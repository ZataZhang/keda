"use client";

// 交付证据模态框：渲染人工验收清单或已有证据索引。
//
// 只看 Markdown 正文，不执行仓库里的 HTML——证据文件不能拿到 Console 同源上下文
// 的脚本能力。页面内的相对图片路径改写到证据取图端点，否则在弹窗里必然是坏图。
// 图片可点开放大，放大层支持方向键在页面内所有图片之间切换。

import { useEffect, useMemo, useState } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import Markdown, { defaultUrlTransform } from "react-markdown";
import remarkGfm from "remark-gfm";
import { handleExternalLinkClick } from "@/lib/open-external";

type HumanReviewPageState =
  | { status: "loading" }
  | {
      status: "ready";
      markdown: string;
      imageBase: string;
      path: string;
      source: string;
    }
  | {
      status: "missing";
      message: string;
      markdown: string;
      imageBase: string;
      path: string;
      source: string;
      evidenceBranchUrl?: string;
    }
  | { status: "error"; message: string };

/** 人审页正文接口的响应形状。 */
type HumanReviewPagePayload = {
  status?: "page" | "missing";
  path: string;
  markdown: string;
  image_base: string;
  message?: string;
  evidence_branch_url?: string;
  /** 证据来源：local 表示仓库本地目录，其他值是证据分支名。 */
  source?: string;
  is_evidence_overview?: boolean;
};

/**
 * 把人审页里的图片地址补成可取图的绝对路径。
 *
 * @param src - Markdown 里写的地址，可能是相对文件名。
 * @param imageBase - 后端给的人审页取图前缀。
 * @returns 可直接交给 img 的地址；地址不合法时返回空串（渲染成空图而不是请求错地址）。
 */
function resolveImageSrc(src: unknown, imageBase: string): string {
  if (typeof src !== "string" || src === "") {
    return "";
  }
  if (/^https?:\/\//i.test(src)) return src;
  // Windows 盘符路径必须在协议过滤前识别；网络图片只允许 HTTP(S)。
  if (/^[a-z][a-z\d+.-]*:/i.test(src) && !/^[a-z]:[\\/]/i.test(src)) return "";
  try {
    return `${imageBase}${encodeURIComponent(decodeURIComponent(src))}`;
  } catch {
    return `${imageBase}${encodeURIComponent(src)}`;
  }
}

/**
 * 按出现顺序取出正文里全部图片地址，作为放大层的切换顺序。
 *
 * @param markdown - 人审页正文。
 * @param imageBase - 后端给的人审页取图前缀。
 * @returns 去重后的图片地址列表。
 */
function collectImageSources(markdown: string, imageBase: string): string[] {
  const pattern = /!\[[^\]]*\]\(\s*(?:<([^>]+)>|([^\s)]+))(?:\s+["'][^"']*["'])?\s*\)/g;
  const sources: string[] = [];
  for (const match of markdown.matchAll(pattern)) {
    const resolved = resolveImageSrc(match[1] ?? match[2], imageBase);
    if (resolved && !sources.includes(resolved)) {
      sources.push(resolved);
    }
  }
  return sources;
}

/**
 * 读取某个任务的人审页正文。
 *
 * @param repoId - 注册仓库标识。
 * @param issueNumber - Issue 编号。
 * @param prdPath - 该 Issue 关联的 PRD 相对路径。
 * @param retry - 是否刷新远端分支索引后重试。
 * @returns 人审页接口响应。
 */
async function fetchHumanReviewPage(
  repoId: string,
  issueNumber: number,
  prdPath: string | null,
  retry: boolean,
): Promise<HumanReviewPagePayload> {
  const params = new URLSearchParams({ repo_id: repoId, issue: String(issueNumber) });
  if (prdPath) params.set("prd_path", prdPath);
  if (retry) params.set("retry", "true");
  const response = await fetch(
    `/api/v1/agent-runner/console/runtime/evidence/page?${params.toString()}`,
    { credentials: "include" },
  );
  if (!response.ok) {
    const responsePayload = (await response.json().catch(() => ({}))) as { detail?: unknown };
    const errorDetail = responsePayload.detail;
    const message =
      typeof errorDetail === "string"
        ? errorDetail
        : typeof errorDetail === "object" && errorDetail !== null && "message" in errorDetail
          ? String((errorDetail as { message: unknown }).message)
          : `读取证据失败（HTTP ${response.status}）`;
    throw new Error(message);
  }
  return (await response.json()) as HumanReviewPagePayload;
}

/**
 * 人审页模态框：分别呈现加载、缺页、读取失败和正文状态。
 *
 * @param props - 任务身份、证据定位参数与关闭回调。
 * @returns 覆盖全屏的阅读层。
 */
