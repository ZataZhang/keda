import Link from "next/link"
import { Ellipsis } from "lucide-react"
import { RepositoryProcesses } from "@/components/operations/process-monitor"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import type { RegistryRepositoryEntry, RunnerProcessRecord } from "@/lib/api/types"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"

const identityLayout =
  "@[60rem]:grid @[60rem]:grid-cols-[minmax(0,2fr)_minmax(0,3fr)] @[60rem]:items-center @[60rem]:gap-4"

/** 以可用宽度决定路径是否独立对齐，始终为操作保留空间。 */
export function RegistryTable({
  repositories,
  records,
  onToggle,
  onRemove,
}: {
  repositories: RegistryRepositoryEntry[]
  records: RunnerProcessRecord[]
  onToggle: (entry: RegistryRepositoryEntry) => void
  onRemove: (entry: RegistryRepositoryEntry) => void
}) {
  return (
    <table className="block w-full table-fixed text-left text-sm @[40rem]:table" data-testid="registry-table">
      <thead className="hidden border-y bg-muted/50 text-xs text-muted-foreground @[40rem]:table-header-group">
        <tr>
          <th className="px-3 py-2 font-medium">
            <div className={identityLayout}>
              <span>
                仓库<span className="@[60rem]:hidden"> / 本地路径</span>
              </span>
              <span className="hidden @[60rem]:block">本地路径</span>
            </div>
          </th>
          <th className="w-20 font-medium">接入状态</th>
          <th className="w-48 font-medium">守护进程 / 日志</th>
          <th className="w-28 pr-3 text-right font-medium">操作</th>
        </tr>
      </thead>
      <tbody className="block border-t @[40rem]:table-row-group">
        {repositories.map((entry) => (
          <tr
            key={entry.repo_id}
            className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-y-2 border-b py-3 hover:bg-muted/30 @[40rem]:table-row"
          >
            <td className="min-w-0 pr-2 @[40rem]:px-3 @[40rem]:py-3">
              <div className={identityLayout}>
                <div className="flex flex-wrap items-baseline gap-x-2 [overflow-wrap:anywhere] @[60rem]:flex-col">
                  <Link
                    href={`/app/repositories/lifecycle/?scope=repository&repo_id=${encodeURIComponent(entry.repo_id)}`}
                    className="font-semibold hover:text-primary hover:underline"
                    aria-label={`配置仓库 ${entry.display_name ?? entry.repo_id} 的执行器与模型`}
                    title="配置此仓库的执行器与模型"
                  >
                    {entry.repo_id}
                  </Link>
                  {entry.display_name && entry.display_name !== entry.repo_id && (
                    <span className="text-xs text-muted-foreground">{entry.display_name}</span>
                  )}
                </div>
                <div className="mt-1 text-xs break-all text-muted-foreground @[60rem]:mt-0">
                  {entry.path}
                  {!entry.path_exists && (
                    <Badge variant="warning" className="ml-2">
                      路径不存在
                    </Badge>
                  )}
                </div>
              </div>
            </td>
            <td className="justify-self-end text-xs">
              <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
                <span
                  className={`size-1.5 rounded-full ${entry.enabled ? "bg-emerald-600" : "bg-muted-foreground"}`}
                />
                {entry.enabled ? "已启用" : "已停用"}
              </span>
            </td>
            <td className="min-w-0 pr-2">
              <RepositoryProcesses records={records} repo={entry.repo_id} />
            </td>
            <td className="justify-self-end @[40rem]:pr-2">
              <div className="flex items-center justify-end gap-1">
                {entry.enabled && (
                  <Link
                    className="px-1 text-xs whitespace-nowrap text-primary hover:underline"
                    href={{ pathname: "/app/workflows/", query: { repo: entry.repo_id } }}
                  >
                    工作流
                  </Link>
                )}
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <Button variant="ghost" size="icon-sm" aria-label={`更多操作 ${entry.repo_id}`}>
                      <Ellipsis />
                    </Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end">
                    <DropdownMenuItem onSelect={() => void onToggle(entry)}>
                      {entry.enabled ? "停用" : "启用"}
                    </DropdownMenuItem>
                    <DropdownMenuItem variant="destructive" onSelect={() => void onRemove(entry)}>
                      移除
                    </DropdownMenuItem>
                  </DropdownMenuContent>
                </DropdownMenu>
              </div>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}
