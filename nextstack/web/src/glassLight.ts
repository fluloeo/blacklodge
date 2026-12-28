/* Where the light on the glass comes from: the pointer or the finger, and it slides while the page is scrolled.
   What moves is drawn at every frame. When nothing moves the light comes to rest and stands still. */
const hand = { x: 0, y: 0, at: -Infinity }
let scrolled = -Infinity
const press = { x: 0, y: 0, target: null as EventTarget | null, at: -Infinity, end: -Infinity }
const RISE = 110,
  FADE = 520
const letGo = () => {
  if (press.end === Infinity) press.end = performance.now()
}
const touch = (x: number, y: number) => {
  hand.x = x
  hand.y = y
  hand.at = performance.now()
}
const listen = { passive: true, capture: true }
addEventListener('pointermove', event => touch(event.clientX, event.clientY), listen)
addEventListener(
  'pointerdown',
  event => {
    touch(event.clientX, event.clientY)
    Object.assign(press, {
      x: event.clientX,
      y: event.clientY,
      target: event.target,
      at: performance.now(),
      end: Infinity,
    })
  },
  listen,
)
for (const end of ['pointerup', 'pointercancel']) addEventListener(end, letGo, listen)
// While a finger scrolls the page, only these still come.
addEventListener(
  'touchmove',
  event => {
    const at = event.touches[0]
    if (at) touch(at.clientX, at.clientY)
  },
  listen,
)
addEventListener(
  'scroll',
  () => {
    scrolled = performance.now()
  },
  listen,
)
// The finger may be lifted where this page does not hear it.
addEventListener('blur', letGo)
document.addEventListener('visibilitychange', letGo)

export const stillGlass = () => matchMedia('(prefers-reduced-motion: reduce)').matches

const follows = (now: number) => now - hand.at < 6000
/** Something is moving right now, so the glass must keep up with it. */
export const stirred = (now: number) => now - Math.max(hand.at, scrolled) < 300
/** How long a glass that stands still may wait for its next picture: only the background behind it changes. */
export const pause = () => (document.hasFocus() ? 100 : 1000)

/** This glass is getting lighter or darker after a press. While the finger lies still, nothing changes. */
export const glows = (whole: Element, now: number) =>
  pressed(whole, now) !== null && (now - press.at < RISE + 50 || press.end !== Infinity)

/** The light that a press lets into the glass, in the place where it landed: from 0 to 1. It comes softly, stays while the finger does and fades. */
export function pressed(whole: Element, now: number) {
  if (now - press.end > FADE + 50 || stillGlass() || !(press.target instanceof Node) || !whole.contains(press.target))
    return null
  const soft = (part: number) => {
    const t = Math.max(0, Math.min(1, part))
    return t * t * (3 - 2 * t)
  }
  const gone = now - Math.max(press.end, press.at + RISE) // a short press comes up to the end too
  return { x: press.x, y: press.y, amount: soft((now - press.at) / RISE) * (1 - soft(gone / FADE)) }
}

/** Part of the way to go in this time. The same on a screen of 60 and of 120 frames. */
const share = (passed: number, slow: number) => 1 - Math.exp(-Math.min(100, passed) / slow)

/** The light along a long glass, 0 at its left end and 1 at the right. */
export function slideLight(light: number, glass: { x: number; width: number }, now: number, passed: number) {
  const still = stillGlass(),
    to =
      (follows(now) && !still ? (hand.x - glass.x) / glass.width : 0.3) + (still ? 0 : 0.22 * Math.sin(scrollY / 130))
  const next =
    light + (Math.max(-0.08, Math.min(1.08, to)) - light) * (still ? 1 : share(passed, follows(now) ? 120 : 800))
  return Math.abs(next - light) < 0.0004 ? light : next
}

/** The light around a small round glass, as an angle. */
export function turnLight(light: number, glass: DOMRect, now: number, passed: number) {
  const to = follows(now)
    ? Math.atan2(hand.y - glass.y - glass.height / 2, hand.x - glass.x - glass.width / 2)
    : Math.PI / 4
  const way = Math.atan2(Math.sin(to - light), Math.cos(to - light))
  return Math.abs(way) < 0.002 ? light : light + way * share(passed, follows(now) ? 110 : 700)
}
