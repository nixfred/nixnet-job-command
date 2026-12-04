"use client"

import * as React from "react"
import { toast } from "sonner"

import { AddJobForm } from "@/components/add-job"
import { PageHeader } from "@/components/app-shell"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field"
import { Table, TableBody, TableCell, TableRow } from "@/components/ui/table"
import { Textarea } from "@/components/ui/textarea"
import { api, refreshAll, useResumes } from "@/lib/api"

function ImportJson() {
  const [text, setText] = React.useState("")
  const go = async () => {
    try {
      const r = await api<{ added: number; updated: number }>("/api/import", { method: "POST", body: text })
      toast(`Added ${r.added}, updated ${r.updated}`)
      await refreshAll()
    } catch {}
  }
  return (
    <Field>
      <FieldLabel htmlFor="import-json">Paste JSON</FieldLabel>
      <FieldDescription>
        Paste {'{"jobs":[…]}'} (an export or a crawl refresh). Existing jobs keep your edits; only empty and crawled fields
        refresh.
      </FieldDescription>
      <Textarea id="import-json" value={text} onChange={(e) => setText(e.target.value)} className="min-h-24 font-mono text-xs" />
      <Button variant="outline" className="self-start" onClick={go} disabled={!text.trim()}>
        Import
      </Button>
    </Field>
  )
}

interface MdExport {
  dir: string
  roles: number
  written: number
  removed: number
}
interface MdImport {
  add: number
  update: number
  skipped: { name: string; why: string }[]
}

// One .md file per role: frontmatter for the fields, sections for the notes and the job description.
function Markdown() {
  const [last, setLast] = React.useState<MdExport | null>(null)
  const [busy, setBusy] = React.useState(false)
  const picker = React.useRef<HTMLInputElement>(null)
  const exportAll = async () => {
    setBusy(true)
    try {
      const r = await api<MdExport>("/api/export/markdown", { method: "POST", body: {} })
      setLast(r)
      toast(`${r.roles} roles written as Markdown`)
    } catch {
    } finally {
      setBusy(false)
    }
  }
  const importFiles = async (list: FileList | null) => {
    if (!list?.length) return
    setBusy(true)
    try {
      const all = Array.from(list).filter((f) => f.name.toLowerCase().endsWith(".md"))
      const files = await Promise.all(all.map(async (f) => ({ name: f.webkitRelativePath || f.name, text: await f.text() })))
      let add = 0
      let update = 0
      let skipped = 0
      for (let i = 0; i < files.length; i += 100) {
        const r = await api<MdImport>("/api/import/markdown", { method: "POST", body: { files: files.slice(i, i + 100) } })
        add += r.add
        update += r.update
        skipped += r.skipped.length
      }
      toast(`Added ${add}, matched ${update} already tracked${skipped ? `, skipped ${skipped}` : ""}`)
      await refreshAll()
    } catch {
    } finally {
      setBusy(false)
      if (picker.current) picker.current.value = ""
    }
  }
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap gap-2">
        <Button variant="outline" onClick={exportAll} disabled={busy}>
          Write Markdown files
        </Button>
        <Button variant="outline" onClick={() => picker.current?.click()} disabled={busy}>
          Import .md files…
        </Button>
        <input
          ref={picker}
          type="file"
          accept=".md,text/markdown"
          multiple
          className="sr-only"
          aria-label="Markdown files to import"
          onChange={(e) => importFiles(e.target.files)}
        />
      </div>
      {last && (
        <p className="text-sm text-muted-foreground">
          {last.roles} roles in <code className="font-mono text-xs text-success">{last.dir}</code> ({last.written} written,{" "}
          {last.removed} old files removed).
        </p>
      )}
      <p className="text-sm text-muted-foreground">
        Each file is one role, in a folder named after its status. Importing a file that describes a role you already track
        updates it and keeps your edits; anything else is added. Nothing is deleted.
      </p>
    </div>
  )
}

