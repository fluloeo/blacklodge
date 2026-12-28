import { type ComponentProps, useEffect, useRef } from 'react'
import { drawGlass, drawPress } from './glassDraw'
import { spring } from './glassLens.mjs'
import { glows, pause, pressed, slideLight, stillGlass, stirred } from './glassLight'
import { isLightTheme } from './workspaceChrome'

const MARGIN = 18
type Place = { x: number; y: number; width: number; height: number }

/** The sheet for what lies under a glass: a whole number of dots around it, so that nothing is blurred. */
function spread(sheet: CanvasRenderingContext2D, width: number, height: number, scale: number) {
  const margin = Math.round(MARGIN * scale) / scale,
    wide = Math.round((width + margin * 2) * scale),
    high = Math.round((height + margin * 2) * scale)
  if (sheet.canvas.width !== wide || sheet.canvas.height !== high) {
    sheet.canvas.width = wide
    sheet.canvas.height = high
  }
  return margin
}

/** One drop of glass for a row of tabs. It lies on the open tab and flows to the next one, and bends everything it passes over:
    the letters, the other tabs, the background of the page. It stands inside the row, after the tabs. */
export function GlassDrop() {
  const drop = useRef<HTMLSpanElement>(null),
    canvas = useRef<HTMLCanvasElement>(null)
  const letters = useRef<HTMLCanvasElement>(null) // stands in the page, so that its letters are as thin as those of the page
  useEffect(() => {
    const lens = drop.current!,
      row = lens.parentElement!,
      context = canvas.current!.getContext('2d')
    const sheet = document.createElement('canvas').getContext('2d'),
      tabs = letters.current!.getContext('2d')
    if (!context || !sheet || !tabs) return
    let frame = 0,
      last = 0,
      past = 0,
      light = 0.3,
      chosen: HTMLElement | null = null,
      open: string | undefined
    let now: Place | null = null,
      speed: Place = { x: 0, y: 0, width: 0, height: 0 } // points in a sixtieth of a second
    let running = false,
      turning = false,
      drawn = ''

    const draw = (time: number) => {
      frame = requestAnimationFrame(draw)
      if (document.hidden) return
      const wanted = row.querySelector<HTMLElement>('button[aria-pressed=true]')
      if (!running && !turning && !stirred(time) && !glows(row, time) && wanted === chosen && time - last < pause())
        return
      const passed = time - past
      last = past = time
      chosen = wanted
      const visible = chosen !== null && getComputedStyle(lens).display !== 'none' && chosen.offsetWidth > 0
      lens.toggleAttribute('data-visible', visible)
      if (!visible) {
        now = null
        return
      }
      const home = row.getBoundingClientRect(),
        box = chosen!.getBoundingClientRect()
      if (box.bottom < -40 || box.top > innerHeight + 40) return
      const to = { x: box.x - home.x + row.scrollLeft, y: box.y - home.y, width: box.width, height: box.height }
      const tab = chosen!.dataset.chip
      if (!now || stillGlass() || (!running && tab === open)) {
        // it only goes with its own tab
        now = to
        speed = { x: 0, y: 0, width: 0, height: 0 }
        running = false
      } else {
        const sixtieths = running ? Math.min(6, passed / (1000 / 60)) : 1 // before the start it stood still
        running = false
        for (const key of ['x', 'y', 'width', 'height'] as const) {
          ;[now[key], speed[key]] = spring(now[key], to[key], speed[key], sixtieths)
          if (Math.abs(speed[key]) < 0.05 && Math.abs(to[key] - now[key]) < 0.2) {
            now[key] = to[key]
            speed[key] = 0
          } else running = true
        }
      }
      open = tab
      // A drop that runs is longer along its way and thinner across it.
      const long = Math.min(22, Math.abs(speed.x) * 0.7),
        thin = Math.min(0.12, Math.abs(speed.x) * 0.004)
      const scale = Math.min(3, Math.max(1, devicePixelRatio || 1)),
        whole = (value: number) => Math.round(value * scale) / scale
      const width = whole(Math.max(now.height, now.width + long)),
        height = whole(now.height * (1 - thin))
      // On whole points of the screen, not of the row: between them the letters would be blurred.
      const x = whole(home.x + now.x + (now.width - width) / 2) - home.x,
        y = whole(home.y + now.y + (now.height - height) / 2) - home.y
      const before = light,
        day = isLightTheme()
      light = slideLight(light, { x: home.x - row.scrollLeft + x, width }, time, passed)
      turning = light !== before

      const margin = spread(sheet, width, height, scale)
      const place = {
        x: home.x - row.scrollLeft + x - margin,
        y: home.y + y - margin,
        width: width + margin * 2,
        height: height + margin * 2,
      }
      drawPage(sheet, scale, place)
      // The tabs are drawn again when something about them may have changed, otherwise only what is behind them.
      const key = [x, y, width, height, scale, day, home.width, Math.floor(time / 1000)].join()
      if (running || stirred(time) || key !== drawn) {
        drawn = key
        spread(tabs, width, height, scale)
        drawTabs(tabs, row, scale, place)
      }
      sheet.setTransform(1, 0, 0, 1, 0, 0)
      sheet.drawImage(tabs.canvas, 0, 0)
      drawGlass(context, sheet, {
        width,
        height,
        scale,
        margin,
        radius: Math.min(width, height) / 2,
        deep: 9,
        power: 1.3,
        clear: false,
        day,
        light,
        strength: 1,
      })
      const lit = pressed(row, time)
      if (lit)
        drawPress(
          context,
          { width, height, scale, radius: Math.min(width, height) / 2, day },
          lit.x - place.x - margin,
          lit.y - place.y - margin,
          lit.amount,
        )
      lens.style.width = width + 'px'
      lens.style.height = height + 'px'
      lens.style.transform = `translate(${x}px, ${y}px)`
    }
    frame = requestAnimationFrame(draw)
    return () => cancelAnimationFrame(frame)
  }, [])
  return (
    <span className="glass-drop" ref={drop} aria-hidden="true">
      <canvas ref={canvas} />
      <canvas className="sheet-under" ref={letters} />
    </span>
  )
}

