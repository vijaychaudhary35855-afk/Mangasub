import { useEffect, useState } from 'react'
import { api } from './services/api'
import Dashboard from './pages/Dashboard'
import Translate from './pages/Translate'
import Projects from './pages/Projects'
import ApiSettings from './pages/ApiSettings'
import Preferences from './pages/Preferences'
import Editor from './editor/Editor'

type View = 'dashboard' | 'translate' | 'projects' | 'keys' | 'preferences' | 'editor'

const NAV: [View, string][] = [
  ['dashboard', 'Dashboard'],
  ['translate', 'Translate Manga'],
  ['projects', 'Projects'],
  ['keys', 'API Settings'],
  ['preferences', 'Preferences'],
]

const LAST_PROJECT_KEY = 'mangasub-last-project'

export default function App() {
  // Page band karke wapas aao to wahi project khule, taaki atka/chalta
  // kaam aur Resume button turant dikhe — Projects me dhoondna na pade.
  const [projectId, setProjectIdState] = useState<string | null>(() => {
    try { return localStorage.getItem(LAST_PROJECT_KEY) } catch { return null }
  })
  const [view, setView] = useState<View>(() => {
    try { return localStorage.getItem(LAST_PROJECT_KEY) ? 'translate' : 'dashboard' } catch { return 'dashboard' }
  })
  const setProjectId = (id: string | null) => {
    setProjectIdState(id)
    try {
      if (id) localStorage.setItem(LAST_PROJECT_KEY, id)
      else localStorage.removeItem(LAST_PROJECT_KEY)
    } catch { /* ignore */ }
  }
  const [editorPage, setEditorPage] = useState(1)
  // Backend (Render free) 15 minute me so jata hai — page khulte hi ping
  // bhej kar jaga do, taaki upload ke time 1 minute ka wait na lage.
  const [backend, setBackend] = useState<'waking' | 'up' | 'down'>('waking')
  const [theme, setTheme] = useState<'dark' | 'light'>(() =>
    (typeof localStorage !== 'undefined' && localStorage.getItem('mangasub-theme') === 'light') ? 'light' : 'dark')
  useEffect(() => {
    document.documentElement.dataset.theme = theme
    try { localStorage.setItem('mangasub-theme', theme) } catch { /* ignore */ }
  }, [theme])

  useEffect(() => {
    let alive = true
    const started = Date.now()
    const ping = async () => {
      while (alive && Date.now() - started < 120000) {
        try {
          await api.health()
          if (alive) setBackend('up')
          return
        } catch {
          await new Promise((r) => setTimeout(r, 3000))
        }
      }
      if (alive) setBackend('down')
    }
    void ping()
    return () => { alive = false }
  }, [])

  const openProject = (id: string) => { setProjectId(id); setView('translate') }
  const openEditor = (id: string, page: number) => { setProjectId(id); setEditorPage(page); setView('editor') }

  return (
    <div className="min-h-screen bg-[radial-gradient(1000px_500px_at_20%_-10%,rgba(124,58,237,0.25),transparent),radial-gradient(800px_400px_at_90%_0%,rgba(56,189,248,0.18),transparent)]">
      <header className="sticky top-0 z-40 border-b border-line bg-ink/85 backdrop-blur">
        <div className="mx-auto max-w-7xl px-4 py-3 flex flex-wrap items-center gap-3">
          <button className="flex items-center gap-2 mr-2" onClick={() => setView('dashboard')}>
            <span className="grid h-9 w-9 place-items-center rounded-xl bg-gradient-to-br from-violet-600 to-sky-500 font-black text-white">M</span>
            <span className="text-left leading-tight">
              <span className="block font-black text-lg">MangaSub</span>
              <span className="block text-[11px] text-slate-400">English manga → Hinglish</span>
            </span>
          </button>
          <button className="btn-ghost !px-3 ml-auto" title="Dark / Light theme"
            onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}>
            {theme === 'dark' ? 'Light' : 'Dark'}
          </button>
          <nav className="flex flex-wrap gap-1">
            {NAV.map(([v, label]) => (
              <button key={v} onClick={() => setView(v)}
                className={`rounded-xl px-3 py-2 text-sm font-semibold transition ${(view === v || (v === 'translate' && view === 'editor')) ? 'bg-violet-600 text-white' : 'text-slate-300 hover:bg-panel2'}`}>
                {label}
              </button>
            ))}
          </nav>
        </div>
      </header>
      {backend !== 'up' && (
        <div className={`border-b px-4 py-2 text-center text-sm ${backend === 'waking' ? 'border-sky-500/40 bg-sky-500/10 text-sky-100' : 'border-red-500/40 bg-red-500/10 text-red-100'}`}>
          {backend === 'waking'
            ? 'Backend jaag raha hai… pehli baar me lagbhag 1 minute lag sakta hai, page khula rakho.'
            : 'Backend jawab nahi de raha. Thodi der me page refresh karke dekho.'}
        </div>
      )}
      <main className="mx-auto max-w-7xl px-4 py-6">
        {view === 'dashboard' && <Dashboard goTranslate={() => setView('translate')} openProject={openProject} goKeys={() => setView('keys')} />}
        {view === 'translate' && <Translate projectId={projectId} setProjectId={setProjectId} openEditor={openEditor} />}
        {view === 'projects' && <Projects openProject={openProject} />}
        {view === 'keys' && <ApiSettings />}
        {view === 'preferences' && <Preferences />}
        {view === 'editor' && projectId && (
          <Editor key={`${projectId}-${editorPage}`} projectId={projectId} initialPage={editorPage} back={() => setView('translate')} />
        )}
        {view === 'editor' && !projectId && (
          <div className="card p-6 text-sm">Pehle koi project kholo. <button className="btn-primary ml-2" onClick={() => setView('projects')}>Projects Dekho</button></div>
        )}
      </main>
      <footer className="mx-auto max-w-7xl px-4 pb-8 text-xs text-slate-500">MangaSub — apni API key, apna manga, Hinglish me.</footer>
    </div>
  )
}
