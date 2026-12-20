export type Style = 'Natural' | 'Simple' | 'Casual' | 'Anime'

export interface Settings {
  style: Style
  font_family: string
  font_size_pct: number
  text_color: string
  alignment: string
  dpi: number
  confidence_threshold: number
  preserve_sfx: boolean
  translate_sfx: boolean
  ocr_refine: boolean
  auto_translate: boolean
  manual_review: boolean
  // Nayi speed/quality settings (backend contract — naam pakke hain).
  // Purana backend ye na bheje to undefined aayega, Preferences default lagata hai.
  pages_per_call?: number // 0 = auto (app khud chune)
  rate_pacing?: boolean // Gemini call ke beech thoda rukna (limit/429 kam)
  gemini_image_px?: number // Gemini ko bheji jaane wali image ki chaudaai (default 1280)
  jpeg_quality?: number // usi image ki JPEG quality (default 80)
  use_bubble_detector?: boolean // bubble ki jagah pakki pehchanna
  use_inpaint_model?: boolean // purana text model se saaf karna (bhaari ho sakta hai)
}

export const SETTINGS_DEFAULTS = {
  pages_per_call: 0,
  rate_pacing: true,
  gemini_image_px: 1280,
  jpeg_quality: 80,
  use_bubble_detector: true,
  use_inpaint_model: false,
} as const

/** Backend se aayi settings me nayi fields na hon to default bhar do. */
export function withSettingsDefaults(s: Settings): Settings {
  return {
    ...s,
    pages_per_call: s.pages_per_call ?? SETTINGS_DEFAULTS.pages_per_call,
    rate_pacing: s.rate_pacing ?? SETTINGS_DEFAULTS.rate_pacing,
    gemini_image_px: s.gemini_image_px ?? SETTINGS_DEFAULTS.gemini_image_px,
    jpeg_quality: s.jpeg_quality ?? SETTINGS_DEFAULTS.jpeg_quality,
    use_bubble_detector: s.use_bubble_detector ?? SETTINGS_DEFAULTS.use_bubble_detector,
    use_inpaint_model: s.use_inpaint_model ?? SETTINGS_DEFAULTS.use_inpaint_model,
  }
}

export interface KeySlot {
  slot: number
  configured: boolean
  masked: string | null
  active: boolean
  model: string | null
}
export interface KeysResponse { slots: KeySlot[]; active_slot: number | null }
export interface ModelInfo { name: string; display_name: string; badge?: string; paid?: boolean; recommended?: boolean; rank?: number }
export type TestResult = { ok: true; models: ModelInfo[]; recommended?: string | null; auto_set_model?: string | null } | { ok: false; error: string }

export interface Region {
  id: string
  original_text: string
  translation: string
  region_type: string
  bbox: [number, number, number, number]
  bubble_bbox?: [number, number, number, number] | null
  polygon?: number[][] | null
  reading_order?: number
  confidence?: number
  preserve_original: boolean
  needs_review?: boolean
  font_size_pct?: number
  bold?: boolean
  italic?: boolean
  alignment?: string
  overflow?: boolean
  ocr_text?: string
  ocr_confidence?: number | null
  bubble_shape?: string
  safe_clean?: boolean | null
}

export interface PageInfo {
  page: number
  status: string
  // Processing ke dauraan backend stage batata hai: 'ocr' | 'typeset' | null
  stage?: string | null
  regions: Region[]
  error: string | null
  width: number | null
  height: number | null
  // Backend bataye to page cache se aaya hai (dobara Gemini call nahi hui).
  cached?: boolean
  from_cache?: boolean
  cache_hit?: boolean
}

export const pageFromCache = (p: PageInfo): boolean => !!(p.cached || p.from_cache || p.cache_hit)

export interface Project {
  id: string
  name: string
  total_pages: number
  status: string
  pages?: PageInfo[]
  created_at?: string
  // Aakhri baar backend ne project kab save kiya — atka job pakadne ke liye.
  updated_at?: string | null
  error?: string | null
  done_pages?: number
  pending_pages?: number
  failed_pages?: number
  progress?: { done: number; total: number; percent: number }
}

export interface Stats {
  total_projects: number
  total_pages: number
  translated_pages: number
  pending_pages: number
  failed_pages: number
  completed_projects: number
}

