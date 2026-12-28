import { useEffect, useState } from 'react'
import { send } from './server'

export type Duplicate = { id: number; title: string; reason: string }

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public duplicate?: Duplicate,
    /** After a conflict: the text that is saved now. */ public current?: string,
  ) {
    super(message)
  }
}

export function errorText(error: unknown, fallback = 'Something went wrong') {
  return error instanceof Error && error.message ? error.message : fallback
}

/** Whose page this is. The server refuses a request when somebody else has signed in meanwhile. */
let account = ''
/** The last answers. A tab shows them at once and asks for new ones meanwhile. They live only in this page and only for this account. */
const kept = new Map<string, { answer: unknown; asked: number }>()
const asking = new Map<string, number>()
let questions = 0
export const lastSeen = <T>(path: string) => kept.get(path)?.answer as T | undefined
export const forget = (path: string) => {
  kept.delete(path)
}
/** The page has changed it itself and will show it so the next time. */
export function keep(path: string, answer: unknown) {
  if (kept.has(path)) kept.set(path, { answer, asked: questions })
}
export async function apiKept<T>(path: string, options?: RequestInit) {
  const asked = ++questions,
    whose = account
  asking.set(path, asked)
  const answer = await api<T>(path, options)
  if (whose === account && asked > (kept.get(path)?.asked ?? 0)) kept.set(path, { answer, asked })
  return answer
}
/** Quietly, one after another: when somebody comes to these tabs, they are full already. */
export async function readAhead(paths: string[], stopped: () => boolean) {
  for (const path of paths) {
    if (stopped()) return
    if (!kept.has(path)) await apiKept(path, { priority: 'low' }).catch(() => {})
  }
}
/** After a change the other tabs are read again, except for what this page has asked for by itself. */
function changedOn(path: string) {
  const [, team, rest] = /^(workspaces\/[^/]+)\/(.*)$/.exec(path) ?? []
  if (!team || rest === 'enter') return
  const touched = rest.startsWith('library')
    ? ['/library']
    : rest.startsWith('notion/') && !rest.startsWith('notion/lines')
      ? []
      : ['/tasks', '/meetings', '/roadmap', ...(rest.includes('/papers') ? ['/library'] : [])]
  const now = questions
  window.setTimeout(() => {
    for (const item of touched)
      if (kept.has(team + item) && (asking.get(team + item) ?? 0) <= now)
        void apiKept(team + item, { priority: 'low' }).catch(() => {})
  }, 500)
}

export function setAccount(id: string) {
  // The same encoding as in Python: quote(id, safe='').
  const next = encodeURIComponent(id).replace(/[!'()*]/g, sign => '%' + sign.charCodeAt(0).toString(16).toUpperCase())
  if (next !== account) kept.clear()
  account = next
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await send(
    path,
    account ? { ...options, headers: { ...options.headers, 'X-Blacklodge-Account': account } } : options,
  )
  if (!response.ok) {
    const body = await response.json().catch(() => ({}))
    const detail = body.detail
    throw new ApiError(
      response.status,
      typeof detail === 'string' ? detail : (detail?.message ?? 'Request failed'),
      detail?.duplicate,
      detail?.current,
    )
  }
  return response.status === 204 ? (undefined as T) : response.json()
}

/** A text that was cut to its length may end with a half of an emoji, and no server can save that. */
const whole = (_: string, value: unknown) =>
  typeof value === 'string'
    ? value.replace(/[\uD800-\uDBFF][\uDC00-\uDFFF]|[\uD800-\uDFFF]/g, sign => (sign.length === 2 ? sign : ''))
    : value

export async function write<T>(path: string, body: object = {}, method = 'POST', leaving = false) {
  const answer = await api<T>(path, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body, whole),
    keepalive: leaving,
  })
  changedOn(path)
  return answer
}

/** For the first moments after the answer has come, when there was nothing to show before: the parts appear softly, one after another. */
export function useArrival(ready: boolean) {
  const [waited, setWaited] = useState(!ready)
  useEffect(() => {
    if (!ready || !waited) return
    const timer = window.setTimeout(() => setWaited(false), 1200)
    return () => window.clearTimeout(timer)
  }, [ready, waited])
  return ready && waited ? ' arrives' : ''
}
