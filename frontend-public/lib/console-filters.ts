"use client"
import { useSyncExternalStore } from "react"

const eventName = "kc:filters"
/** 同步本页条件与浏览器前进后退，不让输入每个字符都生成一条历史。 */
function subscribe(listener: () => void) {
  window.addEventListener("popstate", listener)
  window.addEventListener(eventName, listener)
  return () => {
    window.removeEventListener("popstate", listener)
    window.removeEventListener(eventName, listener)
  }
}

/** 静态导出首帧不依赖浏览器地址。 */
export function useConsoleFilters() {
  const search = useSyncExternalStore(
    subscribe,
    () => location.search,
    () => ""
  )
  const params = new URLSearchParams(search)
  return { read: (name: string) => params.get(name) ?? "", update: updateFilters }
}

/** 仅替换本操作涉及的参数，保留仓库和其他标签页的条件。 */
export function updateFilters(patch: Record<string, string>, push = false) {
  const url = new URL(location.href)
  for (const [field, value] of Object.entries(patch)) {
    if (value) url.searchParams.set(field, value)
    else url.searchParams.delete(field)
  }
  if (url.href === location.href) return
  window.history[push ? "pushState" : "replaceState"](null, "", url)
  window.dispatchEvent(new Event(eventName))
}
