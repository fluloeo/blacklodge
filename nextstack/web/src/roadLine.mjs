/* The road of Roadmap: a line that wanders a little, and the ways of people beside it. */

/** Long smooth swings between -1 and 1 that never quite repeat. The same place always gets the same value. */
export const swing = (distance, size, seed) =>
  0.82 * Math.sin((2 * Math.PI * distance) / size + seed * 2.4) +
  0.18 * Math.sin((2 * Math.PI * distance) / (size * 0.62) + seed * 4.1)

const LAYERS = 7

/** The straight route: rows that turn round at the ends (a snake), or one column. */
function route(points, { narrow, rowHeight, tail }) {
  const parts = points.slice(1).map((to, index) => {
    const from = points[index]
    if (narrow || from.row === to.row) return { length: Math.hypot(to.x - from.x, to.y - from.y), from, to }
    return { length: (Math.PI * rowHeight) / 2, from, to, turn: from.row % 2 ? -1 : 1, radius: rowHeight / 2 }
  })
  const last = points.at(-1)
  const end = narrow ? { x: last.x, y: last.y + tail } : { x: last.x + (last.row % 2 ? -tail : tail), y: last.y }
  return [...parts, { length: tail, from: last, to: end }]
}

function place(part, share) {
  const { from, to, length } = part
  if (!part.turn) {
    const dx = (to.x - from.x) / length,
      dy = (to.y - from.y) / length
    return { x: from.x + (to.x - from.x) * share, y: from.y + (to.y - from.y) * share, nx: -dy, ny: dx }
  }
  const angle = -Math.PI / 2 + Math.PI * share,
    side = part.turn
  // The normal is the direction turned by 90 degrees, as on the straight parts, so that nothing jumps where they meet.
  // A little wider than a circle: the caption of the last stage in the row stays clear of the line.
  return {
    x: from.x + side * Math.cos(angle) * part.radius * 1.24,
    y: from.y + part.radius + Math.sin(angle) * part.radius,
    nx: -Math.cos(angle),
    ny: -side * Math.sin(angle),
  }
}

/** People who share work directly or through someone else: [[a, b], [b, c], [d]] gives [a, b, c] and [d]. */
export function companies(works) {
  const found = []
  for (const work of works) {
    const joined = found.filter(company => company.some(name => work.includes(name)))
    for (const company of joined) found.splice(found.indexOf(company), 1)
    found.push([...new Set([...joined.flat(), ...work])])
  }
  return found
}

