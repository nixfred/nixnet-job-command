"use client"

import * as React from "react"
import { CheckCircle2Icon, DownloadIcon, KeyRoundIcon, PuzzleIcon, RefreshCwIcon, SaveIcon, ShieldCheckIcon } from "lucide-react"
import { toast } from "sonner"

import { PageHeader } from "@/components/app-shell"
import { confirmDialog } from "@/components/dialogs"
import { CopyButton } from "@/components/job-bits"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Skeleton } from "@/components/ui/skeleton"
import { Table, TableBody, TableCell, TableRow } from "@/components/ui/table"
import { api, display, hasAutofillExtension, refreshAll, useLearnedMappings, useOnePasswordStatus, useSettings, useStats } from "@/lib/api"

type IdentityField = { label: string; value: string; section?: string }

const noopSubscribe = () => () => {}

export default function Page() {
  const { data: settings, error: settingsErr } = useSettings()
  const { data: stats } = useStats()
  const { data: opStatus } = useOnePasswordStatus()
  const { data: learned } = useLearnedMappings()
  const d = display(stats)
  const I = settings?.identity ?? { status: "", identities: [], fields: [], steps: [] }

  const origin = React.useSyncExternalStore(
    noopSubscribe,
    () => window.location.origin,
    () => ""
  )
  const secureCtx = React.useSyncExternalStore(
    noopSubscribe,
    () => Boolean(window.isSecureContext),
    () => true
  )
  const [extReady, setExtReady] = React.useState(false)
  const [busy, setBusy] = React.useState<string | null>(null)
  const [editing, setEditing] = React.useState(false)
  const [draftFields, setDraftFields] = React.useState<IdentityField[]>([])

  React.useEffect(() => {
    const check = () => setExtReady(hasAutofillExtension())
    const t0 = window.setTimeout(check, 0)
    const t1 = window.setTimeout(check, 600)
    window.addEventListener("njc-extension-ready", check)
    window.postMessage({ type: "NJC_EXT_PING" }, window.location.origin)
    return () => {
      window.removeEventListener("njc-extension-ready", check)
      window.clearTimeout(t0)
      window.clearTimeout(t1)
    }
  }, [])

  const startEdit = () => {
    setDraftFields(I.fields.map((f) => ({ ...f })))
    setEditing(true)
  }

  const saveIdentity = async () => {
    setBusy("save")
    try {
      const cleaned = draftFields.filter((f) => f.label.trim() && f.value.trim())
      await api("/api/settings", {
        method: "POST",
        body: {
          identity: {
            ...I,
            fields: cleaned,
          },
        },
      })
      toast.success("Saved identity fields & refreshed user.md")
      setEditing(false)
      await refreshAll()
    } catch {
    } finally {
      setBusy(null)
    }
  }

  const syncFrom1Password = async () => {
    setBusy("op-sync")
    try {
      const r = await api<{ ok: boolean; fields_count?: number; error?: string }>("/api/onepassword/sync", {
        method: "POST",
        body: { vault: d.vaultName },
      })
      if (r.ok) {
        toast.success(`Synced ${r.fields_count || 0} fields from 1Password vault '${d.vaultName}'`)
        await refreshAll()
      }
    } catch {
    } finally {
      setBusy(null)
    }
  }

  const reloadProfile = async () => {
    setBusy("reload")
    try {
      await api("/api/identity/reload", { method: "POST", body: {} })
      toast.success("Reloaded identity from profile.json")
      await refreshAll()
    } catch {
    } finally {
      setBusy(null)
    }
  }

  return (
    <>
      <PageHeader
        title="1Password & Remote Autofill"
        description={`Works from any Tailscale client hitting ${origin || "this server"}. Vault ${d.vaultName}. Passwords stay in 1Password and never touch this server.`}
      />

      {settingsErr && (
        <Alert variant="destructive" className="mb-4">
          <AlertDescription>Could not load settings from server: {settingsErr.message}</AlertDescription>
        </Alert>
      )}

      {/* TOP ROW: CHROME EXTENSION + 1PASSWORD MULTI-MACHINE SYNC */}
      <div className="mb-4 grid items-start gap-3.5 lg:grid-cols-2">
        <Card className={extReady ? "border-mint/45" : undefined}>
          <CardHeader>
            <CardTitle className="flex flex-wrap items-center gap-2">
              <PuzzleIcon className="size-4 text-mint" />
              <span>1-Click Autofill Browser Extension</span>
              {extReady ? (
                <Badge variant="success">
                  <CheckCircle2Icon className="mr-1 size-3" />
                  Connected
                </Badge>
              ) : (
                <Badge variant="warning">Not installed in this browser</Badge>
              )}
            </CardTitle>
            <CardDescription>
              Install on Chrome, Brave, or Chromium on any Tailscale machine (macOS, Linux, Windows). Auto-attaches tailored CV + Cover Letter PDFs and fills every ATS form to Review.
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-3 text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <Button asChild>
                <a href="/api/extension/bundle.zip" download="nixnet-autofill-extension.zip">
                  <DownloadIcon className="size-4" />
                  Download Extension (.zip)
                </a>
              </Button>
              <Badge variant={secureCtx ? "secondary" : "warning"}>
                <ShieldCheckIcon className="mr-1 size-3" />
                {secureCtx ? "HTTPS / Secure Context ✓" : "Plain HTTP (use HTTPS port for native clipboard)"}
              </Badge>
            </div>
            <div className="rounded-lg border bg-card/70 p-2.5 font-mono text-xs">
              <div className="text-muted-foreground">Pre-configured server URL inside zip:</div>
              <div className="mt-0.5 flex items-center justify-between gap-2">
                <span className="truncate text-mint">{stats?.public_url || origin || "http://127.0.0.1:8742"}</span>
                {(stats?.public_url || origin) && <CopyButton text={stats?.public_url || origin} label="Copy URL" size="xs" />}
              </div>
              {stats?.client_resume_root && (
                <div className="mt-1.5 text-muted-foreground">
                  Shared NAS resumes: <span className="text-foreground">{stats.client_resume_root}</span>
                </div>
              )}
            </div>
            <ol className="list-decimal space-y-1 pl-5 text-xs text-muted-foreground">
              <li>Download and unzip <code className="text-foreground">nixnet-autofill-extension.zip</code>.</li>
              <li>Open <code className="text-foreground">chrome://extensions</code> (or <code className="text-foreground">brave://extensions</code>) and enable <b>Developer mode</b>.</li>
              <li>Click <b>Load unpacked</b> and pick the unzipped <code className="text-foreground">nixnet-autofill-extension</code> folder. Refresh this tab to see <b>Connected ✓</b>.</li>
            </ol>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="flex flex-wrap items-center gap-2">
              <KeyRoundIcon className="size-4 text-mint" />
              <span>1Password Multi-Machine Sync</span>
              {opStatus?.installed ? (
                <Badge variant={opStatus.headless_ready ? "success" : "secondary"}>
                  op {opStatus.version || "installed"} ({opStatus.mode})
                </Badge>
              ) : (
                <Badge variant="muted">op not on server</Badge>
              )}
            </CardTitle>
            <CardDescription>
              Every desktop client uses its own 1Password app &amp; browser extension for portal logins (Workday, Microsoft, Google, iCIMS) and can push non-secret Identity fields to this server.
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-3 text-sm">
            <div className="flex flex-wrap gap-2">
              <Button
                variant="secondary"
                onClick={syncFrom1Password}
                disabled={!!busy || !opStatus?.installed}
              >
                <RefreshCwIcon className="size-3.5" />
                {busy === "op-sync" ? "Syncing…" : `Pull from 1Password (${d.vaultName})`}
              </Button>
              <Button variant="outline" onClick={reloadProfile} disabled={!!busy}>
                Reload from profile.json
              </Button>
            </div>
            {opStatus?.client_sync_command && (
              <div className="rounded-lg border bg-card/70 p-2.5 text-xs">
                <div className="mb-1 text-muted-foreground">Run from any Tailscale Mac/Linux client with 1Password unlocked:</div>
                <div className="flex items-center gap-2">
                  <code className="min-w-0 flex-1 truncate font-mono text-mint">{opStatus.client_sync_command}</code>
                  <CopyButton text={opStatus.client_sync_command} label="Copy" size="xs" />
                </div>
              </div>
            )}
            <p className="text-xs text-muted-foreground">
              For server-side headless sync on this host, set <code className="font-mono text-foreground">OP_SERVICE_ACCOUNT_TOKEN</code> scoped only to the <code className="font-mono text-foreground">{d.vaultName}</code> vault. Passwords are never stored or served by JCC.
            </p>
          </CardContent>
        </Card>
      </div>

      {!settings ? (
        <Skeleton className="h-64 w-full" />
      ) : (
        <>
          {I.status && (
            <Alert variant="warning" className="mb-3.5">
              <AlertDescription>
                <span>
                  <b>Status:</b> {I.status}
                </span>
              </AlertDescription>
            </Alert>
          )}
          <div className="grid items-start gap-3.5 lg:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle>Identity: {I.identities[0]?.name || d.legalName}</CardTitle>
                <CardAction>
                  {editing ? (
                    <div className="flex gap-1.5">
                      <Button size="xs" onClick={saveIdentity} disabled={!!busy}>
                        <SaveIcon className="size-3" />
                        {busy === "save" ? "Saving…" : "Save"}
                      </Button>
                      <Button size="xs" variant="ghost" onClick={() => setEditing(false)}>
                        Cancel
                      </Button>
                    </div>
                  ) : (
                    <Button size="xs" variant="outline" onClick={startEdit}>
                      Edit fields
                    </Button>
                  )}
                </CardAction>
              </CardHeader>
              <CardContent>
                {editing ? (
                  <div className="flex flex-col gap-2">
                    {draftFields.map((f, i) => (
                      <div key={i} className="grid grid-cols-[1fr_1.4fr] gap-2">
                        <Input
                          aria-label={`Identity field label ${i + 1}`}
                          value={f.label}
                          placeholder="Label"
                          className="h-8 text-xs"
                          onChange={(e) =>
                            setDraftFields((cur) => cur.map((x, idx) => (idx === i ? { ...x, label: e.target.value } : x)))
                          }
                        />
                        <Input
                          aria-label={`Identity field value ${i + 1}`}
                          value={f.value}
                          placeholder="Value"
                          className="h-8 text-xs"
                          onChange={(e) =>
                            setDraftFields((cur) => cur.map((x, idx) => (idx === i ? { ...x, value: e.target.value } : x)))
                          }
                        />
                      </div>
                    ))}
                    <Button
                      size="xs"
                      variant="outline"
                      className="self-start"
                      onClick={() => setDraftFields((cur) => [...cur, { label: "", value: "", section: "" }])}
                    >
                      + Add field
                    </Button>
                  </div>
                ) : (
                  <Table>
                    <TableBody>
                      {I.fields.map((f, i) => (
                        <TableRow key={i}>
                          <TableCell className="w-2/5 align-top whitespace-normal text-muted-foreground">
                            {f.label}
                            {f.section && <div className="text-xs">{f.section}</div>}
                          </TableCell>
                          <TableCell className="whitespace-normal">{f.value}</TableCell>
                          <TableCell className="w-20 text-right">{f.value && <CopyButton text={f.value} />}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                )}
              </CardContent>
            </Card>
            <div className="flex flex-col gap-3.5">
              <Card>
                <CardHeader>
                  <CardTitle>1Password Identities (Legal vs Preferred)</CardTitle>
                </CardHeader>
                <CardContent className="flex flex-col gap-3">
                  {I.identities.map((x) => (
                    <div key={x.name}>
                      <b>{x.name}</b>
                      <div className="text-sm text-muted-foreground">{x.use}</div>
                    </div>
                  ))}
                </CardContent>
              </Card>
              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center justify-between gap-2">
                    <span>Learned Autofill Label Mappings ({learned?.count ?? 0})</span>
                    {!!learned?.count && (
                      <Button
                        size="xs"
                        variant="ghost"
                        disabled={!!busy}
                        onClick={async () => {
                          const ok = await confirmDialog({
                            title: "Clear all learned autofill mappings?",
                            description: `This forgets all ${learned.count} learned label mappings so they will be re-learned cleanly.`,
                            action: "Clear all",
                          })
                          if (!ok) return
                          setBusy("clear-learned")
                          try {
                            await api("/api/learned-mappings/clear", { method: "POST", body: { all: true } })
                            toast("Cleared all learned label mappings")
                            await refreshAll()
                          } catch {
                          } finally {
                            setBusy(null)
                          }
                        }}
                      >
                        Clear all
                      </Button>
                    )}
                  </CardTitle>
                  <CardDescription>
                    Auto-learned from verified deterministic fills (identity &amp; confirmed facts only; never consent, EEO, or AI drafts).
                  </CardDescription>
                </CardHeader>
                <CardContent className="max-h-56 overflow-y-auto text-xs">
                  {learned?.mappings?.length ? (
                    <div className="flex flex-col gap-1.5">
                      {learned.mappings.map((m) => (
                        <div key={m.key} className="flex items-center justify-between gap-2 rounded border bg-card/60 px-2 py-1">
                          <div className="min-w-0 truncate">
                            <span className="font-medium text-foreground">{m.label}</span>
                            <span className="mx-1.5 text-muted-foreground">→</span>
                            <code className="font-mono text-mint">
                              {m.target_type}:{m.target_key}
                            </code>
                            {m.hits ? <span className="ml-1.5 text-muted-foreground">({m.hits}x)</span> : null}
                          </div>
                          <Button
                            size="xs"
                            variant="ghost"
                            disabled={!!busy}
                            aria-label={`Remove learned mapping for ${m.label}`}
                            onClick={async () => {
                              setBusy("clear-one:" + m.key)
                              try {
                                await api("/api/learned-mappings/clear", { method: "POST", body: { key: m.key } })
                                await refreshAll()
                              } catch {
                              } finally {
                                setBusy(null)
                              }
                            }}
                          >
                            ✕
                          </Button>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <p className="text-muted-foreground">None learned yet. Complete a verified autofill run to populate.</p>
                  )}
                </CardContent>
              </Card>
              <Card>
                <CardHeader>
                  <CardTitle>Playwright CLI Fallback (Any Desktop)</CardTitle>
                </CardHeader>
                <CardContent className="flex flex-col gap-2 text-xs text-muted-foreground">
                  <p>Prefer terminal automation? Run against this server from any Tailscale desktop with zero pip install:</p>
                  <div className="flex items-center gap-2 rounded border bg-card p-2">
                    <code className="min-w-0 flex-1 truncate font-mono text-mint">
                      uv run --with playwright python3 builder/form_filler.py --url {stats?.public_url || origin || "http://127.0.0.1:8742"} --batch 5
                    </code>
                    <CopyButton
                      text={`uv run --with playwright python3 builder/form_filler.py --url ${stats?.public_url || origin || "http://127.0.0.1:8742"} --batch 5`}
                      label="Copy"
                      size="xs"
                    />
                  </div>
                </CardContent>
              </Card>
            </div>
          </div>
        </>
      )}
    </>
  )
}
