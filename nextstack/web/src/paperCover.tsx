import { useEffect, useRef, useState } from 'react'

const joints = new Set([
  'of',
  'for',
  'in',
  'on',
  'to',
  'via',
  'with',
  'by',
  'from',
  'at',
  'as',
  'through',
  'under',
  'using',
  'в',
  'на',
  'для',
  'с',
  'из',
  'по',
  'через',
])

/** What people call the article: the method before the colon, or the title up to its first "for", "via", "in". */
export function shortTitle(title: string) {
  const clean = title
    .replace(/\$[^$]*\$/g, '')
    .replace(/\s+/g, ' ')
    .trim()
  const [head] = clean.split(/:|[—–?]\s|\s[-—–]\s/)
  if (head.length <= 32) return head
  const words = head.split(' ')
  const joint = words.findIndex((word, index) => index > 0 && joints.has(word.toLowerCase()))
  const name = (joint > 0 ? words.slice(0, joint).join(' ') : head).split(', ')[0]
  return name.length <= 48 ? name : name.slice(0, name.lastIndexOf(' ', 47)) + '…'
}

const pause = () => new Promise<void>(next => requestAnimationFrame(() => setTimeout(next)))

/** The path of one point under a simple formula. The title sets the numbers, so every article has its own figure.
    A larger picture is the same figure with more points, not a stretched one. */
async function drawFigure(name: string, WIDTH: number) {
  const HEIGHT = Math.round(WIDTH * 0.625),
    size = WIDTH / 640
  const canvas = document.createElement('canvas')
  canvas.width = WIDTH
  canvas.height = HEIGHT
  const context = canvas.getContext('2d')
  if (!context) return ''
  let seed = [...name].reduce((sum, letter) => Math.imul(sum ^ letter.charCodeAt(0), 16777619), 2166136261) >>> 0
  const random = () => {
    seed = (seed + 0x6d2b79f5) >>> 0
    let value = Math.imul(seed ^ (seed >>> 15), seed | 1)
    value ^= value + Math.imul(value ^ (value >>> 7), value | 61)
    return ((value ^ (value >>> 14)) >>> 0) / 4294967296
  }
  let a = 0,
    b = 0,
    c = 0,
    d = 0,
    x = 0,
    y = 0
  const step = () => {
    const next = Math.sin(a * y) + c * Math.cos(a * x)
    y = Math.sin(b * x) + d * Math.cos(b * y)
    x = next
  }
  let box = [0, 0, 0, 0]
  // Some numbers give a few dots or an even cloud. Take the first figure with a shape.
  for (let attempt = 0; attempt < 40; attempt++) {
    const pick = (from: number, to: number) => (from + random() * (to - from)) * (random() < 0.5 ? -1 : 1)
    a = pick(1.3, 2)
    b = pick(1.3, 2)
    c = pick(0.4, 1.3)
    d = pick(0.4, 1.3)
    x = y = 0.1
    for (let i = 0; i < 100; i++) step()
    const cells = new Set<number>()
    box = [9, 9, -9, -9]
    for (let i = 0; i < 6000; i++) {
      step()
      box = [Math.min(box[0], x), Math.min(box[1], y), Math.max(box[2], x), Math.max(box[3], y)]
      cells.add(Math.floor((x + 3) * 10) * 100 + Math.floor((y + 3) * 10))
    }
    const share = cells.size / Math.max(1, (box[2] - box[0]) * (box[3] - box[1]) * 100)
    if (cells.size > 260 && share > 0.3 && share < 0.82) break
  }
  const density = new Float32Array(WIDTH * HEIGHT)
  const scale = size * Math.min(350 / (box[2] - box[0]), 350 / (box[3] - box[1]))
  const left = WIDTH * 0.69 - (scale * (box[0] + box[2])) / 2,
    top = HEIGHT * 0.5 - (scale * (box[1] + box[3])) / 2
  const count = Math.round(700000 * size * size)
  for (let i = 0; i < count; i++) {
    if (i % 250000 === 249999) await pause() // a phone must keep scrolling meanwhile
    step()
    const column = Math.floor(left + x * scale),
      row = Math.floor(top + y * scale)
    if (column >= 0 && column < WIDTH && row >= 0 && row < HEIGHT) density[row * WIDTH + column]++
  }
  // Mix every cell with its neighbours: smoke instead of grain.
  for (const near of [1, WIDTH]) {
    const before = density.slice()
    for (let i = near; i < density.length - near; i++)
      density[i] = before[i] * 0.5 + (before[i - near] + before[i + near]) * 0.25
  }
  // A few cells are far brighter than the rest: they must not make everything else dark.
  const filled = density.filter(value => value > 0).sort()
  const bright = Math.log(1 + (filled[Math.floor(filled.length * 0.995)] || 1))
  const image = context.createImageData(WIDTH, HEIGHT)
  for (let i = 0; i < density.length; i++) {
    image.data.fill(255, i * 4, i * 4 + 3)
    image.data[i * 4 + 3] = 235 * Math.min(1, Math.log(1 + density[i]) / bright) ** 1.5
  }
  context.putImageData(image, 0, 0)
  // A picture, not a canvas: the browser may let go of its pixels while the card is far away.
  const blob = await new Promise<Blob | null>(done => canvas.toBlob(done))
  canvas.width = 0
  return blob ? URL.createObjectURL(blob) : ''
}

let queue = Promise.resolve()
/** Ready figures by title and size, so that the way back to the library does not draw them again. */
const figures = new Map<string, string>()

/** The cover of an article without a presentation: its short name and its own figure. */
export function PaperCover({ title, draw }: { title: string; draw: boolean }) {
  const place = useRef<HTMLImageElement>(null)
  const [figure, setFigure] = useState({ title: '', src: '' })
  useEffect(() => {
    if (!draw || !place.current || figure.title === title) return
    // As many points as the screen really has under the card, so that nothing is stretched on a phone.
    const points = place.current.clientWidth * devicePixelRatio
    const width = Math.min(1280, Math.max(640, Math.ceil(points / 80) * 80)),
      key = width + ' ' + title
    let gone = false
    const show = () => {
      if (!gone) setFigure({ title, src: figures.get(key) ?? '' })
    }
    if (figures.has(key)) {
      show()
      return
    }
    // One figure at a time with a pause between them, so that scrolling stays smooth.
    queue = queue
      .then(async () => {
        if (gone) return
        await pause()
        if (gone) return
        if (!figures.has(key)) {
          const src = await drawFigure(title, width)
          if (src) figures.set(key, src)
        }
        show()
      })
      .catch(() => {})
    return () => {
      gone = true
    }
  }, [draw, title, figure.title])
  return (
    <>
      <img
        ref={place}
        src={figure.src || undefined}
        alt=""
        aria-hidden="true"
        draggable={false}
        decoding="async"
        onLoad={event => event.currentTarget.classList.add('on')}
      />
      <span className="cover-title" aria-hidden="true">
        {shortTitle(title)}
      </span>
    </>
  )
}
