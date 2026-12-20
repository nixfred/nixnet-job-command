"use client"

import * as React from "react"
import Link from "next/link"
import { usePathname, useRouter } from "next/navigation"
import { MenuIcon } from "lucide-react"

import { AddJobHost, draftFromUrl, looksLikeUrl, openAddJob } from "@/components/add-job"
import { CommandBar, openCommandBar } from "@/components/command-bar"
import { Button } from "@/components/ui/button"
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetTrigger } from "@/components/ui/sheet"
import { useStats } from "@/lib/api"
import { legacyHashToPath, NAV, navFor, SETTINGS_PAGES } from "@/lib/nav"
import { cn } from "@/lib/utils"

// True while the user is typing, or a dialog is open: global single-key shortcuts stay quiet.
export function typingOrDialog(e: KeyboardEvent) {
  const t = e.target as HTMLElement
  return (
    e.metaKey ||
    e.ctrlKey ||
    e.altKey ||
    e.defaultPrevented ||
    /INPUT|TEXTAREA|SELECT/.test(t.tagName) ||
    t.isContentEditable ||
    !!document.querySelector("[role=dialog],[role=alertdialog]")
  )
}

function NavLinks({ onNavigate, className, vertical }: { onNavigate?: () => void; className?: string; vertical?: boolean }) {
  const pathname = usePathname()
  const current = navFor(pathname)
  return (
    <nav aria-label="Main" className={className}>
      {NAV.map((n) => {
        const on = current.href === n.href
        return (
          <Link
            key={n.href}
            href={n.href}
            onClick={onNavigate}
            aria-current={on ? "page" : undefined}
            aria-keyshortcuts={n.key}
            className={cn(
              "flex items-center gap-1.5 rounded-md px-2.5 font-mono text-[13px] whitespace-nowrap transition-colors",
              vertical ? "h-11" : "h-8",
              on ? "bg-primary font-semibold text-primary-foreground" : "text-muted-foreground hover:bg-accent hover:text-foreground"
            )}
          >
            <span className={on ? "opacity-70" : "text-muted-foreground/70"}>{n.key}</span>
            {n.label}
          </Link>
        )
      })}
    </nav>
  )
}

// Today's goal as blocks (■■□□□), or a bar when the goal is too big for blocks.
export function GoalMeter({ value, goal, className }: { value: number; goal: number; className?: string }) {
  const g = Math.max(1, goal)
  return (
    <span className={cn("inline-flex items-center gap-2", className)} title="Applied today vs. goal">
      <span aria-hidden="true" className="tracking-[-0.1em]">
        {g <= 10 ? (
          Array.from({ length: g }, (_, i) => (
            <span key={i} className={i < value ? "text-mint" : "text-input"}>
              ■
            </span>
          ))
        ) : (
          <span className="inline-block h-1.5 w-20 overflow-hidden rounded-full bg-input align-middle">
            <span className="block h-full bg-mint" style={{ width: `${Math.min(100, (value / g) * 100)}%` }} />
          </span>
        )}
      </span>
      <span>
        <b className="text-foreground">{value}</b>/{g}
        <span className="sr-only"> applied today</span>
      </span>
    </span>
  )
}

const HINTS: Record<string, { mode: string; keys: string; tone?: "hot" }> = {
  "/": { mode: "today", keys: "⏎ start session · ⌘K command · 1 to 7 switch · paste a link to add a role" },
  "/autopilot": { mode: "autopilot", keys: "2 apply queue · 7 autopilot · ⌘K command" },
  "/queue": { mode: "apply", keys: "o open form · c copy next answer · a applied → next · s skip · ← → move · ⌘K command", tone: "hot" },
  "/jobs": { mode: "pipeline", keys: "⌘K command · 1 to 7 switch · paste a link to add a role" },
  "/progress": { mode: "progress", keys: "⌘K command · 1 to 7 switch" },
  "/answers": { mode: "answers", keys: "⌘K command · 1 to 7 switch" },
  "/settings": { mode: "settings", keys: "⌘K command · 1 to 7 switch" },
}

