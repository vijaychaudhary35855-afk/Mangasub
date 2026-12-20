import { useCallback, useEffect, useState } from 'react'
import { api, errMsg, type Project } from '../services/api'
import {
  agoText, doneCount, isCancelledStatus, isFailedStatus, isPausedStatus,
  isStuckProject, projectBusy, updatedAgeMs,
} from '../services/jobStatus'
import { ErrorBox, Loading, OkBox, PageTitle, StatusBadge } from '../components/ui'

export default function Projects({ openProject }: { openProject: (id: string) => void }) {
  const [projects, setProjects] = useState<Project[]>([])
  const [error, setError] = useState('')
  const [ok, setOk] = useState('')
  const [loading, setLoading] = useState(true)
  const [deleting, setDeleting] = useState<string | null>(null)
  const [resuming, setResuming] = useState<string | null>(null)
  const [now, setNow] = useState(() => Date.now())

  const load = useCallback(async (quiet = false) => {
    if (!quiet) setLoading(true)
    try { setProjects(await api.listProjects()); if (!quiet) setError('') }
    catch (e) { if (!quiet) setError(errMsg(e)) }
    finally { if (!quiet) setLoading(false) }
  }, [])
  useEffect(() => { void load() }, [load])

  // Koi project chal raha / ruka hai to list khud taaza rakho, aur ghadi
  // chalao taaki "atka lag raha hai" sahi time par dikhe.
  const anyActive = projects.some((p) => projectBusy(p) || isPausedStatus(p.status))
  useEffect(() => {
    if (!anyActive) return
    const poll = setInterval(() => { void load(true) }, 5000)
    const tick = setInterval(() => setNow(Date.now()), 1000)
    const refresh = () => { if (document.visibilityState === 'visible') void load(true) }
    document.addEventListener('visibilitychange', refresh)
    window.addEventListener('focus', refresh)
    return () => {
      clearInterval(poll); clearInterval(tick)
      document.removeEventListener('visibilitychange', refresh)
      window.removeEventListener('focus', refresh)
    }
  }, [anyActive, load])

  async function resume(p: Project) {
    setResuming(p.id); setError(''); setOk('')
    try {
      await api.processProject(p.id, null)
      setOk(`Resume bhej diya: ${p.name} — taiyaar page dobara nahi honge.`)
      await load(true)
    } catch (e) { setError(errMsg(e)) }
    finally { setResuming(null) }
  }

  async function remove(p: Project) {
    if (!window.confirm(`"${p.name}" project delete kar dein? Ye wapas nahi aayega.`)) return
    setDeleting(p.id); setError(''); setOk('')
    try { await api.deleteProject(p.id); setOk(`Project delete ho gaya: ${p.name}`); await load() }
    catch (e) { setError(errMsg(e)) }
    finally { setDeleting(null) }
  }

  return (
    <div>
      <PageTitle title="Projects" sub="Saare upload kiye hue manga projects">
        <button className="btn-ghost" onClick={() => void load()}>Refresh</button>
      </PageTitle>
      <div className="space-y-4">
        <ErrorBox message={error} /><OkBox message={ok} />
        {loading ? <Loading /> : projects.length === 0
          ? <div className="card p-6 text-sm text-slate-400">Abhi koi project nahi hai.</div>
          : <div className="grid sm:grid-cols-2 xl:grid-cols-3 gap-3">
              {projects.map((p) => {
                const stuck = isStuckProject(p, now)
                const needsResume = stuck || isPausedStatus(p.status) || isFailedStatus(p.status) || isCancelledStatus(p.status)
                const age = updatedAgeMs(p, now)
                return (
                <div key={p.id} className={`card p-5 flex flex-col gap-3 ${stuck ? '!border-red-500/60' : ''}`}>
                  <div className="flex items-start justify-between gap-2">
                    <h2 className="font-bold break-all">{p.name}</h2><StatusBadge status={p.status} />
                  </div>
                  <p className="text-sm text-slate-400">
                    {doneCount(p)}/{p.total_pages} pages taiyaar
                    {(projectBusy(p) || needsResume) && age !== null ? ` • aakhri update ${agoText(age)}` : ''}
                  </p>
                  {stuck && (
                    <p className="text-sm font-semibold text-red-300">
                      Kaam atka lag raha hai (server restart ho gaya hoga). Resume dabao, taiyaar page dobara nahi honge.
                    </p>
                  )}
                  {!stuck && isPausedStatus(p.status) && (
                    <p className="text-sm font-semibold text-amber-300">Kaam ruka hua hai (paused) — Resume dabao.</p>
                  )}
                  {!stuck && isFailedStatus(p.status) && (
                    <p className="text-sm font-semibold text-red-300">Kaam fail ho gaya hai — dobara process dabao.</p>
                  )}
                  <div className="flex flex-wrap gap-2 mt-auto">
                    {needsResume && (
                      <button className="btn-primary flex-1 !py-2.5 font-bold" disabled={resuming === p.id}
                        onClick={() => void resume(p)}>
                        {resuming === p.id ? 'Resume bhej raha hai…' : isFailedStatus(p.status) && !stuck ? 'Dobara Process Karo' : 'Resume Karo'}
                      </button>
                    )}
                    <button className={`${needsResume ? 'btn-ghost' : 'btn-primary'} flex-1`} onClick={() => openProject(p.id)}>Kholo</button>
                    <button className="btn-danger" disabled={deleting === p.id} onClick={() => void remove(p)}>
                      {deleting === p.id ? 'Delete ho raha…' : 'Delete'}
                    </button>
                  </div>
                </div>
                )
              })}
            </div>}
      </div>
    </div>
  )
}
