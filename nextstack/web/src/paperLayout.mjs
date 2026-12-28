/* Places for the map of papers. The length of a line is the difference of its two papers, and papers without a line stand at least as far
   as the way between them through the others. A sheet has two dimensions and names need room, so this holds as well as it can, not exactly. */
// Chosen on a real library: the places agree with the similarities, and the sheet is filled evenly.
const SHORT = 0.15,
  LONG = 1.2 // lines: from the strongest to the weakest, in average distances between papers
const APART = 0.4,
  FAR = 2.2 // papers without a line: how loudly they push each other away, and up to what distance
const CALM = 0.08 // a slight pull to the middle, so that groups do not line up along the edges
const WIDER = 1.3 // a wide sheet with empty sides: how far the map may be drawn out to them

/** edges: closeness from 0 (the weakest line of the map) to 1 (the strongest). */
export function layout({ nodes, edges }, { width = 630, height = 534 } = {}) {
  if (!nodes.length) return new Map()
  const groups = [...new Set(nodes.map(node => node.group_id ?? null))]
  const centre = groups.map((_, index) => {
    const angle = (index / groups.length) * Math.PI * 2 - 2.2,
      away = groups.length > 1 ? 0.27 : 0
    return { x: width / 2 + Math.cos(angle) * width * away, y: height / 2 + Math.sin(angle) * height * away }
  })
  // Sections are only where the search for the places begins.
  const spots = nodes.map((node, index) => {
    const home = centre[groups.indexOf(node.group_id ?? null)],
      angle = index * 2.399963,
      far = 18 + 9 * Math.sqrt(index)
    // The box holds the point and the name under it.
    return { x: home.x + Math.cos(angle) * far, y: home.y + Math.sin(angle) * far, w: (node.label ?? 70) + 18, h: 52 }
  })
  const place = new Map(nodes.map((node, index) => [node.id, index])),
    room = Math.sqrt((width * height) / nodes.length)
  const lines = nodes.map(() => new Map())
  for (const { source, target, closeness } of edges) {
    const a = place.get(source),
      b = place.get(target)
    if (a === undefined || b === undefined) continue
    const length = room * (SHORT + LONG * (1 - Math.max(0, Math.min(1, closeness))))
    lines[a].set(b, length)
    lines[b].set(a, length)
  }
  const ways = lines.map((_, from) => shortest(lines, from)),
    most = room * FAR
  const rounds = nodes.length > 300 ? 40 : 300
  const settle = down => {
    const crowded = part(spots, down)
    for (const spot of spots) {
      spot.x = Math.max(spot.w / 2 + 6, Math.min(width - spot.w / 2 - 6, spot.x))
      spot.y = Math.max(34, Math.min(height - 48, spot.y))
    }
    return crowded
  }
  for (let round = 0; round < rounds; round++) {
    spots.forEach((spot, i) => {
      // Every other paper says where this one should stand, the near ones louder.
      let weight = CALM,
        x = (width / 2) * weight,
        y = (height / 2) * weight
      spots.forEach((other, j) => {
        if (i === j) return
        const line = lines[i].get(j),
          wish = line ?? Math.min(ways[i][j], most)
        const dx = spot.x - other.x,
          dy = spot.y - other.y,
          length = Math.hypot(dx, dy) || 1
        if (line === undefined && length > wish) return
        const voice = (line === undefined ? APART : 1) * (room / wish) ** 2
        x += voice * (other.x + (dx / length) * wish)
        y += voice * (other.y + (dy / length) * wish)
        weight += voice
      })
      spot.x = x / weight
      spot.y = y / weight
    })
    if (round > rounds * 0.6) settle()
  }
  // On a narrow sheet the sides are in the way, so in the end names move only up and down.
  for (let round = 0; round < (nodes.length > 300 ? 60 : 600) && settle(round > 200); round++);
  const middle = width / 2
  const wider = Math.max(
    1,
    Math.min(WIDER, ...spots.map(spot => (middle - spot.w / 2 - 6) / Math.max(1, Math.abs(spot.x - middle)))),
  )
  return new Map(
    nodes.map((node, index) => [node.id, { x: middle + (spots[index].x - middle) * wider, y: spots[index].y }]),
  )
}

/** Lengths of the shortest ways from one paper to all others. */
function shortest(lines, from) {
  const far = lines.map(() => Infinity),
    queue = [from]
  far[from] = 0
  for (const at of queue)
    for (const [to, length] of lines[at])
      if (far[at] + length < far[to]) {
        far[to] = far[at] + length
        queue.push(to)
      }
  return far
}

/** Boxes that overlap move apart along the shorter way. Says whether there were any. */
function part(spots, down) {
  let crowded = false
  for (let i = 0; i < spots.length; i++)
    for (let j = i + 1; j < spots.length; j++) {
      const a = spots[i],
        b = spots[j],
        dx = b.x - a.x,
        dy = b.y - a.y
      const overX = (a.w + b.w) / 2 - Math.abs(dx),
        overY = (a.h + b.h) / 2 - Math.abs(dy)
      if (overX <= 0.5 || overY <= 0.5) continue
      crowded = true
      if (overX < overY && !down) {
        const move = overX * 0.26 * (dx < 0 ? -1 : 1)
        a.x -= move
        b.x += move
      } else {
        const move = overY * 0.26 * (dy < 0 ? -1 : 1)
        a.y -= move
        b.y += move
      }
    }
  return crowded
}
