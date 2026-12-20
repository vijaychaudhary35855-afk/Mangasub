import { useEffect, useState } from 'react'
import { api, errMsg, type KeysResponse, type Project, type Stats } from '../services/api'
import { agoText, doneCount, isFailedStatus, isPausedStatus, isStuckProject, updatedAgeMs } from '../services/jobStatus'
import { ErrorBox, Loading, PageTitle, StatusBadge } from '../components/ui'

export default function Dashboard({ goTranslate, openProject, goKeys }: {
  goTranslate: () => void
  openProject: (id: string) => void
  goKeys: () => void
}) {
  const [stats, setStats] = useState<Stats | null>(null)
  const [keys, setKeys] = useState<KeysResponse | null>(null)
  const [projects, setProjects] = useState<Project[]>([])
  const [health, setHealth] = useState<boolean | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    (async () => {
      try {
        const [h, s, k, p] = await Promise.all([api.health(), api.getStats(), api.getKeys(), api.listProjects()])
        setHealth(!!h.ok); setStats(s); setKeys(k); setProjects(p)
      } catch (e) { setError(errMsg(e)); setHealth(false) }
      finally { setLoading(false) }
    })()
  }, [])

  const active = keys?.slots.find((s) => s.active) ?? keys?.slots.find((s) => s.slot === keys.active_slot)
  const cards: [string, number | undefined][] = stats ? [
    ['Total Projects', stats.total_projects], ['Total Pages', stats.total_pages],
    ['Translated Pages', stats.translated_pages], ['Pending Pages', stats.pending_pages],
    ['Failed Pages', stats.failed_pages], ['Completed Projects', stats.completed_projects],
  ] : []

  return (
    <div>
      <PageTitle title="Dashboard" sub="MangaSub ka haal ek nazar me">
        <button className="btn-primary" onClick={goTranslate}>PDF Upload Karo</button>
      </PageTitle>
      <ErrorBox message={error} />
      {loading ? <Loading /> : (
        <div className="space-y-5 mt-4">
          <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-3">
            {cards.map(([label, v]) => (
              <div key={label} className="card p-4">
                <div className="text-3xl font-bold bg-gradient-to-r from-violet-300 to-sky-300 bg-clip-text text-transparent">{v ?? '—'}</div>
                <div className="text-xs text-slate-400 mt-1">{label}</div>
              </div>
            ))}
            {!stats && <div className="card p-4 col-span-full text-sm text-slate-400">Stats nahi mile — backend check karo.</div>}
          </div>

          <div className="card p-5">
            <h2 className="font-bold mb-3">API Status</h2>
            <div className="flex flex-wrap gap-x-8 gap-y-2 text-sm">
              <span>Backend: {health === null ? '…' : health ? <b className="text-emerald-300">Chalu hai</b> : <b className="text-red-300">Band hai</b>}</span>
              <span>Active Key: {active ? <b>Slot {active.slot} {active.masked ? `(${active.masked})` : ''}</b> : <b className="text-amber-300">Koi key active nahi</b>}</span>
              <span>Chuna Hua Model: <b>{active?.model || 'Model nahi chuna'}</b></span>
            </div>
            {(!active || !active.model) && (
              <button className="btn-ghost mt-4" onClick={goKeys}>API Settings me key aur model set karo</button>
            )}
          </div>

          <div className="card p-5">
            <div className="flex items-center justify-between mb-3">
              <h2 className="font-bold">Recent Projects</h2>
              <button className="btn-ghost !py-1.5" onClick={goTranslate}>Naya Translate Karo</button>
            </div>
            {projects.length === 0
              ? <p className="text-sm text-slate-400">Abhi koi project nahi hai. Pehla PDF upload karo.</p>
              : <ul className="divide-y divide-line">
                  {projects.slice(0, 8).map((p) => {
                    const stuck = isStuckProject(p, Date.now())
                    const age = updatedAgeMs(p, Date.now())
                    return (
                    <li key={p.id} className="py-3 flex flex-wrap items-center gap-3">
                      <button className="font-semibold text-left hover:text-violet-300 break-all" onClick={() => openProject(p.id)}>{p.name}</button>
                      <span className="text-xs text-slate-400">{doneCount(p)}/{p.total_pages} pages taiyaar</span>
                      <StatusBadge status={p.status} />
                      {stuck && (
                        <span className="text-xs font-bold text-red-300">
                          Atka lag raha hai{age !== null ? ` (aakhri update ${agoText(age)})` : ''} — khol kar Resume dabao
                        </span>
                      )}
                      {!stuck && isPausedStatus(p.status) && <span className="text-xs font-bold text-amber-300">Ruka hai — khol kar Resume dabao</span>}
                      {!stuck && isFailedStatus(p.status) && <span className="text-xs font-bold text-red-300">Fail — khol kar dobara process karo</span>}
                      <button className="btn-ghost !py-1 ml-auto" onClick={() => openProject(p.id)}>Kholo</button>
                    </li>
                    )
                  })}
                </ul>}
          </div>
        </div>
      )}
    </div>
  )
}
