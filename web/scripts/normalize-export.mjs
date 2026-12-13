import { readdirSync, readFileSync, writeFileSync } from "node:fs"
import { join } from "node:path"

// Next.js 16 static export streams <meta name="next-size-adjust" content=""/>
// asynchronously relative to viewport/metadata tags, so its position inside
// <head> varies across builds. Pin it immediately before <meta name="theme-color"
// so `make web-check` stays deterministic across local and CI builds.
const NEXT_SIZE_ADJUST = '<meta name="next-size-adjust" content=""/>'
const THEME_COLOR_ANCHOR = '<meta name="theme-color"'

function normalizeHead(html) {
  const headEnd = html.indexOf("</head>")
  if (headEnd === -1) return html
  const head = html.slice(0, headEnd)
  if (!head.includes(NEXT_SIZE_ADJUST) || !head.includes(THEME_COLOR_ANCHOR)) {
    return html
  }
  const withoutTag = head.replace(NEXT_SIZE_ADJUST, "")
  const normalizedHead = withoutTag.replace(
    THEME_COLOR_ANCHOR,
    NEXT_SIZE_ADJUST + THEME_COLOR_ANCHOR,
  )
  return normalizedHead + html.slice(headEnd)
}

function walk(dir) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = join(dir, entry.name)
    if (entry.isDirectory()) {
      walk(full)
      continue
    }
    if (!entry.isFile() || !entry.name.endsWith(".html")) continue
    const html = readFileSync(full, "utf8")
    const normalized = normalizeHead(html)
    if (normalized !== html) {
      writeFileSync(full, normalized, "utf8")
    }
  }
}

walk(join(process.cwd(), "out"))