function PlainTextFiles() {
  const { data: resumes } = useResumes()
  const [busy, setBusy] = React.useState<string | null>(null)
  const [masterOpen, setMasterOpen] = React.useState(false)
  const [masterMd, setMasterMd] = React.useState("")
  const [userNote, setUserNote] = React.useState("")

  const exportUserMd = async () => {
    setBusy("export-user")
    try {
      const r = await api<{ path: string; facts: number; rules: number }>("/api/user.md/export", { method: "POST", body: {} })
      setUserNote(`Wrote ${r.path} (${r.facts} facts, ${r.rules} rules)`)
      toast("Exported user.md")
    } catch {
    } finally {
      setBusy(null)
    }
  }

  const syncUserMd = async () => {
    setBusy("sync-user")
    try {
      const r = await api<{ ok?: boolean; error?: string; total_facts?: number; total_rules?: number }>("/api/user.md/sync", {
        method: "POST",
        body: {},
      })
      if (r.ok === false) {
        toast.error(r.error || "Sync failed")
      } else {
        setUserNote(`Synced user.md (${r.total_facts} facts, ${r.total_rules} rules)`)
        toast("Synced user.md")
        await refreshAll()
      }
    } catch {
    } finally {
      setBusy(null)
    }
  }

  const openMaster = async () => {
    if (masterOpen) {
      setMasterOpen(false)
      return
    }
    setBusy("load-master")
    try {
      const r = await api<{ markdown: string }>("/api/resumes/master")
      setMasterMd(r.markdown || "")
      setMasterOpen(true)
    } catch {
    } finally {
      setBusy(null)
    }
  }

  const saveMaster = async () => {
    setBusy("save-master")
    try {
      await api("/api/resumes/master", { method: "POST", body: { markdown: masterMd } })
      toast("Saved master.md")
      await refreshAll()
    } catch {
    } finally {
      setBusy(null)
    }
  }

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap gap-2">
        <Button variant="outline" onClick={exportUserMd} disabled={!!busy}>
          Export user.md
        </Button>
        <Button variant="outline" onClick={syncUserMd} disabled={!!busy}>
          Sync user.md → DB
        </Button>
        <Button asChild variant="outline">
          <a href="/api/user.md" target="_blank" rel="noopener noreferrer">
            View user.md ↗
          </a>
        </Button>
        <Button variant="outline" onClick={openMaster} disabled={!!busy}>
          {masterOpen ? "Hide master.md" : "Edit master.md"}
        </Button>
      </div>
      {userNote && <p className="font-mono text-xs text-success">{userNote}</p>}
      {resumes && (
        <p className="text-sm text-muted-foreground">
          Master CV:{" "}
          <code className="font-mono text-xs text-success">{resumes.master_path}</code>{" "}
          ({resumes.master_exists ? `${resumes.master_summary.roles} roles, ${resumes.master_summary.bullets} bullets` : "using example template"}) ·{" "}
          {resumes.tailored.length} tailored CV{resumes.tailored.length === 1 ? "" : "s"} · PDF engine:{" "}
          {resumes.chrome_available ? "ready" : "Chrome/Chromium not found"}
        </p>
      )}
      {masterOpen && (
        <div className="flex flex-col gap-2">
          <Textarea
            aria-label="Master resume Markdown"
            value={masterMd}
            onChange={(e) => setMasterMd(e.target.value)}
            className="h-80 overflow-y-auto font-mono text-xs"
          />
          <Button variant="outline" className="self-start" onClick={saveMaster} disabled={!!busy || !masterMd.trim()}>
            {busy === "save-master" ? "Saving…" : "Save master.md"}
          </Button>
        </div>
      )}
    </div>
  )
}

const C = ({ children }: { children: React.ReactNode }) => <code className="font-mono text-xs text-success">{children}</code>

