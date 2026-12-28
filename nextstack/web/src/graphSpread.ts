import { type RefObject, useEffect, useRef } from 'react'

type Spot = { x: number; y: number }
type Line = { source: number; target: number; bend: number }
const REACH = 210,
  STILL = 26,
  MOST = 20 // pixels of the map
const PULL = 70,
  BRAKE = 12.5 // a soft spring: it swings over a little and comes to rest

/** How far a paper steps aside. What lies under the mouse stays there, so it can be pressed. */
export function push(away: number) {
  if (away <= STILL || away >= REACH) return 0
  const u = (away - STILL) / (REACH - STILL)
  return MOST * 6.75 * u * (1 - u) ** 2
}

export function curve(a: Spot, b: Spot, bend: number) {
  const c = { x: (a.x + b.x) / 2 + (b.y - a.y) * bend, y: (a.y + b.y) / 2 - (b.x - a.x) * bend }
  return { a, b, c, d: `M${a.x} ${a.y}Q${c.x} ${c.y} ${b.x} ${b.y}` }
}

/** Under the mouse the papers move apart a little and come back when it has gone. It is drawn past React, and only while something moves. */
export function useSpread(svg: RefObject<SVGSVGElement | null>, places: ReadonlyMap<number, Spot>, lines: Line[]) {
  const now = useRef({ places, lines })
  now.current = { places, lines }
  const shifts = useRef(new Map<number, { x: number; y: number; vx: number; vy: number }>())
  const placeOf = (id: number) => {
    const spot = now.current.places.get(id)!,
      shift = shifts.current.get(id)
    return shift ? { x: spot.x + shift.x, y: spot.y + shift.y } : spot
  }
  // biome-ignore lint/correctness/useExhaustiveDependencies: placeOf reads only refs
  useEffect(() => {
    const calm = matchMedia('(prefers-reduced-motion: reduce)')
    let mouse: Spot | null = null,
      at: Spot | null = null,
      frame = 0,
      last = 0

    function step(time: number) {
      frame = 0
      const element = svg.current
      if (!element) return
      const seconds = Math.min(0.032, last ? (time - last) / 1000 : 0.016)
      last = time
      if (mouse) at = new DOMPoint(mouse.x, mouse.y).matrixTransform(element.getScreenCTM()!.inverse())
      const { places, lines } = now.current,
        changed = new Set<number>()
      let moving = false
      for (const [id, spot] of places) {
        const x = spot.x - (at?.x ?? 0),
          y = spot.y - (at?.y ?? 0),
          away = Math.hypot(x, y)
        const far = mouse && at ? push(away) : 0,
          shift = shifts.current.get(id)
        if (!far && !shift) continue
        const next = shift ?? { x: 0, y: 0, vx: 0, vy: 0 },
          toX = far ? (x / away) * far : 0,
          toY = far ? (y / away) * far : 0
        next.vx += ((toX - next.x) * PULL - next.vx * BRAKE) * seconds
        next.vy += ((toY - next.y) * PULL - next.vy * BRAKE) * seconds
        next.x += next.vx * seconds
        next.y += next.vy * seconds
        if (Math.hypot(toX - next.x, toY - next.y) < 0.05 && Math.hypot(next.vx, next.vy) < 0.5) {
          Object.assign(next, { x: toX, y: toY, vx: 0, vy: 0 })
        } else moving = true
        if (!far && !next.x && !next.y && !next.vx && !next.vy) shifts.current.delete(id)
        else shifts.current.set(id, next)
        changed.add(id)
      }
      for (const part of element.querySelectorAll<SVGElement>('[data-star]')) {
        const id = Number(part.dataset.star),
          shift = shifts.current.get(id)
        if (changed.has(id)) part.style.translate = shift ? `${shift.x.toFixed(2)}px ${shift.y.toFixed(2)}px` : ''
      }
      const threads = element.querySelectorAll<SVGGElement>('.thread')
      lines.forEach((line, index) => {
        if (
          (!changed.has(line.source) && !changed.has(line.target)) ||
          !threads[index] ||
          !places.has(line.source) ||
          !places.has(line.target)
        )
          return
        const { a, b, d } = curve(placeOf(line.source), placeOf(line.target), line.bend)
        for (const path of threads[index].querySelectorAll('path')) path.setAttribute('d', d)
        const light = threads[index].querySelector('linearGradient')!
        Object.entries({ x1: a.x, y1: a.y, x2: b.x, y2: b.y }).forEach(([name, value]) =>
          light.setAttribute(name, String(value)),
        )
      })
      if (moving) wake()
      else last = 0
    }
    const wake = () => {
      frame ||= requestAnimationFrame(step)
    }
    const move = (event: PointerEvent) => {
      if (event.pointerType !== 'mouse' || calm.matches) return
      const inside = svg.current?.contains(event.target as Node)
      if (!inside && !mouse) return
      mouse = inside ? { x: event.clientX, y: event.clientY } : null
      wake()
    }
    const leave = () => {
      if (mouse) {
        mouse = null
        wake()
      }
    }
    addEventListener('pointermove', move, { passive: true })
    document.documentElement.addEventListener('pointerleave', leave)
    return () => {
      cancelAnimationFrame(frame)
      removeEventListener('pointermove', move)
      document.documentElement.removeEventListener('pointerleave', leave)
    }
  }, [svg])
  return placeOf
}
