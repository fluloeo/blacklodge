import { type PointerEvent, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Dialog } from './dialog'
import { within } from './glassLens.mjs'

type Tab = { id: string; title: string }

/** Known tabs in the order of the team, new ones after them as they come. */
export function arrange<T extends { id: string }>(tabs: T[], order: string[] = []) {
  const place = (tab: T) => {
    const index = order.indexOf(tab.id)
    return index < 0 ? order.length : index
  }
  return tabs
    .map((tab, index) => ({ tab, index }))
    .sort((a, b) => place(a.tab) - place(b.tab) || a.index - b.index)
    .map(item => item.tab)
}

/** Take a tab out and put it where another one stands. */
export function moved(ids: string[], id: string, over: string) {
  const to = ids.indexOf(over),
    rest = ids.filter(item => item !== id)
  rest.splice(to, 0, id)
  return rest
}

type Held = {
  id: string
  startX: number
  startY: number
  grabX: number
  grabY: number
  x: number
  y: number
  moving: boolean
  stop: () => void
}

/** A row of tabs that a mouse puts in order. The tab goes with the pointer, the others make room for it at once, and all of them glide.
    Tabs that are not in ids, such as All, keep their places: the row gets data-chip on every one of them. */
export function useTabs<Row extends HTMLElement>(
  ids: string[],
  reorder: (ids: string[], id: string, index: number) => void,
) {
  const row = useRef<Row>(null)
  const places = useRef(new Map<string, { x: number; y: number }>())
  const form = useRef<boolean | undefined>(undefined) // buttons or dots: when that changes, nothing glides
  const glides = useRef(new Map<string, Animation>())
  const held = useRef<Held | null>(null),
    dragged = useRef(false)
  const [draft, setDraft] = useState<string[] | null>(null) // the order while a tab is held
  const latest = useRef({ ids, draft, reorder })
  latest.current = { ids, draft, reorder }

  const chips = () => [...(row.current?.querySelectorAll<HTMLElement>('[data-chip]') ?? [])]
  /** Where the row has put the tab, whatever moves it on the screen now. */
  const spot = (chip: HTMLElement) => {
    const inside = chip.offsetParent === row.current
    return {
      x: chip.offsetLeft - (inside ? 0 : row.current!.offsetLeft),
      y: chip.offsetTop - (inside ? 0 : row.current!.offsetTop),
    }
  }
  const away = (chip: HTMLElement, { x, y, grabX, grabY }: Held) => {
    const at = spot(chip)
    return { x: x - grabX - at.x, y: y - grabY - at.y }
  }
  function glide(chip: HTMLElement, from: { x: number; y: number }) {
    glides.current.get(chip.dataset.chip!)?.cancel()
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) return
    glides.current.set(
      chip.dataset.chip!,
      chip.animate([{ transform: `translate(${from.x}px,${from.y}px)` }, { transform: 'none' }], {
        duration: 320,
        easing: 'cubic-bezier(.22,1,.36,1)',
      }),
    )
  }

  useLayoutEffect(() => {
    const next = new Map<string, { x: number; y: number }>(),
      dots = row.current?.hasAttribute('data-dots')
    if (dots !== form.current) {
      form.current = dots
      places.current = new Map()
    }
    for (const chip of chips()) {
      const id = chip.dataset.chip!,
        place = spot(chip),
        before = places.current.get(id),
        hold = held.current
      next.set(id, place)
      if (hold?.moving && hold.id === id) {
        const { x, y } = away(chip, hold)
        chip.style.transform = `translate(${x}px,${y}px)`
      } else if (before && (Math.abs(before.x - place.x) >= 1 || Math.abs(before.y - place.y) >= 1)) {
        // A tab that is still on its way goes on from where it is seen.
        const running =
          glides.current.get(id)?.playState === 'running' ? new DOMMatrix(getComputedStyle(chip).transform) : null
        glide(chip, { x: before.x + (running?.m41 ?? 0) - place.x, y: before.y + (running?.m42 ?? 0) - place.y })
      }
    }
    places.current = next
  })
  useEffect(() => () => held.current?.stop(), [])

  function move(event: globalThis.PointerEvent) {
    const hold = held.current,
      box = row.current?.getBoundingClientRect()
    if (!hold || !box) return
    if (!hold.moving && Math.hypot(event.clientX - hold.startX, event.clientY - hold.startY) < 6) return
    hold.x = event.clientX - box.left + row.current!.scrollLeft
    hold.y = event.clientY - box.top
    const all = chips(),
      chip = all.find(item => item.dataset.chip === hold.id)
    if (!chip) return
    if (!hold.moving) {
      hold.moving = dragged.current = true
      glides.current.get(hold.id)?.cancel()
      setDraft(latest.current.ids)
    }
    // Past the ends of the row the tab gives only a little.
    const ends = all.map(item => ({ ...spot(item), width: item.offsetWidth, height: item.offsetHeight }))
    const most = Math.max(row.current!.clientWidth, ...ends.map(item => item.x + item.width))
    hold.x = hold.grabX + within(hold.x - hold.grabX, Math.min(...ends.map(item => item.x)), most - chip.offsetWidth)
    hold.y =
      hold.grabY +
      within(hold.y - hold.grabY, Math.min(...ends.map(item => item.y)), Math.max(...ends.map(item => item.y)))
    const { x, y } = away(chip, hold)
    chip.style.transform = `translate(${x}px,${y}px)`
    // A neighbour gives way as soon as the held tab covers its middle, and comes back when the middle is free again.
    const order = latest.current.draft ?? latest.current.ids,
      from = order.indexOf(hold.id)
    const rows = all.map(item => ({
      id: item.dataset.chip!,
      ...spot(item),
      width: item.offsetWidth,
      height: item.offsetHeight,
    }))
    const left = hold.x - hold.grabX,
      right = left + chip.offsetWidth
    const line = Math.min(
      Math.max(hold.y - hold.grabY + chip.offsetHeight / 2, Math.min(...rows.map(item => item.y))),
      Math.max(...rows.map(item => item.y + item.height)) - 1,
    )
    const before = order.filter((id, index) => {
      const item = rows.find(item => item.id === id)
      if (id === hold.id) return false
      if (!item) return index < from // it waits in the menu and keeps its place
      if (item.y + item.height <= line || item.y > line) return item.y <= line
      return item.x + item.width / 2 < (index < from ? left : right)
    })
    const next = [...before, hold.id, ...order.filter(id => id !== hold.id && !before.includes(id))]
    if (next.join() !== (latest.current.draft ?? latest.current.ids).join()) setDraft(next)
  }
  function finish(keep: boolean) {
    const hold = held.current
    if (!hold) return
    hold.stop()
    const { draft, ids, reorder } = latest.current
    const chip = chips().find(item => item.dataset.chip === hold.id)
    if (hold.moving && chip) {
      const from = away(chip, hold)
      chip.style.transform = ''
      glide(chip, from)
    }
    held.current = null
    if (keep && draft && draft.join() !== ids.join()) reorder(draft, hold.id, draft.indexOf(hold.id))
    setDraft(null)
  }

  const tab = (id: string) => ({
    'data-chip': id,
    'data-dragging': (draft !== null && held.current?.id === id) || undefined,
    onPointerDown: (event: PointerEvent<HTMLElement>) => {
      dragged.current = false
      if (
        event.pointerType !== 'mouse' ||
        event.button !== 0 ||
        ids.length < 2 ||
        !ids.includes(id) ||
        matchMedia('(max-width:600px)').matches
      )
        return
      held.current?.stop()
      const box = event.currentTarget.getBoundingClientRect()
      // The window listens: a tab that changes its place in the row would lose the pointer.
      const up = () => finish(true),
        cancel = () => finish(false)
      const key = (event: globalThis.KeyboardEvent) => {
        if (event.key === 'Escape' && held.current?.moving) {
          event.stopPropagation()
          finish(false)
        }
      }
      addEventListener('pointermove', move)
      addEventListener('pointerup', up)
      addEventListener('pointercancel', cancel)
      addEventListener('keydown', key, true)
      held.current = {
        id,
        startX: event.clientX,
        startY: event.clientY,
        grabX: event.clientX - box.left,
        grabY: event.clientY - box.top,
        x: 0,
        y: 0,
        moving: false,
        stop: () => {
          removeEventListener('pointermove', move)
          removeEventListener('pointerup', up)
          removeEventListener('pointercancel', cancel)
          removeEventListener('keydown', key, true)
        },
      }
    },
  })
  return {
    row,
    order: draft ?? ids,
    tab,
    wasDragged: (event: { detail: number }) => dragged.current && event.detail > 0,
  }
}

