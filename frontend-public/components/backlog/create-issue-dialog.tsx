"use client";

// 一句话建 Issue 对话框（FR-8）：等价 CLI `kc issue create --from-prompt`。
//
// 建完即停在未入队态，不自动打就绪标签——入队时机留给用户在标签面板显式决定。

import { useEffect, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import type { BacklogPrd } from "@/lib/api/types";
import { NativeSelect } from "@/components/ui/native-select";
import { createIssueFromPrompt, fetchLaunchOptions } from "@/lib/api/console";

interface CreateIssueDialogProps {
  candidates?: BacklogPrd[];
  repoId: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** 建 Issue 成功后的回调，用于刷新相关列表。 */
  onCreated?: (number: number, url: string) => void;
}

const ISSUE_TYPES = ["feature", "bug"] as const;

/**
 * 一句话建 Issue 对话框。
 *
 * @param props.repoId - 目标仓库。
 * @param props.open - 是否展开。
 * @param props.onOpenChange - 开合回调。
 * @param props.onCreated - 创建成功回调。
 */
export function CreateIssueDialog({
  repoId,
  open,
  candidates,
  onOpenChange,
  onCreated,
}: CreateIssueDialogProps) {
  const [priority, rank] = useState(""),
    [parent, depend] = useState("");
  const [prompt, setPrompt] = useState("");
  const [issueType, setIssueType] = useState<(typeof ISSUE_TYPES)[number]>("feature");
  const [workflowSelection, setWorkflowSelection] = useState({ repoId, workflowId: "" });
  const workflowId = workflowSelection.repoId === repoId ? workflowSelection.workflowId : "";
  const [workflowOptions, setWorkflowOptions] = useState<string[]>([]);
  const [defaultWorkflowId, setDefaultWorkflowId] = useState<string | null>(null);
  const [workflowLoadError, setWorkflowLoadError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!open) return;
    let active = true;
    void fetchLaunchOptions(repoId).then(
      (options) => {
        if (!active) return;
        setWorkflowOptions(options.workflows);
        setDefaultWorkflowId(options.default_workflow_id);
        setWorkflowLoadError(null);
      },
      (error: unknown) => {
        if (active) {
          setWorkflowLoadError(error instanceof Error ? error.message : "无法读取工作流选项。");
        }
      },
    );
    return () => {
      active = false;
    };
  }, [open, repoId]);

  /** 根据当前提示词提交建单请求。 */
  async function submit() {
    const text = prompt.trim();
    if (!text) {
      toast.warning("请输入一句话需求。");
      return;
    }
    setSubmitting(true);
    try {
      const created = await createIssueFromPrompt(repoId, {
        prompt_text: [text, priority && "建议优先级：" + priority, parent && "交付前置：" + parent]
          .filter(Boolean)
          .join("\n"),
        issue_type: issueType,
        workflow_id: workflowId || null,
      });
      toast.success(`已创建 Issue #${created.number}（未入队）。`);
      onCreated?.(created.number, created.issue_url);
      setPrompt("");
      rank("");
      depend("");
      setIssueType("feature");
      setWorkflowSelection({ repoId, workflowId: "" });
      onOpenChange(false);
    } catch (error: unknown) {
      toast.error(error instanceof Error ? error.message : "创建 Issue 失败。");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>一句话建 Issue</DialogTitle>
          <DialogDescription>
            用一句需求描述创建 GitHub Issue；建完停在未入队态，可稍后在标签面板打
            <code className="mx-1 font-mono text-xs">agent/ready</code>
            入队。
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-3">
          <div className="space-y-1.5">
            <Label htmlFor="issue-prompt">需求描述</Label>
            <Textarea
              id="issue-prompt"
              rows={4}
              value={prompt}
              placeholder="例如：给监控面板加一个导出 CSV 的按钮"
              onChange={(event) => setPrompt(event.target.value)}
            />
          </div>
          <div className="flex items-center gap-2">
            <Label htmlFor="issue-type">类型</Label>
            <select
              id="issue-type"
              className="h-8 rounded-md border border-slate-200 bg-white px-2 text-sm dark:border-slate-800 dark:bg-slate-950"
              value={issueType}
              onChange={(event) => setIssueType(event.target.value as (typeof ISSUE_TYPES)[number])}
            >
              {ISSUE_TYPES.map((type) => (
                <option key={type} value={type}>
                  {type}
                </option>
              ))}
            </select>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="issue-workflow">工作流</Label>
            <NativeSelect
              id="issue-workflow"
              aria-label="工作流"
              value={workflowId}
              onChange={(event) =>
                setWorkflowSelection({ repoId, workflowId: event.target.value })
              }
              disabled={Boolean(workflowLoadError)}
            >
              <option value="">
                跟随仓库默认{defaultWorkflowId ? ` · ${defaultWorkflowId}` : "（内置交付）"}
              </option>
              {workflowOptions.map((workflow) => (
                <option key={workflow} value={workflow}>
                  {workflow}
                </option>
              ))}
            </NativeSelect>
            {workflowLoadError ? (
              <p role="alert" className="text-xs text-red-700 dark:text-red-300">
                {workflowLoadError}
              </p>
            ) : null}
          </div>
          {candidates && (
            <>
              <p className="text-xs text-muted-foreground">
                目标仓库 {repoId} · 以下信息写入需求描述，调度依赖以生成的 PRD 为准。
              </p>
              <div className="flex flex-wrap gap-2">
                <NativeSelect
                  aria-label="建议优先级"
                  value={priority}
                  onChange={(e) => rank(e.target.value)}
                >
                  <option value="">不指定优先级</option>
                  {["P0", "P1", "P2", "P3"].map((value) => (
                    <option key={value}>{value}</option>
                  ))}
                </NativeSelect>
                <NativeSelect
                  className="min-w-0 flex-1"
                  aria-label="交付前置"
                  value={parent}
                  onChange={(e) => depend(e.target.value)}
                >
                  <option value="">无前置任务</option>
                  {candidates.map((prd) => (
                    <option
                      key={prd.prd_path}
                      value={prd.issue_number ? "#" + prd.issue_number : prd.prd_path}
                    >
                      {prd.issue_number ? "#" + prd.issue_number + " " : ""}
                      {prd.title}
                    </option>
                  ))}
                </NativeSelect>
              </div>
            </>
          )}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={submitting}>
            取消
          </Button>
          <Button data-testid="create-issue-submit" onClick={() => void submit()} disabled={submitting}>
            {submitting ? "创建中…" : "创建 Issue"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
