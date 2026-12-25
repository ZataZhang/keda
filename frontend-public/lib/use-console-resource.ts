"use client"
import { useState, useEffect } from "react"

/** 只展示当前范围的返回值，慢请求不能覆盖已切换的仓库。 */
export function useResource<T>(load: (key?: string) => Promise<T>, key?: string, refresh = 0, keepOnRefresh = false) {
  const [snapshot, setSnapshot] = useState<{ key?: string; refresh: number; value?: T; error?: string }>()
  useEffect(() => {
    let active = true
    load(key)
      .then((value) => {
        if (active) setSnapshot({ key, refresh, value })
      })
      .catch((error: unknown) => {
        if (active)
          setSnapshot({ key, refresh, error: error instanceof Error ? error.message : "请求失败" })
      })
    return () => {
      active = false
    }
  }, [key, refresh, load])
  return snapshot && snapshot.key === key && (keepOnRefresh || snapshot.refresh === refresh) ? snapshot : undefined
}
