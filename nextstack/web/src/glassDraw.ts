import { type Bends, bends, bendWhole, film, pane } from './glassLens.mjs'

/** A piece of glass with round corners. Lengths are pixels of the page, scale turns them into dots of the screen. */
export type Glass = {
  width: number
  height: number
  scale: number
  radius: number
  margin: number // the sheet shows this much of the page around the glass
  deep: number // how far from the edge it bends
  power: number
  clear: boolean // only what the bend changes is drawn, the middle stays empty
  day: boolean
  light: number // where the light stands along the upper edge, 0 to 1
  strength: number // of the light
}

/* The same rule as in glassLens.mjs (bends, bendWhole, film), counted by the graphics card: a phone does it sixty times a second. */
const RULE = `precision highp float;
uniform sampler2D under;
uniform vec2 size, sheet;
uniform float rows, scale, radius, margin, deep, power, clear, day, light, strength;
float inside(vec2 p) {
  vec2 d = abs(p - size * .5) - size * .5 + radius;
  return min(deep * 2., radius - length(max(d, 0.)) - min(0., max(d.x, d.y)));
}
vec3 page(vec2 p) { return texture2D(under, (p + margin) / sheet).rgb; }
void main() {
  vec2 p = vec2(gl_FragCoord.x, rows - gl_FragCoord.y) / scale;
  float depth = inside(p), edge = min(1., depth * scale + .5);
  if (edge <= 0.) { gl_FragColor = vec4(0.); return; }
  float cover = 1. - clear;                       // the colour is kept multiplied by it
  vec3 own = page(p), seen = own * cover;
  if (depth < deep) {
    vec2 inward = vec2(inside(p + vec2(.5, 0.)) - inside(p - vec2(.5, 0.)), inside(p + vec2(0., .5)) - inside(p - vec2(0., .5)));
    inward /= max(length(inward), 1e-4);
    float turn = 1. - max(0., depth) / deep, bend = .5 * turn * turn * power;
    seen = vec3(page(p + inward * bend * 13.4).r, page(p + inward * bend * 12.9).g, page(p + inward * bend * 12.4).b);
    if (clear > .5) {
      vec3 change = (seen - own) * (1. - 2. * day) * 255.;
      cover = clamp((max(change.r, max(change.g, change.b)) - 1.) / 9., 0., 1.);
    }
    seen *= cover;
    if (depth < 4.5) {
      float slope = 1. - max(0., depth) / 4.5, spot = size.y * .95;
      float near = (p.x - light * size.x) / spot, across = (p.x - (1. - light) * size.x) / spot;
      float glow = max(0., inward.y) * exp(-near * near) + max(0., -inward.y) * exp(-across * across) * .75 + max(0., -inward.x * (light - .5)) * .8;
      vec3 colour = .5 - .5 * cos(6.2831853 * (.35 + 1.25 * slope * slope + .16 * sin(p.x / size.y * 1.7 + light * 3.)) / vec3(1., .82, .69));
      vec3 shine = mix((130. + 125. * colour) / 255., 1. - (95. / 255.) * (1. - colour), day);
      float alpha = min(.85, strength * glow * pow(slope, 1.4) * mix(.7, .75, day));
      seen = shine * alpha + seen * (1. - alpha);
      cover = alpha + cover * (1. - alpha);
    }
  }
  gl_FragColor = vec4(seen, cover) * edge;
}`

type Card = { gl: WebGLRenderingContext; at: Record<string, WebGLUniformLocation | null> }
let card: Card | null | undefined // one for all the glass of the page: a browser gives only a few

