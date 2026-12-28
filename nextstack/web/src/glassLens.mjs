/* The glass of the calendar for browsers that cannot bend what is behind an element (Safari, every browser on the iPhone, Firefox).
   What lies under the glass is drawn again and bent at the rim, by the same rule as the filter that Chrome uses. */

export const BAND = 9 // how deep the rim bends, in pixels of the page
const BEND = [14, 12.5, 11] // red, green and blue bend a little differently, as in real glass

/** Where the light of every pixel of the rim comes from: a step for each pixel, in pixels of the page. Nothing for the clear middle. */
export function bends(width, height, scale, depthIn, deepest = BAND) {
  const columns = Math.round(width * scale),
    rows = Math.round(height * scale),
    band = Math.min(deepest, height / 3)
  const deep = (x, y) => Math.min(band * 2, depthIn(x, y, width, height))
  const rim = []
  for (let row = 0; row < rows; row++)
    for (let column = 0; column < columns; column++) {
      const x = (column + 0.5) / scale,
        y = (row + 0.5) / scale,
        depth = deep(x, y)
      // The outermost pixels are covered in part, or the edge would have teeth.
      const edge = Math.min(1, depth * scale + 0.5)
      if (!(edge > 0 && depth < band)) continue
      const dx = deep(x + 0.5, y) - deep(x - 0.5, y),
        dy = deep(x, y + 0.5) - deep(x, y - 0.5)
      const strength = (0.5 * (1 - Math.max(0, depth) / band) ** 2) / (Math.hypot(dx, dy) || 1)
      rim.push({
        depth,
        nx: -dx / (Math.hypot(dx, dy) || 1),
        ny: -dy / (Math.hypot(dx, dy) || 1),
        at: (row * columns + column) * 4,
        x,
        y,
        edge,
        dx: dx * strength,
        dy: dy * strength,
      })
    }
  return { columns, rows, rim }
}

/** source: a picture of what is under the glass with `margin` pixels of the page around it. Fills `target`, a picture of the glass itself.
    stretch: the glass is drawn out while it runs, and its picture with it. ground: the colour behind everything. */
export function bend(
  source,
  target,
  { rim },
  { width, height, scale, margin, stretch = [1, 1], ground, split = true },
) {
  const from = source.data,
    to = target.data
  to.fill(0)
  const pixel = (x, y) => {
    const column = Math.round((x + margin) * scale - 0.5),
      row = Math.round((y + margin) * scale - 0.5)
    return column < 0 || row < 0 || column >= source.width || row >= source.height
      ? -1
      : (row * source.width + column) * 4
  }
  const seen = [0, 0, 0]
  for (const { at, x, y, edge, dx, dy } of rim) {
    const px = width / 2 + (x - width / 2) * stretch[0],
      py = height / 2 + (y - height / 2) * stretch[1]
    const own = pixel(px, py)
    // What is under this pixel must not be seen twice, so it is covered wherever something is.
    let cover = own < 0 ? 0 : from[own + 3] / 255
    for (let channel = 0; channel < 3; channel++) {
      const step = split ? BEND[channel] : 13,
        other = pixel(px + dx * step, py + dy * step)
      const alpha = other < 0 ? 0 : from[other + 3] / 255
      seen[channel] = other < 0 ? ground[channel] : from[other + channel] * alpha + ground[channel] * (1 - alpha)
      cover = Math.max(cover, alpha)
    }
    if (!cover) continue
    for (let channel = 0; channel < 3; channel++)
      to[at + channel] = (seen[channel] - ground[channel] * (1 - cover)) / cover
    to[at + 3] = cover * edge * 255
  }
}

/** How deep a point lies under the edge of a drop with round ends. */
export function capsule(x, y, width, height) {
  const radius = Math.min(width, height) / 2
  const cx = Math.max(radius, Math.min(width - radius, x)),
    cy = Math.max(radius, Math.min(height - radius, y))
  return radius - Math.hypot(x - cx, y - cy)
}

/** The same for a pane with round corners. */
export const pane = radius => (x, y, width, height) => {
  const dx = Math.abs(x - width / 2) - width / 2 + radius,
    dy = Math.abs(y - height / 2) - height / 2 + radius
  return radius - Math.hypot(Math.max(0, dx), Math.max(0, dy)) - Math.min(0, Math.max(dx, dy))
}

/** The colours of a thin film at a slope of the rim (0 inside, 1 at the very edge): red, green and blue add up and cancel at different depths. */
export function filmColour(slope, uneven) {
  const thick = 0.35 + 1.25 * slope * slope + uneven
  return [1, 0.82, 0.69].map(wave => 0.5 - 0.5 * Math.cos((2 * Math.PI * thick) / wave))
}

/** The same as bend for a picture without holes: the whole glass is filled, the middle as it is, the rim bent and smooth.
    clear: only what the bend has brought to a place is drawn, the rest stays empty and the page is seen through it. day: it is dark on light. */
