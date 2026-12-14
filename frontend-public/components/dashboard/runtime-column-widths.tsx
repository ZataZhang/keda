"use client"

import { useState, type PointerEvent } from "react"

import { FIELD_LABELS } from "./runtime-column-layout"

const STORAGE_KEY = "keda.runtime.column-widths.v1"
const MIN_WIDTH = 64
const MAX_WIDTH = 1600
const VALID_WIDTH_KEYS = new Set(Object.keys(FIELD_LABELS))

/** 判断存储键是否属于可调整宽度的列。 */
function isValidWidthKey(widthKey: string): boolean {
  const fieldNames = widthKey.split("+")
  return (
    fieldNames.length > 0 &&
    new Set(fieldNames).size === fieldNames.length &&
    fieldNames.every((fieldName) => VALID_WIDTH_KEYS.has(fieldName))
  )
}

/** 忽略已移除的字段、重复列和超出拖动范围的宽度。 */
function normalizeWidths(stored: unknown): Record<string, number> {
  if (!stored || typeof stored !== "object" || Array.isArray(stored)) return {}
  return Object.fromEntries(
    Object.entries(stored).filter(
      ([key, width]) =>
        isValidWidthKey(key) &&
        typeof width === "number" &&
        Number.isFinite(width) &&
        width >= MIN_WIDTH &&
        width <= MAX_WIDTH
    )
  )
}

/** 保存按列标识索引的宽度；存储不可用时仍允许本次会话调整。 */
export function useRuntimeColumnWidths() {
  const [widths, setWidths] = useState<Record<string, number>>(() => {
    try {
      return normalizeWidths(JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "{}"))
    } catch {
      return {}
    }
  })

  /** 更新宽度并同步浏览器偏好。 */
  function saveWidths(next: Record<string, number>) {
    const sanitizedWidths = normalizeWidths(next)
    setWidths(sanitizedWidths)
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(sanitizedWidths))
    } catch {
      /* 浏览器可禁止持久化。 */
    }
  }

  /** 从实际渲染宽度开始拖动，避免弹性列首次拖动时跳变。 */
  function startResize(event: PointerEvent<HTMLSpanElement>, key: string) {
    const handle = event.currentTarget
    const startX = event.clientX
    const startWidth = handle.parentElement!.getBoundingClientRect().width
    handle.setPointerCapture(event.pointerId)
    const originalWidths = widths
    handle.onpointermove = (move) =>
      saveWidths({
        ...originalWidths,
        [key]: Math.max(MIN_WIDTH, Math.min(MAX_WIDTH, startWidth + move.clientX - startX)),
      })
    handle.onpointerup = handle.onpointercancel = () => {
      handle.onpointermove = null
    }
    event.preventDefault()
  }

  return {
    widths,
    startResize,
    saveWidths,
    changeWidth: (key: string, width: number) =>
      saveWidths({
        ...widths,
        [key]: Math.max(MIN_WIDTH, Math.min(MAX_WIDTH, width)),
      }),
    resetWidths: () => saveWidths({}),
  }
}