/** The same for a finger and a keyboard: every tab goes up or down by a press. */
export function TabOrder({
  rows,
  close,
}: {
  rows: { name: string; tabs: Tab[]; reorder: (ids: string[]) => void }[]
  close: () => void
}) {
  return (
    <Dialog className="small-dialog tab-order" label="Order of tabs" close={close}>
      <h2>Order of tabs</h2>
      <p>For the whole team. Notion itself does not change.</p>
      {rows
        .filter(row => row.tabs.length > 1)
        .map(row => (
          <section key={row.name}>
            <h3>{row.name}</h3>
            <ol>
              {row.tabs.map((tab, index) => {
                const ids = row.tabs.map(item => item.id)
                return (
                  <li key={tab.id}>
                    <span>{tab.title}</span>
                    <button
                      type="button"
                      className="quiet"
                      disabled={!index}
                      aria-label={tab.title + ': up'}
                      onClick={() => row.reorder(moved(ids, tab.id, ids[index - 1]))}
                    >
                      ↑
                    </button>
                    <button
                      type="button"
                      className="quiet"
                      disabled={index === ids.length - 1}
                      aria-label={tab.title + ': down'}
                      onClick={() => row.reorder(moved(ids, tab.id, ids[index + 1]))}
                    >
                      ↓
                    </button>
                  </li>
                )
              })}
            </ol>
          </section>
        ))}
    </Dialog>
  )
}
