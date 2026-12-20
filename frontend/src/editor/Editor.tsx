import { useCallback, useEffect, useRef, useState } from 'react'
import { api, errMsg, glossaryToText, type Project, type Region } from '../services/api'
import { ErrorBox, Loading, OkBox, StatusBadge, Toggle } from '../components/ui'

type ViewMode = 'translated' | 'original' | 'side'
const clone = (r: Region[]): Region[] => JSON.parse(JSON.stringify(r)) as Region[]
const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v))
const escapeRe = (t: string) => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

/** Ek text me shabd kitni baar aaya, aur badla hua text kya hoga. */
function replaceCount(text: string, find: string, repl: string, wholeWord: boolean, matchCase: boolean): { count: number; text: string } {
  if (!find || !text) return { count: 0, text }
  const re = new RegExp(wholeWord ? `\\b${escapeRe(find)}\\b` : escapeRe(find), matchCase ? 'g' : 'gi')
  const hits = text.match(re)
  if (!hits) return { count: 0, text }
  return { count: hits.length, text: text.replace(re, repl) }
}

export default function Editor({ projectId, initialPage, back }: {
  projectId: string
  initialPage: number
  back: () => void
}) {
  const [project, setProject] = useState<Project | null>(null)
  const [page, setPage] = useState(initialPage)
  const [regions, setRegions] = useState<Region[]>([])
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [view, setView] = useState<ViewMode>('translated')
  const [zoom, setZoom] = useState(1)
  const [pan, setPan] = useState({ x: 0, y: 0 })
  const [bust, setBust] = useState(0)
  const [error, setError] = useState('')
  const [ok, setOk] = useState('')
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [dirty, setDirty] = useState(false)
  const undoStack = useRef<Region[][]>([])
  const redoStack = useRef<Region[][]>([])
  const [, setHistTick] = useState(0)
  const wrapRef = useRef<HTMLDivElement>(null)
  const dragRef = useRef<null | {
    kind: 'pan' | 'move' | 'resize'; id?: string; startX: number; startY: number
    origBbox?: [number, number, number, number]; origPan?: { x: number; y: number }; snapshot: Region[]
  }>(null)
  const focusSnapshot = useRef<Region[] | null>(null)
  // Find-replace (poora chapter) + glossary
  const [frFind, setFrFind] = useState('')
  const [frRepl, setFrRepl] = useState('')
  const [frWholeWord, setFrWholeWord] = useState(false)
  const [frMatchCase, setFrMatchCase] = useState(false)
  const [frOriginal, setFrOriginal] = useState(false)
  const [frBusy, setFrBusy] = useState('')
  const [frUndo, setFrUndo] = useState<{ label: string; pages: { page: number; regions: Region[] }[] } | null>(null)
  const [glossary, setGlossary] = useState('')
  const [glossaryMsg, setGlossaryMsg] = useState('')
  const [glossaryBusy, setGlossaryBusy] = useState(false)

  const applyPage = useCallback((p: Project, pageNum: number) => {
    const pg = (p.pages ?? []).find((x) => x.page === pageNum) ?? (p.pages ?? [])[0]
    setProject(p)
    if (pg) { setPage(pg.page); setRegions(clone(pg.regions ?? [])); setSelectedId(pg.regions?.[0]?.id ?? null) }
    undoStack.current = []; redoStack.current = []; setDirty(false); setHistTick((t) => t + 1)
  }, [])

  const load = useCallback(async (pageNum: number) => {
    setLoading(true); setError('')
    try { applyPage(await api.getProject(projectId), pageNum) }
    catch (e) { setError(errMsg(e)) }
    finally { setLoading(false) }
  }, [projectId, applyPage])

  useEffect(() => { void load(initialPage) }, [load, initialPage])

  const selected = regions.find((r) => r.id === selectedId) ?? null
  const pageInfo = (project?.pages ?? []).find((p) => p.page === page)

  function commit(next: Region[], snapshot?: Region[]) {
    undoStack.current.push(clone(snapshot ?? regions))
    if (undoStack.current.length > 50) undoStack.current.shift()
    redoStack.current = []
    setRegions(next); setDirty(true); setHistTick((t) => t + 1)
  }
  function undo() {
    const prev = undoStack.current.pop(); if (!prev) return
    redoStack.current.push(clone(regions)); setRegions(prev); setDirty(true); setHistTick((t) => t + 1)
  }
  function redo() {
    const next = redoStack.current.pop(); if (!next) return
    undoStack.current.push(clone(regions)); setRegions(next); setDirty(true); setHistTick((t) => t + 1)
  }
  function updateSelected(patch: Partial<Region>, withHistory = true) {
    if (!selected) return
    const next = regions.map((r) => (r.id === selected.id ? { ...r, ...patch } : r))
    if (withHistory) commit(next); else { setRegions(next); setDirty(true) }
  }
  function setBbox(bbox: [number, number, number, number], withHistory = true) {
    const [x1, y1, x2, y2] = bbox
    const cx1 = clamp(x1, 0, 980), cy1 = clamp(y1, 0, 980)
    updateSelected({ bbox: [cx1, cy1, clamp(x2, cx1 + 20, 1000), clamp(y2, cy1 + 20, 1000)] }, withHistory)
  }

  function onPointerDown(e: React.PointerEvent, kind: 'pan' | 'move' | 'resize', region?: Region) {
    e.stopPropagation()
    ;(e.target as HTMLElement).setPointerCapture?.(e.pointerId)
    if (region) setSelectedId(region.id)
    dragRef.current = {
      kind, id: region?.id, startX: e.clientX, startY: e.clientY,
      origBbox: region ? [...region.bbox] as [number, number, number, number] : undefined,
      origPan: { ...pan }, snapshot: clone(regions),
    }
  }
  function onPointerMove(e: React.PointerEvent) {
    const d = dragRef.current; if (!d) return
    if (d.kind === 'pan' && d.origPan) {
      setPan({ x: d.origPan.x + e.clientX - d.startX, y: d.origPan.y + e.clientY - d.startY }); return
    }
    const rect = wrapRef.current?.getBoundingClientRect(); if (!rect || !d.origBbox || !d.id) return
    const dx = ((e.clientX - d.startX) / rect.width) * 1000
    const dy = ((e.clientY - d.startY) / rect.height) * 1000
    const [x1, y1, x2, y2] = d.origBbox
    const bbox: [number, number, number, number] = d.kind === 'move'
      ? [clamp(x1 + dx, 0, 1000 - (x2 - x1)), clamp(y1 + dy, 0, 1000 - (y2 - y1)), 0, 0]
      : [x1, y1, clamp(x2 + dx, x1 + 20, 1000), clamp(y2 + dy, y1 + 20, 1000)]
    if (d.kind === 'move') { bbox[2] = bbox[0] + (x2 - x1); bbox[3] = bbox[1] + (y2 - y1) }
    setRegions((prev) => prev.map((r) => (r.id === d.id ? { ...r, bbox } : r)))
    setDirty(true)
  }
  function onPointerUp() {
    const d = dragRef.current; dragRef.current = null
    if (d && d.kind !== 'pan' && JSON.stringify(d.snapshot) !== JSON.stringify(regions)) {
      undoStack.current.push(d.snapshot); redoStack.current = []; setHistTick((t) => t + 1)
    }
  }

  async function save() {
    setSaving(true); setError(''); setOk('')
    try {
      const updated = await api.putRegions(projectId, page, regions)
      if (updated?.regions) setRegions(clone(updated.regions))
      setBust(Date.now()); setDirty(false)
      setOk('Save ho gaya — translated image refresh ho gayi.')
    } catch (e) { setError(errMsg(e)) }
    finally { setSaving(false) }
  }

  async function retranslate() {
    if (!selected) return
    setSaving(true); setError(''); setOk('')
    try {
      await api.retranslateRegion(projectId, page, selected.id)
      const p = await api.getProject(projectId)
      const pg = (p.pages ?? []).find((x) => x.page === page)
      setProject(p)
      if (pg) { commit(clone(pg.regions ?? [])) }
      setBust(Date.now()); setOk('Dobara translate ho gaya. Pasand aaye to Save karo.')
    } catch (e) { setError(errMsg(e)) }
    finally { setSaving(false) }
  }

  function addRegion() {
    const id = typeof crypto !== 'undefined' && 'randomUUID' in crypto ? crypto.randomUUID() : `r-${Date.now()}`
    const r: Region = {
      id, original_text: '', translation: 'Naya text yahan likho', region_type: 'dialogue',
      bbox: [400, 420, 600, 520], preserve_original: false, font_size_pct: 100,
      bold: false, italic: false, alignment: 'center', needs_review: true,
    }
    commit([...regions, r]); setSelectedId(id)
  }

  // ---- Find-replace: poore chapter/project ke saare page ek saath ----
  // Current page ke bina-save changes bhi gin-ti me shamil hain.
  function frScan(pages: { page: number; regions: Region[] }[]) {
    let total = 0
    const perPage: { page: number; count: number; before: Region[]; after: Region[] }[] = []
    for (const pg of pages) {
      let count = 0
      const after = pg.regions.map((r) => {
        const t = replaceCount(r.translation || '', frFind, frRepl, frWholeWord, frMatchCase)
        count += t.count
        let next = t.count ? { ...r, translation: t.text } : r
        if (frOriginal) {
          const o = replaceCount(r.original_text || '', frFind, frRepl, frWholeWord, frMatchCase)
          count += o.count
          if (o.count) next = { ...next, original_text: o.text }
        }
        return next
      })
      if (count > 0) { total += count; perPage.push({ page: pg.page, count, before: clone(pg.regions), after }) }
    }
    return { total, perPage }
  }
  const frPreview = frFind.trim()
    ? frScan((project?.pages ?? []).map((p) => ({ page: p.page, regions: p.page === page ? regions : (p.regions ?? []) })))
    : null

  async function frApply() {
    if (!frFind.trim() || frBusy) return
    setFrBusy('Taza haal la raha hoon…'); setError(''); setOk('')
    try {
      // Server se taza project lao, par current page ke bina-save changes rakho.
      const fresh = await api.getProject(projectId)
      const pages = (fresh.pages ?? []).map((p) => ({ page: p.page, regions: p.page === page ? regions : clone(p.regions ?? []) }))
      const { total, perPage } = frScan(pages)
      if (total === 0) { setOk(`"${frFind}" kahin nahi mila — kuch nahi badla.`); return }
      if (!window.confirm(`"${frFind}" → "${frRepl}"\nKul ${total} jagah, ${perPage.length} page par badlega (${perPage.map((x) => `page ${x.page}: ${x.count}`).join(', ')}).\nBadlaav turant save bhi ho jayega. Karein?`)) return
      const donePages: { page: number; regions: Region[] }[] = []
      try {
        for (const x of perPage) {
          setFrBusy(`Page ${x.page} save ho raha hai… (${donePages.length + 1}/${perPage.length})`)
          await api.putRegions(projectId, x.page, x.after)
          donePages.push({ page: x.page, regions: x.before })
          if (x.page === page) { undoStack.current.push(clone(regions)); redoStack.current = []; setRegions(clone(x.after)); setDirty(false) }
        }
      } catch (e) {
        if (donePages.length) setFrUndo({ label: `"${frFind}" → "${frRepl}"`, pages: donePages })
        setProject(await api.getProject(projectId).catch(() => fresh))
        setBust(Date.now())
        setError(`Beech me ruk gaya: ${donePages.length}/${perPage.length} page badle, baki nahi. Wajah: ${errMsg(e)}${donePages.length ? ' Neeche wale Undo se badle hue page wapas ho jayenge.' : ''}`)
        return
      }
      setFrUndo({ label: `"${frFind}" → "${frRepl}" (${total} jagah)`, pages: donePages })
      setProject(await api.getProject(projectId).catch(() => fresh))
      setBust(Date.now()); setHistTick((t) => t + 1)
      setOk(`Ho gaya: "${frFind}" → "${frRepl}" kul ${total} jagah, ${perPage.length} page par badal gaya aur save bhi ho gaya. Galti lage to neeche "Find-Replace Undo" dabao.`)
    } catch (e) { setError(errMsg(e)) }
    finally { setFrBusy('') }
  }

  async function frUndoApply() {
    if (!frUndo || frBusy) return
    setFrBusy('Undo ho raha hai…'); setError(''); setOk('')
    try {
      for (const x of frUndo.pages) {
        await api.putRegions(projectId, x.page, x.regions)
        if (x.page === page) { setRegions(clone(x.regions)); setDirty(false) }
      }
      setProject(await api.getProject(projectId))
      setBust(Date.now())
      setOk(`Undo ho gaya: ${frUndo.label} wala badlaav ${frUndo.pages.length} page par wapas purana ho gaya.`)
      setFrUndo(null)
    } catch (e) { setError(`Undo pura nahi hua: ${errMsg(e)}`) }
    finally { setFrBusy('') }
  }

  // ---- Glossary: naam/shabd har page par ek jaise rahein ----
  useEffect(() => {
    let alive = true
    api.getGlossary(projectId)
      .then((d) => { if (alive) setGlossary(glossaryToText(d)) })
      .catch(() => { if (alive) setGlossaryMsg('Glossary backend se nahi mili (backend purana ho sakta hai). Neeche likh kar save karke dekho.') })
    return () => { alive = false }
  }, [projectId])

  async function saveGlossary() {
    setGlossaryBusy(true); setGlossaryMsg('')
    try {
      const res = await api.putGlossary(projectId, glossary)
      const back = glossaryToText(res)
      if (back) setGlossary(back)
      setGlossaryMsg('Glossary save ho gayi. Agli baar process karne par ye naam/shabd ek jaise rakhe jayenge.')
    } catch (e) {
      const m = errMsg(e)
      setGlossaryMsg(/404|not found/i.test(m)
        ? 'Glossary wali suvidha backend me abhi nahi mili (404) — backend update ke baad chalegi. Likha hua yahan rehne do, save baad me kar lena.'
        : `Glossary save nahi hui: ${m}`)
    } finally { setGlossaryBusy(false) }
  }

  function changePage(n: number) {
    if (dirty && !window.confirm('Bina save kiye page badlein? Changes kho jayenge.')) return
    setZoom(1); setPan({ x: 0, y: 0 }); setBust(Date.now())
    if (project) applyPage(project, n)
  }

  const overlay = (
    <div ref={wrapRef} className="relative select-none touch-none" style={{ transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom})` }}
      onPointerDown={(e) => onPointerDown(e, 'pan')} onPointerMove={onPointerMove} onPointerUp={onPointerUp}>
      <img src={api.imageUrl(projectId, page, view === 'original' ? 'original' : 'translated', bust || undefined)}
        alt={`Page ${page}`} className="block w-full h-auto pointer-events-none" draggable={false} />
      {regions.map((r, i) => {
        const [x1, y1, x2, y2] = r.bbox
        const isSel = r.id === selectedId
        return (
          <div key={r.id} onPointerDown={(e) => onPointerDown(e, 'move', r)}
            className={`absolute cursor-move border-2 ${isSel ? 'border-violet-400 bg-violet-400/20 z-10' : r.overflow || r.needs_review ? 'border-amber-400 bg-amber-400/10' : 'border-sky-400/80 bg-sky-400/10'}`}
            style={{ left: `${x1 / 10}%`, top: `${y1 / 10}%`, width: `${(x2 - x1) / 10}%`, height: `${(y2 - y1) / 10}%` }}
            title={r.translation || r.original_text}>
            <span className="absolute -top-5 left-0 rounded bg-black/80 px-1 text-[10px] font-bold text-white">{i + 1}{(r.overflow || r.needs_review) ? ' !' : ''}</span>
            {isSel && (
              <span onPointerDown={(e) => onPointerDown(e, 'resize', r)}
                className="absolute -bottom-2 -right-2 h-4 w-4 cursor-nwse-resize rounded-sm border border-white bg-violet-500" title="Resize karo" />
            )}
          </div>
        )
      })}
    </div>
  )

  return (
    <div>
      <div className="flex flex-wrap items-center gap-3 mb-4">
        <button className="btn-ghost" onClick={back}>← Wapas</button>
        <h1 className="text-xl font-bold break-all">Editor{project ? ` — ${project.name}` : ''}</h1>
        {pageInfo && <StatusBadge status={pageInfo.status} />}
        {dirty && <span className="text-sm text-amber-300">Save nahi hua hai</span>}
      </div>
      <div className="space-y-4">
        <ErrorBox message={error} /><OkBox message={ok} />
        {loading ? <Loading text="Editor load ho raha hai…" /> : (
          <>
            <div className="card p-3 flex flex-wrap items-center gap-2">
              <label className="text-sm font-semibold">Page
                <select className="input !w-auto ml-2 inline-block" value={page} onChange={(e) => changePage(Number(e.target.value))}>
                  {(project?.pages ?? []).map((p) => <option key={p.page} value={p.page}>Page {p.page} ({p.status})</option>)}
                </select>
              </label>
              <div className="flex rounded-xl border border-line overflow-hidden">
                {([['translated', 'Translated'], ['original', 'Original'], ['side', 'Side-by-Side']] as [ViewMode, string][]).map(([v, label]) => (
                  <button key={v} onClick={() => setView(v)} className={`px-3 py-2 text-sm font-semibold ${view === v ? 'bg-violet-600 text-white' : 'bg-panel2 text-slate-300'}`}>{label}</button>
                ))}
              </div>
              <button className="btn-ghost !px-3" onClick={() => setZoom((z) => clamp(+(z - 0.25).toFixed(2), 0.5, 4))}>Zoom −</button>
              <span className="text-sm w-14 text-center">{Math.round(zoom * 100)}%</span>
              <button className="btn-ghost !px-3" onClick={() => setZoom((z) => clamp(+(z + 0.25).toFixed(2), 0.5, 4))}>Zoom +</button>
              <button className="btn-ghost" onClick={() => { setZoom(1); setPan({ x: 0, y: 0 }) }}>View Reset</button>
              <button className="btn-ghost" disabled={undoStack.current.length === 0} onClick={undo}>Undo</button>
              <button className="btn-ghost" disabled={redoStack.current.length === 0} onClick={redo}>Redo</button>
              <button className="btn-ghost" onClick={addRegion}>+ Naya Region</button>
              <button className="btn-ghost" onClick={() => { if (!dirty || window.confirm('Server se dobara load karein? Bina save changes kho jayenge.')) { setBust(Date.now()); void load(page) } }}>Reset Page</button>
              <button className="btn-primary ml-auto" disabled={saving} onClick={() => void save()}>{saving ? 'Save ho raha…' : 'Save Karo'}</button>
            </div>
            <p className="text-xs text-slate-400">Image ko drag karke pan karo. Region (box) ko drag karke move karo, chune hue box ke neeche-dahine kone se resize karo. Peela box = review/overflow warning.</p>

            <div className="card p-4 space-y-3">
              <div>
                <h2 className="font-bold text-sm">Naam / Shabd Badlo — Poora Chapter Ek Saath</h2>
                <p className="text-xs text-slate-400 mt-0.5">Ek naam ya shabd saare page me dhoondh kar ek baar me badal do. Badalne se pehle gin-ti dikhegi, aur galti ho to undo bhi chalega.</p>
              </div>
              <div className="grid sm:grid-cols-[1fr_1fr_auto] gap-2 items-end">
                <div>
                  <label className="label">Dhoondho (purana naam/shabd)</label>
                  <input className="input" value={frFind} onChange={(e) => setFrFind(e.target.value)} placeholder="jaise Kaido" />
                </div>
                <div>
                  <label className="label">Badlo (naya naam/shabd)</label>
                  <input className="input" value={frRepl} onChange={(e) => setFrRepl(e.target.value)} placeholder="jaise Kaido Bhai" />
                </div>
                <button className="btn-primary" disabled={!frFind.trim() || !!frBusy || !frPreview || frPreview.total === 0} onClick={() => void frApply()}>
                  {frBusy || 'Saare Page me Badlo'}
                </button>
              </div>
              <div className="flex flex-wrap gap-x-5 gap-y-2">
                <Toggle checked={frWholeWord} onChange={setFrWholeWord} label="Poora shabd hi badlo (aadha shabd nahi)" />
                <Toggle checked={frMatchCase} onChange={setFrMatchCase} label="Bade-chhote akshar ka dhyaan rakho (Kaido ≠ kaido)" />
                <Toggle checked={frOriginal} onChange={setFrOriginal} label="English (original) me bhi badlo" />
              </div>
              {frFind.trim() && (
                <p className="text-sm">
                  {frPreview && frPreview.total > 0
                    ? <>Milega: <b>{frPreview.total} jagah</b>, <b>{frPreview.perPage.length} page</b> par ({frPreview.perPage.map((x) => `page ${x.page}: ${x.count}`).join(', ')}). Badlaav save bhi ho jayega.</>
                    : <span className="text-slate-400">"{frFind}" {frOriginal ? 'Hinglish/English' : 'Hinglish'} me kahin nahi mila.</span>}
                </p>
              )}
              {frUndo && (
                <div className="flex flex-wrap items-center gap-3 rounded-xl border border-amber-500/40 bg-amber-500/10 px-3 py-2">
                  <span className="text-sm flex-1">Aakhri badlaav: <b>{frUndo.label}</b> — {frUndo.pages.length} page par hua tha.</span>
                  <button className="btn-ghost" disabled={!!frBusy} onClick={() => void frUndoApply()}>Find-Replace Undo Karo</button>
                </div>
              )}
              <div className="border-t border-line pt-3 space-y-2">
                <div>
                  <h3 className="font-bold text-sm">Glossary — Naam Har Page Par Ek Jaise</h3>
                  <p className="text-xs text-slate-400 mt-0.5">Ek line me ek naam likho: <code>English = Hinglish</code> (jaise <code>Kaido = Kaido</code> ya <code>senpai = senpai</code>). Agli baar process karne par app inhe ek jaisa rakhega.</p>
                </div>
                <textarea className="input" rows={3} value={glossary} onChange={(e) => setGlossary(e.target.value)}
                  placeholder={'Kaido = Kaido\nYamada = Yamada'} />
                <div className="flex flex-wrap items-center gap-3">
                  <button className="btn-ghost" disabled={glossaryBusy} onClick={() => void saveGlossary()}>{glossaryBusy ? 'Save ho raha hai…' : 'Glossary Save Karo'}</button>
                  {glossaryMsg && <span className="text-xs text-slate-300">{glossaryMsg}</span>}
                </div>
              </div>
            </div>

            <div className="grid lg:grid-cols-[1fr_360px] gap-4 items-start">
              <div className="card p-3 overflow-hidden">
                {view === 'side' ? (
                  <div className="grid sm:grid-cols-2 gap-3">
                    <div>
                      <p className="text-xs font-bold text-slate-400 mb-1">ORIGINAL</p>
                      <img src={api.imageUrl(projectId, page, 'original', bust || undefined)} alt="Original" className="w-full h-auto" />
                    </div>
                    <div className="overflow-hidden"><p className="text-xs font-bold text-slate-400 mb-1">TRANSLATED (edit yahan)</p>{overlay}</div>
                  </div>
                ) : <div className="overflow-hidden max-h-[80vh] overflow-y-auto">{overlay}</div>}
                {regions.length === 0 && <p className="text-sm text-slate-400 mt-3">Is page par koi region nahi hai. "+ Naya Region" se box add karo, ya pehle page process karo.</p>}
              </div>

              <div className="card p-4 space-y-4">
                <div>
                  <label className="label">Region Chuno ({regions.length})</label>
                  <select className="input" value={selectedId ?? ''} onChange={(e) => setSelectedId(e.target.value)}>
                    {regions.map((r, i) => (
                      <option key={r.id} value={r.id}>{i + 1}. {(r.translation || r.original_text || '(khaali)').slice(0, 40)}{r.overflow ? ' [overflow]' : ''}{r.needs_review ? ' [review]' : ''}</option>
                    ))}
                  </select>
                </div>
                {!selected ? <p className="text-sm text-slate-400">Koi region select nahi hai.</p> : (
                  <>
                    <div className="flex flex-wrap gap-2">
                      {selected.overflow && <span className="rounded-full border border-red-500/50 bg-red-500/15 px-2 py-0.5 text-[11px] font-bold text-red-300">OVERFLOW — text box se bada hai</span>}
                      {selected.needs_review && <span className="rounded-full border border-amber-500/50 bg-amber-500/15 px-2 py-0.5 text-[11px] font-bold text-amber-300">REVIEW CHAHIYE</span>}
                      <span className="rounded-full border border-line bg-panel2 px-2 py-0.5 text-[11px]">{selected.region_type}</span>
                      {typeof selected.confidence === 'number' && <span className="rounded-full border border-line bg-panel2 px-2 py-0.5 text-[11px]">Confidence {Math.round(selected.confidence * (selected.confidence <= 1 ? 100 : 1))}%</span>}
                    </div>
                    <div>
                      <label className="label">Original English (OCR galat ho to yahan theek karo)</label>
                      <textarea className="input" rows={3} value={selected.original_text}
                        onFocus={() => { focusSnapshot.current = clone(regions) }}
                        onChange={(e) => updateSelected({ original_text: e.target.value }, false)}
                        onBlur={() => { if (focusSnapshot.current && JSON.stringify(focusSnapshot.current) !== JSON.stringify(regions)) { undoStack.current.push(focusSnapshot.current); redoStack.current = []; setHistTick((t) => t + 1) } focusSnapshot.current = null }} />
                      {selected.ocr_text && <p className="text-xs text-slate-400 mt-1">OCR ne padha: {selected.ocr_text}{typeof selected.ocr_confidence === 'number' ? ` (${Math.round(selected.ocr_confidence * 100)}%)` : ''}</p>}
                      {selected.safe_clean === false && <p className="text-xs text-amber-300 mt-1">Panel suraksha: ye text drawing par hai, isliye original rakha gaya hai. Chaho to box theek karke Save karo.</p>}
                    </div>
                    <div>
                      <label className="label">Hinglish (edit karo)</label>
                      <textarea className="input" rows={4} value={selected.translation}
                        onFocus={() => { focusSnapshot.current = clone(regions) }}
                        onChange={(e) => updateSelected({ translation: e.target.value }, false)}
                        onBlur={() => { if (focusSnapshot.current && JSON.stringify(focusSnapshot.current) !== JSON.stringify(regions)) { undoStack.current.push(focusSnapshot.current); redoStack.current = []; setHistTick((t) => t + 1) } focusSnapshot.current = null }} />
                    </div>
                    <div>
                      <label className="label">Move (nudge)</label>
                      <div className="flex gap-2">
                        {([['←', -10, 0], ['→', 10, 0], ['↑', 0, -10], ['↓', 0, 10]] as [string, number, number][]).map(([label, dx, dy]) => (
                          <button key={label} className="btn-ghost !px-3 flex-1"
                            onClick={() => { const [x1, y1, x2, y2] = selected.bbox; setBbox([x1 + dx, y1 + dy, x2 + dx, y2 + dy]) }}>{label}</button>
                        ))}
                      </div>
                    </div>
                    <div>
                      <label className="label">Width: {Math.round(selected.bbox[2] - selected.bbox[0])}</label>
                      <input type="range" min={40} max={1000} value={selected.bbox[2] - selected.bbox[0]} className="w-full accent-violet-500"
                        onFocus={() => { focusSnapshot.current = clone(regions) }}
                        onChange={(e) => setBbox([selected.bbox[0], selected.bbox[1], selected.bbox[0] + Number(e.target.value), selected.bbox[3]], false)}
                        onBlur={() => { if (focusSnapshot.current) { undoStack.current.push(focusSnapshot.current); redoStack.current = []; focusSnapshot.current = null; setHistTick((t) => t + 1) } }} />
                      <label className="label mt-2">Height: {Math.round(selected.bbox[3] - selected.bbox[1])}</label>
                      <input type="range" min={30} max={1000} value={selected.bbox[3] - selected.bbox[1]} className="w-full accent-violet-500"
                        onFocus={() => { focusSnapshot.current = clone(regions) }}
                        onChange={(e) => setBbox([selected.bbox[0], selected.bbox[1], selected.bbox[2], selected.bbox[1] + Number(e.target.value)], false)}
                        onBlur={() => { if (focusSnapshot.current) { undoStack.current.push(focusSnapshot.current); redoStack.current = []; focusSnapshot.current = null; setHistTick((t) => t + 1) } }} />
                    </div>
                    <div>
                      <label className="label">Font Size: {selected.font_size_pct ?? 100}%</label>
                      <input type="range" min={50} max={150} value={selected.font_size_pct ?? 100} className="w-full accent-violet-500"
                        onFocus={() => { focusSnapshot.current = clone(regions) }}
                        onChange={(e) => updateSelected({ font_size_pct: Number(e.target.value) }, false)}
                        onBlur={() => { if (focusSnapshot.current) { undoStack.current.push(focusSnapshot.current); redoStack.current = []; focusSnapshot.current = null; setHistTick((t) => t + 1) } }} />
                    </div>
                    <div className="grid grid-cols-2 gap-3">
                      <Toggle checked={!!selected.bold} onChange={(v) => updateSelected({ bold: v })} label="Bold" />
                      <Toggle checked={!!selected.italic} onChange={(v) => updateSelected({ italic: v })} label="Italic" />
                    </div>
                    <div>
                      <label className="label">Alignment</label>
                      <select className="input" value={selected.alignment ?? 'center'} onChange={(e) => updateSelected({ alignment: e.target.value })}>
                        <option value="left">Left</option><option value="center">Center</option><option value="right">Right</option>
                      </select>
                    </div>
                    <Toggle checked={selected.preserve_original} onChange={(v) => updateSelected({ preserve_original: v })} label="Original text hi rakho (preserve)" />
                    <div className="flex flex-wrap gap-2 border-t border-line pt-3">
                      <button className="btn-ghost" disabled={saving} onClick={() => void retranslate()}>Dobara Translate Karo</button>
                      <button className="btn-danger" onClick={() => {
                        if (!window.confirm('Ye region delete kar dein?')) return
                        const next = regions.filter((r) => r.id !== selected.id)
                        commit(next); setSelectedId(next[0]?.id ?? null)
                      }}>Region Delete Karo</button>
                      <button className="btn-primary flex-1" disabled={saving} onClick={() => void save()}>Save Karo</button>
                    </div>
                  </>
                )}
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  )
}
