// Seven top-level places, each on a number key. Keep existing shortcuts stable.
// Stretch under Queue, the job page and Referrals under Pipeline, the setup pages under Settings.
export const NAV = [
  { href: "/", label: "today", key: "1", also: [] as string[] },
  { href: "/queue", label: "queue", key: "2", also: ["/stretch"] },
  { href: "/jobs", label: "pipeline", key: "3", also: ["/job", "/referrals"] },
  { href: "/progress", label: "progress", key: "4", also: [] as string[] },
  { href: "/answers", label: "answers", key: "5", also: [] as string[] },
  { href: "/settings", label: "settings", key: "6", also: ["/identity", "/rules", "/skills", "/limits", "/feedback", "/data"] },
  { href: "/autopilot", label: "autopilot", key: "7", also: [] as string[] },
] as const

// Pages under Settings, in the order the hub lists them.
export const SETTINGS_PAGES = [
  { href: "/identity", label: "1Password & autofill", blurb: "1Password identity sync across every machine and the 1-click Chrome/Brave autofill extension." },
  { href: "/rules", label: "Profile rules", blurb: "What may be said in an application, phrases never to use, and answers you have confirmed." },
  { href: "/skills", label: "Agent skills", blurb: "What your coding agent can do with this app, and what to type to make it happen." },
  { href: "/limits", label: "Company limits", blurb: "Caps like “2 applications per 90 days”, and companies you’ve paused." },
  { href: "/data", label: "Data, import & API", blurb: "Add roles by hand, import JSON, export CSV, and the API your agents use." },
  { href: "/feedback", label: "Feedback", blurb: "Notes and ideas about the app, kept with your data." },
] as const

// Every page the app has, for old #/ links.
const ROUTES = ["/", "/queue", "/autopilot", "/stretch", "/jobs", "/job", "/referrals", "/progress", "/answers", "/settings", "/identity", "/rules", "/skills", "/limits", "/feedback", "/data"]

// The top-level tab a path belongs to.
export function navFor(pathname: string) {
  const p = pathname.replace(/\/+$/, "") || "/"
  return NAV.find((n) => n.href === p || (n.also as readonly string[]).includes(p)) ?? NAV[0]
}

// Old single-page links were #/queue, #/queue/J-001, #/job/J-001 and so on. Map them to the new paths.
export function legacyHashToPath(hash: string): string | null {
  const m = hash.match(/^#\/?(.*)$/)
  if (!m || !hash.startsWith("#/")) return null
  const [route, arg] = m[1].split("/")
  if (arg && (route === "job" || route === "queue" || route === "stretch")) {
    try {
      return "/" + route + "?ref=" + encodeURIComponent(decodeURIComponent(arg))
    } catch {
      return null
    }
  }
  if (route === "") return "/"
  return ROUTES.includes("/" + route) ? "/" + route : null
}