function start(): Card | null {
  const canvas = document.createElement('canvas')
  const gl = canvas.getContext('webgl', {
    alpha: true,
    premultipliedAlpha: true,
    antialias: false,
    depth: false,
    powerPreference: 'low-power',
  })
  if (!gl) return null
  const program = gl.createProgram()!
  for (const [kind, text] of [
    [gl.VERTEX_SHADER, 'attribute vec2 place; void main() { gl_Position = vec4(place, 0., 1.); }'],
    [gl.FRAGMENT_SHADER, RULE],
  ] as const) {
    const shader = gl.createShader(kind)!
    gl.shaderSource(shader, text)
    gl.compileShader(shader)
    gl.attachShader(program, shader)
  }
  gl.linkProgram(program)
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return null
  // biome-ignore lint/correctness/useHookAtTopLevel: a function of WebGL, not of React
  gl.useProgram(program)
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer())
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW)
  gl.enableVertexAttribArray(0)
  gl.bindAttribLocation(program, 0, 'place')
  gl.vertexAttribPointer(gl.getAttribLocation(program, 'place'), 2, gl.FLOAT, false, 0, 0)
  gl.bindTexture(gl.TEXTURE_2D, gl.createTexture())
  for (const [name, value] of [
    [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE],
    [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE],
    [gl.TEXTURE_MIN_FILTER, gl.LINEAR],
    [gl.TEXTURE_MAG_FILTER, gl.LINEAR],
  ])
    gl.texParameteri(gl.TEXTURE_2D, name, value)
  // The card may be taken away, for example when the phone sleeps. Then the next frame begins anew.
  canvas.addEventListener(
    'webglcontextlost',
    () => {
      card = undefined
    },
    { once: true },
  )
  const names = [
    'size',
    'sheet',
    'rows',
    'scale',
    'radius',
    'margin',
    'deep',
    'power',
    'clear',
    'day',
    'light',
    'strength',
  ]
  return { gl, at: Object.fromEntries(names.map(name => [name, gl.getUniformLocation(program, name)])) }
}

const shapes = new WeakMap<HTMLCanvasElement, { key: string; shape: Bends }>()

/** Draw the glass on its canvas. sheet: what lies under it, with the margin around. */
export function drawGlass(to: CanvasRenderingContext2D, sheet: CanvasRenderingContext2D, glass: Glass) {
  const { width, height, scale, radius, margin, deep, power, clear, day, light, strength } = glass
  const columns = Math.round(width * scale),
    rows = Math.round(height * scale),
    wide = sheet.canvas.width,
    high = sheet.canvas.height
  if (to.canvas.width !== columns || to.canvas.height !== rows) {
    to.canvas.width = columns
    to.canvas.height = rows
  }
  if (card === undefined) card = start()
  if (!card) {
    // Without a graphics card the processor does it.
    const key = [width, height, scale, radius, deep].join()
    let known = shapes.get(to.canvas)
    if (known?.key !== key)
      shapes.set(to.canvas, (known = { key, shape: bends(width, height, scale, pane(radius), deep) }))
    const picture = to.createImageData(columns, rows)
    bendWhole(sheet.getImageData(0, 0, wide, high), picture, known.shape, { scale, margin, power, clear, day })
    film(picture, known.shape, { width, height, from: light, day, strength })
    to.putImageData(picture, 0, 0)
    return
  }
  const { gl, at } = card,
    own = gl.canvas as HTMLCanvasElement
  if (own.width < columns || own.height < rows) {
    own.width = Math.max(own.width, columns + 64)
    own.height = Math.max(own.height, rows + 16)
  }
  gl.viewport(0, 0, columns, rows)
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, sheet.canvas)
  gl.uniform2f(at.size, width, height)
  gl.uniform2f(at.sheet, wide / scale, high / scale)
  for (const [name, value] of Object.entries({
    rows,
    scale,
    radius,
    margin,
    deep,
    power,
    clear: clear ? 1 : 0,
    day: day ? 1 : 0,
    light,
    strength,
  }))
    gl.uniform1f(at[name], value)
  gl.drawArrays(gl.TRIANGLES, 0, 3)
  to.clearRect(0, 0, columns, rows)
  to.drawImage(own, 0, own.height - rows, columns, rows, 0, 0, columns, rows)
}

/** The light of a press inside the glass: a wide soft spot without an edge. x, y: from the corner of the glass. */
export function drawPress(
  to: CanvasRenderingContext2D,
  { width, height, scale, radius, day }: Pick<Glass, 'width' | 'height' | 'scale' | 'radius' | 'day'>,
  x: number,
  y: number,
  amount: number,
) {
  const wide = Math.max(48, Math.min(120, width * 0.4)),
    spot = to.createRadialGradient(x, y, 0, x, y, wide)
  for (const [at, part] of [
    [0, 1],
    [0.35, 0.68],
    [0.7, 0.2],
    [1, 0],
  ])
    spot.addColorStop(at, `rgba(255,255,255,${(part * amount * (day ? 0.42 : 0.1)).toFixed(4)})`)
  to.save()
  to.setTransform(scale, 0, 0, scale, 0, 0)
  to.fillStyle = spot
  to.beginPath()
  to.roundRect(0, 0, width, height, radius)
  to.fill()
  to.restore()
}
