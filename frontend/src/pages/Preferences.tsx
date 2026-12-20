import { useEffect, useState } from 'react'
import { api, errMsg, SETTINGS_DEFAULTS, withSettingsDefaults, type Settings, type Style } from '../services/api'
import { ErrorBox, Loading, OkBox, PageTitle, Toggle } from '../components/ui'

export default function Preferences() {
  const [s, setS] = useState<Settings | null>(null)
  const [error, setError] = useState('')
  const [ok, setOk] = useState('')
  const [saving, setSaving] = useState(false)
  const [clearing, setClearing] = useState(false)

  useEffect(() => {
    api.getSettings().then((v) => setS(withSettingsDefaults(v))).catch((e) => setError(errMsg(e)))
  }, [])

  async function save() {
    if (!s) return
    setSaving(true); setError(''); setOk('')
    try {
      const res = await api.putSettings(withSettingsDefaults(s))
      setS(withSettingsDefaults({ ...s, ...res }))
      // Purana backend nayi fields wapas na bheje to jhoothi tasalli mat do.
      if (!('pages_per_call' in res) && !('gemini_image_px' in res)) {
        setOk('Purani settings save ho gayi. Dhyaan do: backend ne nayi speed settings wapas nahi bheji — matlab backend abhi purana hai, nayi settings backend update ke baad hi pakki save hongi.')
      } else setOk('Preferences save ho gayi.')
    }
    catch (e) { setError(errMsg(e)) }
    finally { setSaving(false) }
  }

  async function clearCache() {
    if (!window.confirm('Cache saaf kar dein? Ho gaye page/project nahi mitenge — sirf dobara-use wala cache mitega, agli baar page fir se process ho sakta hai.')) return
    setClearing(true); setError(''); setOk('')
    try {
      const r = await api.clearCache()
      setOk(r?.message || (typeof r?.cleared === 'number' ? `Cache saaf ho gaya (${r.cleared} cheezein hati).` : 'Cache saaf ho gaya.'))
    } catch (e) {
      const m = errMsg(e)
      setError(/404|not found/i.test(m)
        ? 'Cache saaf karne wali suvidha backend me abhi nahi mili (404). Backend update hone ke baad ye button chalega — tab tak kuch nahi bigda hai.'
        : `Cache saaf nahi hua: ${m}`)
    } finally { setClearing(false) }
  }

  return (
    <div>
      <PageTitle title="Preferences" sub="Sab setting best default par khud set hai — kuch set karna zaroori nahi. Sirf badalna chaaho to badlo." />
      <div className="space-y-4 max-w-3xl">
        <ErrorBox message={error} /><OkBox message={ok} />
        {!s ? (error ? null : <Loading />) : (
          <div className="card p-5 space-y-5">
            <div className="grid sm:grid-cols-2 gap-4">
              <div>
                <label className="label">Hinglish Style</label>
                <select className="input" value={s.style} onChange={(e) => setS({ ...s, style: e.target.value as Style })}>
                  {(['Natural', 'Simple', 'Casual', 'Anime'] as Style[]).map((v) => <option key={v} value={v}>{v}</option>)}
                </select>
              </div>
              <div>
                <label className="label">Font Family</label>
                <input className="input" value={s.font_family} onChange={(e) => setS({ ...s, font_family: e.target.value })} placeholder="jaise Anime Ace, Arial" />
              </div>
              <div>
                <label className="label">Font Size: {s.font_size_pct}% (70–110)</label>
                <input type="range" min={70} max={110} value={s.font_size_pct} className="w-full accent-violet-500"
                  onChange={(e) => setS({ ...s, font_size_pct: Number(e.target.value) })} />
              </div>
              <div>
                <label className="label">Text Color</label>
                <div className="flex gap-2">
                  <input type="color" value={/^#[0-9a-fA-F]{6}$/.test(s.text_color) ? s.text_color : '#000000'}
                    onChange={(e) => setS({ ...s, text_color: e.target.value })} className="h-10 w-14 rounded-xl bg-ink border border-line cursor-pointer" />
                  <input className="input" value={s.text_color} onChange={(e) => setS({ ...s, text_color: e.target.value })} />
                </div>
              </div>
              <div>
                <label className="label">Alignment</label>
                <select className="input" value={s.alignment} onChange={(e) => setS({ ...s, alignment: e.target.value })}>
                  <option value="left">Left</option><option value="center">Center</option><option value="right">Right</option>
                </select>
              </div>
              <div>
                <label className="label">DPI: {s.dpi} (200–300)</label>
                <input type="range" min={200} max={300} step={10} value={s.dpi} className="w-full accent-violet-500"
                  onChange={(e) => setS({ ...s, dpi: Number(e.target.value) })} />
              </div>
              <div>
                <label className="label">Confidence Threshold: {s.confidence_threshold}</label>
                <input type="range" min={0} max={1} step={0.05} value={s.confidence_threshold} className="w-full accent-violet-500"
                  onChange={(e) => setS({ ...s, confidence_threshold: Number(e.target.value) })} />
                <p className="text-xs text-slate-400 mt-1">Isse kam confidence wale hisse review ke liye mark honge.</p>
              </div>
            </div>
            <div className="space-y-3 border-t border-line pt-4">
              <Toggle checked={s.preserve_sfx} onChange={(v) => setS({ ...s, preserve_sfx: v })} label="SFX (sound effect) original rakho — preserve SFX" />
              <Toggle checked={!!s.translate_sfx} onChange={(v) => setS({ ...s, translate_sfx: v })} label="English SFX ka Hinglish karo (BOOM → DHADAM). Japanese SFX ko haath nahi lagega" />
              <Toggle checked={s.ocr_refine !== false} onChange={(v) => setS({ ...s, ocr_refine: v })} label="Pakka OCR box (RapidOCR) — bubble ki sahi jagah, panel suraksha" />
              <Toggle checked={s.auto_translate} onChange={(v) => setS({ ...s, auto_translate: v })} label="Upload ke baad auto translate shuru karo" />
              <Toggle checked={s.manual_review} onChange={(v) => setS({ ...s, manual_review: v })} label="Manual review — har page khud check karunga" />
            </div>
            <div className="space-y-4 border-t border-line pt-4">
              <div>
                <h2 className="font-bold">Speed aur Quality (nayi settings)</h2>
                <p className="text-xs text-slate-400 mt-1">Ye sab <b>best default par khud set hai</b> — tumhe kuch set karne ki zaroorat nahi, seedha kaam shuru karo. Ye settings tay karti hain ki Gemini ko page kaise bheja jaye; sirf tab badlo jab khaas wajah ho. Galti se badal jaye to neeche wala button best default wapas le aayega (key/model ko haath nahi lagega).</p>
                <button className="btn-ghost mt-2" onClick={() => { setS({ ...s, ...SETTINGS_DEFAULTS }); setOk('Speed settings best default par wapas aa gayi. Pakka karne ke liye neeche "Save Karo" dabao.') }}>
                  Speed Settings Best Default Par Wapas Karo
                </button>
              </div>
              <div className="grid sm:grid-cols-2 gap-4">
                <div>
                  <label className="label">Ek Call me Kitne Page: {(s.pages_per_call ?? 0) === 0 ? 'Auto (app khud chune)' : s.pages_per_call}</label>
                  <input type="range" min={0} max={6} step={1} value={s.pages_per_call ?? 0} className="w-full accent-violet-500"
                    onChange={(e) => setS({ ...s, pages_per_call: Number(e.target.value) })} />
                  <p className="text-xs text-slate-400 mt-1">0 = Auto, app khud sahi ginti chunta hai (salah: yahi rakho). Zyada page ek saath = tez, par galti ya limit (429) ka chance badhta hai. 1 = ek-ek page, sabse pakka par slow.</p>
                </div>
                <div>
                  <label className="label">Gemini ko Bheji Image ka Size</label>
                  <select className="input" value={s.gemini_image_px ?? 1280} onChange={(e) => setS({ ...s, gemini_image_px: Number(e.target.value) })}>
                    <option value={768}>768px — sabse tez, chhota text miss ho sakta hai</option>
                    <option value={1024}>1024px — tez, aam page ke liye theek</option>
                    <option value={1280}>1280px — default, roz ka best balance</option>
                    <option value={1600}>1600px — chhota text saaf, thoda slow</option>
                    <option value={2048}>2048px — sabse saaf, sabse slow/zyada data</option>
                  </select>
                  <p className="text-xs text-slate-400 mt-1">Page ki tasveer kitni badi karke Gemini ko bhejni hai. Badi = chhoti likhai saaf padhegi, par time aur data zyada lagega.</p>
                </div>
                <div>
                  <label className="label">JPEG Quality: {s.jpeg_quality ?? 80} (50–95)</label>
                  <input type="range" min={50} max={95} step={5} value={s.jpeg_quality ?? 80} className="w-full accent-violet-500"
                    onChange={(e) => setS({ ...s, jpeg_quality: Number(e.target.value) })} />
                  <p className="text-xs text-slate-400 mt-1">Bheji jaane wali tasveer kitni saaf ho. 80 default theek hai. Kam = tez par dhundhli, zyada = saaf par bhaari file.</p>
                </div>
              </div>
              <div className="space-y-3">
                <div>
                  <Toggle checked={s.rate_pacing !== false} onChange={(v) => setS({ ...s, rate_pacing: v })} label="Rate pacing — Gemini call ke beech thoda rukna" />
                  <p className="text-xs text-slate-400 mt-1 ml-14">On rakho to app call ke beech halka sa rukta hai, isse limit (429) wali rukawat kam aati hai. Off = bilkul tez, par limit jaldi lag sakti hai.</p>
                </div>
                <div>
                  <Toggle checked={s.use_bubble_detector !== false} onChange={(v) => setS({ ...s, use_bubble_detector: v })} label="Bubble detector — baat wale gole (bubble) ki jagah pakki pehchanna" />
                  <p className="text-xs text-slate-400 mt-1 ml-14">On rakho to Hinglish text bubble ke andar sahi jagah baithega. Off sirf tab karo jab ye kuch galat kar raha ho.</p>
                </div>
                <div>
                  <Toggle checked={s.use_inpaint_model !== false} onChange={(v) => setS({ ...s, use_inpaint_model: v })} label="Inpaint model — purana English text khaas model se saaf karna" />
                  <p className="text-xs text-slate-400 mt-1 ml-14">On karne par safai zyada saaf ho sakti hai, par model bhaari hai — laptop par slow chalega aur pehli baar download bhi ho sakta hai. Aam taur par off hi rakho.</p>
                </div>
              </div>
              <div className="rounded-xl border border-line bg-panel2 px-4 py-3 flex flex-wrap items-center gap-3">
                <div className="flex-1 min-w-52">
                  <p className="text-sm font-semibold">Cache saaf karo</p>
                  <p className="text-xs text-slate-400 mt-0.5">Cache matlab pehle se taiyaar rakha kaam, taaki wahi page dobara turant aa jaye. Saaf karne se project/page nahi mitenge, sirf dobara-use wala hissa mitega.</p>
                </div>
                <button className="btn-danger" disabled={clearing} onClick={() => void clearCache()}>{clearing ? 'Saaf ho raha hai…' : 'Cache Saaf Karo'}</button>
              </div>
            </div>
            <button className="btn-primary" disabled={saving} onClick={() => void save()}>{saving ? 'Save ho raha hai…' : 'Save Karo'}</button>
          </div>
        )}
      </div>
    </div>
  )
}
