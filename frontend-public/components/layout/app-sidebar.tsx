"use client"

import { useEffect, useRef, useState } from "react"
import { ConsoleSearch } from "./console-search"
import Image from "next/image"
import Link from "next/link"
import { usePathname } from "next/navigation"
import { useTheme } from "next-themes"
import kedaAppIcon from "@/app/apple-icon.png"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { CONSOLE_NAV_COLLAPSED_KEY, usePersistedBoolean } from "@/lib/console-ui-prefs"
import { cn } from "@/lib/utils"
import {
  Activity,
  BarChart3,
  Boxes,
  Workflow,
  FlaskConical,
  GitBranch,
  LayoutDashboard,
  Lightbulb,
  Map,
  Palette,
  PanelLeftClose,
  PanelLeftOpen,
  Settings,
  Users,
} from "lucide-react"

// 导航项对齐 keda/frontend 吸收进来的 agent-runner 监控页面；
// settings 保留以承载模板原有的登出入口。
const navItems = [
  { href: "/app/dashboard", label: "Dashboard", icon: LayoutDashboard },
  { href: "/app/processes", label: "Processes", icon: Activity },
  { href: "/app/repositories", label: "Repositories", icon: GitBranch },
  { href: "/app/nodes", label: "Nodes", icon: Boxes },
  { href: "/app/workflows", label: "Workflows", icon: Workflow },
  { href: "/app/employees", label: "Employees", icon: Users },
  { href: "/app/stats", label: "Stats", icon: BarChart3 },
  { href: "/app/evaluations", label: "Evaluations", icon: FlaskConical },
  { href: "/app/backlog", label: "Backlog", icon: Map },
  { href: "/app/ideas", label: "Ideas", icon: Lightbulb },
  { href: "/app/settings", label: "Settings", icon: Settings },
]

/** 共享侧栏导航；桌面端保持窗口高度，菜单过长时在侧栏内滚动。 */
export function AppSidebar() {
  const pathname = usePathname()
  const nav = useRef<HTMLElement>(null)
  useEffect(() => {
    if (window.matchMedia("(max-width: 767px)").matches) {
      nav.current
        ?.querySelector('[aria-current="page"]')
        ?.scrollIntoView({ inline: "center", block: "nearest" })
    }
  }, [pathname])
  const { theme, setTheme } = useTheme()
  // 收起偏好跨页面、跨刷新记忆：纯展示选择，不影响路由与数据。
  const [narrow, setNarrow] = useState(false)
  useEffect(() => {
    const media = window.matchMedia("(min-width: 768px) and (max-width: 1179px)")
    const sync = () => setNarrow(media.matches)
    sync()
    media.addEventListener("change", sync)
    return () => media.removeEventListener("change", sync)
  }, [])
  const [collapsed, setCollapsed] = usePersistedBoolean(CONSOLE_NAV_COLLAPSED_KEY, narrow)

  return (
    <aside
      className={cn(
        // 窄屏（<md）侧栏改为顶部整宽导航条，把横向空间让给内容；md 起恢复左侧栏。
        "flex shrink-0 flex-col border-b bg-sidebar transition-[width] duration-200 md:h-full md:min-h-0 md:border-r md:border-b-0",
        collapsed ? "w-full md:w-[60px]" : "w-full md:w-[184px]"
      )}
    >
      <div
        className={cn(
          "flex shrink-0 items-center",
          collapsed ? "h-14 justify-center gap-1 md:h-auto md:flex-col md:gap-2 md:py-3" : "h-14 gap-1 px-2"
        )}
      >
        {collapsed ? (
          <Image src={kedaAppIcon} alt="KedaCode" unoptimized className="mb-1 hidden size-6 md:block" />
        ) : (
          <>
            <Image src={kedaAppIcon} alt="" aria-hidden="true" unoptimized className="size-6 shrink-0" />
            <span className="text-sm font-semibold text-sidebar-foreground">KedaCode</span>
            <div className="flex-1" />
          </>
        )}
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              className="shrink-0"
              aria-label="选择配色风格"
              title="选择配色风格"
            >
              <Palette className="size-4" />
              <span className="sr-only">主题</span>
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuLabel>配色风格</DropdownMenuLabel>
            <DropdownMenuRadioGroup value={theme ?? "light"} onValueChange={setTheme}>
              <DropdownMenuRadioItem value="light">浅色</DropdownMenuRadioItem>
              <DropdownMenuRadioItem value="dark">深色</DropdownMenuRadioItem>
              <DropdownMenuRadioItem value="system">跟随系统</DropdownMenuRadioItem>
            </DropdownMenuRadioGroup>
          </DropdownMenuContent>
        </DropdownMenu>
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          className="shrink-0"
          onClick={() => setCollapsed(!collapsed)}
          aria-label={collapsed ? "展开导航栏" : "收起导航栏"}
          title={collapsed ? "展开导航栏" : "收起导航栏"}
        >
          {collapsed ? <PanelLeftOpen className="size-4" /> : <PanelLeftClose className="size-4" />}
        </Button>
      </div>
      <nav
        ref={nav}
        className="flex-1 max-md:flex max-md:min-w-0 max-md:gap-2 max-md:overflow-x-auto max-md:p-2 md:min-h-0 md:overflow-y-auto md:p-2.5"
      >
        <ConsoleSearch pages={navItems} collapsed={collapsed} />
        <ul className="max-md:flex max-md:gap-1 md:space-y-1">
          {navItems.map((item) => (
            <li key={item.href}>
              <Link
                href={item.href}
                aria-current={
                  pathname === item.href || pathname?.startsWith(`${item.href}/`) ? "page" : undefined
                }
                // 收起态的图标对屏幕阅读器仍要可辨：title 同时充当原生悬停提示。
                title={collapsed ? item.label : undefined}
                className={cn(
                  "flex items-center rounded-md py-2 text-[13px] font-medium whitespace-nowrap transition-colors max-md:min-w-9",
                  collapsed ? "justify-center px-0" : "gap-3 px-3",
                  pathname === item.href || pathname?.startsWith(`${item.href}/`)
                    ? "bg-sidebar-accent text-primary"
                    : "text-muted-foreground hover:bg-muted hover:text-foreground"
                )}
              >
                <item.icon className="size-[18px] shrink-0" />
                {collapsed ? <span className="sr-only">{item.label}</span> : item.label}
              </Link>
            </li>
          ))}
        </ul>
      </nav>
    </aside>
  )
}
