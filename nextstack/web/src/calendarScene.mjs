// Glass effects from the original blacklodge calendar.
export function startCalendarScene(cv, host, isLight = () => false) {
  const controls = new AbortController()
  const listeners = { signal: controls.signal }
  const g = cv.getContext('2d')
  let W = 0,
    H = 0,
    dpr = 1,
    vis = true,
    hands = [],
    px = null,
    py = null,
    idleT = 0,
    nextHand = performance.now() + 6000
  const rng = seed => () => {
    seed = (seed * 1664525 + 1013904223) >>> 0
    return seed / 4294967296
  }
  function size() {
    const r = host.getBoundingClientRect()
    if (Math.abs(r.width - W) < 1 && Math.abs(r.height - H) < 1) return
    dpr = Math.min(3, devicePixelRatio || 1)
    W = r.width
    H = r.height
    cv.width = Math.round(W * dpr)
    cv.height = Math.round(H * dpr)
    cv.style.width = W + 'px'
    cv.style.height = H + 'px'
  }
  // a hand pressed against the glass from behind: palm, fingers and the ridges of the fingertips
  function addHand(x, y, now, hold) {
    if (hands.length >= 3) return
    const R = rng((Math.random() * 1e9) | 0)
    hands.push({
      x,
      y,
      a: (R() - 0.5) * 0.7 + (x < W / 2 ? -0.15 : 0.15),
      s: 0.75 + R() * 0.35,
      flip: R() < 0.5 ? -1 : 1,
      born: now,
      hold: hold || 3000 + R() * 3000,
      R: R() * 1000,
    })
  }
  function drawHand(h, now, light) {
    const age = now - h.born,
      fin = 1600,
      out = 3200
    let a = age < fin ? age / fin : age < fin + h.hold ? 1 : 1 - (age - fin - h.hold) / out
    if (a <= 0) return age < fin
    a = a * a * (3 - 2 * a)
    const tint = light ? '110,97,79' : '225,225,225',
      ridge = light ? '101,89,72' : '240,240,240'
    g.save()
    g.translate(h.x, h.y)
    g.rotate(h.a)
    g.scale(h.s * h.flip, h.s)
    const smear = (cx, cy, rx, ry, rot) => {
      g.save()
      g.translate(cx, cy)
      g.rotate(rot)
      g.scale(1, ry / rx)
      const gr = g.createRadialGradient(0, 0, rx * 0.2, 0, 0, rx)
      gr.addColorStop(0, `rgba(${tint},${0.13 * a})`)
      gr.addColorStop(0.75, `rgba(${tint},${0.07 * a})`)
      gr.addColorStop(1, `rgba(${tint},0)`)
      g.fillStyle = gr
      g.beginPath()
      g.arc(0, 0, rx, 0, 7)
      g.fill()
      g.restore()
    }
    smear(0, 14, 30, 34, 0)
    smear(-26, 22, 13, 22, 0.3)
    const F = [
      [-24, -28, -0.55, 30],
      [-9, -44, -0.15, 38],
      [8, -46, 0.05, 40],
      [24, -38, 0.25, 34],
      [-34, 6, -1.15, 26],
    ]
    g.lineWidth = 0.55
    for (const [fx, fy, fa, fl] of F) {
      smear(fx, fy + 6, 8, fl * 0.55, fa)
      const tx = fx + Math.sin(fa) * fl * 0.42,
        ty = fy - Math.cos(fa) * fl * 0.42
      g.save()
      g.translate(tx, ty)
      g.rotate(fa)
      for (let k = 1; k <= 6; k++) {
        g.strokeStyle = `rgba(${ridge},${(0.16 - k * 0.018) * a})`
        g.beginPath()
        g.ellipse(0, 0, k * 1.25, k * 1.7, 0, 0, 7)
        g.stroke()
      }
      g.restore()
    }
    g.restore()
    return true
  }
  host.addEventListener(
    'pointermove',
    e => {
      const r = host.getBoundingClientRect()
      const nx = e.clientX - r.left,
        ny = e.clientY - r.top
      if (px == null || Math.hypot(nx - px, ny - py) > 6) {
        px = nx
        py = ny
        idleT = performance.now()
      }
    },
    listeners,
  )
  host.addEventListener(
    'pointerleave',
    () => {
      px = null
    },
    listeners,
  )
  const observer = new IntersectionObserver(es => {
    vis = es[0].isIntersecting
  })
  observer.observe(host)
  function frame(t) {
    if (!vis || !W) return
    if (t > nextHand) {
      addHand(30 + Math.random() * (W - 60), 40 + Math.random() * (H - 80), t)
      nextHand = t + 12000 + Math.random() * 16000
    }
    if (px != null && t - idleT > 1800) {
      addHand(px, py + 30, t, 2600)
      idleT = t + 9000
    }
    g.setTransform(dpr, 0, 0, dpr, 0, 0)
    g.clearRect(0, 0, W, H)
    g.save()
    g.beginPath()
    g.roundRect ? g.roundRect(0, 0, W, H, 22) : g.rect(0, 0, W, H)
    g.clip()
    const light = isLight()
    hands = hands.filter(h => drawHand(h, t, light))
    g.restore()
  }
  return {
    size,
    frame,
    destroy() {
      controls.abort()
      observer.disconnect()
    },
    burst() {
      addHand(30 + Math.random() * (W - 60), 40 + Math.random() * (H - 80), performance.now(), 1800)
    },
  }
}
