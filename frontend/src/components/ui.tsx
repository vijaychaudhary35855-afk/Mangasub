import type { ReactNode } from 'react'

export function ErrorBox({ message }: { message: string }) {
  if (!message) return null
  return <div className="rounded-xl border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-200">{message}</div>
}
export function OkBox({ message }: { message: string }) {
  if (!message) return null
  return <div className="rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-200">{message}</div>
}
export function Loading({ text = 'Load ho raha hai…' }: { text?: string }) {
  return <div className="flex items-center gap-3 text-slate-300 text-sm py-8 justify-center"><span className="h-5 w-5 animate-spin rounded-full border-2 border-violet-400 border-t-transparent" />{text}</div>
}
export function StatusBadge({ status }: { status: string }) {
  const s = (status || 'pending').toLowerCase()
  const cls = s === 'done' || s === 'completed' || s === 'translated'
    ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40'
    : s === 'failed' || s === 'error'
      ? 'bg-red-500/15 text-red-300 border-red-500/40'
      : s === 'working' || s === 'processing' || s === 'running'
        ? 'bg-sky-500/15 text-sky-300 border-sky-500/40'
        : s === 'cancelled' || s === 'canceled' || s === 'paused'
          ? 'bg-amber-500/15 text-amber-300 border-amber-500/40'
          : 'bg-slate-500/15 text-slate-300 border-slate-500/40'
  return <span className={`inline-block rounded-full border px-2 py-0.5 text-[11px] font-semibold capitalize ${cls}`}>{status || 'pending'}</span>
}
export function PageTitle({ title, sub, children }: { title: string; sub?: string; children?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-3 mb-5">
      <div><h1 className="text-2xl font-bold">{title}</h1>{sub && <p className="text-sm text-slate-400 mt-1">{sub}</p>}</div>
      {children}
    </div>
  )
}
export function Toggle({ checked, onChange, label }: { checked: boolean; onChange: (v: boolean) => void; label: string }) {
  return (
    <button type="button" onClick={() => onChange(!checked)} className="flex items-center gap-3 text-left">
      <span className={`relative h-6 w-11 shrink-0 rounded-full transition ${checked ? 'bg-violet-600' : 'bg-slate-600'}`}>
        <span className={`absolute top-0.5 h-5 w-5 rounded-full bg-white transition-all ${checked ? 'left-[22px]' : 'left-0.5'}`} />
      </span>
      <span className="text-sm">{label}</span>
    </button>
  )
}
