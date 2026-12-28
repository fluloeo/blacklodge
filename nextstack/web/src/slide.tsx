import {
  type CSSProperties,
  type PointerEvent,
  type RefObject,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from 'react'
import { rubber } from './glassLens.mjs'
import { GlassPane } from './glassTabs'
import { Menu } from './menu'
import { swing } from './roadLine.mjs'

const MOST_TABS = 16
/** The tabs that stand in the row, and the rest for its last button. The open one is always in the row. */
export function fitting<T>(tabs: T[], isOpen: (tab: T) => boolean): { seen: T[]; rest: T[] } {
  if (tabs.length <= MOST_TABS) return { seen: tabs, rest: [] }
  const open = tabs.findIndex(isOpen),
    seen = open < MOST_TABS ? tabs.slice(0, MOST_TABS) : [...tabs.slice(0, MOST_TABS - 1), tabs[open]]
  return { seen, rest: tabs.filter(tab => !seen.includes(tab)) }
}

/** The line under the dots wanders a little, as the road of Roadmap does. */
const wave = (x: number) => 7 * swing(x, 150, 1)

/** On the phone the tabs stand in one row while there is room for all of them. When there is not, they are dots on one line (the class slide in
    style.css): a finger that moves along it sees the name of every tab, and the tab under it opens when the finger is lifted. On a wide screen
    the row stays as it is. names: the tabs as they stand in the row. rest: those that wait in the menu of the last button.
    content: what else their width depends on. */
export function useSlide<Row extends HTMLElement>(
  place: RefObject<Row | null>,
  seen: string[],
  open: (index: number) => void,
  rest: { label: string; run: () => void }[] = [],
  content = '',
) {
  const names = rest.length ? [...seen, rest.length + ' more…'] : seen
  const [dots, setDots] = useState(0) // the width of the row, when it is dots
  const [listed, list] = useState(false)
  const button = useRef<HTMLButtonElement>(null)
  const choose = (index: number) => {
    if (index < seen.length) open(index)
    else list(true)
  }
  useLayoutEffect(() => {
    const row = place.current
    if (!row) return
    const measure = () => {
      if (!matchMedia('(max-width:600px)').matches) return setDots(0)
      const now = row.hasAttribute('data-dots')
      row.removeAttribute('data-dots') // as buttons, for a moment that nobody sees
      const tabs = row.querySelectorAll<HTMLElement>(':scope>button'),
        first = tabs[0],
        last = tabs[tabs.length - 1]
      const full = tabs.length > 1 && last.offsetLeft + last.offsetWidth - first.offsetLeft > row.clientWidth
      if (now) row.setAttribute('data-dots', 'true')
      setDots(full ? row.clientWidth : 0)
    }
    measure()
    let here = true
    void document.fonts.ready.then(() => {
      if (here) measure()
    })
    const observer = new ResizeObserver(measure)
    observer.observe(row)
    return () => {
      here = false
      observer.disconnect()
    }
  }, [place, names.join('\n'), content])
  const [at, setAt] = useState<number | null>(null)
  // The name does not vanish with the finger: after a tab has opened it stays for a moment and fades, when the page scrolls it only fades.
  const [last, setLast] = useState<{ at: number; end: 'opened' | 'away' } | null>(null)
  useEffect(() => {
    if (!last) return
    const timer = window.setTimeout(() => setLast(null), last.end === 'opened' ? 900 : 300)
    return () => window.clearTimeout(timer)
  }, [last])
  const lifted = useRef(-1000)
  const [lean, setLean] = useState(0) // past the last dot the name goes a little after the finger
  const leaning = (event: PointerEvent<Row>) => {
    const x = event.clientX - event.currentTarget.getBoundingClientRect().left,
      from = middle(0),
      to = middle(names.length - 1)
    setLean(Math.round(rubber(x < from ? x - from : x > to ? x - to : 0, 18) * 2) / 2)
  }
  const under = (event: PointerEvent<Row>) => {
    const box = event.currentTarget.getBoundingClientRect()
    return Math.max(0, Math.min(names.length - 1, Math.floor(((event.clientX - box.left) / box.width) * names.length)))
  }
  const middle = (index: number) => ((index + 0.5) / names.length) * dots
  const tab = (index: number) => ({
    'data-under': index === at || undefined,
    style: dots ? ({ '--rise': wave(middle(index)).toFixed(1) + 'px' } as CSSProperties) : undefined,
  })
  const steps = Math.ceil((middle(names.length - 1) - middle(0)) / 5)
  const road = Array.from(
    { length: steps + 1 },
    (_, step) => middle(0) + ((middle(names.length - 1) - middle(0)) * step) / steps,
  ).map(x => `${x.toFixed(1)} ${(26 + wave(x)).toFixed(1)}`)
  return {
    row: {
      'data-dots': dots ? 'true' : undefined,
      'data-sliding': at !== null || undefined,
      onPointerDown: (event: PointerEvent<Row>) => {
        // The menu of the rest is a child of the row for React, but it lies elsewhere on the page.
        if (!event.isPrimary || event.button !== 0 || !dots || !event.currentTarget.contains(event.target as Node))
          return
        event.currentTarget.setPointerCapture(event.pointerId)
        setLast(null)
        setAt(under(event))
      },
      onPointerMove: (event: PointerEvent<Row>) => {
        if (at !== null) {
          setAt(under(event))
          leaning(event)
        }
      },
      onPointerUp: (event: PointerEvent<Row>) => {
        if (at === null) return
        lifted.current = event.timeStamp
        setLean(0)
        setAt(null)
        setLast({ at: under(event), end: 'opened' })
        choose(under(event))
      },
      // The page scrolls instead, or a call comes: nothing opens.
      onPointerCancel: () => {
        setLean(0)
        if (at !== null) setLast({ at, end: 'away' })
        setAt(null)
      },
      onContextMenu: (event: { preventDefault: () => void }) => {
        if (at !== null) event.preventDefault()
      },
    },
    tab,
    /** The click that follows a lifted finger has been answered already. */
    answered: (event: { detail: number; timeStamp: number }) =>
      event.detail > 0 && event.timeStamp - lifted.current <= 500,
    /** What stands in the row after the tabs. */
    more: (
      <>
        {rest.length > 0 && (
          <button
            type="button"
            ref={button}
            {...tab(seen.length)}
            title={rest.length + ' more tabs'}
            aria-label={rest.length + ' more tabs'}
            aria-haspopup="menu"
            aria-expanded={listed}
            onClick={event => {
              if (!(event.detail > 0 && event.timeStamp - lifted.current <= 500)) list(true)
            }}
          >
            <span>+{rest.length}</span>
          </button>
        )}
        {listed && button.current && (
          <Menu anchor={button.current} label="More tabs" close={() => list(false)} items={rest} />
        )}
        {dots > 0 && (
          <svg className="slide-line" aria-hidden="true">
            <path d={'M' + road.join('L')} />
          </svg>
        )}
      </>
    ),
    name: (at !== null || last) && (
      <span
        className="slide-name"
        data-end={at === null ? last?.end : undefined}
        data-back={lean === 0 || undefined}
        style={{ translate: lean + 'px 0' }}
        aria-hidden="true"
      >
        <GlassPane />
        {names[at ?? last!.at]}
      </span>
    ),
  }
}
