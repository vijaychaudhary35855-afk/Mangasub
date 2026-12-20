import { useEffect, useState } from 'react'
import { api, errMsg, type Settings, type Style } from '../services/api'
import { ErrorBox, Loading, OkBox, PageTitle, Toggle } from '../components/ui'

export default function Preferences() {
  const [s, setS] = useState<Settings | null>(null)
  const [error, setError] = useState('')
  const [ok, setOk] = useState('')
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    api.getSettings().then(setS).catch((e) => setError(errMsg(e)))
  }, [])

  async function save() {
    if (!s) return
    setSaving(true); setError(''); setOk('')
    try { setS(await api.putSettings(s)); setOk('Preferences save ho gayi.') }
    catch (e) { setError(errMsg(e)) }
    finally { setSaving(false) }
  }

  return (
    <div>
      <PageTitle title="Preferences" sub="Translation aur text ki settings" />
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
            <button className="btn-primary" disabled={saving} onClick={() => void save()}>{saving ? 'Save ho raha hai…' : 'Save Karo'}</button>
          </div>
        )}
      </div>
    </div>
  )
}