const API_ROWS: [React.ReactNode, React.ReactNode][] = [
  [<C key="c">GET /api/jobs</C>, <>All jobs (add <C>?status=Applied</C>, <C>?full=1</C>, <C>?stretch=1</C>)</>],
  [<C key="c">GET /api/jobs/J-001</C>, "One job with answers, JD, screenshots, history, and Who to contact"],
  [
    <C key="c">PATCH /api/jobs/J-001</C>,
    <>
      Any field, e.g. <C>{'{"status":"Applied","gmail_receipt_url":"…"}'}</C> or{" "}
      <C>{'{"status":"Closed","closed_reason":"Not accepting applications"}'}</C>. Undo a close with{" "}
      <C>{'{"undo_close":true}'}</C>. Move a role with <C>POST /api/jobs/J-001/stretch</C> and{" "}
      <C>{'{"stretch":true,"stretch_reason":"…"}'}</C>. Send header <C>X-Actor: assistant</C> so the timeline shows who
      changed it.
    </>,
  ],
  [<C key="c">POST /api/jobs</C>, "Create a job (ref auto-assigned)"],
  [
    <C key="c">POST /api/jobs/J-001/activity</C>,
    <>
      Add a dated note to the role&apos;s activity log: <C>{'{"text":"Recruiter called","date":"2026-01-31"}'}</C> (date is
      optional). <C>GET</C> lists it. Entries are never edited or deleted
    </>,
  ],
  [
    <C key="c">POST /api/no-response/sweep</C>,
    <>
      Move Applied roles with nothing heard for <C>no_response_days</C> (config) to No response now. It also runs by itself
      once a day; 0 turns it off
    </>,
  ],
  [<C key="c">GET /api/jobs/J-001/ics</C>, "Interview calendar file"],
  [<C key="c">GET /api/stats</C>, "Counts, per-day, funnel, streak"],
  [<C key="c">GET /api/progress</C>, "Daily application counts since your progress start date, with running totals and streak"],
  [<><C>GET|POST /api/answers</C>, <C>PATCH /api/answers/:id</C></>, "Answer library"],
  [
    <C key="c">GET /api/profile</C>,
    <>
      The profile, the rules for what may be said, and the answers already confirmed. Read it before writing anything for a
      form. <C>POST /api/profile/check</C> with <C>{'{"text":"…"}'}</C> lists any phrase the rules forbid;{" "}
      <C>POST /api/profile/facts</C> (<C>{'{"q":"…","a":"…"}'}</C>) and <C>POST /api/profile/rules</C> save new ones
    </>,
  ],
  [<C key="c">POST /api/jobs/J-001/custom-answers</C>, <>Generate or regenerate custom answers for one job (<C>{'{"force":true}'}</C>)</>],
  [<C key="c">POST /api/custom-answers/generate</C>, "Generate custom answers for every non-closed job that is missing them"],
  [
    <C key="c">GET /api/lookup?url=…&amp;company=…&amp;role=…</C>,
    <>
      Is this role already tracked? <C>match</C> is the tracked role for that posting, and <C>same_company</C> lists every
      role at that company. Ask before adding
    </>,
  ],
  [<C key="c">GET /api/duplicates</C>, <>Audit near-duplicate jobs (add <C>?later=1</C> for Applied-or-later only)</>],
  [<C key="c">GET|POST /api/feedback</C>, "Feedback"],
  [
    <C key="c">POST /api/alerts/ingest</C>,
    <>
      Job-alert emails in, roles out: parse, dedupe against every tracked role, triage to the queue or Stretch (<C>dry_run</C>{" "}
      to preview). <C>GET /api/alerts/seen</C> lists emails already read
    </>,
  ],
  [<C key="c">POST /api/import</C>, "Merge jobs and answers, never deletes"],
  [<C key="c">GET /api/export.csv|json</C>, "Exports"],
  [
    <C key="c">GET /api/export.md?ref=J-001</C>,
    <>
      One role as a Markdown file (leave out <C>ref</C> for every role in one download). <C>POST /api/export/markdown</C>{" "}
      writes one file per role into the Markdown folder (<C>markdown_dir</C> in config)
    </>,
  ],
  [
    <C key="c">POST /api/import/markdown</C>,
    <>
      <C>{'{"files":[{"name":"applied/acme.md","text":"…"}]}'}</C>: one role per file. Add <C>dry_run</C> to preview and{" "}
      <C>overwrite</C> to let the file win. <C>python3 builder/markdown_tool.py import &lt;folder&gt;</C> sends a whole folder
    </>,
  ],
  [<C key="c">GET /api/history</C>, "Every change, newest first"],
  [<C key="c">GET /api/company-policy</C>, "Skips, apply limits, and computed caps"],
  [<C key="c">POST /api/company-skips</C>, <>Pause a company (<C>{'{"company":"Acme","until":"2026-12-18"}'}</C>). <C>until</C> is optional.</>],
  [<C key="c">POST /api/company-skips/resume</C>, "Clear a manual company skip"],
  [<C key="c">POST /api/company-apply-limits</C>, <>Add or update one company cap, or replace the table with <C>{'{"limits":[…]}'}</C></>],
  [
    <C key="c">GET /api/user.md</C>,
    <>
      Plain-text candidate dossier (identity, fit, rules, confirmed facts). <C>POST /api/user.md/export</C> writes{" "}
      <C>data/user.md</C>; <C>POST /api/user.md/sync</C> merges edits back into the app
    </>,
  ],
  [
    <C key="c">GET /api/resumes</C>,
    <>
      Master CV overview and tailored CV list. <C>GET|POST /api/resumes/master</C> reads or saves <C>master.md</C>;{" "}
      <C>POST /api/jobs/J-001/resume/tailor</C> generates per-job <C>.md/.txt/.html/.pdf</C> (pass <C>reveal: true</C> or
      call <C>POST /api/jobs/J-001/resume/reveal</C> to highlight it in Finder/folder)
    </>,
  ],
  [
    <C key="c">POST /api/jobs/J-001/crawl</C>,
    "Fetch live status, full JD, and exact form questions from official Greenhouse, Ashby or Lever public APIs",
  ],
  [
    <C key="c">GET /api/jobs/J-001/packet</C>,
    <>
      Complete rule-checked autofill packet (identity, tailored PDF path, mapped fields, missing facts, human gates).{" "}
      <C>POST /api/jobs/J-001/prepare</C> runs crawl + tailor + answers + packet in one call
    </>,
  ],
]

