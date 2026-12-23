import { useState } from "react"
import { TriangleAlert } from "lucide-react"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { useApp } from "@/lib/store"
import type { SlowModel } from "@/lib/types"

const gb = (mib: number) => `${(mib / 1024).toFixed(1)} GB`
const size = (mib: number) => (mib >= 1000 ? gb(mib) : `${mib} MB`)

/** The model and its context don't fit in the free graphics memory, so replies are slow: says so, why, and what to do
 *  (free memory and reload, or a context that fits; nothing changes unless the user picks it). The backend sends "slow_model" once per model start (llama_local.slow_reason). */
export function SlowModelDialog() {
  const info = useApp((s) => s.slowModel) as SlowModel | null
  const [busy, setBusy] = useState(false)
  if (!info) return null
  const close = () => useApp.setState({ slowModel: null })
  const memory = info.reason === "memory"
  const name = info.model.split(/[\\/]/).pop()
  const k = (n: number) => `${Math.round(n / 1024)}K`
  const reload = async (ctx?: number) => {
    setBusy(true)
    try {
      const st = useApp.getState(), a = st.settings?.agent as any
      if (ctx && a) {
        const all = a.model_overrides || {}
        await st.saveSettings({ agent: info.ctx_setting === "hardware"
          ? { hardware: { ...(a.hardware || {}), num_ctx: ctx } }
          : { model_overrides: { ...all, [a.model]: { ...(all[a.model] || {}), num_ctx: ctx } } } } as any)
      }
      const r = await fetch("/api/model/reload", { method: "POST" })
      if (!r.ok) throw new Error()
      const { stopped } = await r.json()
      close()
      toast.success(stopped ? "Reply stopped. Send your message again to load the model" : "The model loads again with your next message", { duration: 8000 })
    } catch {
      toast.error("Couldn't reload the model")
    }
    setBusy(false)
  }
  return (
    <Dialog open onOpenChange={(o) => { if (!o) close() }}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2"><TriangleAlert className="size-4 text-warning" /> Replies will be much slower</DialogTitle>
          <DialogDescription className="text-ui leading-relaxed">
            {memory
              ? "There isn't enough free graphics memory for this model and its context, so part of the work moves to your PC's much slower main memory."
              : "This model is larger than your graphics card's memory, so part of it runs on your processor. Closing programs won't change that; a smaller model would be faster."}
          </DialogDescription>
        </DialogHeader>
        <dl className="grid grid-cols-[112px_1fr] gap-x-3 gap-y-1 rounded-card border border-line-1 bg-surface-1 px-3 py-2 text-caption">
          <dt className="text-faint">Model</dt><dd className="mono truncate" title={name}>{name}</dd>
          <dt className="text-faint">Needs</dt><dd className="mono tabular-nums">{gb(info.need_mib)} with {k(info.ctx)} context</dd>
          <dt className="text-faint">Free</dt>
          <dd className="mono tabular-nums">{gb(info.free_mib)}{info.total_mib ? ` of ${gb(info.total_mib)}` : ""}</dd>
        </dl>
        {memory && info.programs.length > 0 && (
          <div className="text-caption">
            <p className="mb-1 text-faint">Using graphics memory now</p>
            <ul className="grid gap-y-0.5">
              {info.programs.map((p) => (
                <li key={p.name} className="flex justify-between gap-3">
                  <span className="truncate">{p.name}</span><span className="mono tabular-nums text-muted-foreground">{size(p.mib)}</span>
                </li>
              ))}
            </ul>
          </div>
        )}
        {memory && <p className="text-ui leading-relaxed">{info.ctx_fits
          ? `For full speed, use a ${k(info.ctx_fits)} context, which fits now but means long chats are summarized sooner. Or close programs you don't need and reload.`
          : "For full speed, close programs you don't need, then reload the model."}{" "}
          This stops a reply in progress; send the message again afterwards.</p>}
        <DialogFooter>
          <Button variant="ghost" onClick={close}>{memory ? "Keep as is" : "Close"}</Button>
          {memory && <Button variant={info.ctx_fits ? "outline" : "default"} disabled={busy} onClick={() => reload()}>Reload model</Button>}
          {memory && !!info.ctx_fits && <Button disabled={busy} onClick={() => reload(info.ctx_fits)}>Use {k(info.ctx_fits)} context</Button>}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