export function RuntimeTaskHumanReviewPage({
  repoId,
  issueNumber,
  prdPath,
  identity,
  onClose,
}: {
  repoId: string;
  issueNumber: number;
  prdPath: string | null;
  identity: string;
  onClose: () => void;
}) {
  const [state, setState] = useState<HumanReviewPageState>({ status: "loading" });
  const [zoomedSrc, setZoomedSrc] = useState<string | null>(null);
  const [failedImages, setFailedImages] = useState<ReadonlySet<string>>(() => new Set());
  const [retryCount, setRetryCount] = useState(0);

  useEffect(() => {
    let cancelled = false;
    fetchHumanReviewPage(repoId, issueNumber, prdPath, retryCount > 0)
      .then((payload) => {
        if (!cancelled) {
          setFailedImages(new Set());
          setZoomedSrc(null);
          if (payload.status === "missing" || payload.is_evidence_overview) {
            setState({
              status: "missing",
              message: payload.message ?? "该任务尚未发布人审页。",
              markdown: payload.markdown,
              imageBase: payload.image_base,
              path: payload.path,
              source: payload.source ?? "local",
              evidenceBranchUrl: payload.evidence_branch_url,
            });
          } else {
            setState({
              status: "ready",
              markdown: payload.markdown,
              imageBase: payload.image_base,
              path: payload.path,
              source: payload.source ?? "local",
            });
          }
        }
      })
      .catch((error: unknown) => {
        if (!cancelled) {
          setState({
            status: "error",
            message: error instanceof Error ? error.message : "读取证据失败。",
          });
        }
      });
    return () => {
      cancelled = true;
    };
  }, [repoId, issueNumber, prdPath, retryCount]);

  const readableState = state.status === "ready" || state.status === "missing" ? state : null;

  const images = useMemo(
    () =>
      readableState
        ? collectImageSources(readableState.markdown, readableState.imageBase).filter(
            (src) => !failedImages.has(src),
          )
        : [],
    [readableState, failedImages],
  );

  // 放大层打开时才挂键盘监听：左右切图、Esc 只退出放大，不关掉人审页本身。
  useEffect(() => {
    if (zoomedSrc === null) {
      return;
    }
    /**
     * 放大层键盘操作：左右切图、Esc 只退出放大层。
     *
     * @param event - 浏览器键盘事件。
     */
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        setZoomedSrc(null);
        return;
      }
      if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
        event.preventDefault();
        const index = images.indexOf(zoomedSrc);
        if (index < 0) return;
        const delta = event.key === "ArrowLeft" ? -1 : 1;
        setZoomedSrc(images[(index + delta + images.length) % images.length]);
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [zoomedSrc, images]);

  const remoteImageFailed = readableState?.source.startsWith("iar-evidence/") && failedImages.size > 0;
  const zoomIndex = zoomedSrc === null ? -1 : images.indexOf(zoomedSrc);

  /**
   * 标记失败图片；如果正在查看该图，则退出放大层。
   *
   * @param src - 加载失败的证据图片地址。
   */
  function markImageFailed(src: string) {
    setFailedImages((previous) => new Set(previous).add(src));
    setZoomedSrc((current) => (current === src ? null : current));
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-slate-950/70 p-6"
      role="dialog"
      aria-modal="true"
      aria-label={`${identity} 交付证据`}
      data-testid="runtime-task-evidence-page-dialog"
      onClick={onClose}
    >
      <div
        className="w-full max-w-4xl rounded-lg bg-background p-4 shadow-xl"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="mb-3 flex items-center justify-between gap-3 text-sm">
          <span className="font-medium text-foreground">
            {identity} {state.status === "ready" ? "人工验收" : "交付证据"}
            {readableState ? (
              <span className="ml-2 text-xs font-normal text-muted-foreground">
                {readableState.path}
                {readableState.source !== "local" ? ` · 来自 ${readableState.source}` : ""}
              </span>
            ) : null}
          </span>
          <button
            type="button"
            onClick={onClose}
            className="rounded-md border border-border px-2 py-0.5 text-xs"
          >
            关闭
          </button>
        </div>
        {state.status === "loading" ? (
          <p className="py-8 text-center text-sm text-muted-foreground">正在读取证据…</p>
        ) : null}
        {state.status === "error" || remoteImageFailed ? (
          <div className="py-8 text-center" role="alert" data-testid="runtime-task-evidence-error">
            <p className="mb-3 text-sm text-red-600">{state.status === "error" ? state.message : "读取证据图片失败，请重试。"}</p>
            <button
              type="button"
              onClick={() => {
                setState({ status: "loading" });
                setRetryCount((previousCount) => previousCount + 1);
              }}
              className="rounded-md border border-border bg-background px-3 py-1.5 text-sm text-foreground hover:bg-muted"
              data-testid="runtime-task-evidence-retry"
            >
              {remoteImageFailed ? "刷新远端证据" : "重试"}
            </button>
          </div>
        ) : null}
        {state.status === "missing" ? (
          <div
            className="mb-4 rounded-md border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-900 dark:bg-amber-950/50 dark:text-amber-200"
            role="status"
            data-testid="runtime-task-evidence-missing"
          >
            <p className="font-medium">缺少人审页</p>
            <p className="mt-1">{state.message}</p>
            {state.evidenceBranchUrl ? (
              <a
                href={state.evidenceBranchUrl}
                target="_blank"
                rel="noreferrer"
                onClick={handleExternalLinkClick}
                className="mt-2 inline-block text-amber-800 underline dark:text-amber-200"
                data-testid="runtime-task-evidence-branch-link"
              >
                打开证据分支
              </a>
            ) : null}
          </div>
        ) : null}
        {readableState && readableState.markdown ? (
          <div
            className="prd-markdown max-w-none text-sm"
            data-testid="runtime-task-evidence-page-body"
          >
            <Markdown
              remarkPlugins={[remarkGfm]}
              urlTransform={(url, key) =>
                key === "src"
                  ? resolveImageSrc(url, readableState.imageBase)
                  : defaultUrlTransform(url)
              }
              components={{
                a: ({ href, title, children }) => {
                  if (!href) return <span>{children}</span>;
                  if (href.startsWith("#")) return <a href={href} title={title}>{children}</a>;

                  let destination = href;
                  if (!/^(?:https?:|\/\/)/i.test(href)) {
                    // 附件端点只接受同目录文件名，仓库路径不能作为控制台页面打开。
                    const attachment = /^(?:\.\/)?([^/:\\?#]+)(?:#[^\r\n]*)?$/.exec(href);
                    if (!attachment || !/\.(?:png|jpe?g|gif|webp|txt|log|md|json)$/i.test(attachment[1])) {
                      return <span title="此链接指向证据目录以外的路径或不支持的附件">{children}</span>;
                    }
                    // 保留 Markdown 已编码的文件名，同时防止查询分隔符被当成参数。
                    destination = `${readableState.imageBase}${attachment[1].replaceAll("&", "%26").replaceAll("+", "%2B")}`;
                  }
                  return (
                    <a
                      href={destination}
                      title={title}
                      target="_blank"
                      rel="noreferrer"
                      onClick={handleExternalLinkClick}
                    >
                      {children}
                    </a>
                  );
                },
                img: ({ src, alt }) => {
                  const resolved = typeof src === "string" ? src : "";
                  if (!resolved || failedImages.has(resolved)) {
                    return (
                      <span className="rounded-md border border-border px-2 py-1 text-sm text-muted-foreground">
                        {alt ? `${alt}：` : ""}图片加载失败
                        {resolved ? (
                          <button
                            type="button"
                            className="ml-2 underline"
                            onClick={() => {
                              setFailedImages((previous) => {
                                const remaining = new Set(previous);
                                remaining.delete(resolved);
                                return remaining;
                              });
                            }}
                          >
                            重试
                          </button>
                        ) : null}
                      </span>
                    );
                  }
                  return (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img
                      src={resolved}
                      alt={alt ?? ""}
                      className="max-w-full cursor-zoom-in rounded-md border border-border"
                      onError={() => markImageFailed(resolved)}
                      onClick={(event) => {
                        event.stopPropagation();
                        setZoomedSrc(resolved);
                      }}
                      data-testid="runtime-task-evidence-page-image"
                    />
                  );
                },
              }}
            >
              {readableState.markdown}
            </Markdown>
          </div>
        ) : null}
      </div>
      {zoomedSrc ? (
        <div
          className="fixed inset-0 z-[60] flex cursor-zoom-out items-center justify-center bg-slate-950/85 p-6"
          role="dialog"
          aria-modal="true"
          aria-label="查看大图"
          data-testid="runtime-task-evidence-page-zoom"
          onClick={(event) => {
            // 只退出放大层：事件不能再冒泡到人审页遮罩，否则会连页面一起关掉。
            event.stopPropagation();
            setZoomedSrc(null);
          }}
        >
          {images.length > 1 && zoomIndex >= 0 ? (
            <button
              type="button"
              aria-label="上一张"
              className="absolute left-6 rounded-full bg-white/90 p-2 text-foreground shadow hover:bg-white"
              onClick={(event) => {
                event.stopPropagation();
                setZoomedSrc(images[(zoomIndex - 1 + images.length) % images.length]);
              }}
            >
              <ChevronLeft size={18} aria-hidden />
            </button>
          ) : null}
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src={zoomedSrc}
            onError={() => markImageFailed(zoomedSrc)}
            alt=""
            className="max-h-[90vh] max-w-full cursor-zoom-out rounded-md bg-background shadow-2xl"
          />
          {images.length > 1 && zoomIndex >= 0 ? (
            <button
              type="button"
              aria-label="下一张"
              className="absolute right-6 rounded-full bg-white/90 p-2 text-foreground shadow hover:bg-white"
              onClick={(event) => {
                event.stopPropagation();
                setZoomedSrc(images[(zoomIndex + 1) % images.length]);
              }}
            >
              <ChevronRight size={18} aria-hidden />
            </button>
          ) : null}
          {images.length > 1 && zoomIndex >= 0 ? (
            <span className="absolute bottom-6 rounded-full bg-slate-900/80 px-3 py-1 text-xs text-white">
              {zoomIndex + 1} / {images.length} · ←/→ 切换 · Esc 关闭
            </span>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
