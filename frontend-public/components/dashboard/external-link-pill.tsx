"use client"
import { useState } from "react"
import { Check, Copy } from "lucide-react"
import { cn } from "@/lib/utils"
import { handleExternalLinkClick } from "@/lib/open-external"
/**
 * 一分为二的外链胶囊：左半跳转，右半只复制 URL（复制不触发跳转）。
 *
 * @param props - 目标地址、左半文案、配色语义、两段各自的 testid 与读屏用描述。
 * @returns 可跳转 + 可复制的外链胶囊。
 */
export function ExternalLinkPill({
  href,
  label,
  tone,
  linkTestId,
  copyTestId,
  description,
}: {
  href: string
  label: string
  tone: keyof typeof LINK_PILL_TONES
  linkTestId: string
  copyTestId: string
  description: string
}) {
  const [copied, setCopied] = useState(false)
  const toneClass = LINK_PILL_TONES[tone]

  /** 复制 URL；失败时保持图标不变，用户仍可选中链接文本手动复制。 */
  async function handleCopy() {
    try {
      await navigator.clipboard.writeText(href)
      setCopied(true)
      setTimeout(() => setCopied(false), 1500)
    } catch {
      // 复制失败是环境限制（非安全上下文/无权限），不该弹窗打断看板浏览。
    }
  }

  return (
    <span
      className={cn(
        "inline-flex shrink-0 items-stretch overflow-hidden rounded-md border leading-4 whitespace-nowrap",
        toneClass.shell
      )}
    >
      <a
        href={href}
        target="_blank"
        rel="noreferrer"
        onClick={handleExternalLinkClick}
        className={cn("inline-flex items-center px-2 py-0.5", toneClass.segment)}
        data-testid={linkTestId}
      >
        {label}
      </a>
      <button
        type="button"
        onClick={() => void handleCopy()}
        className={cn("flex items-center border-l px-1.5", toneClass.divider, toneClass.segment)}
        aria-label={copied ? "已复制链接" : `复制 ${description} 链接`}
        title={copied ? "已复制" : `复制 ${description} 链接`}
        data-testid={copyTestId}
      >
        {copied ? <Check size={11} aria-hidden /> : <Copy size={11} aria-hidden />}
      </button>
    </span>
  )
}

/** Issue / PR 胶囊的配色（左半是跳转链接，右半是复制按钮，共用同一个外壳）。 */
const LINK_PILL_TONES = {
  issue: {
    shell: "border-sky-200 bg-sky-50 text-sky-700 dark:border-sky-900 dark:bg-sky-950/50 dark:text-sky-300",
    segment: "hover:bg-sky-100 dark:hover:bg-sky-900/60",
    divider: "border-sky-200 dark:border-sky-900",
  },
  pr: {
    shell:
      "border-violet-200 bg-violet-50 text-violet-700 dark:border-violet-900 dark:bg-violet-950/50 dark:text-violet-300",
    segment: "hover:bg-violet-100 dark:hover:bg-violet-900/60",
    divider: "border-violet-200 dark:border-violet-900",
  },
} as const
