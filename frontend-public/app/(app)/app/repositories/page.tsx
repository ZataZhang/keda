"use client"
/* eslint-disable react-hooks/set-state-in-effect */

// 项目页：仓库 registry 管理（列表 / 添加 / 启停）+ 审计日志。
//
// registry（config.toml 的 [agent_runner.repositories.*]）仍是事实来源，
// 本页只是它的受控编辑器；写回保留文件注释与格式。

import {
  OperationsHeader,
  useProcessMonitor,
  RepositoryProcesses,
  daemonFor,
  processState,
} from "@/components/operations/process-monitor"
import { includesTerms } from "@/lib/console-search"
import { useCallback, useEffect, useState } from "react"
import Link from "next/link"
import { toast } from "sonner"

import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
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
  const [audits, setAudits] = useState<AuditEntry[]>([])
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
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "无法加载仓库 registry。")
    }
    try {
      setAudits(await fetchAuditLog(50))
    } catch {
      setAudits([])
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

  /** 选中尚未接入的扫描结果。 */
  function selectAllUnregistered() {
    const unregistered = discovered
      .filter((entry) => !entry.already_registered)
      .map((entry) => entry.repo_id)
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
      toast.success(messages.join("，") || "同步完成。")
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
      setScanRoot(selection.path)
      return
    }
    setNewRepoPath(selection.path)
    // 用户已手填过的值优先，选择器只补空缺，避免覆盖输入。
    setNewRepoId((current) => current || selection.suggestedRepoId)
    setNewDisplayName((current) => current || selection.suggestedDisplayName)
  }

  return (
    <ConsolePage>
      <ConsolePageHeader
        title="项目接入"
        description={
          <>
            {" "}
            registry 写回 <code>config.toml</code>，注释与格式保留。添加前会校验 路径存在、为 git
            仓库且未被其他条目占用；移除只删除注册条目，不删除本地仓库。{" "}
          </>
        }
      />
      <RepositoriesWorkspaceTabs activeTab="list" />

      <Card>
        <CardHeader>
          <CardTitle className="text-sm">
            已注册仓库 · {filtered.length} / {repositories.length}
          </CardTitle>
          {monitor.toolbar(true)}
        </CardHeader>
        <CardContent>
          {repositories.length && !filtered.length ? (
            <p>没有匹配的仓库。</p>
          ) : repositories.length === 0 ? (
            <p className="text-sm text-slate-500">
              registry 为空。未注册仓库时，runner 默认以当前仓库为目标。
            </p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <OperationsHeader
                  columns={["repo_id", "路径", "显示名", "状态", "最近 daemon / 进程", "操作"]}
                />
                <tbody>
                  {filtered.map((entry) => (
                    <tr key={entry.repo_id} className="border-b border-slate-100 dark:border-slate-800">
                      <td className="py-2 pr-3 font-medium">
                        <Link
                          href={`/app/repositories/lifecycle/?scope=repository&repo_id=${encodeURIComponent(entry.repo_id)}`}
                          className="cursor-pointer text-primary underline decoration-primary/50 underline-offset-4 hover:decoration-primary focus-visible:rounded-sm focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
                          aria-label={`配置仓库 ${entry.display_name ?? entry.repo_id} 的执行器与模型`}
                          title="配置此仓库的执行器与模型"
                        >
                          {entry.repo_id}
                        </Link>
                        {entry.enabled && (
                          <Link
                            className="ml-2 text-xs text-primary hover:underline"
                            href={{ pathname: "/app/workflows/", query: { repo: entry.repo_id } }}
                          >
                            工作流
                          </Link>
                        )}
                      </td>
                      <td className="py-2 pr-3 font-mono text-xs">
                        {entry.path}
                        {!entry.path_exists ? (
                          <Badge variant="warning" className="ml-2 text-[10px]">
                            路径不存在
                          </Badge>
                        ) : null}
                      </td>
                      <td className="py-2 pr-3">{entry.display_name ?? "—"}</td>
                      <td className="py-2 pr-3">
                        <Badge variant={entry.enabled ? "ready" : "default"}>
                          {entry.enabled ? "enabled" : "disabled"}
                        </Badge>
                      </td>
                      <td className="min-w-36 py-3 pr-3">
                        <RepositoryProcesses records={monitor.records} repo={entry.repo_id} />
                      </td>
                      <td className="py-2 pr-3">
                        <div className="flex gap-2">
                          <Button size="sm" variant="outline" onClick={() => void handleToggle(entry)}>
                            {entry.enabled ? "停用" : "启用"}
                          </Button>
                          <Button size="sm" variant="outline" onClick={() => void handleRemove(entry)}>
                            移除
                          </Button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-sm">扫描本地 KedaCode 仓库</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <Input
              className="w-72"
              placeholder="扫描根目录，如 /Users/zata/code"
              value={scanRoot}
              onChange={(event) => setScanRoot(event.target.value)}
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
                <Button size="sm" variant="outline" onClick={() => selectAllUnregistered()}>
                  全选未注册
                </Button>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead>
                    <tr className="border-b border-slate-200 text-xs text-slate-500 dark:border-slate-700">
                      <th className="py-2 pr-3">
                        <input
                          type="checkbox"
                          checked={
                            selectedDiscovered.size ===
                            discovered.filter((entry) => !entry.already_registered).length
                          }
                          onChange={(event) =>
                            event.target.checked
                              ? selectAllUnregistered()
                              : setSelectedDiscovered(new Set())
                          }
                        />
                      </th>
                      <th className="py-2 pr-3">repo_id</th>
                      <th className="py-2 pr-3">路径</th>
                      <th className="py-2 pr-3">显示名</th>
                      <th className="py-2 pr-3">状态</th>
                    </tr>
                  </thead>
                  <tbody>
                    {discovered.map((entry) => (
                      <tr key={entry.repo_id} className="border-b border-slate-100 dark:border-slate-800">
                        <td className="py-2 pr-3">
                          <input
                            type="checkbox"
                            checked={selectedDiscovered.has(entry.repo_id)}
                            disabled={entry.already_registered}
                            onChange={() => toggleDiscoveredSelection(entry.repo_id)}
                          />
                        </td>
                        <td className="py-2 pr-3 font-medium">{entry.repo_id}</td>
                        <td className="py-2 pr-3 font-mono text-xs">{entry.path}</td>
                        <td className="py-2 pr-3">{entry.display_name ?? "—"}</td>
                        <td className="py-2 pr-3">
                          <Badge variant={entry.already_registered ? "default" : "ready"}>
                            {entry.already_registered ? "已注册" : "未注册"}
                          </Badge>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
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
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-sm">添加仓库</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-wrap items-center gap-2">
          <Input
            className="w-40"
            placeholder="repo_id（小写-连字符）"
            value={newRepoId}
            onChange={(event) => setNewRepoId(event.target.value)}
          />
          <Input
            className="w-72"
            placeholder="本地路径，如 /Users/me/code/foo"
            value={newRepoPath}
            onChange={(event) => setNewRepoPath(event.target.value)}
          />
          <Button
            size="sm"
            variant="outline"
            onClick={() => setPickerTarget("newRepo")}
            data-testid="repositories-add-path-picker"
          >
            选择目录…
          </Button>
          <Input
            className="w-40"
            placeholder="显示名（可选）"
            value={newDisplayName}
            onChange={(event) => setNewDisplayName(event.target.value)}
          />
          <Button size="sm" onClick={() => void handleAdd()} disabled={submitting}>
            {submitting ? "校验中…" : "校验并添加"}
          </Button>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-sm">审计日志</CardTitle>
        </CardHeader>
        <CardContent>
          {audits.length === 0 ? (
            <p className="text-sm text-slate-500">暂无审计记录。</p>
          ) : (
            <ul className="space-y-1 text-xs">
              {audits.map((audit, index) => (
                <li
                  key={`${audit.occurred_at}-${index}`}
                  className="flex flex-wrap items-center gap-2 border-b border-slate-100 py-1.5 dark:border-slate-800"
                >
                  <span className="font-mono text-[11px] text-slate-400">
                    {formatLocalDateTime(audit.occurred_at)}
                  </span>
                  <Badge
                    variant={audit.result === "accepted" ? "ready" : "warning"}
                    className="text-[10px]"
                  >
                    {audit.result}
                  </Badge>
                  <code>{audit.action}</code>
                  {audit.repo_id ? <span>{audit.repo_id}</span> : null}
                  {audit.issue_number ? <span>#{audit.issue_number}</span> : null}
                  {audit.detail ? <span className="text-slate-500">{audit.detail}</span> : null}
                </li>
              ))}
            </ul>
          )}
        </CardContent>
      </Card>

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
