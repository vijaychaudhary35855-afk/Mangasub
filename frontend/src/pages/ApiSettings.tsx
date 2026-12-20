import { useEffect, useState } from 'react'
import { api, errMsg, type KeySlot, type ModelInfo } from '../services/api'
import { ErrorBox, Loading, OkBox, PageTitle } from '../components/ui'

export default function ApiSettings() {
  const [slots, setSlots] = useState<KeySlot[]>([])
  const [activeSlot, setActiveSlot] = useState<number | null>(null)
  const [inputs, setInputs] = useState<Record<number, string>>({})
  const [models, setModels] = useState<Record<number, ModelInfo[]>>({})
  const [busy, setBusy] = useState<string>('')
  const [error, setError] = useState('')
  const [ok, setOk] = useState('')
  const [loading, setLoading] = useState(true)

  async function load() {
    try {
      const data = await api.getKeys()
      const bySlot = new Map(data.slots.map((s) => [s.slot, s]))
      setSlots([1, 2, 3, 4, 5].map((n) => bySlot.get(n) ?? { slot: n, configured: false, masked: null, active: false, model: null }))
      setActiveSlot(data.active_slot)
      setError('')
    } catch (e) { setError(errMsg(e)) }
    finally { setLoading(false) }
  }
  useEffect(() => { void load() }, [])

  async function run(key: string, fn: () => Promise<void>) {
    setBusy(key); setError(''); setOk('')
    try { await fn() } catch (e) { setError(errMsg(e)) } finally { setBusy('') }
  }

  return (
    <div>
      <PageTitle title="API Settings" sub="Apni Gemini API keys yahan lagao — 5 slots hain" />
      <div className="space-y-4">
        <ErrorBox message={error} /><OkBox message={ok} />
        <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-sm text-amber-100 space-y-1">
          <p><b>Limit (429) aane par app khud dusri key par shift nahi karega.</b> Job wahi ruk jayega. Tum khud yahan dusri key ko "Active Karo", fir process dobara/resume karna. Ye Google ke niyam ke liye hai — limit se bachne ke liye key ghumana allowed nahi hai.</p>
          <p>Key save hone ke baad <b>kabhi wapas nahi dikhegi</b> — sirf masked (chhupa hua) roop dikhega. Key kisi ke saath share mat karo.</p>
        </div>

        {loading ? <Loading /> : (
          <div className="grid lg:grid-cols-2 gap-4">
            {slots.map((s) => {
              const isActive = s.active || s.slot === activeSlot
              return (
                <div key={s.slot} className={`card p-5 space-y-3 ${isActive ? '!border-violet-400' : ''}`}>
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="font-bold">Key Slot {s.slot}</h2>
                    {isActive && <span className="rounded-full border border-violet-400 bg-violet-500/20 px-2 py-0.5 text-[11px] font-bold text-violet-200">ACTIVE</span>}
                    <span className="text-sm text-slate-400 ml-auto">{s.configured ? `Lagi hui hai: ${s.masked || '••••'}` : 'Key nahi lagi'}</span>
                  </div>
                  <p className="text-sm">Chuna Hua Model: <b>{s.model || 'Abhi model nahi chuna'}</b></p>

                  <div>
                    <label className="label">{s.configured ? 'Nayi Key (Replace)' : 'API Key'}</label>
                    <input type="password" autoComplete="off" className="input" placeholder="Apni API key yahan paste karo"
                      value={inputs[s.slot] ?? ''} onChange={(e) => setInputs({ ...inputs, [s.slot]: e.target.value })} />
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <button className="btn-primary" disabled={!!busy || !(inputs[s.slot] ?? '').trim()}
                      onClick={() => void run(`save${s.slot}`, async () => {
                        await api.putKey(s.slot, (inputs[s.slot] ?? '').trim())
                        setInputs({ ...inputs, [s.slot]: '' })
                        setOk(`Slot ${s.slot} ki key save ho gayi. Ab "Test Karo" se models lao.`)
                        await load()
                      })}>{s.configured ? 'Replace Karo' : 'Save Karo'}</button>
                    <button className="btn-ghost" disabled={!!busy || !s.configured || isActive}
                      onClick={() => void run(`act${s.slot}`, async () => { await api.activateKey(s.slot); setOk(`Slot ${s.slot} active ho gaya.`); await load() })}>
                      Active Karo</button>
                    <button className="btn-ghost" disabled={!!busy || !s.configured}
                      onClick={() => void run(`test${s.slot}`, async () => {
                        const r = await api.testKey(s.slot)
                        if (r.ok) { setModels({ ...models, [s.slot]: r.models }); setOk(`Slot ${s.slot} test pass — ${r.models.length} models mile. Neeche se model chuno.`) }
                        else setError(`Slot ${s.slot} test fail: ${r.error}`)
                      })}>
                      {busy === `test${s.slot}` ? 'Test ho raha hai…' : 'Test Karo — Models Lao'}</button>
                    {s.configured && (
                      <button className="btn-danger" disabled={!!busy}
                        onClick={() => { if (window.confirm(`Slot ${s.slot} ki key delete kar dein?`)) void run(`del${s.slot}`, async () => { await api.deleteKey(s.slot); setOk(`Slot ${s.slot} ki key delete ho gayi.`); await load() }) }}>
                        Delete</button>
                    )}
                  </div>

                  {(models[s.slot]?.length ?? 0) > 0 && (
                    <div>
                      <label className="label">Model Chuno ({models[s.slot].length} models)</label>
                      <select className="input" value={s.model ?? ''} disabled={!!busy}
                        onChange={(e) => { const m = e.target.value; if (m) void run(`model${s.slot}`, async () => { await api.putModel(s.slot, m); setOk(`Slot ${s.slot} ka model set ho gaya: ${m}`); await load() }) }}>
                        <option value="">— Model chuno —</option>
                        {models[s.slot].map((m) => <option key={m.name} value={m.name}>{m.display_name} ({m.name})</option>)}
                      </select>
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        )}
      </div>
    </div>
  )
}