function StatusLine() {
  const pathname = usePathname()
  const { data } = useStats()
  const tab = navFor(pathname)
  const h = HINTS[tab.href] ?? HINTS["/"]
  return (
    <footer
      data-app-statusline
      className="fixed inset-x-0 bottom-0 z-20 hidden h-7 items-center border-t bg-surface font-mono text-xs md:flex"
    >
      <span
        className={cn(
          "flex h-full items-center px-3 font-bold uppercase",
          h.tone === "hot" ? "bg-hot text-[#1a0a04]" : "bg-primary text-primary-foreground"
        )}
      >
        {h.mode}
      </span>
      <span className="truncate px-3 text-muted-foreground">{h.keys}</span>
      <span className="ml-auto shrink-0 px-3 text-muted-foreground">
        {data ? `${data.total} tracked${data.version ? " · v" + data.version : ""}` : "connecting…"}
      </span>
    </footer>
  )
}

// "settings / company limits" above pages that live under a tab.
function Trail() {
  const pathname = usePathname().replace(/\/+$/, "")
  const sub = SETTINGS_PAGES.find((p) => p.href === pathname)
  const crumb = sub
    ? { parent: "/settings", parentLabel: "settings", label: sub.label.toLowerCase() }
    : pathname === "/referrals"
      ? { parent: "/jobs", parentLabel: "pipeline", label: "referrals" }
      : null
  if (!crumb) return null
  return (
    <nav aria-label="Breadcrumb" className="mb-3 font-mono text-xs text-muted-foreground">
      <Link href={crumb.parent} className="hover:text-mint">
        {crumb.parentLabel}
      </Link>
      <span className="px-1.5 text-input">/</span>
      <span className="text-foreground">{crumb.label}</span>
    </nav>
  )
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const { data } = useStats()
  const route = usePathname().replace(/\/+$/, "")
  const fixedWorkspace = route === "/queue" || route === "/stretch" || route === "/autopilot"
  const router = useRouter()
  const [open, setOpen] = React.useState(false)

  // Keep old bookmarks (#/queue, #/job/J-001) working.
  React.useEffect(() => {
    const to = legacyHashToPath(window.location.hash)
    if (to) router.replace(to)
  }, [router])

  // Number keys switch tabs. Pasting a job link anywhere (outside a text box) opens "Add a role".
  React.useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (typingOrDialog(e)) return
      const n = NAV.find((x) => x.key === e.key)
      if (!n) return
      e.preventDefault()
      router.push(n.href)
    }
    const onPaste = (e: ClipboardEvent) => {
      const t = e.target as HTMLElement
      if (/INPUT|TEXTAREA/.test(t.tagName) || t.isContentEditable || document.querySelector("[role=dialog],[role=alertdialog]")) return
      const text = e.clipboardData?.getData("text") ?? ""
      if (!looksLikeUrl(text)) return
      e.preventDefault()
      openAddJob(draftFromUrl(text))
    }
    document.addEventListener("keydown", onKey)
    document.addEventListener("paste", onPaste)
    return () => {
      document.removeEventListener("keydown", onKey)
      document.removeEventListener("paste", onPaste)
    }
  }, [router])

  // Branding is a runtime setting (config `app_name`, `favicon`).
  React.useEffect(() => {
    if (data?.app_name) document.title = data.app_name
  }, [data?.app_name])
  React.useEffect(() => {
    if (!data?.favicon) return
    document.querySelectorAll<HTMLLinkElement>("link[rel~='icon']").forEach((l) => (l.href = data.favicon))
  }, [data?.favicon])

  return (
    <>
      <a
        href="#pageTop"
        className="sr-only z-50 rounded bg-primary px-3 py-2 text-primary-foreground focus:not-sr-only focus:fixed focus:top-2 focus:left-2"
      >
        Skip to content
      </a>
      <header data-app-header className="sticky top-0 z-30 border-b bg-surface/95 backdrop-blur">
        <div className="flex h-14 items-center gap-2 px-3 sm:gap-4 md:px-5">
          <Link href="/" className="flex items-center gap-2.5 whitespace-nowrap text-foreground">
            {/* The logo is a runtime setting served by the backend, so a plain img. */}
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={data?.logo || "/logo.svg"} alt="" className="size-8" />
            <span className="flex flex-col leading-tight">
              <b className="font-mono text-sm">{data?.app_name ?? "NixNet Job Command"}</b>
              <small className="font-mono text-[11px] text-muted-foreground">{data?.brand ?? "nixfred"}</small>
            </span>
          </Link>
          <span className="hidden h-5 w-px bg-border min-[1180px]:block" aria-hidden="true" />
          <NavLinks className="hidden items-center gap-0.5 min-[1180px]:flex" />
          <div className="ml-auto flex items-center gap-1.5 font-mono text-xs text-muted-foreground sm:gap-3">
            {data && (
              <>
                <GoalMeter value={data.applied_today} goal={data.goal} className="hidden sm:inline-flex" />
                <span className="hidden xl:inline">
                  streak <b className="text-mint">{data.streak}</b>
                </span>
              </>
            )}
            <button
              type="button"
              onClick={() => openCommandBar()}
              className="flex h-9 items-center gap-2 rounded-md border border-input bg-background px-2.5 text-muted-foreground hover:border-mint/50 hover:text-foreground"
              aria-label="Open command bar"
              aria-keyshortcuts="Meta+K Control+K"
            >
              <span className="text-mint">&gt;</span>
              <span className="hidden xl:inline">command</span>
              <span className="hidden rounded border border-input px-1 text-[10px] min-[375px]:inline">⌘K</span>
            </button>
            <Sheet open={open} onOpenChange={setOpen}>
              <SheetTrigger asChild>
                <Button variant="outline" size="icon" className="min-[1180px]:hidden" aria-label="Menu">
                  <MenuIcon />
                </Button>
              </SheetTrigger>
              <SheetContent side="right" className="bg-surface">
                <SheetHeader>
                  <SheetTitle className="font-mono">menu</SheetTitle>
                </SheetHeader>
                <NavLinks vertical className="flex flex-col gap-1 px-4" onNavigate={() => setOpen(false)} />
              </SheetContent>
            </Sheet>
          </div>
        </div>
      </header>
      <main className={fixedWorkspace
        ? "mx-auto flex h-[calc(100dvh-57px)] max-w-[1680px] flex-col gap-3 px-3 py-3 md:h-[calc(100dvh-85px)] md:px-5 md:py-4"
        : "mx-auto max-w-7xl px-4 pt-6 pb-24 md:px-6"}>
        <Trail />
        {children}
      </main>
      <StatusLine />
      <CommandBar />
      <AddJobHost />
    </>
  )
}

// Page title with a shell prompt above it: `~ $ answers`.
export function PageHeader({
  title,
  description,
  command,
  actions,
}: {
  title: string
  description?: React.ReactNode
  command?: string
  actions?: React.ReactNode
}) {
  const pathname = usePathname()
  const cmd = command ?? (pathname.replace(/^\/+|\/+$/g, "") || "today")
  return (
    <div className="mb-6 flex flex-wrap items-end gap-4">
      <div className="min-w-0 flex-1">
        <p className="mb-1.5 font-mono text-xs text-muted-foreground" aria-hidden="true">
          <span className="text-chart-2">~</span> $ {cmd}
        </p>
        <h1 className="text-3xl font-semibold" id="pageTop" tabIndex={-1}>
          {title}
        </h1>
        {description && <p className="mt-1.5 max-w-3xl text-muted-foreground">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
    </div>
  )
}
