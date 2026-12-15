"use client"
/* eslint-disable react-hooks/set-state-in-effect */

// 项目页：仓库 registry 管理（列表 / 添加 / 启停）+ 审计日志。
//
// registry（config.toml 的 [agent_runner.repositories.*]）仍是事实来源，
// 本页只是它的受控编辑器；写回保留文件注释与格式。

import { useProcessMonitor, daemonFor, processState } from "@/components/operations/process-monitor"
import { includesTerms } from "@/lib/console-search"
import { useCallback, useEffect, useState } from "react"
import { toast } from "sonner"

import { FolderSearch, History, Plus } from "lucide-react"
import { RegistryTable } from "@/components/agent-runner/registry-table"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import {
  DirectoryPickerDialog,
  type DirectorySelection,
} from "@/components/agent-runner/directory-picker-dialog"
import { RepositoriesWorkspaceTabs } from "@/components/agent-runner/repositories-workspace-tabs"
import { ConsolePage, ConsolePageHeader } from "@/components/layout/console-page"
import { confirmAction } from "@/lib/confirm-action"
import { formatLocalDateTime } from "@/lib/utils"
import {
  addRegistryRepository,
  batchAddRepositories,
  discoverRepositories,
  fetchAuditLog,
  fetchRegistryRepositories,
  removeRegistryRepository,
  setRegistryRepositoryEnabled,
} from "@/lib/api/console"
import type { AuditEntry, DiscoveredRepositoryEntry, RegistryRepositoryEntry } from "@/lib/api/types"