/** stages[i] is the list of people of stage i, shared[i] the lists of those who work there together. */
export function road(points, stages, { narrow, rowHeight, tail, shared = [] }) {
  if (!points.length) return { nodes: [], segments: [], at: () => null, ways: [] }
  const parts = route(points, { narrow, rowHeight, tail })
  const starts = [0]
  for (const part of parts) starts.push(starts.at(-1) + part.length)
  const amplitude = narrow ? 5 : 11,
    size = narrow ? 300 : 430
  /** A point of the road at a distance from its start, moved to the side by offset. */
  function spot(distance, offset = 0) {
    let index = parts.findIndex((_, i) => distance <= starts[i + 1])
    if (index < 0) index = parts.length - 1
    const base = place(parts[index], (distance - starts[index]) / parts[index].length)
    const drift = amplitude * swing(distance, size, 1)
    return { x: base.x + base.nx * (drift + offset), y: base.y + base.ny * (drift + offset) }
  }
  const text = ({ x, y }) => `${x.toFixed(2)} ${y.toFixed(2)}`
  function line(from, to, offset = () => 0, size = 24) {
    // Bezier curves that keep the direction where they meet: no corners, however large the screen is.
    const steps = Math.max(1, Math.ceil((to - from) / size)),
      step = (to - from) / steps
    const place = s => spot(s, offset(s))
    const slope = s => {
      const a = place(s - 0.5),
        b = place(s + 0.5)
      return { x: b.x - a.x, y: b.y - a.y }
    }
    const shift = (a, by, length) => ({ x: a.x + by.x * length, y: a.y + by.y * length })
    let result = 'M ' + text(place(from))
    for (let k = 0; k < steps; k++) {
      const s = from + step * k,
        next = s + step
      result += ` C ${text(shift(place(s), slope(s), step / 3))} ${text(shift(place(next), slope(next), -step / 3))} ${text(place(next))}`
    }
    return result
  }

  const names = [...new Set(stages.flat())]
  const grain = narrow ? 4 : 10 // on a phone the way from a stage to the road is short
  // Everyone has a lane beside the road. At a stage with shared work those people come together, the others stay apart.
  const sides = narrow ? [-10, 9, -17, 16, -22, 21, -26, 25] : [-10, 10, -17, 17, -24, 24, -30, 30]
  const lane = name => sides[names.indexOf(name) % sides.length]
  const spots = stages.map((people, i) =>
    Object.fromEntries(
      (shared[i] ?? [])
        .map(company => company.filter(name => people.includes(name)))
        .filter(company => company.length > 1)
        .flatMap(company => {
          const order = [...company].sort((a, b) => lane(a) - lane(b)),
            middle = order.reduce((sum, name) => sum + lane(name), 0) / order.length
          return order.map((name, index) => [
            name,
            middle * 0.45 + (index - (order.length - 1) / 2) * (narrow ? 4.5 : 2.6),
          ])
        }),
    ),
  )
  const ways = names.map((name, index) => {
    // Seen beside the stages of this person. It leaves the road before the first of them and melts back into it after the last.
    const seen = distance =>
      Math.max(
        0,
        ...stages.map((people, i) => {
          if (!people.includes(name)) return 0
          const before = i ? parts[i - 1].length / 2 : 0,
            after = parts[i].length * (i === stages.length - 1 ? 0.9 : 0.5)
          const away = starts[i] - distance
          if (
            away > 0 ? stages[i - 1]?.includes(name) && away <= before : stages[i + 1]?.includes(name) && -away <= after
          )
            return 1
          return Math.max(0, 1 - Math.max(0, Math.abs(away) - 12) / Math.max(1, (away > 0 ? before : after) - 12))
        }),
      )
    /** From the lane to the meeting place and back: 1 at the stage itself, 0 halfway to the next one. */
    const beside = distance => {
      const i = starts.findIndex(
        (start, k) =>
          k < stages.length &&
          Math.abs(distance - start) <= (distance < start ? (parts[k - 1]?.length ?? 0) : parts[k].length) / 2,
      )
      const own = sides[index % sides.length],
        target = spots[i]?.[name]
      if (target === undefined) return own
      const reach = (distance < starts[i] ? (parts[i - 1]?.length ?? 1) : parts[i].length) / 2
      const near = Math.min(1, Math.max(0, 1 - Math.abs(distance - starts[i]) / reach) * 1.15),
        t = near * near * (3 - 2 * near)
      return own + (target - own) * t
    }
    const shift = distance => {
      const t = seen(distance)
      return (beside(distance) + (narrow ? 0.8 : 1.5) * swing(distance, 210, 5 + index)) * t * t * (3 - 2 * t)
    }
    // Transparent layers, each a little shorter than the one under it: together the line has no ends that can be seen.
    // All of them pass through the same points, so they lie exactly on each other.
    const layers = Array.from({ length: LAYERS }, (_, level) => {
      const runs = []
      let start = null
      for (let s = 0; s <= starts.at(-1) + grain; s += grain) {
        const here = s <= starts.at(-1) && seen(s) > level / LAYERS
        if (here) start ??= s
        else if (start !== null) {
          if (s - grain > start) runs.push(line(start, s - grain, shift, grain))
          start = null
        }
      }
      return runs.join(' ')
    })
    return { name, layers }
  })
  return {
    nodes: points.map((_, index) => spot(starts[index])),
    segments: parts.map((_, index) => line(starts[index], starts[index + 1])),
    /** The middle of the part after a stage. */
    at: (index, share = 0.5) => spot(starts[index] + parts[index].length * share),
    ways,
  }
}
