import { useEffect, useState } from 'react'
import { api, errMsg, type Project } from '../services/api'
import { ErrorBox, Loading, OkBox, PageTitle, StatusBadge } from '../components/ui'

export default function Projects({ openProject }: { openProject: (id: string) => void }) {
  const [projects, setProjects] = useState<Project[]>([])
  const [error, setError] = useState('')
  const [ok, setOk] = useState('')
  const [loading, setLoading] = useState(true)
  const [deleting, setDeleting] = useState<string | null>(null)

  async function load() {
    setLoading(true)
    try { setProjects(await api.listProjects()); setError('') }
    catch (e) { setError(errMsg(e)) }
    finally { setLoading(false) }
  }
  useEffect(() => { void load() }, [])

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
              {projects.map((p) => (
                <div key={p.id} className="card p-5 flex flex-col gap-3">
                  <div className="flex items-start justify-between gap-2">
                    <h2 className="font-bold break-all">{p.name}</h2><StatusBadge status={p.status} />
                  </div>
                  <p className="text-sm text-slate-400">{p.total_pages} pages{p.created_at ? ` • ${p.created_at}` : ''}</p>
                  <div className="flex gap-2 mt-auto">
                    <button className="btn-primary flex-1" onClick={() => openProject(p.id)}>Kholo</button>
                    <button className="btn-danger" disabled={deleting === p.id} onClick={() => void remove(p)}>
                      {deleting === p.id ? 'Delete ho raha…' : 'Delete'}
                    </button>
                  </div>
                </div>
              ))}
            </div>}
      </div>
    </div>
  )
}
