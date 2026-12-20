import { useCallback, useEffect, useRef, useState } from 'react'
import { api, errMsg, pageFromCache, type Project } from '../services/api'
import {
  agoText, doneCount, isBusyStatus as isBusy, isCancelledStatus, isDoneStatus as isDone,
  isFailedStatus, isPausedStatus, isStuckProject, projectBusy, stageLabel, updatedAgeMs,
} from '../services/jobStatus'
import { ErrorBox, Loading, OkBox, PageTitle, StatusBadge } from '../components/ui'
// Pehle 3 page priority par bante hain, taaki padhna turant shuru ho jaye.
const PRIORITY_PAGES = 3

export default function Translate({ projectId, setProjectId, openEditor }: {
  projectId: string | null
  setProjectId: (id: string | null) => void
  openEditor: (id: string, page: number) => void
}) {
  const [project, setProject] = useState<Project | null>(null)
  const [selected, setSelected] = useState<Set<number>>(new Set())
  const [exportPage, setExportPage] = useState(1)
  const [error, setError] = useState('')
  const [ok, setOk] = useState('')
  const [uploading, setUploading] = useState(false)
  const [uploadPct, setUploadPct] = useState<number | null>(null)
  const [acting, setActing] = useState(false)
  const [drag, setDrag] = useState(false)
  const [loading, setLoading] = useState(false)
  const [newlyDone, setNewlyDone] = useState<Set<number>>(new Set())
  // Ghadi: "aakhri update kitni der pehle" aur atka-job jaanch taaza rahe.
  const [now, setNow] = useState(() => Date.now())
  // Resume dabane ke baad thodi der atka-banner chhupao, backend ko
  // kaam dobara shuru karke updated_at taaza karne ka time do.
  const [resumeAt, setResumeAt] = useState<number | null>(null)
  // Progress/stage aakhri baar kab badla tha (frontend ki apni jaanch).
  const [noProgressSince, setNoProgressSince] = useState<number | null>(null)
  const progressSig = useRef<string>('')
  const prevStatus = useRef<Map<number, string>>(new Map())
  const fileRef = useRef<HTMLInputElement>(null)

  const load = useCallback(async (id: string, quiet = false) => {
    if (!quiet) setLoading(true)
    try {
      const p = await api.getProject(id)
      // Jo page abhi-abhi taiyaar hua, use "Naya taiyaar" nishaan se dikhao.
      const fresh = (p.pages ?? []).filter((pg) => isDone(pg.status) && prevStatus.current.has(pg.page) && !isDone(prevStatus.current.get(pg.page)))
      if (fresh.length) setNewlyDone((prev) => new Set([...prev, ...fresh.map((pg) => pg.page)]))
      prevStatus.current = new Map((p.pages ?? []).map((pg) => [pg.page, pg.status]))
      setProject(p)
      if (!quiet) setError('')
      return p
    } catch (e) {
      const msg = errMsg(e)
      // Yaad rakha hua purana project delete ho gaya ho to wahi atke mat raho.
      if (!quiet && /nahi mila|404/i.test(msg)) {
        setProject(null); setProjectId(null)
        setError('Pichhla project nahi mila (shayad delete ho gaya). Projects me se koi project chuno ya naya PDF upload karo.')
      } else if (!quiet) setError(msg)
      return null
    }
    finally { if (!quiet) setLoading(false) }
  }, [setProjectId])

  useEffect(() => {
    if (projectId) { setSelected(new Set()); setNewlyDone(new Set()); prevStatus.current = new Map(); void load(projectId) }
    else setProject(null)
  }, [projectId, load])

  const busy = projectBusy(project)
  const paused = !!project && isPausedStatus(project.status)
  const failedProject = !!project && isFailedStatus(project.status)
  const cancelled = !!project && isCancelledStatus(project.status)

  // Progress ya kisi page ka stage badle to "atka" wali ghadi zero se shuru.
  useEffect(() => {
    if (!project) { progressSig.current = ''; setNoProgressSince(null); return }
    const sig = `${doneCount(project)}|` +
      (project.pages ?? []).map((p) => `${p.page}:${p.status}:${p.stage ?? ''}`).join(',')
    if (sig !== progressSig.current) {
      progressSig.current = sig
      setNoProgressSince(Date.now())
    }
  }, [project])

  // Har second ghadi badhao taaki "aakhri update … pehle" aur atka-banner
  // bina refresh ke sahi time par dikhe.
  useEffect(() => {
    if (!project) return
    setNow(Date.now())
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [project?.id]) // eslint-disable-line react-hooks/exhaustive-deps

  // Process chalte waqt har 1.5 second me haal lao — taiyaar page turant dikhega,
  // poora chapter khatam hone ka intezaar nahi karna padega.
  // Paused par bhi dheere-dheere dekho: backend khud resume kare (restart ke
  // baad) to yahan bina refresh ke processing dikhne lagega.
  useEffect(() => {
    if (!projectId || (!busy && !paused)) return
    const t = setInterval(() => { void load(projectId, true) }, busy ? 1500 : 5000)
    return () => clearInterval(t)
  }, [projectId, busy, paused, load])

  // Page/tab band karke wapas aao to turant taaza haal lao — background me
  // browser polling rok deta hai, isliye wapas aate hi ek baar pakka check.
  useEffect(() => {
    if (!projectId) return
    const refresh = () => { if (document.visibilityState === 'visible') void load(projectId, true) }
    document.addEventListener('visibilitychange', refresh)
    window.addEventListener('focus', refresh)
    window.addEventListener('online', refresh)
    return () => {
      document.removeEventListener('visibilitychange', refresh)
      window.removeEventListener('focus', refresh)
      window.removeEventListener('online', refresh)
    }
  }, [projectId, load])

  async function handleFile(file: File | undefined) {
    setError(''); setOk('')
    if (!file) return
    if (!file.name.toLowerCase().endsWith('.pdf') && file.type !== 'application/pdf') {
      setError('Sirf PDF file chalegi. Sahi PDF chuno.'); return
    }
    if (file.size === 0) { setError('File khaali hai (0 byte). Dusri PDF chuno.'); return }
    setUploading(true)
    try {
      const p = await api.uploadProject(file, (pct) => setUploadPct(pct))
      setOk(`Project ban gaya: ${p.name} (${p.total_pages} pages)`)
      setProjectId(p.id)
      if (!p.pages) await load(p.id); else setProject(p)
    } catch (e) { setError(errMsg(e)) }
    finally { setUploading(false); setUploadPct(null); if (fileRef.current) fileRef.current.value = '' }
  }

  async function act(fn: () => Promise<unknown>, success: string) {
    if (!project) return
    setError(''); setOk(''); setActing(true)
    try { await fn(); setOk(success); await load(project.id, true) }
    catch (e) { setError(errMsg(e)) }
    finally { setActing(false) }
  }

  // Resume = process API dobara. Taiyaar page backend skip kar deta hai,
  // isliye atka/paused/failed — teeno me ye surakshit hai.
  function resume() {
    if (!project) return
    setResumeAt(Date.now())
    progressSig.current = ''
    setNoProgressSince(Date.now())
    void act(() => api.processProject(project.id, null),
      'Resume bhej diya — bache hue page wahi se chalenge, taiyaar page dobara nahi honge.')
  }

  const pages = project?.pages ?? []
  const done = pages.filter((p) => isDone(p.status)).length
  const working = pages.filter((p) => isBusy(p.status)).length
  const failed = pages.filter((p) => ['failed', 'error'].includes(p.status.toLowerCase())).length
  const cachedCount = pages.filter((p) => pageFromCache(p)).length
  const toggle = (n: number) => setSelected((prev) => { const s = new Set(prev); if (s.has(n)) s.delete(n); else s.add(n); return s })

  // Atka job: processing hai par 3 minute se update/progress nahi badha.
  // Resume dabane ke 1 minute tak banner mat dikhao (backend jaag/shuru ho raha hoga).
  const stuck = isStuckProject(project, now, noProgressSince) &&
    !(resumeAt !== null && now - resumeAt < 60_000)
  const updateAge = project ? updatedAgeMs(project, now) : null
  // Abhi kaun se page kis stage par hain (backend stage de tabhi).
  const stageGroups = new Map<string, number[]>()
  for (const p of pages) {
    if (isBusy(p.status) && p.stage) {
      const label = stageLabel(p.stage)
      stageGroups.set(label, [...(stageGroups.get(label) ?? []), p.page])
    }
  }
  const stageSummary = [...stageGroups.entries()]
    .map(([label, nums]) => `Page ${nums.join(', ')} — ${label}`).join(' · ')
  const showResumeBox = stuck || paused || failedProject || cancelled

  return (
    <div>
      <PageTitle title="Translate Manga" sub="PDF upload karo, pages chuno, Hinglish process shuru karo" />
      <div className="space-y-4">
        <ErrorBox message={error} /><OkBox message={ok} />

        <div
          className={`card p-6 text-center border-dashed ${drag ? '!border-violet-400 bg-violet-500/10' : ''}`}
          onDragOver={(e) => { e.preventDefault(); setDrag(true) }}
          onDragLeave={() => setDrag(false)}
          onDrop={(e) => { e.preventDefault(); setDrag(false); void handleFile(e.dataTransfer.files?.[0]) }}
        >
          <p className="font-semibold">PDF yahan drag karke chhodo</p>
          <p className="text-sm text-slate-400 mt-1">ya button se chuno — sirf .pdf file chalegi</p>
          <input ref={fileRef} type="file" accept="application/pdf,.pdf" className="hidden"
            onChange={(e) => void handleFile(e.target.files?.[0])} />
          <button className="btn-primary mt-4" disabled={uploading} onClick={() => fileRef.current?.click()}>
            {uploading ? (uploadPct !== null && uploadPct < 100 ? `PDF ja raha hai… ${uploadPct}%` : 'PDF mil gaya, pages taiyaar ho rahe hain…') : 'PDF Upload Karo'}
          </button>
        </div>

        {loading && <Loading text="Project load ho raha hai…" />}

        {project && !loading && (
          <>
            <div className="card p-5">
              <div className="flex flex-wrap items-center gap-3">
                <h2 className="font-bold break-all">{project.name}</h2>
                <StatusBadge status={project.status} />
                <span className="text-sm text-slate-400">{done}/{project.total_pages} pages done{working ? ` · ${working} chal rahe hain` : ''}{failed ? ` · ${failed} fail` : ''}{cachedCount ? ` · ${cachedCount} cache se` : ''}</span>
                {busy && !stuck && <span className="text-sm text-sky-300">Process chal raha hai — taiyaar page turant yahi dikhega…</span>}
              </div>
              {(busy || paused || failedProject || cancelled) && (
                <p className="text-sm text-slate-400 mt-2">
                  {stageSummary && <span className="text-sky-300">{stageSummary}. </span>}
                  {updateAge !== null
                    ? <>Aakhri update: <b>{agoText(updateAge)}</b></>
                    : 'Aakhri update ka time backend ne nahi diya.'}
                </p>
              )}
              {showResumeBox && (
                <div className={`mt-4 rounded-xl border px-4 py-4 ${stuck || failedProject ? 'border-red-500/50 bg-red-500/10' : 'border-amber-500/50 bg-amber-500/10'}`}>
                  <p className="font-semibold">
                    {stuck
                      ? 'Kaam atka lag raha hai (server restart ho gaya hoga). Resume dabao, taiyaar page dobara nahi honge.'
                      : paused
                        ? 'Kaam ruka hua hai (paused). Resume dabao, taiyaar page dobara nahi honge — bache hue page wahi se chalenge.'
                        : failedProject
                          ? 'Kaam fail ho gaya hai. Dobara process dabao, taiyaar page dobara nahi honge — fail/bache hue page fir chalenge.'
                          : 'Kaam cancel kiya gaya tha. Resume dabao, taiyaar page dobara nahi honge.'}
                  </p>
                  {project.error && !stuck && <p className="text-sm text-red-300 mt-1 break-words">{project.error}</p>}
                  {stuck && updateAge !== null && (
                    <p className="text-sm text-slate-300 mt-1">{done}/{project.total_pages} page taiyaar hain, aakhri update {agoText(updateAge)} hua tha.</p>
                  )}
                  <button className="btn-primary mt-3 !px-8 !py-3 text-base font-bold" disabled={acting} onClick={resume}>
                    {acting ? 'Resume bhej raha hai…' : failedProject ? 'Dobara Process Karo (Resume)' : 'Resume Karo'}
                  </button>
                </div>
              )}
              <div className="mt-3 h-2 rounded-full bg-ink overflow-hidden">
                <div className="h-full bg-gradient-to-r from-violet-500 to-sky-400 transition-all"
                  style={{ width: `${project.total_pages ? (done / project.total_pages) * 100 : 0}%` }} />
              </div>
              <div className="flex flex-wrap gap-2 mt-4">
                <button className="btn-ghost" onClick={() => setSelected(new Set(pages.map((p) => p.page)))}>Saare Pages Chuno</button>
                <button className="btn-ghost" onClick={() => setSelected(new Set())}>Selection Saaf Karo</button>
                <button className="btn-primary" disabled={acting || busy}
                  onClick={() => void act(() => api.processProject(project.id, selected.size ? [...selected].sort((a, b) => a - b) : null),
                    selected.size ? `${selected.size} page ka process shuru ho gaya.` : 'Saare pages ka process shuru ho gaya.')}>
                  {selected.size ? `Process Shuru Karo (${selected.size} pages)` : 'Process Shuru Karo (Saare Pages)'}
                </button>
                <button className="btn-danger" disabled={acting || !busy}
                  onClick={() => void act(() => api.cancelProject(project.id), 'Cancel bhej diya gaya.')}>Cancel Karo</button>
                <button className="btn-ghost" onClick={() => void load(project.id)}>Refresh</button>
              </div>
              <p className="text-xs text-slate-400 mt-2">Koi page select nahi kiya to saare pages process honge. Specific pages ke liye neeche checkbox lagao. <b>Page 1–{PRIORITY_PAGES} priority par hain</b> — ye sabse pehle taiyaar honge, taaki tum padhna turant shuru kar sako, baki page peeche bante rahenge.</p>

              <div className="flex flex-wrap items-end gap-2 mt-5 border-t border-line pt-4">
                <span className="font-semibold text-sm mr-1">Export:</span>
                <a className="btn-ghost" href={api.exportPdfUrl(project.id)}>PDF Download</a>
                <a className="btn-ghost" href={api.exportZipUrl(project.id)}>ZIP Download</a>
                <label className="text-sm">Page
                  <input type="number" min={1} max={project.total_pages} value={exportPage}
                    onChange={(e) => setExportPage(Math.max(1, Number(e.target.value) || 1))}
                    className="input !w-20 ml-2 inline-block" />
                </label>
                <a className="btn-ghost" href={api.exportPngUrl(project.id, exportPage)}>PNG (Page {exportPage})</a>
                <a className="btn-ghost" href={api.exportCompareUrl(project.id, exportPage)}>Compare (Page {exportPage})</a>
              </div>
            </div>

            {pages.length === 0
              ? <div className="card p-5 text-sm text-slate-400">Pages ki jaankari abhi nahi mili. Refresh karke dekho.</div>
              : <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 gap-3">
                  {pages.map((p) => (
                    <div key={p.page} className={`card overflow-hidden ${selected.has(p.page) ? '!border-violet-400' : ''} ${newlyDone.has(p.page) ? '!border-emerald-400 ring-2 ring-emerald-400/40' : ''}`}>
                      <button className="block w-full relative" onClick={() => openEditor(project.id, p.page)} title="Editor kholo">
                        {/* Done hote hi URL badal jata hai, isliye taiyaar tasveer turant refresh hoti hai */}
                        <img src={api.imageUrl(project.id, p.page, 'thumb', isDone(p.status) ? 2 : undefined)} alt={`Page ${p.page}`}
                          className="w-full h-44 object-contain bg-black/40" loading="lazy" />
                        {p.page <= PRIORITY_PAGES && (
                          <span className="absolute top-2 left-2 rounded-full border border-violet-400 bg-violet-600/90 px-2 py-0.5 text-[11px] font-bold text-white">★ Pehle ye page</span>
                        )}
                        {newlyDone.has(p.page) && (
                          <span className="absolute top-2 right-2 rounded-full border border-emerald-400 bg-emerald-600/90 px-2 py-0.5 text-[11px] font-bold text-white">Naya taiyaar</span>
                        )}
                      </button>
                      <div className="p-3 space-y-2">
                        <div className="flex items-center justify-between gap-2">
                          <label className="flex items-center gap-2 text-sm font-semibold cursor-pointer">
                            <input type="checkbox" checked={selected.has(p.page)} onChange={() => toggle(p.page)} className="h-4 w-4 accent-violet-500" />
                            Page {p.page}
                          </label>
                          <StatusBadge status={p.status} />
                        </div>
                        {(pageFromCache(p) || p.page <= PRIORITY_PAGES || (isBusy(p.status) && p.stage)) && (
                          <div className="flex flex-wrap gap-1.5">
                            {isBusy(p.status) && p.stage && <span className="rounded-full border border-sky-500/40 bg-sky-500/10 px-2 py-0.5 text-[11px] font-semibold text-sky-200">{stageLabel(p.stage)}…</span>}
                            {p.page <= PRIORITY_PAGES && <span className="rounded-full border border-violet-500/40 bg-violet-500/10 px-2 py-0.5 text-[11px] font-semibold text-violet-200">Priority — pehle banega</span>}
                            {pageFromCache(p) && <span className="rounded-full border border-sky-500/40 bg-sky-500/10 px-2 py-0.5 text-[11px] font-semibold text-sky-200" title="Ye page pehle se taiyaar rakha tha, dobara Gemini call nahi hui">Cache se — turant aaya</span>}
                          </div>
                        )}
                        {p.error && <p className="text-xs text-red-300 break-words">{p.error}</p>}
                        <div className="flex gap-2">
                          <button className="btn-ghost !px-2 !py-1 text-xs flex-1" onClick={() => openEditor(project.id, p.page)}>Editor Kholo</button>
                          {['failed', 'error'].includes(p.status.toLowerCase()) && (
                            <button className="btn-primary !px-2 !py-1 text-xs flex-1" disabled={acting}
                              onClick={() => void act(() => api.reprocessPage(project.id, p.page), `Page ${p.page} dobara process shuru.`)}>Dobara Try Karo</button>
                          )}
                        </div>
                      </div>
                    </div>
                  ))}
                </div>}
          </>
        )}
      </div>
    </div>
  )
}