/** 发现本地仓库并维护接入配置。 */
export default function RepositoriesPage() {
  const [repositories, setRepositories] = useState<RegistryRepositoryEntry[]>([])
  const monitor = useProcessMonitor()
  const filtered = repositories.filter((entry) => {
    const state = processState(daemonFor(monitor.records, entry.repo_id))
    return (
      (!monitor.status || monitor.status === state) &&
      includesTerms(monitor.query, [
        entry.repo_id,
        entry.display_name ?? "",
        entry.path,
        ...monitor.records.filter((row) => row.repo_id === entry.repo_id).map((row) => String(row.pid)),
      ])
    )
  })
  const [panel, setPanel] = useState<"scan" | "add" | "audit" | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState(false)
  const [newRepoId, setNewRepoId] = useState("")
  const [newRepoPath, setNewRepoPath] = useState("")
  const [newDisplayName, setNewDisplayName] = useState("")
  const [submitting, setSubmitting] = useState(false)
  const [scanRoot, setScanRoot] = useState("")
  const [discovered, setDiscovered] = useState<DiscoveredRepositoryEntry[]>([])
  const [selectedDiscovered, setSelectedDiscovered] = useState<Set<string>>(new Set())
  const [scanning, setScanning] = useState(false)
  const [syncing, setSyncing] = useState(false)
  // 目录选择器当前要回填哪个输入框；null 表示未打开。
  const [pickerTarget, setPickerTarget] = useState<"newRepo" | "scanRoot" | null>(null)

  const refresh = useCallback(async () => {
    try {
      setRepositories(await fetchRegistryRepositories())
      setLoadError(false)
    } catch (error) {
      setLoadError(true)
      toast.error(error instanceof Error ? error.message : "无法加载仓库列表。")
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void refresh()
  }, [refresh])

  /** 提交手动填写的仓库配置。 */
  async function handleAdd() {
    if (!newRepoId || !newRepoPath) {
      toast.warning("repo_id 和路径均为必填。")
      return
    }
    setSubmitting(true)
    try {
      await addRegistryRepository({
        repo_id: newRepoId,
        path: newRepoPath,
        display_name: newDisplayName || undefined,
      })
      toast.success(`已添加仓库 ${newRepoId} 并写回 config.toml。`)
      setNewRepoId("")
      setNewRepoPath("")
      setNewDisplayName("")
      setPanel((current) => (current === "add" ? null : current))
      await refresh()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "添加仓库失败。")
    } finally {
      setSubmitting(false)
    }
  }

  /** 扫描指定目录下的候选仓库。 */
  async function handleScan() {
    if (!scanRoot) {
      toast.warning("请输入扫描根目录。")
      return
    }
    setScanning(true)
    setDiscovered([])
    setSelectedDiscovered(new Set())
    try {
      const entries = await discoverRepositories(scanRoot)
      setDiscovered(entries)
      if (entries.length === 0) {
        toast.info("未找到已初始化 KedaCode 的 git 仓库。")
      }
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "扫描失败。")
    } finally {
      setScanning(false)
    }
  }

  /** 切换单个扫描结果的选中状态。 */
  function toggleDiscoveredSelection(repoId: string) {
    setSelectedDiscovered((previous) => {
      const next = new Set(previous)
      if (next.has(repoId)) {
        next.delete(repoId)
      } else {
        next.add(repoId)
      }
      return next
    })
  }

  const allSelected =
    selectedDiscovered.size > 0 &&
    selectedDiscovered.size === discovered.filter((entry) => !entry.already_registered).length

  /** 选中尚未接入的扫描结果。 */
  function selectAllUnregistered() {
    const unregistered = discovered.filter((entry) => !entry.already_registered).map((entry) => entry.repo_id)
    setSelectedDiscovered(new Set(unregistered))
  }

  /** 批量接入已选仓库。 */
  async function handleSyncSelected() {
    const selectedEntries = discovered.filter((entry) => selectedDiscovered.has(entry.repo_id))
    if (selectedEntries.length === 0) {
      toast.warning("请先勾选要同步的仓库。")
      return
    }
    setSyncing(true)
    try {
      const result = await batchAddRepositories(selectedEntries)
      const messages: string[] = []
      if (result.added.length > 0) {
        messages.push(`已添加 ${result.added.length} 个`)
      }
      if (result.skipped.length > 0) {
        messages.push(`跳过 ${result.skipped.length} 个已注册`)
      }
      if (result.errors.length > 0) {
        messages.push(`${result.errors.length} 个失败`)
      }
      if (result.errors.length) {
        toast.warning(messages.join("，"))
        const registered = new Set([...result.added.map((repo) => repo.repo_id), ...result.skipped])
        setDiscovered((previous) =>
          previous.map((repo) =>
            registered.has(repo.repo_id) ? { ...repo, already_registered: true } : repo
          )
        )
      } else {
        toast.success(messages.join("，") || "同步完成。")
        setDiscovered([])
        setPanel((current) => (current === "scan" ? null : current))
      }
      setSelectedDiscovered(new Set())
      await refresh()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "同步失败。")
    } finally {
      setSyncing(false)
    }
  }

  /** 切换仓库的启用状态。 */
  async function handleToggle(entry: RegistryRepositoryEntry) {
    const verb = entry.enabled ? "停用" : "启用"
    const confirmed = await confirmAction(`确认${verb}仓库 ${entry.repo_id}？`)
    if (!confirmed) {
      return
    }
    try {
      await setRegistryRepositoryEnabled(entry.repo_id, !entry.enabled)
      toast.success(`仓库 ${entry.repo_id} 已${verb}。`)
      await refresh()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : `${verb}失败。`)
    }
  }

  /** 从接入配置中移除指定仓库。 */
  async function handleRemove(entry: RegistryRepositoryEntry) {
    const confirmed = await confirmAction(
      `确认移除仓库 ${entry.repo_id} 的注册？\n\n` +
        "只会停止它的 daemon 并从 config.toml 删除注册条目；" +
        "本地仓库目录不会被删除，需要时请自行在外部处理。"
    )
    if (!confirmed) {
      return
    }
    try {
      await removeRegistryRepository(entry.repo_id)
      toast.success(`已移除仓库 ${entry.repo_id} 的注册，本地仓库未改动。`)
      await refresh()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "移除失败。")
    }
  }

  /** 把目录选择器的结果回填到对应输入框。 */
  function handleDirectorySelected(selection: DirectorySelection) {
    if (pickerTarget === "scanRoot") {
      changeRoot(selection.path)
      return
    }
    setNewRepoPath(selection.path)
    // 用户已手填过的值优先，选择器只补空缺，避免覆盖输入。
    setNewRepoId((current) => current || selection.suggestedRepoId)
    setNewDisplayName((current) => current || selection.suggestedDisplayName)
  }

  /** 更换目录时清空上一目录的扫描结果，防止误同步。 */
  function changeRoot(path: string) {
    setScanRoot(path)
    setSelectedDiscovered(new Set())
    setDiscovered([])
  }

  return (
    <ConsolePage>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <ConsolePageHeader title="项目接入" />
        <div className="flex flex-wrap items-center gap-1.5">
          <Sheet open={panel === "audit"} onOpenChange={(open) => setPanel(open ? "audit" : null)}>
            <SheetTrigger asChild>
              <Button size="sm" variant="ghost">
                <History />
                审计日志
              </Button>
            </SheetTrigger>
            <SheetContent className="w-full sm:max-w-xl">
              <SheetHeader>
                <SheetTitle>审计日志</SheetTitle>
                <SheetDescription>最近 50 条操作记录</SheetDescription>
              </SheetHeader>
              <AuditHistory />
            </SheetContent>
          </Sheet>
          <Sheet open={panel === "scan"} onOpenChange={(open) => setPanel(open ? "scan" : null)}>
            <SheetTrigger asChild>
              <Button size="sm" variant="outline">
                <FolderSearch />
                扫描本地
              </Button>
            </SheetTrigger>
            <SheetContent className="w-full sm:max-w-3xl">
              <SheetHeader>
                <SheetTitle>扫描本地 KedaCode 仓库</SheetTitle>
                <SheetDescription>
                  从根目录发现仓库，勾选后同步到 config.toml。已注册仓库会自动跳过。
                </SheetDescription>
              </SheetHeader>
              <div className="flex min-h-0 flex-col gap-4 overflow-y-auto px-4 pb-6">
                <fieldset disabled={scanning || syncing} className="min-w-0 space-y-4">
                  <div className="flex flex-wrap items-center gap-2">
                    <Input
                      aria-label="扫描根目录"
                      className="min-w-44 flex-1"
                      placeholder="扫描根目录，如 /Users/zata/code"
                      value={scanRoot}
                      onChange={(event) => changeRoot(event.target.value)}
                    />
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => setPickerTarget("scanRoot")}
                      data-testid="repositories-scan-root-picker"
                    >
                      选择目录…
                    </Button>
                    <Button size="sm" onClick={() => void handleScan()} disabled={scanning}>
                      {scanning ? "扫描中…" : "扫描"}
                    </Button>
                  </div>

                  {discovered.length > 0 && (
                    <>
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <p className="text-xs text-slate-500">
                          共发现 {discovered.length} 个仓库，其中{" "}
                          {discovered.filter((entry) => entry.already_registered).length} 个已注册。
                        </p>
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() =>
                            allSelected ? setSelectedDiscovered(new Set()) : selectAllUnregistered()
                          }
                        >
                          {allSelected ? "取消选择" : "全选未注册"}
                        </Button>
                      </div>
                      <div className="divide-y border-y text-sm">
                        {discovered.map((entry) => (
                          <label key={entry.repo_id} className="flex items-center gap-3 py-3">
                            <input
                              type="checkbox"
                              aria-label={`选择 ${entry.repo_id}`}
                              checked={selectedDiscovered.has(entry.repo_id)}
                              disabled={entry.already_registered}
                              onChange={() => toggleDiscoveredSelection(entry.repo_id)}
                            />
                            <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">
                              <span className="font-medium">{entry.repo_id}</span>
                              {entry.display_name && entry.display_name !== entry.repo_id && (
                                <span className="ml-2 text-xs text-muted-foreground">
                                  {entry.display_name}
                                </span>
                              )}
                              <span className="block text-xs text-muted-foreground">{entry.path}</span>
                            </span>
                            <Badge variant={entry.already_registered ? "default" : "ready"}>
                              {entry.already_registered ? "已注册" : "未注册"}
                            </Badge>
                          </label>
                        ))}
                      </div>
                      <div className="flex justify-end">
                        <Button
                          size="sm"
                          onClick={() => void handleSyncSelected()}
                          disabled={syncing || selectedDiscovered.size === 0}
                        >
                          {syncing ? "同步中…" : `同步选中仓库 (${selectedDiscovered.size})`}
                        </Button>
                      </div>
                    </>
                  )}
                </fieldset>
              </div>
            </SheetContent>
          </Sheet>
          <Sheet open={panel === "add"} onOpenChange={(open) => setPanel(open ? "add" : null)}>
            <SheetTrigger asChild>
              <Button size="sm">
                <Plus />
                添加仓库
              </Button>
            </SheetTrigger>
            <SheetContent className="w-full sm:max-w-md">
              <SheetHeader>
                <SheetTitle>添加仓库</SheetTitle>
                <SheetDescription>
                  选择本地 Git 仓库后自动补全名称。路径须存在且未被占用，写入 config.toml
                  时保留原有注释和格式。
                </SheetDescription>
              </SheetHeader>
              <form
                className="min-h-0 overflow-y-auto px-4 pb-6"
                onSubmit={(event) => {
                  event.preventDefault()
                  void handleAdd()
                }}
              >
                <fieldset disabled={submitting} className="min-w-0 space-y-5 text-sm">
                  <div className="space-y-2">
                    <label htmlFor="registry-path">本地路径</label>
                    <div className="flex items-center gap-2">
                      <Input
                        id="registry-path"
                        className="min-w-0 flex-1"
                        placeholder="本地路径，如 /Users/me/code/foo"
                        value={newRepoPath}
                        onChange={(event) => setNewRepoPath(event.target.value)}
                      />
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        onClick={() => setPickerTarget("newRepo")}
                        data-testid="repositories-add-path-picker"
                      >
                        选择目录…
                      </Button>
                    </div>
                  </div>
                  <label className="grid gap-2">
                    仓库 ID
                    <Input
                      placeholder="repo_id（小写-连字符）"
                      value={newRepoId}
                      onChange={(event) => setNewRepoId(event.target.value)}
                    />
                  </label>
                  <label className="grid gap-2">
                    显示名
                    <Input
                      placeholder="显示名（可选）"
                      value={newDisplayName}
                      onChange={(event) => setNewDisplayName(event.target.value)}
                    />
                  </label>
                  <Button size="sm" type="submit">
                    {submitting ? "校验中…" : "校验并添加"}
                  </Button>
                </fieldset>
              </form>
            </SheetContent>
          </Sheet>
        </div>
      </div>
      <RepositoriesWorkspaceTabs activeTab="list" />
      <section className="@container min-w-0 space-y-3" aria-label="仓库列表">
        <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
          <span className="text-sm font-medium">
            已注册仓库{" "}
            <span className="ml-1 text-muted-foreground tabular-nums">
              {filtered.length} / {repositories.length}
            </span>
          </span>
          <div className="min-w-0 grow basis-80 space-y-2">{monitor.toolbar()}</div>
        </div>
        {loadError && (
          <p role="alert" className="text-sm text-destructive">
            仓库列表读取失败。
            <Button size="sm" variant="ghost" onClick={() => void refresh()}>
              重试
            </Button>
          </p>
        )}
        {loading ? (
          <p role="status">读取仓库中…</p>
        ) : !repositories.length ? (
          !loadError && (
            <p className="py-6 text-center text-sm text-muted-foreground">
              暂无已注册仓库，Runner 默认使用当前仓库。
            </p>
          )
        ) : !filtered.length ? (
          <p className="py-6 text-center text-sm text-muted-foreground">没有匹配的仓库。</p>
        ) : (
          <RegistryTable
            repositories={filtered}
            records={monitor.records}
            onToggle={handleToggle}
            onRemove={handleRemove}
          />
        )}
      </section>
      <DirectoryPickerDialog
        open={pickerTarget !== null}
        onOpenChange={(nextOpen) => {
          if (!nextOpen) {
            setPickerTarget(null)
          }
        }}
        initialPath={pickerTarget === "scanRoot" ? scanRoot || undefined : newRepoPath || undefined}
        onSelect={handleDirectorySelected}
      />
    </ConsolePage>
  )
}