export default function Page() {
  return (
    <>
      <PageHeader
        title="Data and API"
        description="Your data lives in a local SQLite database (njc.db in the data directory). Screenshots are files beside it. Nothing is ever hard-deleted."
      />
      <div className="grid items-start gap-3.5 lg:grid-cols-2">
        <div className="flex flex-col gap-3.5">
          <Card>
            <CardHeader>
              <CardTitle>Export</CardTitle>
            </CardHeader>
            <CardContent className="flex flex-wrap gap-2">
              <Button asChild>
                <a href="/api/export.csv">Download CSV</a>
              </Button>
              <Button asChild variant="outline">
                <a href="/api/export.json">Download JSON (everything)</a>
              </Button>
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle>Plain-text dossier &amp; Master CV</CardTitle>
              <CardDescription>
                Keep your identity, rules, confirmed facts (<code className="font-mono text-xs">user.md</code>) and master resume (
                <code className="font-mono text-xs">master.md</code>) as plain text files that agents tailor per job.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <PlainTextFiles />
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle>Markdown files</CardTitle>
              <CardDescription>Your roles as plain files, to search, keep in git, or bring in from a folder of notes.</CardDescription>
            </CardHeader>
            <CardContent>
              <Markdown />
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle>Add a job by hand</CardTitle>
            </CardHeader>
            <CardContent>
              <AddJobForm />
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle>Import JSON</CardTitle>
            </CardHeader>
            <CardContent>
              <ImportJson />
            </CardContent>
          </Card>
        </div>
        <Card>
          <CardHeader>
            <CardTitle>JSON API</CardTitle>
            <CardDescription>Everything the app does goes through these endpoints, so your agents can do it too.</CardDescription>
          </CardHeader>
          <CardContent>
            <Table>
              <TableBody>
                {API_ROWS.map(([ep, what], i) => (
                  <TableRow key={i}>
                    <TableCell className="align-top whitespace-normal">{ep}</TableCell>
                    <TableCell className="whitespace-normal text-muted-foreground">{what}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      </div>
    </>
  )
}