const BACKEND_DOWN = 'Backend band hai ya jawab nahi de raha. Pehle backend chalu karo (port 8000), fir dobara try karo.'

async function parseError(res: Response): Promise<string> {
  // 502/503 matlab backend so raha tha / jaag raha hai — number wala
  // "Server error (502)" user ko kabhi mat dikhao.
  if (res.status === 502 || res.status === 503) {
    return 'Backend jaag raha hai, thoda ruko… fir dobara try karo.'
  }
  try {
    const data = await res.json()
    if (typeof data?.detail === 'string') return data.detail
    if (Array.isArray(data?.detail)) return data.detail.map((d: { msg?: string }) => d.msg || JSON.stringify(d)).join('; ')
    if (typeof data?.error === 'string') return data.error
    if (typeof data?.message === 'string') return data.message
    return `Server error (${res.status})`
  } catch {
    return `Server error (${res.status})`
  }
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))

async function request<T>(path: string, init?: RequestInit, opts?: { retry?: boolean }): Promise<T> {
  const method = (init?.method || 'GET').toUpperCase()
  // GET dobara try kar sakte hain: backend jaagte waqt 502 aaye to
  // ~1 minute tak khud try karo, user ko error mat dikhao.
  // retry:true wale POST bhi aise hi hain (process/resume/cancel dobara
  // bhejne se nuksaan nahi — chal raha ho to backend wahi haal lauta deta hai),
  // isliye server restart ke baad Resume dabane par jaagte backend ka
  // intezaar khud ho jata hai, user ko baar-baar dabana nahi padta.
  const attempts = method === 'GET' || opts?.retry ? 12 : 1
  let res: Response | null = null
  for (let attempt = 0; attempt < attempts; attempt++) {
    if (attempt > 0) await sleep(4000)
    try {
      res = await fetch(path, init)
    } catch {
      res = null
      continue
    }
    if ((res.status === 502 || res.status === 503) && attempt < attempts - 1) continue
    break
  }
  if (!res) throw new Error('Backend jaag raha hai, thoda ruko… fir dobara try karo.')
  if (!res.ok) throw new Error(await parseError(res))
  if (res.status === 204) return undefined as T
  const text = await res.text()
  if (!text) return undefined as T
  try { return JSON.parse(text) as T } catch { throw new Error(BACKEND_DOWN) }
}

const jsonInit = (method: string, body?: unknown): RequestInit => ({
  method,
  headers: { 'Content-Type': 'application/json' },
  body: body === undefined ? undefined : JSON.stringify(body),
})

