"use client";

// PRD 详情「实时输出」标签：按仓库 + Issue 号轮询该 Issue 的 Agent 可见输出。
//
// 复用进程日志抽屉的 offset 轮询模式（2.5s），但数据源换成 Issue 日志 API
// （`/console/repositories/<repo_id>/issues/<N>/logs`）。支持暂停/继续、
// 新尝试切换提示、截断/清理/无日志的明确空态，且关闭标签即停止轮询。

import { useEffect, useRef, useState } from "react";

import { useLogContext, type LogScope } from "./log-context";
import { Button } from "@/components/ui/button";
import { fetchIssueLog } from "@/lib/api/console";
import type { IssueLogChunk } from "@/lib/api/types";

const LOG_POLL_INTERVAL_MS = 2500;
// 防止超长日志拖垮页面，只保留尾部 ~200KB。
const MAX_LOG_CHARS = 200_000;
const LATEST_OUTPUT_LINE_LIMIT = 20;

type IssueLogViewMode = "latest" | "full";

interface PrdIssueOutputViewProps {
  repoId: string;
  issueNumber: number;
  /** 历史查看只读取一次，不跟随新尝试或轮询。 */
  scope?: LogScope;
  mode?: "live" | "history";
}

/**
 * 渲染单个 Issue 的实时输出面板。
 *
 * @param props.repoId - 已注册仓库标识。
 * @param props.issueNumber - 要跟随的 Issue 编号。
 * @param props.mode - 实时跟随或历史单次读取，默认实时跟随。
 * @returns Issue 实时输出面板。
 */
export function PrdIssueOutputView(props: PrdIssueOutputViewProps) {
  return (
    <IssueOutputSession
      key={`${props.repoId}:${props.issueNumber}:${props.mode ?? "live"}:${props.scope?.attempt}:${props.scope?.invocation}`}
      {...props}
    />
  );
}

