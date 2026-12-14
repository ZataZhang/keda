"use client"
import { useSearchParams } from "next/navigation"
import { NativeSelect } from "@/components/ui/native-select"
import type { RegistryRepositoryEntry } from "@/lib/api/types"

/** 只在切换详情时增加浏览器历史，保留未修改的筛选条件。 */
export function useDirectoryRoute() {
  const params = useSearchParams()
  /** 仅更新指定的 URL 参数，空值清除对应条件。 */
  function update(patch: Record<string, string>, push = false) {
    const url = new URL(window.location.href)
    for (const [key, value] of Object.entries(patch)) {
      if (value) url.searchParams.set(key, value)
      else url.searchParams.delete(key)
    }
    if (url.href !== location.href) window.history[push ? "pushState" : "replaceState"](null, "", url)
  }
  return { params, update, repo: params.get("repo") || "" }
}

/** 无仓库视角时展示服务端默认定义。 */
export function WorkflowScope({
  repositories,
  repo,
  onChange,
}: {
  repositories?: RegistryRepositoryEntry[]
  repo: string
  onChange: (id: string) => void
}) {
  const available = repositories?.filter((entry) => entry.enabled) ?? []
  return (
    <NativeSelect aria-label="工作流仓库" value={repo} onChange={(e) => onChange(e.target.value)}>
      <option value="">全局</option>
      {repo && !available.some((entry) => entry.repo_id === repo) && <option value={repo}>{repo}</option>}
      {available.map((entry) => (
        <option key={entry.repo_id} value={entry.repo_id}>
          {entry.display_name || entry.repo_id}
        </option>
      ))}
    </NativeSelect>
  )
}