export const api = {
  health: () => request<{ ok: boolean }>('/api/health'),
  getSettings: () => request<Settings>('/api/settings'),
  putSettings: (s: Settings) => request<Settings>('/api/settings', jsonInit('PUT', s)),

  getKeys: () => request<KeysResponse>('/api/keys'),
  putKey: (slot: number, api_key: string) => request<unknown>(`/api/keys/${slot}`, jsonInit('PUT', { api_key })),
  deleteKey: (slot: number) => request<unknown>(`/api/keys/${slot}`, { method: 'DELETE' }),
  activateKey: (slot: number) => request<unknown>(`/api/keys/${slot}/activate`, { method: 'POST' }),
  putModel: (slot: number, model: string) => request<unknown>(`/api/keys/${slot}/model`, jsonInit('PUT', { model })),
  testKey: (slot: number) => request<TestResult>(`/api/keys/${slot}/test`, { method: 'POST' }),

  uploadProject: (file: File, onProgress?: (pct: number) => void) => {
    const fd = new FormData()
    fd.append('file', file)
    if (!onProgress) return request<Project>('/api/projects', { method: 'POST', body: fd })
    // XHR sirf upload % dikhane ke liye
    return new Promise<Project>((resolve, reject) => {
      const xhr = new XMLHttpRequest()
      xhr.open('POST', '/api/projects')
      xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(Math.round(100 * e.loaded / e.total)) }
      xhr.onload = () => {
        try {
          const data = JSON.parse(xhr.responseText)
          if (xhr.status >= 200 && xhr.status < 300) resolve(data as Project)
          else reject(new Error(typeof data?.detail === 'string' ? data.detail : `Server error (${xhr.status})`))
        } catch { reject(new Error(BACKEND_DOWN)) }
      }
      xhr.onerror = () => reject(new Error(BACKEND_DOWN))
      xhr.send(fd)
    })
  },
  listProjects: async (): Promise<Project[]> => {
    const data = await request<Project[] | { projects: Project[] }>('/api/projects')
    return Array.isArray(data) ? data : data.projects ?? []
  },
  getProject: (id: string) => request<Project>(`/api/projects/${encodeURIComponent(id)}`),
  deleteProject: (id: string) => request<unknown>(`/api/projects/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  processProject: (id: string, pages: number[] | null) =>
    request<unknown>(`/api/projects/${encodeURIComponent(id)}/process`, jsonInit('POST', { pages }), { retry: true }),
  cancelProject: (id: string) => request<unknown>(`/api/projects/${encodeURIComponent(id)}/cancel`, { method: 'POST' }, { retry: true }),
  reprocessPage: (id: string, page: number) =>
    request<unknown>(`/api/projects/${encodeURIComponent(id)}/pages/${page}/reprocess`, { method: 'POST' }),
  putRegions: (id: string, page: number, regions: Region[]) =>
    request<PageInfo>(`/api/projects/${encodeURIComponent(id)}/pages/${page}/regions`, jsonInit('PUT', { regions })),
  retranslateRegion: (id: string, page: number, regionId: string) =>
    request<unknown>(`/api/projects/${encodeURIComponent(id)}/pages/${page}/regions/${encodeURIComponent(regionId)}/retranslate`, { method: 'POST' }),

  getStats: () => request<Stats>('/api/stats'),

  // Cache saaf karo (backend me na ho to saaf error aayega, Preferences dikhayega).
  clearCache: () => request<{ ok?: boolean; cleared?: number; message?: string }>('/api/cache/clear', { method: 'POST' }),

  // Glossary: naam/shabd ki pakki list, taaki har page par ek jaisa Hinglish aaye.
  getGlossary: (id: string) => request<unknown>(`/api/projects/${encodeURIComponent(id)}/glossary`),
  putGlossary: (id: string, glossary: string) =>
    request<unknown>(`/api/projects/${encodeURIComponent(id)}/glossary`, jsonInit('PUT', { glossary })),

  imageUrl: (id: string, page: number, kind: 'original' | 'translated' | 'cleaned' | 'thumb', bust?: number) =>
    `/api/projects/${encodeURIComponent(id)}/pages/${page}/image/${kind}${bust ? `?t=${bust}` : ''}`,
  exportPdfUrl: (id: string) => `/api/projects/${encodeURIComponent(id)}/export/pdf`,
  exportZipUrl: (id: string) => `/api/projects/${encodeURIComponent(id)}/export/zip`,
  exportPngUrl: (id: string, page: number) => `/api/projects/${encodeURIComponent(id)}/export/png/${page}`,
  exportCompareUrl: (id: string, page: number) => `/api/projects/${encodeURIComponent(id)}/export/compare/${page}`,
}

/** Glossary backend se jis roop me bhi aaye, "English = Hinglish" line wala text bana do. */
export function glossaryToText(data: unknown): string {
  if (typeof data === 'string') return data
  if (!data || typeof data !== 'object') return ''
  const d = data as Record<string, unknown>
  if (typeof d.glossary === 'string') return d.glossary
  if (typeof d.text === 'string') return d.text
  const entries = Array.isArray(d.entries) ? d.entries : Array.isArray(data) ? (data as unknown[]) : null
  if (entries) {
    return entries.map((e) => {
      if (typeof e === 'string') return e
      if (e && typeof e === 'object') {
        const o = e as Record<string, unknown>
        const from = o.source ?? o.original ?? o.english ?? o.from ?? o.key ?? ''
        const to = o.target ?? o.translation ?? o.hinglish ?? o.to ?? o.value ?? ''
        return from || to ? `${String(from)} = ${String(to)}` : ''
      }
      return ''
    }).filter(Boolean).join('\n')
  }
  // Seedha map ho to: { "Kaido": "Kaido" }
  const pairs = Object.entries(d).filter(([, v]) => typeof v === 'string')
  if (pairs.length) return pairs.map(([k, v]) => `${k} = ${v as string}`).join('\n')
  return ''
}

export function errMsg(e: unknown): string {
  return e instanceof Error ? e.message : 'Kuch galat ho gaya. Dobara try karo.'
}
