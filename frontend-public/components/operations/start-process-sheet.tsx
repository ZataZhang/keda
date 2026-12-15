import {
  Sheet,
  SheetHeader,
  SheetContent,
  SheetTitle,
  SheetTrigger,
  SheetDescription,
} from "@/components/ui/sheet"
import { useState, useRef, useEffect } from "react"
import { Plus } from "lucide-react"
import { Button } from "@/components/ui/button"
import { NativeSelect } from "@/components/ui/native-select"
import type { RunnerProcessKind } from "@/lib/api/types"
import type { useRepositorySelection } from "@/lib/console-repository-selection"
import type { useProcessActions } from "./process-actions"
import { KIND_LABELS } from "./process-monitor"

const startKinds: RunnerProcessKind[] = ["daemon", "run_once"]

/** 单次启动跟随仓库筛选，补齐操作使用全部已启用的仓库。 */
export function StartProcessSheet({
  selection,
  repo,
  daemonCounts,
  count,
  blocked,
  apply,
  startMissing,
}: {
  selection: ReturnType<typeof useRepositorySelection>
  repo: string
  daemonCounts: Map<string, number>
  count: number
  blocked: boolean
  apply: ReturnType<typeof useProcessActions>["apply"]
  startMissing: () => Promise<boolean>
}) {
  const { enabledRepositories: enabled, selectedRepoId, selectRepoId } = selection
  const [open, setOpen] = useState(false)
  const [kind, setKind] = useState<RunnerProcessKind>("daemon")
  const startTarget = enabled.find((entry) => entry.repo_id === selectedRepoId)
  const existing = kind === "daemon" && daemonCounts.has(selectedRepoId)
  const synced = useRef("")
  useEffect(() => {
    if (repo !== synced.current && (!repo || enabled.some((entry) => entry.repo_id === repo))) {
      synced.current = repo
      if (repo) selectRepoId(repo)
    }
  }, [repo, enabled, selectRepoId])
  return (
    <Sheet open={open} onOpenChange={setOpen}>
      <SheetTrigger asChild>
        <Button size="sm">
          <Plus />
          启动进程
        </Button>
      </SheetTrigger>
      <SheetContent className="w-full overflow-y-auto sm:max-w-md">
        <SheetHeader>
          <SheetTitle>启动进程</SheetTitle>
          <SheetDescription>每个仓库可独立启动守护进程。进程在后台运行，关闭页面不会停止。</SheetDescription>
        </SheetHeader>
        <div className="grid gap-4 px-4 text-sm">
          <label className="grid gap-2">
            目标仓库
            <NativeSelect
              value={selectedRepoId}
              aria-label="目标仓库"
              onChange={(e) => selectRepoId(e.target.value)}
            >
              {!enabled.length && <option value="">无可用仓库</option>}
              {enabled.map((entry) => (
                <option key={entry.repo_id} value={entry.repo_id}>
                  {entry.repo_id}
                </option>
              ))}
            </NativeSelect>
          </label>
          <label className="grid gap-2">
            进程类型
            <NativeSelect
              aria-label="进程类型"
              value={kind}
              onChange={(e) => setKind(e.target.value as RunnerProcessKind)}
            >
              {startKinds.map((k) => (
                <option key={k} value={k}>
                  {KIND_LABELS[k]}
                </option>
              ))}
            </NativeSelect>
          </label>
          {startTarget?.path_exists === false ? (
            <p>仓库路径不存在</p>
          ) : existing ? (
            <p>该仓库已有守护进程运行。</p>
          ) : null}
          <Button
            disabled={blocked || !startTarget || startTarget.path_exists === false || existing}
            onClick={async () => {
              if (await apply({ verb: "启动", rows: [{ repo_id: selectedRepoId, kind }] })) setOpen(false)
            }}
          >
            启动
          </Button>
          <div className="space-y-3 border-t pt-4">
            <p className="font-medium">补齐守护进程 · {count}</p>
            <p className="text-xs text-muted-foreground">
              检查全部已启用仓库，跳过已运行和路径失效的仓库，不受列表筛选影响。
            </p>
            <Button
              variant="outline"
              disabled={blocked || !count}
              onClick={async () => {
                if (await startMissing()) setOpen(false)
              }}
            >
              启动缺失的守护进程
            </Button>
          </div>
        </div>
      </SheetContent>
    </Sheet>
  )
}