/** 打开审计侧栏后才读取最近的操作。 */
function AuditHistory() {
  const [audits, setAudits] = useState<AuditEntry[]>()
  const [error, setError] = useState(false)
  useEffect(() => {
    let active = true
    fetchAuditLog(50)
      .then((records) => {
        if (active) setAudits(records)
      })
      .catch(() => {
        if (active) setError(true)
      })
    return () => {
      active = false
    }
  }, [])
  if (error)
    return (
      <p role="alert" className="px-4 text-sm text-destructive">
        读取审计日志失败，请重新打开。
      </p>
    )
  if (!audits)
    return (
      <p role="status" className="px-4 text-sm text-muted-foreground">
        读取审计日志中…
      </p>
    )
  return (
    <div className="min-h-0 overflow-y-auto px-4 pb-6 [overflow-wrap:anywhere]">
      {audits.length === 0 ? (
        <p className="text-sm text-muted-foreground">暂无审计记录。</p>
      ) : (
        <ul className="space-y-1 text-xs">
          {audits.map((audit, index) => (
            <li
              key={`${audit.occurred_at}-${index}`}
              className="flex flex-wrap items-center gap-2 border-b py-3"
            >
              <span className="font-mono text-[11px] text-muted-foreground">
                {formatLocalDateTime(audit.occurred_at)}
              </span>
              <Badge variant={audit.result === "accepted" ? "ready" : "warning"} className="text-[10px]">
                {audit.result}
              </Badge>
              <code>{audit.action}</code>
              {audit.repo_id ? <span>{audit.repo_id}</span> : null}
              {audit.issue_number ? <span>#{audit.issue_number}</span> : null}
              {audit.detail ? <span className="basis-full text-muted-foreground">{audit.detail}</span> : null}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