/** A clear pane of glass as the ground of a panel. The page is seen through it as it is, only the edge bends it, and the light goes round after the pointer. */
export function GlassPane() {
  const canvas = useRef<HTMLCanvasElement>(null)
  useEffect(() => {
    const picture = canvas.current!,
      context = picture.getContext('2d'),
      sheet = document.createElement('canvas').getContext('2d')
    if (!context || !sheet) return
    const inWindow = picture.closest('dialog') !== null // the page is not what lies behind it there
    let frame = 0,
      last = 0,
      light = 0.3,
      turning = false,
      size = ''
    const draw = (time: number) => {
      frame = requestAnimationFrame(draw)
      if (
        document.hidden ||
        (!turning &&
          !stirred(time) &&
          !glows(picture.parentElement!, time) &&
          size === picture.clientWidth + 'x' + picture.clientHeight &&
          time - last < pause())
      )
        return
      const passed = time - last
      last = time
      size = picture.clientWidth + 'x' + picture.clientHeight
      const box = picture.getBoundingClientRect(),
        { width, height } = box,
        day = isLightTheme()
      if (!width || box.bottom < 0 || box.top > innerHeight) {
        turning = false
        return
      }
      const scale = Math.min(3, Math.max(1, devicePixelRatio || 1)),
        radius = Math.min(height / 2, parseFloat(getComputedStyle(picture).borderTopLeftRadius) || 0)
      const before = light
      light = slideLight(light, box, time, passed)
      turning = light !== before
      const margin = spread(sheet, width, height, scale)
      drawPage(
        sheet,
        scale,
        { x: box.x - margin, y: box.y - margin, width: width + margin * 2, height: height + margin * 2 },
        inWindow,
      )
      drawGlass(context, sheet, {
        width,
        height,
        scale,
        margin,
        radius,
        deep: Math.min(16, height / 3),
        power: 3.4,
        clear: true,
        day,
        light,
        strength: 0.7,
      })
      const lit = pressed(picture.parentElement!, time)
      if (lit) drawPress(context, { width, height, scale, radius, day }, lit.x - box.x, lit.y - box.y, lit.amount)
    }
    frame = requestAnimationFrame(draw)
    return () => cancelAnimationFrame(frame)
  }, [])
  return <canvas className="glass-pane" ref={canvas} aria-hidden="true" />
}

