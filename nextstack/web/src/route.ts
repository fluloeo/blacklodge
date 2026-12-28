import { useMemo, useSyncExternalStore } from 'react'

export type View = 'tasks' | 'library' | 'graph' | 'roadmap' | 'members' | 'notion' | 'mcp' | 'create'
export type PaperMode = '' | 'read' | 'doc' | 'edit'
export type Route = { view: View; paper: number | null; mode: PaperMode; page: string; part: string }

const listeners = new Set<() => void>()
const address = () => location.search + location.hash

function subscribe(listener: () => void) {
  listeners.add(listener)
  addEventListener('popstate', listener)
  addEventListener('hashchange', listener)
  return () => {
    listeners.delete(listener)
    removeEventListener('popstate', listener)
    removeEventListener('hashchange', listener)
  }
}

/** The addresses of the first version stay valid: #library/12 opens an article, #library/12/read its PDF. */
export function parseRoute(hash: string): Route {
  const [section, id = '', mode = ''] = hash.replace(/^#/, '').split('/')
  const route: Route = { view: 'tasks', paper: null, mode: '', page: '', part: '' }
  if (section === 'library') {
    route.view = 'library'
    if (/^[1-9]\d{0,15}$/.test(id)) {
      route.paper = Number(id)
      if (mode === 'read' || mode === 'doc' || mode === 'edit') route.mode = mode
    }
  } else if (section === 'graph') {
    // #graph/12 is the map with the paper 12 chosen, #graph/12/15 compares it with the paper 15
    route.view = 'graph'
    if (/^[1-9]\d{0,15}$/.test(id)) {
      route.paper = Number(id)
      if (/^[1-9]\d{0,15}$/.test(mode)) route.part = mode
    }
  } else if (section === 'notion') {
    route.view = 'notion'
    if (/^[0-9a-f-]{32,36}$/i.test(id)) {
      route.page = id
      if (/^[\w-]{1,40}$/.test(mode)) route.part = mode
    }
  } else if (section === 'roadmap' || section === 'members' || section === 'mcp' || section === 'create') {
    route.view = section
  }
  return route
}

export function routeHash({ view, paper, mode, page, part }: Partial<Route> & { view: View }) {
  if (view === 'tasks') return ''
  if (view === 'library' && paper) return '#library/' + paper + (mode ? '/' + mode : '')
  if (view === 'graph' && paper) return '#graph/' + paper + (part ? '/' + part : '')
  return '#' + view + (view === 'notion' && page ? '/' + page + (part ? '/' + part : '') : '')
}

export function useRoute() {
  const current = useSyncExternalStore(subscribe, address)
  return useMemo(
    () => ({
      ...parseRoute(location.hash),
      team: new URLSearchParams(location.search).get('team') ?? '',
    }),
    [current],
  )
}

export function hrefFor(route: Partial<Route> & { view: View }, team?: string) {
  const query = new URLSearchParams(location.search)
  if (team) query.set('team', team)
  const search = query.size ? '?' + query : ''
  return location.pathname + search + routeHash(route)
}

export function navigate(route: Partial<Route> & { view: View }, options: { team?: string; replace?: boolean } = {}) {
  const target = hrefFor(route, options.team)
  if (target === location.pathname + address()) return
  const sameView = parseRoute(location.hash).view === route.view
  if (options.replace) history.replaceState(history.state, '', target)
  else history.pushState({ inside: true }, '', target)
  if (!sameView) scrollTo(0, 0)
  for (const listener of listeners) listener()
}

/** Close an article: go back to where it was opened from, or to the list when it was opened by a link. */
export function leavePaper() {
  if (history.state?.inside) history.back()
  else navigate({ view: 'library' }, { replace: true })
}
