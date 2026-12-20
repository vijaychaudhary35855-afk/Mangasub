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
  auto_translate: boolean
  manual_review: boolean
}

export interface KeySlot {
  slot: number
  configured: boolean
  masked: string | null
  active: boolean
  model: string | null
}
export interface KeysResponse { slots: KeySlot[]; active_slot: number | null }
export interface ModelInfo { name: string; display_name: string }
export type TestResult = { ok: true; models: ModelInfo[] } | { ok: false; error: string }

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
}

export interface PageInfo {
  page: number
  status: string
  regions: Region[]
  error: string | null
  width: number | null
  height: number | null
}

export interface Project {
  id: string
  name: string
  total_pages: number
  status: string
  pages?: PageInfo[]
  created_at?: string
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

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response
  try {
    res = await fetch(path, init)
  } catch {
    throw new Error(BACKEND_DOWN)
  }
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

  uploadProject: (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return request<Project>('/api/projects', { method: 'POST', body: fd })
  },
  listProjects: async (): Promise<Project[]> => {
    const data = await request<Project[] | { projects: Project[] }>('/api/projects')
    return Array.isArray(data) ? data : data.projects ?? []
  },
  getProject: (id: string) => request<Project>(`/api/projects/${encodeURIComponent(id)}`),
  deleteProject: (id: string) => request<unknown>(`/api/projects/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  processProject: (id: string, pages: number[] | null) =>
    request<unknown>(`/api/projects/${encodeURIComponent(id)}/process`, jsonInit('POST', { pages })),
  cancelProject: (id: string) => request<unknown>(`/api/projects/${encodeURIComponent(id)}/cancel`, { method: 'POST' }),
  reprocessPage: (id: string, page: number) =>
    request<unknown>(`/api/projects/${encodeURIComponent(id)}/pages/${page}/reprocess`, { method: 'POST' }),
  putRegions: (id: string, page: number, regions: Region[]) =>
    request<PageInfo>(`/api/projects/${encodeURIComponent(id)}/pages/${page}/regions`, jsonInit('PUT', { regions })),
  retranslateRegion: (id: string, page: number, regionId: string) =>
    request<unknown>(`/api/projects/${encodeURIComponent(id)}/pages/${page}/regions/${encodeURIComponent(regionId)}/retranslate`, { method: 'POST' }),

  getStats: () => request<Stats>('/api/stats'),

  imageUrl: (id: string, page: number, kind: 'original' | 'translated' | 'cleaned', bust?: number) =>
    `/api/projects/${encodeURIComponent(id)}/pages/${page}/image/${kind}${bust ? `?t=${bust}` : ''}`,
  exportPdfUrl: (id: string) => `/api/projects/${encodeURIComponent(id)}/export/pdf`,
  exportZipUrl: (id: string) => `/api/projects/${encodeURIComponent(id)}/export/zip`,
  exportPngUrl: (id: string, page: number) => `/api/projects/${encodeURIComponent(id)}/export/png/${page}`,
  exportCompareUrl: (id: string, page: number) => `/api/projects/${encodeURIComponent(id)}/export/compare/${page}`,
}

export function errMsg(e: unknown): string {
  return e instanceof Error ? e.message : 'Kuch galat ho gaya. Dobara try karo.'
}
