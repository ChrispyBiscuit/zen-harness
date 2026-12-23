import { useCallback, useEffect, useState } from "react"
import { Copy, Trash2 } from "lucide-react"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { api } from "@/lib/api"
import { useApp } from "@/lib/store"
import { Field, More, Section, inputCls } from "@/components/SettingsDialog"

/* Settings → Machines: Zazen on several computers. One parent, any number of children, paired once with a code.
   Changes apply at once (they are not part of the dialog's Save). Backend: machines.py, machines_api.py. */

type Found = { id: string; name: string; role: string; address: string; port: number; version: string }
type Model = {
  name: string; about: string; parameters: string; quant: string; size_gb: number | null; context: number | null; vision: boolean
  current: boolean; speed: { output_tok_s: number | null; prompt_tok_s: number | null; runs: number | null } | null
}
type Child = {
  id: string; name: string; address: string; port: number; online: boolean; problem?: string
  status?: { os?: string; model?: string; busy?: boolean; models?: Model[]; queued?: number; version?: string; ram_mib?: number; gpu?: { name: string; vram_mib: number } | null }
}
type Job = { chat: string; title: string; machine: string; status: string; waiting: boolean }
type May = "ask" | "read-only" | "trust"
type View = {
  may: May; jobs: Job[]
  role: "off" | "child" | "parent"; name: string; port: number; id: string; running: boolean; error: string
  parent: { id: string; name: string } | null; children: Child[]; models: Model[]; found: Found[]; code: { code: string; expires: number } | null
}

const ROLE_TEXT = {
  off: "Doesn't look for other machines and doesn't answer them.",
  parent: "Finds children on your network and gives them work.",
  child: "Takes work from one parent, after you pair them. Opens an encrypted port that answers nobody else.",
}

const MAY_TEXT: Record<May, string> = {
  ask: "Commands and file changes wait for a yes from the person at the parent.",
  "read-only": "It may look around, also with commands that only read, but not change anything.",
  trust: "It runs commands and changes files here without asking anyone.",
}

/** Give a child a task (no c: Zazen picks the child); it opens as a normal chat here. */
function SendForm({ c }: { c?: Child }) {
  const [text, setText] = useState("")
  const [model, setModel] = useState("")
  const [readOnly, setReadOnly] = useState(false)
  const [prefer, setPrefer] = useState("")
  const [files, setFiles] = useState<File[]>([])
  const [busy, setBusy] = useState(false)
  const send = async () => {
    setBusy(true)
    try {
      const attachments = files.length ? await api.upload(files) : []
      const r = await fetch("/api/machines/send", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ machine: c?.id ?? "auto", text, model, prefer, attachments, read_only: readOnly }) })
      const b = await r.json()
      if (!r.ok) return void toast.error(b.error || "That didn't work")
      if (b.why) toast.info(`Sent to ${b.why}`)
      openChat(b.conv_id)
    } catch (e: any) {
      toast.error(e?.message || "Zazen didn't answer")
    } finally {
      setBusy(false)
    }
  }
  return (
    <form className="mt-2 space-y-2" onSubmit={(e) => { e.preventDefault(); send() }}>
      <textarea autoFocus aria-label={c ? `Task for ${c.name}` : "Task"} rows={3} value={text} onChange={(e) => setText(e.target.value)}
        placeholder={`What should ${c ? c.name : "it"} do? It doesn't see the files here: add the ones it needs.`} className={inputCls + " resize-y"} />
      <div className="flex flex-wrap items-center gap-3">
        {!c && (
          <select aria-label="Choose by" value={prefer} onChange={(e) => setPrefer(e.target.value)} className={inputCls + " max-w-64"}>
            <option value="">A free machine, its current model</option>
            <option value="fast">The fastest model</option>
            <option value="large">The largest model</option>
          </select>
        )}
        {c && <select aria-label="Model" value={model} onChange={(e) => setModel(e.target.value)} className={inputCls + " max-w-64"}>
          <option value="">Its current model</option>
          {(c.status?.models || []).filter((m) => !m.current).map((m) => (
            <option key={m.name} value={m.name}>{m.name.split(/[\\/]/).pop()}{m.speed?.output_tok_s ? ` · ${m.speed.output_tok_s} tok/s` : ""}</option>
          ))}
        </select>}
        <label className="cursor-pointer text-caption text-info hover:underline">
          {files.length ? files.map((f) => f.name).join(", ") : "Add files"}
          <input type="file" multiple className="sr-only" onChange={(e) => setFiles([...(e.target.files || [])])} />
        </label>
        <label className="flex items-center gap-1.5 text-caption"><input type="checkbox" checked={readOnly} onChange={(e) => setReadOnly(e.target.checked)} /> Read-only</label>
        <Button size="sm" type="submit" disabled={busy || !text.trim()}>Send</Button>
      </div>
    </form>
  )
}

function openChat(id: string) {
  useApp.getState().select(id)
  useApp.getState().set({ settingsOpen: false } as any)
}

