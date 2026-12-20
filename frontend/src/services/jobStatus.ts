import type { Project } from './api'

/** Itni der progress na badhe / update na aaye to kaam atka maano. */
export const STUCK_AFTER_MS = 3 * 60 * 1000

const norm = (s?: string | null) => (s || '').toLowerCase()

export const isBusyStatus = (s?: string | null) =>
  ['working', 'processing', 'running', 'queued'].includes(norm(s))
export const isDoneStatus = (s?: string | null) =>
  ['done', 'completed', 'translated'].includes(norm(s))
export const isPausedStatus = (s?: string | null) => norm(s) === 'paused'
export const isFailedStatus = (s?: string | null) => ['failed', 'error'].includes(norm(s))
export const isCancelledStatus = (s?: string | null) =>
  ['cancelled', 'canceled'].includes(norm(s))

/** Project chal raha hai ya nahi (status ya koi page busy). */
export function projectBusy(p: Project | null | undefined): boolean {
  if (!p) return false
  return isBusyStatus(p.status) || (p.pages ?? []).some((pg) => isBusyStatus(pg.status))
}

/** Taiyaar page ki ginti — backend progress de to wahi, warna pages gin lo. */
export function doneCount(p: Project): number {
  if (typeof p.progress?.done === 'number') return p.progress.done
  if (typeof p.done_pages === 'number') return p.done_pages
  return (p.pages ?? []).filter((pg) => isDoneStatus(pg.status)).length
}

/**
 * Backend ke updated_at se aakhri update kitni der pehle hua (ms).
 * updated_at na ho / galat ho to null. Server ghadi aage ho to 0.
 */
export function updatedAgeMs(p: Project, now: number): number | null {
  if (!p.updated_at) return null
  const t = Date.parse(p.updated_at)
  if (Number.isNaN(t)) return null
  return Math.max(0, now - t)
}

/**
 * Atka hua job: status processing hai lekin updated_at 3 minute se purana
 * hai (server restart par aisa hota hai — kaam mar gaya, status wahi reh gaya).
 * localNoProgressSince: frontend ne khud dekha ki itni der se progress/stage
 * nahi badla (updated_at taaza aata rahe tab bhi ye pakad lega).
 */
export function isStuckProject(
  p: Project | null | undefined,
  now: number,
  localNoProgressSince?: number | null,
): boolean {
  if (!p || !projectBusy(p)) return false
  // Paused/failed/cancelled/completed ka apna banner/button hai — koi page
  // 'processing' atka reh gaya ho tab bhi use "atka job" mat kaho.
  if (isPausedStatus(p.status) || isFailedStatus(p.status) ||
      isCancelledStatus(p.status) || isDoneStatus(p.status)) return false
  const age = updatedAgeMs(p, now)
  if (age !== null && age > STUCK_AFTER_MS) return true
  if (localNoProgressSince != null && now - localNoProgressSince > STUCK_AFTER_MS) return true
  return false
}

/** "12 second pehle" / "4 minute pehle" / "1 ghante 5 minute pehle" */
export function agoText(ageMs: number): string {
  const sec = Math.floor(ageMs / 1000)
  if (sec < 5) return 'abhi-abhi'
  if (sec < 60) return `${sec} second pehle`
  const min = Math.floor(sec / 60)
  if (min < 60) return `${min} minute pehle`
  const hr = Math.floor(min / 60)
  const rest = min % 60
  return rest ? `${hr} ghante ${rest} minute pehle` : `${hr} ghante pehle`
}

/** Page stage ka saaf Hindi naam. Backend stage na de to khaali string. */
export function stageLabel(stage?: string | null): string {
  switch (norm(stage)) {
    case 'ocr': return 'OCR + Hinglish chal raha hai'
    case 'typeset': return 'Text lag raha hai'
    case 'clean': case 'cleaning': return 'Purana text saaf ho raha hai'
    case 'render': case 'rendering': return 'Page taiyaar ho raha hai'
    case '': return ''
    default: return `${stage} chal raha hai`
  }
}