/** 按仓库、Issue 和查看模式重建缓冲，避免切换后保留上一份输出。 */
function IssueOutputSession({ scope, repoId, issueNumber, mode = "live" }: PrdIssueOutputViewProps) {
  const pinned = scope?.attempt;
  const historical = mode === "history";
  const logIdentity = `${repoId}:${issueNumber}`;
  const [logContent, setLogContent] = useState("");
  const [logViewSelection, setLogViewSelection] = useState<{
    identity: string;
    mode: IssueLogViewMode;
  }>(() => ({ identity: logIdentity, mode: scope?.phase || scope?.invocation ? "full" : "latest" }));
  const [paused, setPaused] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [attemptId, setAttemptId] = useState<string | null>(pinned ?? null);
  const offsetRef = useRef(0);
  const attemptIdRef = useRef<string | null>(null);
  const containerRef = useRef<HTMLPreElement | null>(null);
  const fullLogFollowRef = useRef(true);
  const logViewMode = logViewSelection.identity === logIdentity ? logViewSelection.mode : "latest";
  const search = useLogContext({
    raw: logContent,
    scope,
    identity: repoId + "#" + issueNumber,
    latest: logViewMode === "latest" ? LATEST_OUTPUT_LINE_LIMIT : 0,
    showFull: () => selectLogView("full"),
  });

  useEffect(() => {
    // 切换 PRD / Issue 时重置状态，避免把上一个 Issue 的偏移拼到当前内容。
    // ref 重置可以同步做；state 重置必须异步（React 禁止在 effect 体内同步
    // setState，会把渲染级联放大）。
    offsetRef.current = 0;
    attemptIdRef.current = pinned ?? null;
    fullLogFollowRef.current = true;
    let cancelled = false;
    let reading = false;
    let complete = false;
    let suffix = "";
    const endMarker = scope?.invocation ? "[kc-invocation-end] invocation=" + scope.invocation + " " : "";

    /**
     * 拉取一次 Issue 日志块并按状态机更新视图。
     *
     * 首次请求（attempt 未知）走尾部窗口；之后按 ``offsetRef`` 增量续读。
     * 暂停、卸载或切换 Issue 时直接短路。
     */
    async function pollLog() {
      if (cancelled || paused || reading || complete) {
        return;
      }
      try {
        reading = true;
        const previousOffset = offsetRef.current;
        const chunk: IssueLogChunk = await fetchIssueLog({
          repoId,
          issueNumber,
          offset: offsetRef.current,
          attemptId: attemptIdRef.current,
          // 首次（attempt 未知）取尾部窗口，之后按字节偏移增量续读。
          tail: attemptIdRef.current === null,
        });
        if (cancelled) {
          return;
        }
        // 首次成功响应清空本次会话；跨 Issue 的缓冲由组件 key 隔离。
        if (attemptIdRef.current === null) {
          setLogContent("");
          setNotice(null);
          setAttemptId(null);
        }

        if (chunk.status === "no_attempt") {
          setNotice("该 Issue 暂无可用输出（尚未开始或日志已清理）。");
          return;
        }
        if (chunk.status === "repo_not_found") {
          setNotice("目标仓库未注册或已禁用，无法读取 Issue 输出。");
          return;
        }
        if (chunk.status === "attempt_gone") {
          if (pinned) {
            complete = true;
            setNotice("所选调用的尝试日志已清理。");
            return;
          }
          setNotice(
            chunk.latest_attempt_id && chunk.latest_attempt_id !== attemptIdRef.current
              ? `当前尝试已不可用，已切换到最新尝试 ${chunk.latest_attempt_id}。`
              : "当前尝试已不可用（日志已清理）。",
          );
          // 尝试被清理：重置到最新尝试，避免把旧偏移拼到新文件。
          attemptIdRef.current = chunk.latest_attempt_id;
          offsetRef.current = 0;
          if (chunk.latest_attempt_id) {
            setLogContent("");
          }
          return;
        }
        if (chunk.status === "truncated") {
          setNotice("日志已轮转或截断，已从最新位置续读。");
          offsetRef.current = chunk.next_offset;
          return;
        }

        // 检测是否出现了新尝试（重试/新执行）。
        if (
          !historical &&
          !pinned &&
          chunk.latest_attempt_id &&
          chunk.attempt_id &&
          chunk.latest_attempt_id !== chunk.attempt_id
        ) {
          setNotice(`检测到新尝试：${chunk.attempt_id} → ${chunk.latest_attempt_id}。`);
          attemptIdRef.current = chunk.latest_attempt_id;
          offsetRef.current = 0;
          setLogContent("");
          return;
        }

        if (chunk.attempt_id && chunk.attempt_id !== attemptIdRef.current) {
          setAttemptId(chunk.attempt_id);
          attemptIdRef.current = chunk.attempt_id;
        }
        if (chunk.content) {
          setNotice(null);
          offsetRef.current = chunk.next_offset;
          setLogContent((current) => {
            const merged = current + chunk.content;
            return merged.length > MAX_LOG_CHARS ? merged.slice(-MAX_LOG_CHARS) : merged;
          });
        } else {
          offsetRef.current = chunk.next_offset;
        }
        if (pinned && endMarker) {
          complete = (suffix + chunk.content).includes(endMarker);
          suffix = (suffix + chunk.content).slice(-endMarker.length);
        }
        if (pinned && !complete && !chunk.eof && chunk.next_offset > previousOffset) {
          if (chunk.next_offset < 8 * 1024 * 1024) {
            window.setTimeout(() => void pollLog(), 0);
          } else {
            complete = true;
            setNotice("已读取 8 MiB，日志较大，请在本机查看完整文件。");
          }
        }
      } catch (error) {
        if (!cancelled) {
          setNotice(
            error instanceof Error ? `读取 Issue 输出失败：${error.message}` : "读取 Issue 输出失败。",
          );
        }
      } finally {
        reading = false;
      }
    }

    void pollLog();
    const timer = historical ? undefined : setInterval(() => void pollLog(), LOG_POLL_INTERVAL_MS);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [repoId, issueNumber, paused, historical, pinned, scope?.invocation]);

  useEffect(() => {
    if (search.query) return;
    const container = containerRef.current;
    if (container && logViewMode === "latest") {
      container.scrollTop = 0;
    } else if (container && fullLogFollowRef.current) {
      container.scrollTop = container.scrollHeight;
    }
  }, [logContent, logViewMode, search.query]);

  const selectLogView = (mode: IssueLogViewMode) => {
    setLogViewSelection({ identity: logIdentity, mode });
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2" data-testid="prd-issue-output">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
        <div className="flex flex-wrap items-center gap-2">
          <span data-testid="prd-issue-output-attempt">
            {attemptId
              ? `${historical ? "历史日志文件" : "本次尝试"}：${attemptId}`
              : historical
                ? "读取历史输出…"
                : "等待第一次输出…"}
          </span>
          {notice ? (
            <span className="text-amber-600 dark:text-amber-400" data-testid="prd-issue-output-notice">
              {notice}
            </span>
          ) : null}
        </div>
        {!historical ? (
          <Button
            size="sm"
            variant="outline"
            onClick={() => setPaused((current) => !current)}
            data-testid="prd-issue-output-toggle"
          >
            {paused ? "继续" : "暂停"}
          </Button>
        ) : null}
      </div>
      {/* 行前缀 [HH:MM:SS] 由 runner 机器写入，缺日期与时区信息，浏览器无法
          可靠换算，故原样展示、不做时区转换（见 docs/guides/agent-runner.md）。 */}
      <p className="text-xs text-muted-foreground" data-testid="prd-issue-output-tz-note">
        行首时间 [HH:MM:SS] 为 runner 机器的本地墙钟，不含时区，未做浏览器时区换算。
      </p>
      <div className="flex w-fit border-b border-border" role="group" aria-label="日志视图">
        <Button
          size="sm"
          variant="ghost"
          className={`h-auto rounded-t-md rounded-b-none border-b-2 px-3 py-2 ${
            logViewMode === "latest"
              ? "border-b-primary text-primary"
              : "border-b-transparent text-muted-foreground"
          }`}
          aria-pressed={logViewMode === "latest"}
          title={`显示最近 ${LATEST_OUTPUT_LINE_LIMIT} 行，最新输出置顶`}
          onClick={() => selectLogView("latest")}
          data-testid="prd-issue-output-latest-tab"
        >
          最新输出
        </Button>
        <Button
          size="sm"
          variant="ghost"
          className={`h-auto rounded-t-md rounded-b-none border-b-2 px-3 py-2 ${
            logViewMode === "full"
              ? "border-b-primary text-primary"
              : "border-b-transparent text-muted-foreground"
          }`}
          aria-pressed={logViewMode === "full"}
          onClick={() => selectLogView("full")}
          data-testid="prd-issue-output-full-log-tab"
        >
          完整日志
        </Button>
      </div>
      {search.controls}
      <pre
        ref={containerRef}
        className="min-h-0 flex-1 overflow-auto rounded-md border border-border bg-muted/50 p-3 text-xs break-all whitespace-pre-wrap"
        aria-label={logViewMode === "latest" ? "Issue 最新输出" : "Issue 完整日志"}
        onScroll={(event) => {
          if (logViewMode !== "full") {
            return;
          }
          const container = event.currentTarget;
          fullLogFollowRef.current =
            container.scrollHeight - container.scrollTop - container.clientHeight <= 24;
        }}
        data-testid="prd-issue-output-content"
      >
        {search.output || "（暂无输出）"}
      </pre>
    </div>
  );
}
