import {
  type CSSProperties,
  type KeyboardEvent,
  type ReactNode,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react'
import { ApiError, apiKept, errorText, lastSeen, useArrival, write } from './api'
import { MathText } from './autosave'
import { GlassPane, SearchField } from './glassTabs'
import { curve, useSpread } from './graphSpread'
import { useRefresh } from './home'
import { useResource } from './library'
import { useLibrarySearch } from './librarySearch'
import { shortTitle } from './paperCover'
import { layout } from './paperLayout.mjs'
import type { PaperSummary, Section } from './papers'
import { navigate } from './route'
import { fileUrl } from './server'
import { toast } from './toast'

type Node = {
  id: number
  title: string
  group_id: number | null
  has_pdf: boolean
  indexed: boolean
  has_chunks: boolean
  reading: 'queued' | 'running' | 'failed' | null
  reading_error: string | null
}
type Passage = { section: string; page: number; excerpt: string }
type Edge = { source: number; target: number; similarity: number; left_chunk: Passage; right_chunk: Passage }
type Graph = { nodes: Node[]; edges: Edge[] }

/** Hues of sections: pale lights in the dark theme, deeper ink in the light one. */
// The colours of sections at night and by day. By day amber turns brown and lime turns muddy, so they move to sand and sage.
const hues = [
  [75, 70],
  [262, 262],
  [150, 158],
  [310, 308],
  [20, 16],
  [195, 215],
  [110, 130],
  [345, 345],
]
const keyOf = (edge: Edge) => edge.source + ':' + edge.target
const bendOf = (edge: Edge) => ((edge.source + edge.target) % 2 ? 1 : -1) * 0.075
const otherOf = (edge: Edge, id: number) => (edge.source === id ? edge.target : edge.source)

function cutName(title: string, most: number) {
  const short = shortTitle(title)
  if (short.length <= most) return short
  const cut = short.slice(0, most - 1),
    space = cut.lastIndexOf(' ')
  return (space > 7 ? cut.slice(0, space) : cut).replace(/[,;:]$/, '') + '…'
}
const FONT = '400 13px "Inter Tight"'
let ruler: CanvasRenderingContext2D | null | undefined
function widthOf(text: string) {
  ruler ??= document.createElement('canvas').getContext('2d')
  if (!ruler) return text.length * 6.2
  ruler.font = FONT + ', sans-serif'
  return ruler.measureText(text).width
}
const press = (action: () => void) => ({
  tabIndex: 0,
  role: 'button',
  onClick: action,
  onKeyDown: (event: KeyboardEvent) => {
    if (event.key !== 'Enter' && event.key !== ' ') return
    event.preventDefault()
    action()
  },
})

/** The map has its own tab. The chosen paper is in the address, so Back from an article returns to the same place. */
export function GraphView({
  path,
  selected,
  other,
  onExpired,
  canIndex,
}: {
  path: string
  selected: number | null
  other: number | null
  onExpired: () => void
  canIndex: boolean
}) {
  const base = path + '/library'
  const { data, error, load } = useResource<{ groups: Section[]; papers: PaperSummary[] }>(base, onExpired)
  const [search, setSearch] = useState('')
  useRefresh(load)
  const arrival = useArrival(data !== undefined)
  const found = useLibrarySearch(base, search, data?.papers ?? [], data?.groups ?? [], true)
  // The order of the papers has a part in their places, so the map keeps the order of the library.
  const shown = data?.papers.filter(paper => !found || found.papers.includes(paper)) ?? []
  return (
    <section className={'workspace-panel library' + arrival}>
      <div className="page-title">
        <h1 className="workspace-title tab-name">Graph</h1>
      </div>
      <p className="lede">
        Papers with close abstracts are linked. Select a paper to see its neighbours, or a line to compare the two.
      </p>
      {error ? (
        <p role="alert">
          {error}{' '}
          <button type="button" onClick={() => void load()}>
            Refresh
          </button>
        </p>
      ) : !data ? (
        <p role="status">Loading the graph…</p>
      ) : !data.papers.length ? (
        <p>
          The map appears when there are papers in the library.{' '}
          <button type="button" onClick={() => navigate({ view: 'library' })}>
            Open the library
          </button>
        </p>
      ) : (
        <PaperGraph
          finder={
            <SearchField
              key="finder"
              field="graph-field"
              className="graph-search"
              spellCheck={false}
              value={search}
              placeholder="Find papers"
              aria-label="Find papers on the map"
              onChange={event => setSearch(event.target.value)}
            />
          }
          path={base}
          papers={shown}
          sections={data.groups}
          focus={selected}
          other={other}
          openPaper={paper => navigate({ view: 'library', paper })}
          onExpired={onExpired}
          canIndex={canIndex}
        />
      )}
    </section>
  )
}

/** Folded at first. Who opened it and went to an article finds it open on the way back. */
let wasUnfolded = false

/** The library as a map. A paper shows its neighbours, a line shows the two abstracts. */
function PaperGraph({
  finder,
  path,
  papers,
  sections,
  focus,
  other,
  openPaper,
  onExpired,
  canIndex,
}: {
  finder: ReactNode
  path: string
  papers: PaperSummary[]
  sections: Section[]
  focus: number | null
  other: number | null
  openPaper: (id: number) => void
  onExpired: () => void
  canIndex: boolean
}) {
  const [graph, setGraph] = useState<Graph | null>(() => lastSeen<Graph>(path + '/graph') ?? null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [width, setWidth] = useState(0) // not measured yet: nothing is drawn, or the map would travel from one size to another
  const [settled, settle] = useState(false) // while the tab opens, papers stand in their places at once; later they glide
  const [room, setRoom] = useState(600)
  const [near, setNear] = useState('')
  const [over, setOver] = useState<number | null>(null)
  const [unfolded, setUnfolded] = useState(wasUnfolded) // the panel is one line over the map, on the phone under it
  const [whole, setWhole] = useState(false) // the map alone, on the whole screen
  const sky = useRef<HTMLDivElement>(null)

  const load = useCallback(async () => {
    try {
      setGraph(await apiKept<Graph>(path + '/graph'))
      setError('')
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) onExpired()
      else setError(errorText(failure, 'Could not load the graph'))
    }
  }, [path, onExpired])
  useEffect(() => {
    void load()
  }, [load])
  useRefresh(load)
  // Without the font the names have other widths, and the map would move when it comes. It waits for the font, but not for long,
  // and a name keeps the width with which it was placed.
  const [lettered, letter] = useState(() => document.fonts.check(FONT))
  useEffect(() => {
    const timer = window.setTimeout(() => letter(true), 1000)
    void document.fonts.load(FONT).then(
      () => letter(true),
      () => {},
    )
    return () => window.clearTimeout(timer)
  }, [])
  const widths = useRef(new Map<string, number>())
  const widthOnce = (name: string) => widths.current.get(name) ?? widths.current.set(name, widthOf(name)).get(name)!
  const ready = graph !== null
  useLayoutEffect(() => {
    if (!sky.current) return
    const element = sky.current
    const measure = () => {
      setWidth(Math.max(300, Math.round(element.clientWidth / 10) * 10))
      setRoom(
        Math.floor(
          parseFloat(getComputedStyle(element).maxHeight) -
            (element.querySelector<HTMLElement>('.legend')?.offsetHeight ?? 0),
        ),
      )
    }
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(element)
    addEventListener('resize', measure)
    return () => {
      observer.disconnect()
      removeEventListener('resize', measure)
    }
  }, [ready, whole, width > 0, lettered])
  const drawable = width > 0 && lettered
  useEffect(() => {
    if (!drawable) return
    const timer = window.setTimeout(() => settle(true), 800)
    return () => window.clearTimeout(timer)
  }, [drawable])

  const about = new Map(papers.map(paper => [paper.id, paper]))
  // Names and sections come from the library itself, so an edit of an article is seen here at once.
  const nodes = (graph?.nodes ?? []).flatMap(node => {
    const paper = about.get(node.id)
    return paper ? [{ ...node, title: paper.title, group_id: paper.group_id }] : []
  })
  const edges =
    graph?.edges.filter(
      edge => nodes.some(node => node.id === edge.source) && nodes.some(node => node.id === edge.target),
    ) ?? []
  // The map is drawn in the pixels of the page, so the names have the same size on every screen.
  // On a large screen it takes the space under the panel, unless the papers would be too close there. Then it scrolls.
  // On a phone it is almost two screens wide and goes under the finger in all directions, so the papers are not pressed together.
  const wide = width > 600,
    sheet = wide ? width : Math.round(width * 1.9),
    need = Math.round(nodes.length * (wide ? 20 * Math.min(1, 908 / width) : 24)),
    fits = Math.round(Math.min(room, width * 0.75))
  const height = wide && fits >= Math.max(320, need * 0.8) ? fits : Math.max(430, need)
  const nameOf = (title: string) => cutName(title, wide ? 32 : 28)
  // Every model has its own scale, so a line is strong or weak only next to the others.
  const scores = (graph?.edges ?? []).map(edge => edge.similarity),
    low = Math.min(...scores),
    high = Math.max(...scores)
  const strength = (edge: Edge) => (high > low ? (edge.similarity - low) / (high - low) : 1)
  // The places depend on everything that is drawn and on nothing else, so a refresh does not move the map.
  const labels = drawable ? nodes.map(node => widthOnce(nameOf(node.title))) : []
  const outline = nodes.map((node, index) => [node.id, node.group_id, labels[index]].join(':')).join()
  const drawn = edges.map(edge => keyOf(edge) + ':' + strength(edge)).join()
  // biome-ignore lint/correctness/useExhaustiveDependencies: outline and drawn say all that matters about the papers and the links
  const places = useMemo(
    () =>
      !drawable
        ? new Map<number, { x: number; y: number }>()
        : layout(
            {
              nodes: nodes.map((node, index) => ({ ...node, label: labels[index] })),
              edges: edges.map(edge => ({ ...edge, closeness: strength(edge) })),
            },
            { width: sheet, height },
          ),
    [outline, drawn, sheet, height, drawable],
  )
  const picture = useRef<SVGSVGElement>(null)
  const placeNow = useSpread(
    picture,
    places,
    edges.map(edge => ({ source: edge.source, target: edge.target, bend: bendOf(edge) })),
  )

  // The sheet ends where the papers end.
  const ys = [...places.values()].map(spot => spot.y),
    top = Math.max(0, Math.min(...ys) - 40),
    tall = Math.max(200, Math.min(height, Math.max(...ys) + 48) - top)
  // The map opens in its middle, or at the paper that the address names, and stays there until the person moves it.
  const [named] = useState(focus)
  const map = useRef<HTMLDivElement>(null)
  const opened = useRef(false),
    moved = useRef(false),
    put = useRef([0, 0])
  /** The window is filled in any case. The screen is asked for too, but a phone may refuse. */
  const wanted = useRef(false)
  const expand = (on: boolean) => {
    moved.current = false
    wanted.current = on
    setWhole(on)
    // The browser takes a moment. Whoever has gone back meanwhile must not be left in the full screen.
    if (on)
      document.documentElement.requestFullscreen?.().then(
        () => {
          if (!wanted.current) void document.exitFullscreen().catch(() => {})
        },
        () => {},
      )
    else if (document.fullscreenElement) void document.exitFullscreen().catch(() => {})
  }
  useEffect(() => {
    if (!whole) return
    const close = () => {
      moved.current = false
      setWhole(false)
    }
    const key = (event: globalThis.KeyboardEvent) => {
      if (event.key === 'Escape') close()
    }
    const left = () => {
      if (!document.fullscreenElement) close()
    }
    addEventListener('keydown', key)
    document.addEventListener('fullscreenchange', left)
    return () => {
      wanted.current = false
      removeEventListener('keydown', key)
      document.removeEventListener('fullscreenchange', left)
      if (document.fullscreenElement) void document.exitFullscreen().catch(() => {})
    }
  }, [whole])
  const start = named !== null && places.has(named) ? places.get(named)!.y - top : tall / 2
  const across = named !== null && places.has(named) ? places.get(named)!.x : sheet / 2
  /** Where the map goes on, its edge fades. */
  const fade = () => {
    const box = map.current
    if (!box) return
    if (Math.abs(box.scrollTop - put.current[0]) > 2 || Math.abs(box.scrollLeft - put.current[1]) > 2)
      moved.current = true
    box.style.setProperty('--up', Math.min(64, box.scrollTop) + 'px')
    box.style.setProperty(
      '--down',
      Math.min(64, Math.max(0, box.scrollHeight - box.clientHeight - box.scrollTop)) + 'px',
    )
    box.style.setProperty('--left', Math.min(40, box.scrollLeft) + 'px')
    box.style.setProperty(
      '--right',
      Math.min(40, Math.max(0, box.scrollWidth - box.clientWidth - box.scrollLeft)) + 'px',
    )
  }
  // biome-ignore lint/correctness/useExhaustiveDependencies: fade reads only refs
  useLayoutEffect(() => {
    const box = map.current
    if (!box) return
    // The tab opens at the map itself. The top of the page is above it. After the first picture the page belongs to the person.
    if (!opened.current) {
      scrollBy({ top: box.closest('.network')!.parentElement!.getBoundingClientRect().top - 12, behavior: 'instant' })
      requestAnimationFrame(() => {
        opened.current = true
      })
    }
    if (!moved.current) {
      // The middle of what is seen: a part of the map may be under the end of the screen, and on the phone under the panel.
      const top = box.getBoundingClientRect().top,
        panel = box.closest('.network')!.querySelector('aside')!.getBoundingClientRect().top
      const seen = Math.min(box.clientHeight, innerHeight - top, panel > top ? panel - top : Infinity)
      box.scrollTop = start - Math.max(seen, box.clientHeight / 3) / 2
      box.scrollLeft = across - box.clientWidth / 2
      put.current = [box.scrollTop, box.scrollLeft]
    }
    fade()
  }, [ready, width, tall, room, start, across, whole, drawable])
  // A paper chosen in the panel may be out of sight: the map goes to it. What is seen already stays where it is.
  const shown = useRef(focus)
  useEffect(() => {
    const box = map.current,
      spot = focus === null ? undefined : places.get(focus)
    if (shown.current === focus || !box || !spot) return
    shown.current = focus
    const x = spot.x - box.scrollLeft,
      y = spot.y - top - box.scrollTop
    if (x > 24 && x < box.clientWidth - 24 && y > 16 && y < box.clientHeight - 32) return
    box.scrollTo({
      left: spot.x - box.clientWidth / 2,
      top: spot.y - top - box.clientHeight / 2,
      behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth',
    })
  }, [focus, places, top])

  const related = (id: number) =>
    edges.filter(edge => edge.source === id || edge.target === id).sort((a, b) => b.similarity - a.similarity)
  const sizeOf = (node: Node) => 3.1 + Math.min(8, related(node.id).length) * 0.49
  const most = nodes.reduce<Node | undefined>(
    (best, node) => (!best || related(node.id).length > related(best.id).length ? node : best),
    undefined,
  )
  const current = nodes.find(node => node.id === focus) ?? most
  const edge =
    other === null
      ? undefined
      : edges.find(
          item => (item.source === focus && item.target === other) || (item.source === other && item.target === focus),
        )
  const isMarked = (node: Node) => (edge ? edge.source === node.id || edge.target === node.id : node === current)
  const order = [...sections.map(section => section.id as number | null), null]
  const colour = (group: number | null) => {
    const index = order.indexOf(group)
    const [night, day] = hues[Math.max(0, index) % hues.length]
    return { '--night': night, '--day': day, '--tint': group === null || index < 0 ? 0 : 1 } as CSSProperties
  }
  const sectionName = (group: number | null) => sections.find(section => section.id === group)?.name ?? 'No section'

  const choose = (paper: number, pair?: number) =>
    navigate({ view: 'graph', paper, part: pair ? String(pair) : '' }, { replace: true })
  const compare = (item: Edge) => {
    const from = current && current.id === item.target ? item.target : item.source
    choose(from, otherOf(item, from))
  }

  async function backfill() {
    setBusy(true)
    try {
      const { queued, active } = await write<{ queued: number; active: number }>(path + '/graph/index')
      toast(
        queued
          ? 'Reading the PDFs. New papers will appear on the map.'
          : active
            ? 'The PDFs are being read already.'
            : 'All PDFs have been read already.',
      )
      await load()
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) onExpired()
      else toast(errorText(failure, 'Could not start reading'))
    } finally {
      setBusy(false)
    }
  }

  if (!graph)
    return error ? (
      <p role="alert">
        {error}{' '}
        <button type="button" onClick={() => void load()}>
          Refresh
        </button>
      </p>
    ) : (
      <p role="status">Loading the graph…</p>
    )
  const line = (
    <div className="map-line">
      <button type="button" className="link" onClick={() => expand(!whole)}>
        {whole ? 'Exit full screen' : 'Full screen'}
      </button>
    </div>
  )
  // The same places as below, so the search field stays where it is while someone types in it.
  if (!current || !drawable)
    return (
      <section aria-label="Paper similarity graph">
        {line}
        {false}
        <div className="network">
          <aside aria-live="polite">{!current && <p className="sheet nothing">No papers match.</p>}</aside>
          {finder}
          <div className="sky" ref={sky} />
        </div>
      </section>
    )
  // A paper has its lines when the PDF was read and compared with the others.
  const failed = nodes.filter(node => node.reading === 'failed').length
  const waiting = nodes.filter(node => node.reading && node.reading !== 'failed').length
  const unread = nodes.filter(node => node.has_pdf && !node.indexed && !node.reading).length
  const pdfs = (count: number) => (count === 1 ? '1 PDF' : count + ' PDFs')
  const rest = [
    unread > 0 &&
      `${pdfs(unread)} ${unread === 1 ? 'has' : 'have'} not been read yet, so ${unread === 1 ? 'it has' : 'they have'} no lines.`,
    failed > 0 && `${pdfs(failed)} could not be read.`,
    waiting > 0 && `${pdfs(waiting)} ${waiting === 1 ? 'is' : 'are'} being read.`,
  ]
    .filter(Boolean)
    .join(' ')
  const reason = (node: Node) =>
    !node.has_pdf
      ? 'This paper has no PDF to compare.'
      : node.reading === 'failed'
        ? node.reading_error === 'pdf_extraction_failed'
          ? 'The PDF could not be read. The file may be damaged: replace it in the article.'
          : 'The PDF could not be read this time.'
        : node.reading
          ? 'The PDF is being read.'
          : node.has_chunks
            ? 'No close papers here.'
            : node.indexed
              ? 'The PDF has no text to compare.'
              : 'The PDF has not been read yet.'

  const passages =
    edge &&
    ([
      [edge.source, edge.left_chunk],
      [edge.target, edge.right_chunk],
    ] as const)
  const shape = (item: Edge) => curve(places.get(item.source)!, places.get(item.target)!, bendOf(item))
  /** In a dense place wide invisible borders of lines cover each other. The line that is really the closest answers. */
  function closest(event: { clientX: number; clientY: number; currentTarget: SVGGraphicsElement }) {
    const at = new DOMPoint(event.clientX, event.clientY).matrixTransform(event.currentTarget.getScreenCTM()!.inverse())
    let found = edges[0],
      least = Infinity
    for (const item of edges) {
      const { a, b, c } = curve(placeNow(item.source), placeNow(item.target), bendOf(item)) // where it is seen now
      for (let t = 0; t <= 1; t += 0.025) {
        const u = 1 - t,
          away = Math.hypot(
            u * u * a.x + 2 * u * t * c.x + t * t * b.x - at.x,
            u * u * a.y + 2 * u * t * c.y + t * t * b.y - at.y,
          )
        if (away < least) {
          least = away
          found = item
        }
      }
    }
    return found
  }
  const groupOf = (id: number) => nodes.find(node => node.id === id)!.group_id
  return (
    <section aria-label="Paper similarity graph" className={whole ? 'whole-map' : undefined}>
      {line}
      {rest && (
        <p className="network-rest">
          <span>{rest}</span>
          {canIndex && unread + failed > 0 && (
            <button type="button" disabled={busy} onClick={() => void backfill()}>
              {busy ? 'Starting…' : !unread ? 'Try again' : unread + failed === 1 ? 'Read it' : 'Read them'}
            </button>
          )}
        </p>
      )}
      <div className="network">
        <aside aria-live="polite" className={(edge ? 'pair' : '') + (unfolded ? ' unfolded' : '')}>
          <div className="sheet">
            <GlassPane />
            <button
              type="button"
              className="fold"
              aria-expanded={unfolded}
              onClick={() => {
                wasUnfolded = !unfolded
                setUnfolded(!unfolded)
              }}
            >
              {unfolded ? (
                <span>Hide</span>
              ) : (
                <>
                  {edge ? (
                    [edge.source, edge.target].map(id => <span key={id}>{shortTitle(about.get(id)!.title)}</span>)
                  ) : (
                    <span>
                      <MathText text={current.title} />
                    </span>
                  )}
                  <small>{edge ? edge.similarity.toFixed(2) : `${related(current.id).length || 'no'} related`}</small>
                </>
              )}
              <i aria-hidden="true">⌄</i>
            </button>
            <div className="panel-body">
              <div>
                {edge && passages ? (
                  <>
                    <div>
                      <small>Cosine similarity</small>
                      <b>{edge.similarity.toFixed(2)}</b>
                      <button type="button" onClick={() => choose(current.id)}>
                        ← Back
                      </button>
                    </div>
                    {passages.map(([id, chunk]) => (
                      <div key={id}>
                        <button type="button" className="listbtn" title="Open the paper" onClick={() => openPaper(id)}>
                          <span>{shortTitle(about.get(id)!.title)}</span>
                          <i aria-hidden="true">↗</i>
                        </button>
                        <blockquote>
                          <a
                            href={fileUrl(`${path}/${id}/pdf`) + '#page=' + chunk.page}
                            target="_blank"
                            rel="noreferrer"
                          >
                            {chunk.section} · p. {chunk.page}
                          </a>
                          <p>{chunk.excerpt}</p>
                        </blockquote>
                      </div>
                    ))}
                  </>
                ) : (
                  <>
                    <div>
                      <h3>
                        <MathText text={current.title} />
                      </h3>
                      <p>
                        <button type="button" onClick={() => openPaper(current.id)}>
                          Open paper ↗
                        </button>
                        <small>
                          {[sectionName(current.group_id), about.get(current.id)?.metadata.year]
                            .filter(Boolean)
                            .join(' · ')}
                        </small>
                      </p>
                    </div>
                    <div>
                      <small>Related papers · cosine similarity</small>
                      <div className="near">
                        {related(current.id).map(item => (
                          <button type="button" key={keyOf(item)} className="listbtn" onClick={() => compare(item)}>
                            <span>{shortTitle(about.get(otherOf(item, current.id))!.title)}</span>
                            <small>{item.similarity.toFixed(2)}</small>
                          </button>
                        ))}
                      </div>
                      {related(current.id).length === 0 && <p>{reason(current)}</p>}
                    </div>
                  </>
                )}
              </div>
            </div>
          </div>
        </aside>
        {finder}
        <div className="sky" ref={sky}>
          <div className="sky-map" key={String(whole)} ref={map} onScroll={fade}>
            <svg
              ref={picture}
              className={settled ? undefined : 'opening'}
              viewBox={`0 ${top} ${sheet} ${tall}`}
              style={wide ? undefined : { width: sheet }}
              aria-label="Papers and the links between them"
            >
              <defs>
                <filter id="node-glow" x="-100%" y="-100%" width="300%" height="300%">
                  <feGaussianBlur stdDeviation="12" />
                </filter>
              </defs>
              {/* biome-ignore lint/a11y/noStaticElementInteractions: for the mouse; the panel beside the map has the same list for the keyboard */}
              <g
                onPointerMove={event => setNear(keyOf(closest(event)))}
                onPointerLeave={() => setNear('')}
                onClick={event => compare(closest(event))}
              >
                {edges.map((item, index) => {
                  const { a, b, d } = shape(item),
                    chosen = item === edge
                  const lit = !edge && (item.source === current.id || item.target === current.id)
                  return (
                    <g
                      key={keyOf(item)}
                      data-pair={[String(item.source), String(item.target)].sort().join()}
                      className={near === keyOf(item) ? 'thread near' : 'thread'}
                      aria-label={`Compare ${nameOf(about.get(item.source)!.title)} and ${nameOf(
                        about.get(item.target)!.title,
                      )}`}
                      {...press(() => compare(item))}
                      onClick={undefined}
                    >
                      <defs>
                        <linearGradient
                          id={'thread-' + index}
                          gradientUnits="userSpaceOnUse"
                          x1={a.x}
                          y1={a.y}
                          x2={b.x}
                          y2={b.y}
                        >
                          <stop className="light" style={colour(groupOf(item.source))} />
                          <stop className="light" offset="1" style={colour(groupOf(item.target))} />
                        </linearGradient>
                      </defs>
                      <path
                        className="strand"
                        d={d}
                        stroke={`url(#thread-${index})`}
                        opacity={chosen ? 1 : lit ? 0.7 : edge ? 0.18 : 0.34}
                        strokeWidth={chosen ? 1.7 : 0.5 + strength(item) * 0.7}
                      />
                      <path className="grip" d={d} />
                    </g>
                  )
                })}
              </g>
              {/* The glow lies under all stars, so it does not cover the name of a neighbour. */}
              <g>
                {nodes.map(node => (
                  <circle
                    key={node.id}
                    data-star={node.id}
                    r="22"
                    filter="url(#node-glow)"
                    className={
                      'aura' + (isMarked(node) || over === node.id ? ' on' : '') + (node.has_chunks ? '' : ' faint')
                    }
                    style={
                      {
                        ...colour(node.group_id),
                        '--size': sizeOf(node),
                        transform: `translate(${places.get(node.id)!.x}px,${places.get(node.id)!.y}px) scale(var(--glow))`,
                      } as CSSProperties
                    }
                  />
                ))}
              </g>
              {nodes.map(node => {
                const spot = places.get(node.id)!,
                  size = sizeOf(node),
                  marked = isMarked(node)
                return (
                  // biome-ignore lint/a11y/noStaticElementInteractions: press() makes it a button
                  // biome-ignore lint/a11y/useAriaPropsSupportedByRole: the same
                  <g
                    key={node.id}
                    data-star={node.id}
                    className={'star' + (marked ? ' sel' : '') + (node.has_chunks ? '' : ' faint')}
                    style={{ ...colour(node.group_id), transform: `translate(${spot.x}px,${spot.y}px)` }}
                    aria-label={node.title}
                    aria-pressed={marked}
                    {...press(() => choose(node.id))}
                    onPointerEnter={() => setOver(node.id)}
                    onPointerLeave={() => setOver(null)}
                    onFocus={() => setOver(node.id)}
                    onBlur={() => setOver(null)}
                  >
                    <title>{node.title}</title>
                    <circle r="20" fill="transparent" />
                    <circle className="ring" r={size + 5.5} />
                    <circle className="core" r={size} />
                    <circle r="1.5" className="spark" />
                    <text textAnchor="middle" y="26">
                      {nameOf(node.title)}
                    </text>
                  </g>
                )
              })}
            </svg>
          </div>
          <div className="legend">
            {order
              .filter(group => nodes.some(node => (node.group_id ?? null) === group))
              .map(group => (
                <span key={group ?? 'none'} style={colour(group)}>
                  <i />
                  {sectionName(group)}
                </span>
              ))}
          </div>
        </div>
      </div>
    </section>
  )
}