/** A field of search on a pane of glass. field: the class of the whole, className: of the input. */
export function SearchField({ field, ...input }: ComponentProps<'input'> & { field?: string }) {
  return (
    <span className={'search-field' + (field ? ' ' + field : '')}>
      <GlassPane />
      <input type="search" {...input} />
    </span>
  )
}

/** The background of the page, as it stands in this place of the window. */
function drawPage(to: CanvasRenderingContext2D, scale: number, place: Place, empty = false) {
  to.setTransform(scale, 0, 0, scale, 0, 0)
  to.fillStyle = getComputedStyle(document.documentElement).backgroundColor
  to.fillRect(0, 0, place.width, place.height)
  to.translate(-place.x, -place.y)
  const fog = document.querySelector<HTMLCanvasElement>('canvas.fog')
  if (fog?.width && !empty) {
    const box = fog.getBoundingClientRect(),
      dots = fog.width / box.width
    to.globalAlpha = fogSeen(place.x + place.width / 2)
    to.drawImage(
      fog,
      (place.x - box.x) * dots,
      (place.y - box.y) * dots,
      place.width * dots,
      place.height * dots,
      place.x,
      place.y,
      place.width,
      place.height,
    )
    to.globalAlpha = 1
  }
}

/** In the light theme the branches are paler under the text: .fog in style.css has the same numbers. */
function fogSeen(x: number) {
  if (!isLightTheme()) return 1
  if (innerWidth < 900) return 0.6
  const side = Math.min(x, innerWidth - x) / innerWidth
  return side > 0.24 ? 0.5 : side < 0.08 ? 1 : 1 - ((side - 0.08) / 0.16) * 0.5
}

/** The tabs, the tint of the glass and the letters, as they stand in this place of the window, on an empty sheet. */
function drawTabs(to: CanvasRenderingContext2D, row: HTMLElement, scale: number, place: Place) {
  to.setTransform(scale, 0, 0, scale, 0, 0)
  to.clearRect(0, 0, place.width, place.height)
  to.translate(-place.x, -place.y)
  const tabs = [...row.querySelectorAll<HTMLElement>('button')]
    .map(tab => ({ tab, box: tab.getBoundingClientRect() }))
    .filter(
      ({ box }) =>
        box.right > place.x && box.x < place.x + place.width && box.bottom > place.y && box.y < place.y + place.height,
    )
  for (const { tab, box } of tabs) {
    to.fillStyle = getComputedStyle(tab).backgroundColor
    to.beginPath()
    to.roundRect(box.x, box.y, box.width, box.height, box.height / 2)
    to.fill()
  }
  to.fillStyle = getComputedStyle(row).getPropertyValue('--tab-drop')
  to.fillRect(place.x, place.y, place.width, place.height)
  for (const { tab } of tabs) {
    const words = document.createTreeWalker(tab, NodeFilter.SHOW_TEXT),
      range = document.createRange()
    while (words.nextNode()) {
      const node = words.currentNode as Text,
        holder = node.parentElement!,
        look = getComputedStyle(holder)
      range.selectNodeContents(node)
      const at = range.getBoundingClientRect(),
        room = holder.getBoundingClientRect()
      to.font = `${look.fontWeight} ${look.fontSize} ${look.fontFamily}`
      to.fillStyle = look.color
      to.globalAlpha = Number(look.opacity)
      to.letterSpacing = look.letterSpacing === 'normal' ? '0px' : look.letterSpacing
      let text = node.data
      if (holder !== tab && look.textOverflow === 'ellipsis' && at.right > room.right + 1) {
        while (text && to.measureText(text + '…').width > room.width) text = text.slice(0, -1)
        text += '…'
      }
      to.fillText(
        text,
        at.x,
        Math.round((at.y + Math.round(to.measureText(text).fontBoundingBoxAscent)) * scale) / scale,
      )
      to.globalAlpha = 1
    }
  }
}