export function bendWhole(
  source,
  target,
  { columns, rows, rim },
  { scale, margin, power, clear = false, day = false },
) {
  const from = source.data,
    to = target.data,
    wide = source.width,
    first = Math.round(margin * scale)
  for (let row = 0; row < rows && !clear; row++) {
    const start = ((row + first) * wide + first) * 4
    to.set(from.subarray(start, start + columns * 4), row * columns * 4)
  }
  for (const { at, x, y, edge, dx, dy } of rim) {
    let change = 0
    for (let channel = 0; channel < 3; channel++) {
      const step = (13.4 - channel * 0.5) * power // the colours part a little
      const px = Math.max(0, Math.min(wide - 2, (x + dx * step + margin) * scale - 0.5)),
        py = Math.max(0, Math.min(source.height - 2, (y + dy * step + margin) * scale - 0.5))
      const column = Math.floor(px),
        line = Math.floor(py),
        right = px - column,
        down = py - line,
        place = (line * wide + column) * 4 + channel
      to[at + channel] =
        (from[place] * (1 - right) + from[place + 4] * right) * (1 - down) +
        (from[place + wide * 4] * (1 - right) + from[place + wide * 4 + 4] * right) * down
      if (clear)
        change = Math.max(
          change,
          (day ? -1 : 1) *
            (to[at + channel] -
              from[
                (Math.min(source.height - 1, Math.floor((y + margin) * scale)) * wide +
                  Math.min(wide - 1, Math.floor((x + margin) * scale))) *
                  4 +
                  channel
              ]),
        )
    }
    if (clear) to[at + 3] = 255 * edge * Math.min(1, Math.max(0, change - 1) / 9)
  }
}

/** Light on a long drop, laid over its bent rim. It is a spot, not a line: it lies on the upper edge at `from` (0 left, 1 right),
    and comes out on the lower edge across from it. */
export function film(picture, { rim }, { width, height, from, day, strength = 1 }) {
  const to = picture.data,
    deep = 4.5,
    spot = height * 0.95
  for (const { at, x, edge, depth, nx, ny } of rim) {
    if (depth >= deep) continue
    const slope = 1 - Math.max(0, depth) / deep
    const near = Math.exp(-(((x - from * width) / spot) ** 2)),
      across = Math.exp(-(((x - (1 - from) * width) / spot) ** 2))
    const side = Math.max(0, nx * (from - 0.5)) * 0.8 // the end of the drop on the side of the light
    const glow = Math.max(0, -ny) * near + Math.max(0, ny) * across * 0.75 + side
    if (glow < 0.01) continue
    const colour = filmColour(slope, 0.16 * Math.sin((x / height) * 1.7 + from * 3))
    const alpha = Math.min(0.85, strength * glow * slope ** 1.4 * (day ? 0.75 : 0.7)),
      had = to[at + 3] / 255,
      own = had < 1 ? alpha * edge : alpha,
      all = own + had * (1 - own)
    for (let channel = 0; channel < 3; channel++) {
      const shine = day ? 255 - 95 * (1 - colour[channel]) : 130 + 125 * colour[channel]
      to[at + channel] = (shine * own + to[at + channel] * had * (1 - own)) / all
    }
    to[at + 3] = all * 255
  }
}

const FAR = 210 // the spring pulls no harder than from here, so a far tab does not shoot the drop off
const FADE = 0.193,
  SWING = 0.17 // how soon it settles and how fast it swings, in a sixtieth of a second

/** A springy drop after some time: its new place and speed. passed: how many sixtieths of a second have gone.
    This is the exact way of a damped spring, so it is the same on a fast screen, on a slow one and when frames are lost. */
export function spring(at, to, speed, passed) {
  for (let left = passed; left > 1e-6; left -= 0.5) {
    // in small parts, because the pull of a far tab is held back
    const time = Math.min(0.5, left),
      goal = at + Math.max(-FAR, Math.min(FAR, to - at)),
      off = at - goal
    const side = (speed + FADE * off) / SWING,
      fade = Math.exp(-FADE * time),
      cos = Math.cos(SWING * time),
      sin = Math.sin(SWING * time)
    const rest = (off * cos + side * sin) * fade
    speed = fade * SWING * (side * cos - off * sin) - FADE * rest
    at = goal + rest
  }
  return [at, speed]
}

/** Past the end a thing follows the hand less and less and never goes further than limit. */
export function rubber(past, limit) {
  return Math.sign(past) * limit * (1 - 1 / ((Math.abs(past) * 0.55) / limit + 1))
}

/** A place that is held between two ends and gives a little behind them. */
export function within(at, from, to, limit = 26) {
  return at < from ? from + rubber(at - from, limit) : at > to ? to + rubber(at - to, limit) : at
}