function Models({ rows }: { rows: Model[] }) {
  if (!rows.length) return null
  return (
    <details className="mt-1 text-caption">
      <summary className="cursor-pointer text-muted-foreground hover:text-foreground">{rows.length} model{rows.length === 1 ? "" : "s"}</summary>
      <ul className="mt-1 space-y-1">
        {rows.map((m) => (
          <li key={m.name}>
            <span className="break-all">{m.name.split(/[\\/]/).pop()}{m.current ? " (current)" : ""}</span>
            <span className="block text-muted-foreground">
              {[m.parameters, m.quant, m.size_gb && `${m.size_gb} GB`, m.context && `${Math.round(m.context / 1024)}K context`, m.vision && "images",
                m.speed?.output_tok_s ? `${m.speed.output_tok_s} tok/s` : "speed not measured"].filter(Boolean).join(" · ")}
            </span>
          </li>
        ))}
      </ul>
    </details>
  )
}

export function MachinesPanel() {
  const [v, setV] = useState<View | null>(null)
  const [name, setName] = useState("")
  const [port, setPort] = useState(8767)
  const [target, setTarget] = useState("")
  const [code, setCode] = useState("")
  const [busy, setBusy] = useState(false)
  const [open, setOpen] = useState("")               // the child whose send form is open
  const [now, setNow] = useState(() => Date.now())

  const load = useCallback(async () => {
    try {
      const r = await fetch("/api/machines")
      if (r.ok) setV(await r.json())
    } catch { /* the app's own banner says when the server is gone */ }
    setNow(Date.now())
  }, [])
  useEffect(() => {
    let on = true
    let t = 0
    const loop = async () => { await load(); if (on) t = window.setTimeout(loop, 3000) }   // never two at once: an offline machine is slow
    loop()
    return () => { on = false; window.clearTimeout(t) }
  }, [load])
  const saved = v ? `${v.name}|${v.port}` : ""
  useEffect(() => { if (v) { setName(v.name); setPort(v.port) } }, [saved])   // eslint-disable-line react-hooks/exhaustive-deps

  const act = async (what: string, body: object = {}) => {
    setBusy(true)
    try {
      const r = await fetch(`/api/machines/${what}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
      const b = await r.json()
      if (!r.ok) { toast.error(b.error || "That didn't work"); return null }
      return b
    } catch {
      toast.error("Zazen didn't answer")
      return null
    } finally {
      setBusy(false)
      load()
    }
  }
  const pair = async () => {
    const r = await act("pair", { machine: target.trim(), code })
    if (r) { toast.success(`Paired with ${r.machine.name}`); setTarget(""); setCode("") }
  }
  const remove = async (c: Child) => {
    if (!confirm(`Remove ${c.name}? It must be paired again before it can take work.`)) return
    const r = await act("remove", { machine: c.id })
    if (r && !r.told) toast.info(`${c.name} couldn't be told. On that machine, choose Leave.`)
  }
  const leave = async () => {
    if (confirm(`Leave ${v?.parent?.name}? It can no longer give this machine work.`)) await act("leave")
  }

  if (!v) return <div className="py-6 text-ui text-muted-foreground">Loading…</div>
  const left = v.code ? Math.max(0, Math.ceil((v.code.expires * 1000 - now) / 60000)) : 0
  const children = v.found.filter((m) => m.role === "child")
  return (
    <>
      <Section title="This machine">
        <Field label="Role" hint={ROLE_TEXT[v.role]}>
          <select aria-label="Role" value={v.role} disabled={busy} onChange={(e) => act("role", { role: e.target.value })} className={inputCls}>
            <option value="off">Off</option>
            <option value="parent">Parent: gives work</option>
            <option value="child">Child: takes work</option>
          </select>
        </Field>
        {v.error && <div className="rounded-lg border border-line-1 px-3 py-2 text-caption text-warning">{v.error}</div>}
        {v.role !== "off" && (
          <More>
            <Field label="Name" hint="What other machines call it.">
              <input aria-label="Name" value={name} maxLength={40} onChange={(e) => setName(e.target.value)} className={inputCls} />
            </Field>
            {v.role === "child" && (
              <Field label="Port" hint="TCP. A firewall on this machine must allow it.">
                <input aria-label="Port" type="number" min={1024} max={65535} value={port} onChange={(e) => setPort(Number(e.target.value))} className={inputCls + " w-28"} />
              </Field>
            )}
            <Button size="sm" variant="outline" disabled={busy || (name === v.name && port === v.port)}
              onClick={() => act("role", { role: v.role, name, port })}>Apply</Button>
          </More>
        )}
      </Section>

      {v.role === "child" && (
        <Section title="What the parent may do here">
          <select aria-label="What the parent may do here" value={v.may} disabled={busy} className={inputCls} onChange={(e) => {
            if (e.target.value !== "trust" || confirm("The parent will run commands and change files here without anyone being asked. Go ahead?"))
              act("may", { may: e.target.value })
          }}>
            <option value="ask">Ask first</option>
            <option value="read-only">Read only</option>
            <option value="trust">Everything, without asking</option>
          </select>
          <div className="mt-1.5 text-caption text-muted-foreground">{MAY_TEXT[v.may]} This machine's allowed folders and blocked commands always apply.</div>
        </Section>
      )}
      {v.role === "child" && (
        <Section title="Parent">
          {v.parent ? (
            <div className="flex items-center justify-between gap-3 text-ui">
              <span>{v.parent.name} <span className="mono text-caption text-muted-foreground">{v.parent.id.slice(0, 12)}</span></span>
              <Button size="sm" variant="outline" disabled={busy} onClick={leave}>Leave</Button>
            </div>
          ) : v.code ? (
            <div>
              <div className="flex items-center gap-2">
                <span className="mono text-2xl tracking-widest">{v.code.code}</span>
                <Button size="icon-sm" variant="ghost" aria-label="Copy code"
                  onClick={() => navigator.clipboard.writeText(v.code!.code).then(() => toast.success("Code copied"), () => toast.error("Could not copy"))}><Copy /></Button>
              </div>
              <div className="mt-1 text-caption text-muted-foreground">
                Type it on the parent, next to “{v.name}”. It works once, for {left} more minute{left === 1 ? "" : "s"}. Whoever pairs can have this machine do work, so use it only on your own parent.
              </div>
            </div>
          ) : (
            <div className="flex items-center justify-between gap-3 text-ui">
              <span className="text-muted-foreground">Not paired yet.</span>
              <Button size="sm" disabled={busy || !v.running} onClick={() => act("code")}>Show pairing code</Button>
            </div>
          )}
        </Section>
      )}

      {v.role === "parent" && (
        <>
          <Section title="Paired machines">
            {!v.children.length && <div className="text-ui text-muted-foreground">None yet.</div>}
            {v.children.length > 1 && (
              <div className="border-b border-line-1 pb-2">
                <Button size="sm" variant="outline" disabled={!v.children.some((c) => c.online)} onClick={() => setOpen(open === "auto" ? "" : "auto")}>Send a task to any of them</Button>
                {open === "auto" && <SendForm />}
              </div>
            )}
            {v.children.map((c) => (
              <div key={c.id} className="border-b border-line-1 py-2 last:border-0"><div className="flex items-start justify-between gap-3">
                <div className="min-w-0 text-ui">
                  <span className={c.online ? "text-success" : "text-muted-foreground"}>●</span> {c.name}{" "}
                  <span className="text-muted-foreground">{c.online ? (c.status?.busy ? "busy" : "ready") : "offline"} · {c.address}</span>
                  <div className="text-caption text-muted-foreground">
                    {c.online ? [c.status?.os, c.status?.gpu && `${c.status.gpu.name}, ${Math.round(c.status.gpu.vram_mib / 1024)} GB`, c.status?.model].filter(Boolean).join(" · ") : c.problem}
                  </div>
                  <Models rows={c.status?.models || []} />
                </div>
                <div className="flex shrink-0 items-center gap-1">
                  <Button size="sm" variant="outline" disabled={!c.online} onClick={() => setOpen(open === c.id ? "" : c.id)}>Send a task</Button>
                  <Button size="icon-sm" variant="ghost" aria-label={`Remove ${c.name}`} disabled={busy} onClick={() => remove(c)}><Trash2 /></Button>
                </div>
              </div>
                {v.jobs.filter((j) => j.machine === c.id).map((j) => (
                  <button key={j.chat} type="button" onClick={() => openChat(j.chat)} className="mt-1 block max-w-full truncate text-left text-caption text-info hover:underline">
                    {j.waiting ? "Needs your approval" : "Working"}: {j.title}
                  </button>
                ))}
                {open === c.id && <SendForm c={c} />}
              </div>
            ))}
          </Section>
          <Section title="Pair a machine">
            <div className="mb-2 text-caption text-muted-foreground">On the other machine choose Child here, or run <span className="mono">zazen machines code</span>. It shows a code.</div>
            {children.length > 0 && (
              <div className="mb-2 flex flex-wrap gap-1.5">
                {children.map((m) => (
                  <Button key={m.id} size="sm" variant={target === m.id ? "default" : "outline"} onClick={() => setTarget(m.id)}>{m.name} · {m.address}</Button>
                ))}
              </div>
            )}
            <form className="flex flex-wrap items-center gap-2" onSubmit={(e) => { e.preventDefault(); pair() }}>
              <input aria-label="Machine" placeholder="Name or address" value={children.find((m) => m.id === target)?.name ?? target}
                onChange={(e) => setTarget(e.target.value)} className={inputCls + " max-w-52"} />
              <input aria-label="Code" placeholder="Code" value={code} autoComplete="off" onChange={(e) => setCode(e.target.value)} className={inputCls + " mono max-w-40"} />
              <Button size="sm" type="submit" disabled={busy || !target.trim() || !code.trim()}>Pair</Button>
            </form>
            {!children.length && <div className="mt-2 text-caption text-muted-foreground">No unpaired child found yet. Some networks block finding; an address such as 192.168.1.20 always works.</div>}
          </Section>
        </>
      )}
    </>
  )
}
