import { type CSSProperties, useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { ConfirmButton } from './autosave'
import { startCalendarScene } from './calendarScene.mjs'
import { monthDays } from './checkpoint.mjs'
import { type Bends, bend, bends, filmColour, spring as springStep } from './glassLens.mjs'
import { pause, stillGlass, stirred, turnLight } from './glassLight'
import { GlassPane } from './glassTabs'
import { real } from './server'
import { own } from './whispers'
import { isLightTheme } from './workspaceChrome'

// A meeting can be closed from fifteen minutes before it starts.
const FINISH_FROM = 15 * 60000
const mood = real ? own : null
const whispers = mood?.under ?? ['press to move it', 'tasks for it are below', 'every reschedule is remembered']

const longDay = new Intl.DateTimeFormat('en-GB', { weekday: 'long', day: 'numeric', month: 'long' })
const shortDay = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'long' })
const clock = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit' })

/** The next meeting as a small card. A click opens the calendar. */
export function MeetingWidget({
  scheduled,
  busy,
  finish,
  open,
}: {
  scheduled: number | null
  busy: boolean
  finish: () => void
  open: () => void
}) {
  const [now, setNow] = useState(Date.now)
  const [whisper, setWhisper] = useState(0)
  useEffect(() => {
    const motion = matchMedia('(prefers-reduced-motion: reduce)')
    const timer = window.setInterval(() => {
      if (!motion.matches && !document.hidden) setWhisper(index => (index + 1) % whispers.length)
    }, 9000)
    return () => window.clearInterval(timer)
  }, [])
  useEffect(() => {
    if (scheduled === null) return
    setNow(Date.now())
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [scheduled])
  const [here, setHere] = useState(false) // now and then the label is another one for a moment
  useEffect(() => {
    setHere(false)
    if (scheduled === null) return
    const motion = matchMedia('(prefers-reduced-motion: reduce)')
    let next = 0
    let clear = 0
    function tick() {
      if (!motion.matches && !document.hidden) {
        setHere(true)
        clear = window.setTimeout(() => setHere(false), 650)
      }
      next = window.setTimeout(tick, 25000 + Math.random() * 45000)
    }
    function reset() {
      window.clearTimeout(next)
      window.clearTimeout(clear)
      setHere(false)
      if (!motion.matches && !document.hidden) next = window.setTimeout(tick, 15000)
    }
    reset()
    motion.addEventListener('change', reset)
    document.addEventListener('visibilitychange', reset)
    return () => {
      window.clearTimeout(next)
      window.clearTimeout(clear)
      motion.removeEventListener('change', reset)
      document.removeEventListener('visibilitychange', reset)
    }
  }, [scheduled])
  const live = scheduled !== null && scheduled <= now
  return (
    <section className={live ? 'meeting-widget live' : 'meeting-widget'} aria-label="Next meeting">
      <GlassPane />
      <button
        type="button"
        className="meeting-open"
        aria-haspopup="dialog"
        aria-label={scheduled === null ? 'Schedule a meeting' : 'Change the meeting time'}
        onClick={open}
      />
      <div className="meeting-text">
        <p className="lbl">
          {scheduled === null
            ? 'Nothing scheduled'
            : here && mood
              ? mood.label
              : live
                ? 'It is happening now'
                : 'Next meeting'}
        </p>
        <p className="when">
          {scheduled === null ? (
            'Pick a date'
          ) : (
            <time dateTime={new Date(scheduled).toISOString()}>
              {longDay.format(scheduled)}, {clock.format(scheduled)}
            </time>
          )}
        </p>
        <p className="whisper" aria-hidden="true">
          <span key={whisper}>{whispers[whisper]}</span>
        </p>
      </div>
      {scheduled !== null && scheduled - now <= FINISH_FROM && (
        <button type="button" className="btn pri finish-checkpoint" disabled={busy} onClick={finish}>
          It happened
        </button>
      )}
    </section>
  )
}

// Without a date suggest the weekday and hour of the last meeting, or the day after tomorrow at 15:00.
function suggestion(scheduled: number | null, last: number | null) {
  const next = new Date(scheduled ?? last ?? Date.now())
  if (scheduled !== null) return next
  if (last === null) {
    next.setDate(next.getDate() + 2)
    next.setHours(15, 0, 0, 0)
  }
  while (next.getTime() < Date.now() + 3600000) next.setDate(next.getDate() + 7)
  return next
}

export function CheckpointCalendar({
  scheduled,
  last,
  rescheduleCount,
  busy,
  save,
  startOver,
  undo,
}: {
  rescheduleCount: number
  scheduled: number | null
  last: number | null
  busy: boolean
  save: (time: number) => void
  startOver: (time: number) => void
  undo: () => void
}) {
  const host = useRef<HTMLElement>(null)
  const glass = useRef<HTMLCanvasElement>(null)
  const effect = useRef<ReturnType<typeof startCalendarScene> | null>(null)
  useEffect(() => {
    if (!host.current || !glass.current?.getContext('2d')) return
    const calm = matchMedia('(prefers-reduced-motion: reduce)')
    if (calm.matches) return
    const scene = startCalendarScene(glass.current, host.current, isLightTheme)
    effect.current = scene
    const observer = new ResizeObserver(scene.size)
    observer.observe(host.current)
    let frame = 0
    function animate(time: number) {
      if (!document.hidden && !calm.matches) scene.frame(time)
      frame = requestAnimationFrame(animate)
    }
    frame = requestAnimationFrame(animate)
    return () => {
      effect.current = null
      observer.disconnect()
      scene.destroy()
      cancelAnimationFrame(frame)
    }
  }, [])
  const [selected, setSelected] = useState(() => suggestion(scheduled, last))
  const [month, setMonth] = useState(() => new Date(selected.getFullYear(), selected.getMonth(), 1))
  const [direction, setDirection] = useState('')
  // biome-ignore lint/correctness/useExhaustiveDependencies: a new date of the meeting is what moves the calendar
  useEffect(() => {
    const next = suggestion(scheduled, last)
    setSelected(next)
    setMonth(new Date(next.getFullYear(), next.getMonth(), 1))
  }, [scheduled])

  const year = month.getFullYear(),
    monthIndex = month.getMonth()
  const today = new Date()
  const firstDay = new Date(today.getFullYear(), today.getMonth(), today.getDate())
  const passed = selected.getTime() <= Date.now() + 60000
  const checkpoint = scheduled === null ? null : new Date(scheduled)
  const dateIs = (date: Date | null, day: number) =>
    date?.getFullYear() === year && date.getMonth() === monthIndex && date.getDate() === day

  const dayGrid = useRef<HTMLDivElement>(null)
  const lens = useRef<HTMLSpanElement>(null)
  const rim = useRef<HTMLCanvasElement>(null)
  const hover = useRef<HTMLSpanElement>(null)
  const refraction = useRef<SVGFEImageElement>(null)
  const filterId = useId()
  const supportsRefraction =
    /(?:Chrome|Chromium)\//.test(navigator.userAgent) && !/iPhone|iPad|iPod/.test(navigator.userAgent)
  useLayoutEffect(() => {
    const grid = dayGrid.current
    const selection = lens.current
    const reflection = hover.current
    if (!grid || !selection || !reflection) return
    const placeSelection = () => {
      const day = grid.querySelector<HTMLButtonElement>('.d.sel')
      placeLens(selection, day)
      if (!day) return
      const { width, height } = pebble(day)
      if (refraction.current) updateRefraction(refraction.current, width, height)
      if (rim.current) drawRim(rim.current, width, height, isLightTheme())
    }
    placeSelection()
    placeLens(reflection, null)
    const observer = new ResizeObserver(placeSelection)
    observer.observe(grid)
    return () => observer.disconnect()
  }, [year, monthIndex, selected])

  // The light on the glass follows the pointer. Browsers that do not bend what is behind an element get it drawn.
  const bent = useRef<HTMLCanvasElement>(null)
  useEffect(() => {
    let frame = 0,
      last = 0,
      turning = false
    const draw = (time: number) => {
      frame = requestAnimationFrame(draw)
      const selection = lens.current,
        grid = dayGrid.current
      if (document.hidden || !selection?.hasAttribute('data-visible') || !grid) return
      if (!springs.get(selection)?.frame && !turning && !stirred(time) && time - last < pause()) return
      const passed = time - last
      last = time
      turning =
        rim.current !== null &&
        !stillGlass() &&
        drawRim(rim.current, parseFloat(selection.style.width), parseFloat(selection.style.height), isLightTheme(), {
          time,
          passed,
        })
      if (bent.current) drawBent(bent.current, selection, grid, glass.current)
    }
    frame = requestAnimationFrame(draw)
    return () => cancelAnimationFrame(frame)
  }, [supportsRefraction])

  function moveMonth(delta: number) {
    setDirection(delta > 0 ? 'inR' : 'inL')
    setMonth(new Date(year, monthIndex + delta, 1))
  }

  function shiftTime(minutes: number) {
    const next = new Date(selected.getTime() + minutes * 60000)
    setSelected(next)
    setMonth(new Date(next.getFullYear(), next.getMonth(), 1))
  }

  return (
    <section className="cal" ref={host} aria-label="Checkpoint calendar">
      <canvas className="calendar-glass" ref={glass} aria-hidden="true" />
      <div className="ch">
        <button
          className="nav"
          type="button"
          aria-label="Previous month"
          disabled={month.getTime() <= firstDay.getTime()}
          onClick={() => moveMonth(-1)}
        >
          ←
        </button>
        <div className="mon">
          {month.toLocaleDateString('en-GB', { month: 'long' })}
          <small>{year}</small>
        </div>
        <button className="nav" type="button" aria-label="Next month" onClick={() => moveMonth(1)}>
          →
        </button>
      </div>
      <div className="wd" aria-hidden="true">
        {['mo', 'tu', 'we', 'th', 'fr', 'sa', 'su'].map(day => (
          <span key={day}>{day}</span>
        ))}
      </div>
      {supportsRefraction && (
        <svg className="calendar-filter" width="0" height="0" aria-hidden="true">
          <filter id={filterId} x="0" y="0" width="100%" height="100%" colorInterpolationFilters="sRGB">
            <feImage ref={refraction} x="0" y="0" preserveAspectRatio="none" result="edge" />
            {isLightTheme() ? (
              <feDisplacementMap in="SourceGraphic" in2="edge" scale="-13" xChannelSelector="R" yChannelSelector="G" />
            ) : (
              <>
                {/* Each colour bends a little differently, as in real glass. The bend is too short to reach the digits of other days. */}
                <feDisplacementMap
                  in="SourceGraphic"
                  in2="edge"
                  scale="-14"
                  xChannelSelector="R"
                  yChannelSelector="G"
                  result="bent-r"
                />
                <feColorMatrix in="bent-r" values="1 0 0 0 0  0 0 0 0 0  0 0 0 0 0  0 0 0 1 0" result="r" />
                <feDisplacementMap
                  in="SourceGraphic"
                  in2="edge"
                  scale="-12.5"
                  xChannelSelector="R"
                  yChannelSelector="G"
                  result="bent-g"
                />
                <feColorMatrix in="bent-g" values="0 0 0 0 0  0 1 0 0 0  0 0 0 0 0  0 0 0 1 0" result="g" />
                <feDisplacementMap
                  in="SourceGraphic"
                  in2="edge"
                  scale="-11"
                  xChannelSelector="R"
                  yChannelSelector="G"
                  result="bent-b"
                />
                <feColorMatrix in="bent-b" values="0 0 0 0 0  0 0 0 0 0  0 0 1 0 0  0 0 0 1 0" result="b" />
                <feBlend in="r" in2="g" mode="screen" result="rg" />
                <feBlend in="rg" in2="b" mode="screen" />
              </>
            )}
          </filter>
        </svg>
      )}
      <div className="calendar-days">
        <span
          className="calendar-lens"
          ref={lens}
          aria-hidden="true"
          style={supportsRefraction ? ({ '--calendar-refraction': `url("#${filterId}")` } as CSSProperties) : undefined}
        >
          {!supportsRefraction && <canvas ref={bent} />}
          <canvas ref={rim} />
        </span>
        <span className="calendar-reflection" ref={hover} aria-hidden="true" />
        <div
          ref={dayGrid}
          key={year + ':' + monthIndex}
          className={'days ' + direction}
          onPointerOver={event => {
            if (hover.current && event.pointerType !== 'touch') {
              placeLens(hover.current, (event.target as HTMLElement).closest<HTMLButtonElement>('.d:not(:disabled)'))
            }
          }}
          onPointerLeave={() => {
            if (hover.current) placeLens(hover.current, null)
          }}
        >
          {monthDays(year, monthIndex).map((day, index) =>
            day === null ? (
              <span key={index} />
            ) : (
              <button
                className={[
                  'd',
                  dateIs(today, day) && 'today',
                  dateIs(checkpoint, day) && 'call',
                  dateIs(selected, day) && 'sel',
                ]
                  .filter(Boolean)
                  .join(' ')}
                key={index}
                type="button"
                disabled={new Date(year, monthIndex, day) < firstDay}
                aria-label={new Date(year, monthIndex, day).toLocaleDateString('en-GB', { dateStyle: 'full' })}
                aria-pressed={dateIs(selected, day)}
                onClick={() => setSelected(new Date(year, monthIndex, day, selected.getHours(), selected.getMinutes()))}
              >
                {day}
              </button>
            ),
          )}
        </div>
      </div>
      <div className="time">
        <div className="tv">
          <button type="button" aria-label="Hour earlier" onClick={() => shiftTime(-60)}>
            −
          </button>
          <b key={selected.getHours()}>{String(selected.getHours()).padStart(2, '0')}</b>
          <button type="button" aria-label="Hour later" onClick={() => shiftTime(60)}>
            +
          </button>
        </div>
        <span className="colon">:</span>
        <div className="tv">
          <button type="button" aria-label="Minutes earlier" onClick={() => shiftTime(-15)}>
            −
          </button>
          <b key={selected.getMinutes()}>{String(selected.getMinutes()).padStart(2, '0')}</b>
          <button type="button" aria-label="Minutes later" onClick={() => shiftTime(15)}>
            +
          </button>
        </div>
      </div>
      <div className="acts">
        <button
          className="btn pri"
          type="button"
          disabled={busy || passed || selected.getTime() === scheduled}
          onClick={() => save(selected.getTime())}
        >
          {passed
            ? 'That time has passed'
            : selected.getTime() === scheduled
              ? 'Already set for this time'
              : `${checkpoint ? 'Move to' : 'Set for'} ${shortDay.format(selected)}, ${clock.format(selected)}`}
        </button>
        {checkpoint && (
          <ConfirmButton
            className="btn"
            label="The current meeting goes to the journal"
            ask="Sure?"
            disabled={busy || passed}
            run={() => startOver(selected.getTime())}
          >
            Start over
          </ConfirmButton>
        )}
      </div>
      {rescheduleCount > 0 && (
        <button type="button" className="link dream" disabled={busy} onClick={undo}>
          Undo reschedule
        </button>
      )}
      <button
        type="button"
        className="link dream"
        onClick={() => {
          const next = new Date()
          next.setDate(next.getDate() + 1 + Math.floor(Math.random() * 21))
          next.setHours(8 + Math.floor(Math.random() * 14), 15 * Math.floor(Math.random() * 4), 0, 0)
          setSelected(next)
          setMonth(new Date(next.getFullYear(), next.getMonth(), 1))
          effect.current?.burst()
        }}
      >
        let the dream decide
      </button>
    </section>
  )
}

/** The pebble around a day: a little narrower than its cell. */
const pebble = (day: HTMLElement) => {
  const width = Math.round(day.offsetWidth * 0.86)
  return { width, height: day.offsetHeight, x: day.offsetLeft + (day.offsetWidth - width) / 2, y: day.offsetTop }
}

/* The outline is four quarters of ellipses, as --pebble in style.css: [centre x, centre y, radius x, radius y] in shares of the size. */
const quarters = [
  [0.46, 0.55, 0.46, 0.55],
  [0.46, 0.5, 0.54, 0.5],
  [0.52, 0.5, 0.48, 0.5],
  [0.52, 0.55, 0.52, 0.45],
]

/** How deep a point lies under the edge of the pebble. Outside it is negative. */
function depthIn(x: number, y: number, width: number, height: number) {
  let depth = Infinity
  quarters.forEach(([cx, cy, rx, ry], index) => {
    const dx = x - cx * width,
      dy = y - cy * height,
      a = rx * width,
      b = ry * height
    if ((index === 0 || index === 3 ? dx > 0 : dx < 0) || (index < 2 ? dy > 0 : dy < 0)) return
    const slope = 2 * Math.hypot(dx / a ** 2, dy / b ** 2)
    if (slope) depth = Math.min(depth, (1 - (dx / a) ** 2 - (dy / b) ** 2) / slope)
  })
  return depth
}

type Spring = {
  x: number
  y: number
  vx: number
  vy: number
  to: { x: number; y: number }
  frame: number
  past: number
}
const springs = new WeakMap<HTMLElement, Spring>()

/** The glass runs to the day like a drop: it speeds up, stretches along the way and settles. */
function placeLens(lens: HTMLElement, day: HTMLButtonElement | null) {
  const shown = lens.hasAttribute('data-visible')
  lens.toggleAttribute('data-visible', day !== null)
  if (!day) return
  const { width, height, ...to } = pebble(day)
  lens.style.width = width + 'px'
  lens.style.height = height + 'px'
  let spring = springs.get(lens)
  if (!spring || !shown || matchMedia('(prefers-reduced-motion: reduce)').matches) {
    if (spring) cancelAnimationFrame(spring.frame)
    spring = { ...to, vx: 0, vy: 0, to, frame: 0, past: 0 }
    springs.set(lens, spring)
    lens.style.transform = `translate(${to.x}px, ${to.y}px)`
    return
  }
  spring.to = to
  if (!spring.frame) {
    spring.past = performance.now()
    spring.frame = requestAnimationFrame(time => stepLens(lens, spring, time))
  }
}

function stretchOf({ vx, vy }: Spring): [number, number] {
  const alongX = Math.abs(vx) * 0.014,
    alongY = Math.abs(vy) * 0.014
  const within = (value: number) => Math.max(0.7, Math.min(1.45, value))
  return [within(1 + alongX - alongY / 2), within(1 + alongY - alongX / 2)]
}

const MARGIN = 16 // the rim takes the light from a little further than the glass itself
let under: CanvasRenderingContext2D | null | undefined
const lenses = new WeakMap<HTMLCanvasElement, { key: string; bends: Bends; picture: ImageData }>()

/** What is under the glass, drawn once more and bent at its rim: the hands, the mark of the meeting, the numbers. */
function drawBent(canvas: HTMLCanvasElement, lens: HTMLElement, grid: HTMLElement, scene: HTMLCanvasElement | null) {
  const spring = springs.get(lens),
    width = parseFloat(lens.style.width),
    height = parseFloat(lens.style.height)
  const context = canvas.getContext('2d')
  under ??= document.createElement('canvas').getContext('2d', { willReadFrequently: true })
  if (!spring || !width || !height || !context || !under) return
  const scale = Math.min(3, Math.max(1, devicePixelRatio || 1)),
    key = [width, height, scale].join(),
    light = isLightTheme()
  let glass = lenses.get(canvas)
  if (glass?.key !== key) {
    const shape = bends(width, height, scale, depthIn)
    canvas.width = shape.columns
    canvas.height = shape.rows
    glass = { key, bends: shape, picture: context.createImageData(shape.columns, shape.rows) }
    lenses.set(canvas, glass)
  }
  const [wide, high] = [width + MARGIN * 2, height + MARGIN * 2].map(size => Math.ceil(size * scale))
  if (under.canvas.width !== wide || under.canvas.height !== high) {
    under.canvas.width = wide
    under.canvas.height = high
  }
  under.setTransform(scale, 0, 0, scale, 0, 0)
  under.clearRect(0, 0, wide, high)
  const left = spring.x - MARGIN,
    top = spring.y - MARGIN
  under.translate(-left, -top) // from here on the numbers are places in the grid of days
  const place = grid.parentElement!
  if (scene?.width && scene.clientWidth)
    under.drawImage(scene, -place.offsetLeft, -place.offsetTop, scene.clientWidth, scene.clientHeight)
  for (const day of grid.querySelectorAll<HTMLElement>('.d')) {
    const box = { x: day.offsetLeft, y: day.offsetTop, width: day.offsetWidth, height: day.offsetHeight }
    if (
      box.x > left + width + MARGIN * 2 ||
      box.x + box.width < left ||
      box.y > top + height + MARGIN * 2 ||
      box.y + box.height < top
    )
      continue
    const look = getComputedStyle(day),
      larger = day.classList.contains('sel') ? 1.14 : 1
    under.save()
    under.translate(box.x + box.width / 2, box.y + box.height / 2)
    under.scale(larger, larger)
    if (day.classList.contains('call')) {
      under.fillStyle = light ? getComputedStyle(day, '::after').backgroundColor : '#b4b8ba'
      outline(under, box.width * 0.76, box.height - 4)
      under.fill()
      if (!light) {
        // the same light as on .d.call::after
        const wide = box.width * 0.76,
          high = box.height - 4,
          x = wide * -0.16,
          y = high * -0.24,
          far = Math.hypot(wide * 0.66, high * 0.74)
        const shine = under.createRadialGradient(x, y, 0, x, y, far * 0.46)
        shine.addColorStop(0, 'rgba(255,255,255,.35)')
        shine.addColorStop(1, 'rgba(255,255,255,0)')
        under.fillStyle = shine
        under.fill()
      }
    }
    under.font = `${look.fontWeight} ${look.fontSize} ${look.fontFamily}`
    under.fillStyle = look.color
    under.textAlign = 'center'
    under.textBaseline = 'middle'
    under.fillText(day.textContent ?? '', 0, 1)
    under.restore()
  }
  bend(under.getImageData(0, 0, wide, high), glass.picture, glass.bends, {
    width,
    height,
    scale,
    margin: MARGIN,
    stretch: stretchOf(spring),
    ground: light ? [222, 224, 223] : [7, 7, 7],
    split: !light,
  })
  context.putImageData(glass.picture, 0, 0)
}

/** The outline of a pebble around the zero point. */
function outline(context: CanvasRenderingContext2D, width: number, height: number) {
  const turns = [Math.PI, -Math.PI / 2, 0, Math.PI / 2]
  const order = [0, 1, 2, 3]
  context.beginPath()
  for (const index of order) {
    const [cx, cy, rx, ry] = quarters[index]
    context.ellipse(
      (cx - 0.5) * width,
      (cy - 0.5) * height,
      rx * width,
      ry * height,
      0,
      turns[index],
      turns[index] + Math.PI / 2,
    )
  }
  context.closePath()
}

function stepLens(lens: HTMLElement, spring: Spring, time: number) {
  const passed = Math.max(0.1, Math.min(6, (time - spring.past) / (1000 / 60)))
  spring.past = time
  ;[spring.x, spring.vx] = springStep(spring.x, spring.to.x, spring.vx, passed)
  ;[spring.y, spring.vy] = springStep(spring.y, spring.to.y, spring.vy, passed)
  const rest =
    Math.abs(spring.to.x - spring.x) + Math.abs(spring.to.y - spring.y) + Math.abs(spring.vx) + Math.abs(spring.vy) <
    0.08
  if (rest) Object.assign(spring, spring.to, { vx: 0, vy: 0 })
  lens.style.transform = `translate(${spring.x.toFixed(2)}px, ${spring.y.toFixed(2)}px) scale(${stretchOf(spring)
    .map(value => value.toFixed(3))
    .join(', ')})`
  spring.frame = rest || !lens.isConnected ? 0 : requestAnimationFrame(next => stepLens(lens, spring, next))
}

// A neutral centre keeps the date legible. The rounded edge bends the backdrop along its normal.
/* The rim of the glass: a thin film gets thicker towards the edge, so red, green and blue light add up and cancel at
   different depths. That gives fine coloured lines along the outline, as on a drop of oil or a soap bubble. */
type Rim = { key: string; picture: ImageData; light: number; dots: { at: number; angle: number; strength: number }[] }
const rims = new WeakMap<HTMLCanvasElement, Rim>()

/** With turn the light goes on to where it comes from now. Says whether it is still on its way. */
function drawRim(
  canvas: HTMLCanvasElement,
  width: number,
  height: number,
  light: boolean,
  turn?: { time: number; passed: number },
) {
  const scale = Math.min(3, Math.max(2, devicePixelRatio || 1)),
    key = [width, height, scale, light].join()
  const context = canvas.getContext('2d')
  if (!width || !height || !context) return false
  let rim = rims.get(canvas)
  if (rim?.key === key && !turn) return false
  if (rim?.key !== key) {
    canvas.width = Math.round(width * scale)
    canvas.height = Math.round(height * scale)
    rim = {
      key,
      picture: context.createImageData(canvas.width, canvas.height),
      light: rim?.light ?? Math.PI / 4,
      dots: [],
    }
    const band = 3.6
    for (let y = 0; y < canvas.height; y++)
      for (let x = 0; x < canvas.width; x++) {
        const cx = (x + 0.5) / scale - width / 2,
          cy = (y + 0.5) / scale - height / 2
        const depth = depthIn((x + 0.5) / scale, (y + 0.5) / scale, width, height)
        if (depth <= 0 || depth >= band) continue
        const angle = Math.atan2(cy / height, cx / width),
          slope = 1 - depth / band
        const [red, green, blue] = filmColour(slope, 0.16 * Math.sin(angle * 2 + 0.6)) // the drop is not quite even
        const low = Math.min(red, green, blue),
          range = Math.max(red, green, blue) - low
        const shade = light ? 150 : 255,
          base = light ? 0.06 : 0.42,
          at = (y * canvas.width + x) * 4
        rim.picture.data.set(
          [red, green, blue].map(value => shade * (base + ((1 - base) * (value - low)) / (range || 1))),
          at,
        )
        rim.dots.push({
          at,
          angle,
          strength: 255 * range * Math.sqrt(slope) * Math.min(1, depth * scale) * (light ? 0.4 : 0.56),
        })
      }
    rims.set(canvas, rim)
  }
  const before = rim.light
  if (turn) rim.light = turnLight(rim.light, canvas.getBoundingClientRect(), turn.time, turn.passed)
  // The glass shines towards the light and on the opposite side.
  for (const { at, angle, strength } of rim.dots)
    rim.picture.data[at + 3] = strength * (0.1 + 0.9 * Math.cos(angle - rim.light) ** 4)
  context.putImageData(rim.picture, 0, 0)
  return rim.light !== before
}

function updateRefraction(image: SVGFEImageElement, width: number, height: number) {
  if (
    !width ||
    !height ||
    (image.getAttribute('width') === String(width) && image.getAttribute('height') === String(height))
  )
    return
  const canvas = document.createElement('canvas')
  canvas.width = width
  canvas.height = height
  const context = canvas.getContext('2d')
  if (!context) return
  const map = context.createImageData(width, height)
  const band = Math.min(9, height / 3)
  const distance = (x: number, y: number) => -Math.min(band * 2, depthIn(x, y, width, height))
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      const px = x + 0.5,
        py = y + 0.5
      const depth = -distance(px, py)
      const offset = (y * width + x) * 4
      let red = 128,
        green = 128
      if (depth > 0 && depth < band) {
        const dx = distance(px + 0.5, py) - distance(px - 0.5, py)
        const dy = distance(px, py + 0.5) - distance(px, py - 0.5)
        const strength = (127 * (1 - depth / band) ** 2) / (Math.hypot(dx, dy) || 1)
        red += dx * strength
        green += dy * strength
      }
      map.data.set([red, green, 128, 255], offset)
    }
  }
  context.putImageData(map, 0, 0)
  image.setAttribute('href', canvas.toDataURL())
  image.setAttribute('width', String(width))
  image.setAttribute('height', String(height))
}
