// Shared by the public sign-in screen and the private workspace.
// biome-ignore lint/correctness/noUnusedVariables: signin.js and the new interface call it
function startScene(fog, mascot, isLight = () => false) {
  const calm = matchMedia('(prefers-reduced-motion: reduce)')
  const controls = new AbortController()
  const listeners = { signal: controls.signal }
  // Hover uses the independent rotate property so the intro and idle transforms keep their timelines.
  function bindEars(target) {
    const ears = target.querySelectorAll('.ear')
    let motion
    target.addEventListener(
      'pointerenter',
      e => {
        if (e.pointerType === 'touch' || calm.matches || motion?.playState === 'running') return
        for (const ear of ears) {
          motion = ear.animate(
            [0, -9, 6, -3, 0].map((angle, i) => ({
              rotate: angle + 'deg',
              offset: [0, 0.25, 0.55, 0.8, 1][i],
              easing: 'ease-in-out',
            })),
            { duration: 700 },
          )
        }
      },
      listeners,
    )
  }
  bindEars(mascot)
  /* ---------- background: eyes in the dark ---------- */
  const fx = fog.getContext('2d')
  let FW = 0,
    FH = 0,
    dil = 1,
    lookX = 0.5,
    lookY = 0.4
  let S2 = 0.5,
    lit = null // the dark theme draws at half resolution: softer, cheaper. Thin branches of the light one need every pixel
  let eyes = [],
    wide = 0,
    high = 0
  // each eye opens somewhere random, stares for a while, fades and reappears elsewhere;
  // a new eye never lands on top of one that is visible
  function place(e, others) {
    const sz = (18 + Math.random() ** 2 * 95) * S2
    for (let k = 0; k < 30; k++) {
      const x = sz + Math.random() * (FW - 2 * sz),
        y = sz + Math.random() * (FH - 2 * sz)
      if (others.every(o => o === e || o.t0 < 0 || Math.hypot(o.x - x, o.y - y) > (o.s + sz) * 0.95)) {
        e.x = x
        e.y = y
        e.s = sz
        return true
      }
    }
    return false
  }
  function mkEye(now, delay) {
    return {
      x: -999,
      y: -999,
      s: 0,
      pr: 0.42 + Math.random() * 0.2,
      amax: 0.13 + Math.random() * 0.17,
      lx: 0,
      ly: 0,
      bt: -1,
      nb: 0,
      tilt: (Math.random() - 0.5) * 0.25,
      t0: -1,
      life: 0,
      wake: now + delay,
    }
  }
  function wakeEye(e, t) {
    if (!place(e, eyes)) {
      e.wake = t + 800
      return
    }
    e.t0 = t
    e.life = 6000 + Math.random() * 9000
    e.amax = 0.13 + Math.random() * 0.17
    e.pr = 0.42 + Math.random() * 0.2
    e.tilt = (Math.random() - 0.5) * 0.25
    e.lx = e.ly = 0
    e.bt = -1
    e.nb = t + 1500 + Math.random() * 5000
  }
  function fsize() {
    lit = isLight()
    S2 = lit ? Math.min(2, window.devicePixelRatio || 1) : 0.5
    FW = fog.width = Math.max(200, Math.round(innerWidth * S2))
    FH = fog.height = Math.max(200, Math.round(innerHeight * S2))
    eyes = []
    trees = []
    wide = innerWidth
    high = innerHeight
    if (lit) {
      plantAll(performance.now())
      return
    }
    const n = Math.round(Math.min(26, Math.max(innerWidth < 600 ? 7 : 10, (innerWidth * innerHeight) / 45000)))
    const now = performance.now()
    eyes = Array.from({ length: n }, (_, i) => mkEye(now, i < n / 2 ? 0 : Math.random() * 12000))
    for (const e of eyes) if (e.wake <= now) wakeEye(e, now) // every eye starts at its fade-in: a reload begins dim, never with contrasty eyes
  }
  function eyeShape(w, h) {
    fx.beginPath()
    fx.moveTo(-w / 2, 0)
    fx.quadraticCurveTo(0, -h * 1.3, w / 2, 0)
    fx.quadraticCurveTo(0, h * 1.3, -w / 2, 0)
    fx.closePath()
  }
  function drawEye(e, t) {
    if (e.t0 < 0) {
      if (t >= e.wake) wakeEye(e, t)
      if (e.t0 < 0) return
    }
    const p = (t - e.t0) / e.life
    if (p >= 1) {
      e.t0 = -1
      e.wake = t + 1000 + Math.random() * 6000
      return
    }
    // slow fade in, long stare, slow fade out
    const env = p < 0.25 ? p / 0.25 : p > 0.75 ? (1 - p) / 0.25 : 1,
      a = env * env * (3 - 2 * env) * e.amax
    if (a < 0.004) return
    if (e.bt < 0 && t > e.nb) e.bt = 0
    let open = 1
    if (e.bt >= 0) {
      e.bt += 0.07
      open = 1 - Math.sin(Math.min(1, e.bt) * Math.PI)
      if (e.bt >= 1) {
        e.bt = -1
        e.nb = t + 2500 + Math.random() * 9000
      }
    }
    const w = e.s,
      h = w * 0.4 * Math.max(0.04, open)
    const dx = lookX * FW - e.x,
      dy = lookY * FH - e.y,
      m = Math.hypot(dx, dy) || 1
    e.lx += (dx / m - e.lx) * 0.06
    e.ly += (dy / m - e.ly) * 0.06
    fx.save()
    fx.translate(e.x, e.y)
    fx.rotate(e.tilt)
    fx.globalAlpha = a
    const glow = fx.createRadialGradient(0, 0, 0, 0, 0, w * 0.9)
    glow.addColorStop(0, 'rgba(120,120,120,.18)')
    glow.addColorStop(1, 'rgba(0,0,0,0)')
    fx.fillStyle = glow
    fx.fillRect(-w, -w, w * 2, w * 2)
    eyeShape(w, h)
    const g = fx.createRadialGradient(0, 0, 0, 0, 0, w * 0.55)
    g.addColorStop(0, '#cfcfcf')
    g.addColorStop(0.5, '#7e7e7e')
    g.addColorStop(1, '#0c0c0c')
    fx.fillStyle = g
    fx.fill()
    fx.clip()
    const px = e.lx * w * 0.17,
      py = e.ly * h * 0.3,
      pr = w * 0.5 * e.pr * dil
    const ir = fx.createRadialGradient(px, py, pr * 0.6, px, py, pr * 1.3)
    ir.addColorStop(0, '#000')
    ir.addColorStop(0.7, '#262626')
    ir.addColorStop(1, 'rgba(0,0,0,.2)')
    fx.fillStyle = ir
    fx.beginPath()
    fx.arc(px, py, pr * 1.3, 0, 7)
    fx.fill()
    fx.fillStyle = '#000'
    fx.beginPath()
    fx.arc(px, py, pr, 0, 7)
    fx.fill()
    fx.fillStyle = 'rgba(255,255,255,.9)'
    fx.beginPath()
    fx.arc(px - pr * 0.38, py - pr * 0.36, Math.max(0.6, pr * 0.13), 0, 7)
    fx.fill()
    const lid = fx.createLinearGradient(0, -h * 1.3, 0, h * 0.2)
    lid.addColorStop(0, 'rgba(0,0,0,.85)')
    lid.addColorStop(1, 'rgba(0,0,0,0)')
    fx.fillStyle = lid
    fx.fillRect(-w / 2, -h * 1.4, w, h * 1.6)
    fx.restore()
  }
  /* ---------- background of the light theme: cherry branches that live like the eyes ----------
   A branch fades in, grows slowly all its life, puts out new shoots, fades out, and another one appears elsewhere.
   Each has a layer of its own: a frame adds only the new bit of every tip, and the whole branch fades as one picture. */
  let trees = []
  const rnd = (a, b) => a + Math.random() * (b - a)
  const PETALS = ['#d396a6', '#daa3b1', '#e0b1bc']
  const smooth = x => {
    x = Math.min(1, Math.max(0, x))
    return x * x * (3 - 2 * x)
  }
  /* Where a new branch starts: on a branch that is seen now, or beyond an edge of the screen, away from the others. */
  function findRoot(tree, t) {
    const unit = Math.min(FH, FW * 1.1),
      living = trees.filter(o => o !== tree && o.layer)
    const hosts = living.filter(
      o => !o.host && !living.some(child => child.host === o) && t - o.t0 > 6000 && o.t0 + o.life - t > 15000,
    )
    if (hosts.length && Math.random() < 0.4) {
      const host = hosts[Math.floor(Math.random() * hosts.length)]
      const spots = host.parts
        .slice(0, host.done)
        .filter(p => !p.flower && p.w < 1.9 * S2 && p.x > 0 && p.x < FW && p.y > 0 && p.y < FH)
      if (spots.length) {
        const p = spots[Math.floor(Math.random() * spots.length)]
        return {
          host,
          x: p.x,
          y: p.y,
          angle: Math.atan2(p.ny - p.y, p.nx - p.x) + rnd(0.5, 1) * (Math.random() < 0.5 ? -1 : 1),
          size: unit * rnd(0.09, 0.13),
          width: p.w * 0.9,
        }
      }
    }
    for (let k = 0; k < 20; k++) {
      const size = unit * rnd(0.13, 0.18),
        side = Math.random() < 0.5 ? 0 : Math.random() < 0.5 ? -1 : 1
      const root = {
        side,
        size,
        width: rnd(2.1, 2.9) * S2,
        x: side ? (side < 0 ? -size * 0.3 : FW + size * 0.3) : FW * rnd(0.04, 0.96),
        y: side ? FH * rnd(0.06, 0.75) : FH + size * 0.4,
        angle: side ? (side < 0 ? 0 : Math.PI) + rnd(-0.35, 0.35) : -Math.PI / 2 + rnd(-0.2, 0.2),
      }
      if (living.every(o => Math.hypot(o.x - root.x, o.y - root.y) > unit * 0.5)) return root
    }
    return null // no free place now: try again later
  }
  function plant(tree, t) {
    const root = findRoot(tree, t)
    if (!root) {
      tree.wake = t + rnd(1500, 3000)
      return
    }
    const parts = [],
      unit = Math.min(FH, FW * 1.1),
      step = Math.max(3, unit * 0.007),
      speed = unit * 0.05 // pixels in a second
    const upright = !root.side && !root.host
    /* A flower sits on a short stalk beside the twig, a closed bud looks outwards. Flowers do not cover each other. */
    const flowers = []
    function bloom(x, y, at, angle) {
      const bud = Math.random() < 0.28,
        r = (bud ? rnd(3, 4.2) : rnd(4.4, 7.4)) * S2,
        far = r * (bud ? 1.7 : 1.35)
      const fx = x + Math.cos(angle) * far,
        fy = y + Math.sin(angle) * far
      if (flowers.some(o => Math.hypot(o.x - fx, o.y - fy) < (o.r + r) * 1.05)) return
      const flower = { x: fx, y: fy, r, turn: bud ? angle : rnd(0, 6.3), tone: Math.random(), bud }
      flowers.push(flower)
      at += rnd(0.3, 4)
      parts.push(
        { x, y, nx: fx, ny: fy, w: 0.7 * S2, from: at - 0.3, at: at + 0.5, seen: 0 },
        { flower, from: at, at: at + rnd(2, 3.5), seen: 0 },
      )
    }
    /* Branches neither cross nor run side by side: every piece of wood, also the wood of the other trees, is on a map of taken places. */
    const gap = unit * 0.034,
      cell = gap * 2.2,
      map = new Map()
    const take = (x, y, own) => {
      const key = Math.floor(x / cell) + ':' + Math.floor(y / cell)
      if (map.has(key)) map.get(key).push({ x, y, own })
      else map.set(key, [{ x, y, own }])
    }
    for (const other of trees)
      if (other !== tree && other.layer)
        for (const p of other.parts) if (!p.flower) take(p.nx, p.ny, other === root.host ? 0 : -1)
    /* The nearest taken place, as a share of the distance to keep. A fork is close to its own beginning, that does not count. */
    function nearest(x, y, tip, walked) {
      let best = 9,
        at = null
      const cx = Math.floor(x / cell),
        cy = Math.floor(y / cell)
      for (let i = cx - 1; i <= cx + 1; i++)
        for (let j = cy - 1; j <= cy + 1; j++)
          for (const p of map.get(i + ':' + j) || []) {
            if (p.own === tip.id) continue
            const far = Math.hypot(p.x - x, p.y - y),
              fork = walked < gap * 3 && p.own >= 0 && Math.hypot(p.x - tip.x0, p.y - tip.y0) < gap * 2.6
            if (fork && (walked < gap * 0.8 || far > gap * 0.4)) continue
            const d = far / (p.own < 0 ? gap * 2.1 : gap)
            if (d < best) {
              best = d
              at = p
            }
          }
      return { best, at }
    }
    let tips = [],
      ids = 0
    function sprout(x, y, angle, length, width, at, depth) {
      const tip = {
        id: ++ids,
        x,
        y,
        x0: x,
        y0: y,
        angle,
        width,
        at,
        depth,
        k: 0,
        count: Math.max(2, Math.round(length / step)),
        bend: rnd(-0.012, 0.012),
        turn: 0,
        node: Math.round(rnd(3, 7)),
        side: Math.random() < 0.5 ? 1 : -1,
        length,
        own: [],
      }
      // Not started where it would soon meet something.
      for (const far of [1.6, 2.8, 4])
        if (
          depth > 1 &&
          nearest(x + Math.cos(angle) * gap * far, y + Math.sin(angle) * gap * far, tip, gap * far).best < 1
        )
          return
      tips.push(tip)
    }
    function stop(tip) {
      // no room ahead: the end gets thin and blooms
      const last = tip.own.slice(-10)
      last.forEach((p, i) => {
        p.w *= 1 - (0.75 * (i + 1)) / last.length
      })
      if (tip.k > 2 || tip.depth > 2) bloom(tip.x, tip.y, tip.at, tip.angle)
    }
    function extend(tip) {
      const { depth } = tip,
        ahead = nearest(
          tip.x + Math.cos(tip.angle) * gap * 1.3,
          tip.y + Math.sin(tip.angle) * gap * 1.3,
          tip,
          tip.k * step + gap * 1.3,
        )
      // A twig is almost straight between its nodes. At a node it turns a little, now to one side, now to the other.
      const node = --tip.node <= 0
      if (node) {
        tip.turn = tip.side * rnd(0.09, 0.24)
        tip.side = -tip.side
        tip.node = Math.round(rnd(5, 10))
        tip.bend = rnd(-0.012, 0.012)
      }
      tip.angle += tip.turn * 0.5
      tip.turn *= 0.5 // not in one point, wood does not break
      tip.angle += tip.bend - (upright ? Math.cos(tip.angle) * 0.009 : 0) // a little towards the light
      if (ahead.at && ahead.best < 1.7) {
        // lean away in good time
        const cross = Math.cos(tip.angle) * (ahead.at.y - tip.y) - Math.sin(tip.angle) * (ahead.at.x - tip.x)
        tip.angle -= Math.sign(cross) * 0.09 * (1.7 - ahead.best)
      }
      const nx = tip.x + Math.cos(tip.angle) * step,
        ny = tip.y + Math.sin(tip.angle) * step
      if (nearest(nx, ny, tip, tip.k * step).best < 1) {
        stop(tip)
        return false
      }
      const from = tip.at
      tip.at += (step / speed) * (1 + depth * 0.07)
      const part = {
        x: tip.x,
        y: tip.y,
        nx,
        ny,
        w: tip.width * (1 - (0.2 * tip.k) / tip.count),
        from,
        at: tip.at,
        seen: 0,
      }
      parts.push(part)
      tip.own.push(part)
      take(nx, ny, tip.id)
      tip.x = nx
      tip.y = ny
      tip.k++
      // Side shoots wait for their time, so that something new keeps coming out of the old wood.
      if (depth < 4 && node && tip.k > 2 && Math.random() < 0.5)
        sprout(
          nx,
          ny,
          tip.angle + rnd(0.6, 1) * tip.side,
          tip.length * rnd(0.4, 0.7),
          tip.width * 0.58,
          tip.at + rnd(1, 9),
          depth + 2,
        )
      if (depth > 2 && node && Math.random() < 0.6) bloom(nx, ny, tip.at, tip.angle - tip.side * rnd(0.7, 1.2))
      if (tip.k < tip.count) return true
      if (depth >= 5) {
        for (let k = Math.floor(rnd(1, 3.6)); k > 0; k--) bloom(nx, ny, tip.at, tip.angle + rnd(-1.1, 1.1))
        return false
      }
      // The stem goes on, a thinner branch leaves it to one side.
      const before = tips.length
      sprout(
        nx,
        ny,
        tip.angle - tip.side * rnd(0.08, 0.24),
        tip.length * rnd(0.76, 0.92),
        tip.width * 0.8,
        tip.at,
        depth + 1,
      )
      if (depth < 4 || Math.random() < 0.6)
        sprout(
          nx,
          ny,
          tip.angle + tip.side * rnd(0.5, 0.85),
          tip.length * rnd(0.55, 0.8),
          tip.width * 0.6,
          tip.at + rnd(0, 2.5),
          depth + 1,
        )
      if (tips.length === before) stop(tip)
      return false
    }
    sprout(root.x, root.y, root.angle, root.size, root.width, 0, root.host ? 3 : 1)
    // In the order of time: who comes first takes the place.
    while (tips.length) {
      let first = 0
      for (let k = 1; k < tips.length; k++) if (tips[k].at < tips[first].at) first = k
      const tip = tips[first]
      if (!extend(tip)) tips.splice(tips.indexOf(tip), 1)
    }
    if (parts.length < 12) {
      tree.wake = t + rnd(500, 1500)
      return
    }
    // The layer covers only the seen part of the branch.
    let l = FW,
      r = 0,
      u = FH,
      d = 0
    for (const p of parts) {
      const x = p.flower ? p.flower.x : p.nx,
        y = p.flower ? p.flower.y : p.ny,
        m = 12 * S2
      l = Math.min(l, x - m)
      r = Math.max(r, x + m)
      u = Math.min(u, y - m)
      d = Math.max(d, y + m)
    }
    l = Math.max(0, Math.floor(l))
    u = Math.max(0, Math.floor(u))
    r = Math.min(FW, Math.ceil(r))
    d = Math.min(FH, Math.ceil(d))
    const layer = document.createElement('canvas')
    layer.width = Math.max(1, r - l)
    layer.height = Math.max(1, d - u)
    const pen = layer.getContext('2d')
    pen.translate(-l, -u)
    pen.lineCap = 'round'
    Object.assign(tree, {
      layer,
      pen,
      left: l,
      top: u,
      x: root.x,
      y: root.y,
      host: root.host,
      parts: parts.sort((a, b) => a.from - b.from),
      done: 0,
      active: [],
      t0: t,
      head: root.host ? 0.5 : rnd(3, 6),
      amax: rnd(0.75, 1),
      // A shoot goes together with the branch that carries it: nothing is left hanging in the air.
      life: root.host ? root.host.t0 + root.host.life - t : rnd(24000, 38000) * (tree.first || 1),
    })
    tree.first = 0
  }
  /* A flower is a thin outline: five petals with a notch and a few stamens, or a closed bud. */
  function outline(pen, { x, y, r, turn, bud }, share) {
    const size = r * (1 - (1 - share) ** 2)
    pen.save()
    pen.translate(x, y)
    pen.rotate(turn)
    pen.scale(size, size)
    pen.beginPath()
    if (bud) {
      pen.moveTo(-0.9, 0)
      pen.bezierCurveTo(-0.4, -0.75, 0.5, -0.6, 1, 0)
      pen.bezierCurveTo(0.5, 0.6, -0.4, 0.75, -0.9, 0)
      pen.moveTo(-0.5, -0.1)
      pen.quadraticCurveTo(0.1, 0.2, 1, 0)
    } else
      for (let k = 0; k < 5; k++) {
        pen.moveTo(0.16, 0)
        pen.bezierCurveTo(0.3, -0.4, 0.74, -0.52, 0.97, -0.17)
        pen.lineTo(0.86, 0)
        pen.lineTo(0.97, 0.17)
        pen.bezierCurveTo(0.74, 0.52, 0.3, 0.4, 0.16, 0)
        pen.rotate(1.2566)
      }
    pen.restore()
  }
  function drawFlower(pen, flower, share) {
    outline(pen, flower, share)
    pen.strokeStyle = PETALS[Math.floor(flower.tone * PETALS.length)]
    pen.lineWidth = 0.8 * S2
    pen.lineJoin = 'round'
    pen.stroke()
    if (flower.bud) return
    const size = flower.r * (1 - (1 - share) ** 2)
    pen.beginPath()
    for (let k = 0; k < 5; k++) {
      const a = flower.turn + 0.63 + k * 1.2566
      pen.moveTo(flower.x + Math.cos(a) * size * 0.12, flower.y + Math.sin(a) * size * 0.12)
      pen.lineTo(flower.x + Math.cos(a) * size * 0.36, flower.y + Math.sin(a) * size * 0.36)
    }
    pen.lineWidth = 0.6 * S2
    pen.stroke()
  }
  /* Draw what has grown since the last frame. */
  function drawPart(pen, part, share) {
    const seen = part.seen
    part.seen = share
    if (part.flower) {
      // The wood does not show through the petals. An open flower stays on the layer, an opening one is drawn anew each frame.
      outline(pen, part.flower, share)
      pen.globalCompositeOperation = 'destination-out'
      pen.fill()
      pen.globalCompositeOperation = 'source-over'
      if (share === 1) drawFlower(pen, part.flower, 1)
      return
    }
    const { x, y, nx, ny, w } = part,
      shade = Math.round(Math.max(0, 1 - w / (2.9 * S2)) * 20)
    pen.strokeStyle = `rgb(${156 + shade},${157 + shade},${155 + shade})`
    pen.lineWidth = Math.max(w, 0.7 * S2)
    pen.beginPath()
    pen.moveTo(x + (nx - x) * seen, y + (ny - y) * seen)
    pen.lineTo(x + (nx - x) * share, y + (ny - y) * share)
    pen.stroke()
  }
  function drawTree(tree, t) {
    if (!tree.layer) {
      if (t < tree.wake) return
      plant(tree, t)
      if (!tree.layer) return
    }
    const age = t - tree.t0,
      p = age / tree.life
    if (p >= 1 && !calm.matches) {
      tree.layer = tree.pen = tree.host = null
      tree.parts = []
      tree.wake = t + rnd(200, 1500)
      return
    }
    const now = calm.matches ? 1e9 : tree.head + age / 1000,
      { parts, active, pen } = tree
    while (tree.done < parts.length && parts[tree.done].from <= now) active.push(parts[tree.done++])
    let left = 0
    for (const part of active) {
      const share = Math.min(1, (now - part.from) / (part.at - part.from))
      if (share > part.seen) drawPart(pen, part, share)
      if (share < 1) active[left++] = part
    }
    active.length = left
    fx.globalAlpha = tree.amax * (calm.matches ? 1 : smooth(age / 5000) * smooth((tree.life - age) / 8000))
    fx.drawImage(tree.layer, tree.left, tree.top)
    for (const part of active) if (part.flower && part.seen > 0) drawFlower(fx, part.flower, part.seen)
  }
  function plantAll(now) {
    const count = Math.max(5, Math.min(9, Math.round(innerWidth / 180)))
    trees = Array.from({ length: count }, (_, k) => ({
      first: 0.6 + k / count,
      wake: now + (k < count / 2 || calm.matches ? k * 250 : rnd(3000, 14000)),
    }))
  }
  function fdraw(t) {
    const light = isLight()
    if (light !== lit) fsize()
    if (light) {
      if (calm.matches) for (const tree of trees) tree.wake = 0
      fx.clearRect(0, 0, FW, FH)
      for (const tree of trees) drawTree(tree, t)
      fx.globalAlpha = 1
      return
    }
    fx.fillStyle = '#050505'
    fx.fillRect(0, 0, FW, FH)
    for (const e of eyes) drawEye(e, t)
    const c = fx.createRadialGradient(FW / 2, FH * 0.42, 0, FW / 2, FH * 0.42, Math.max(FW, FH) * 0.62)
    c.addColorStop(0, 'rgba(5,5,5,.25)')
    c.addColorStop(0.6, 'rgba(5,5,5,.06)')
    c.addColorStop(1, 'rgba(5,5,5,0)')
    fx.fillStyle = c
    fx.fillRect(0, 0, FW, FH)
  }
  addEventListener(
    'pointermove',
    e => {
      lookX = e.clientX / innerWidth
      lookY = e.clientY / innerHeight
    },
    listeners,
  )
  fsize()
  fdraw(performance.now())

  let resizeTimer
  addEventListener(
    'resize',
    () => {
      clearTimeout(resizeTimer)
      resizeTimer = setTimeout(() => {
        // The address bar of a phone changes the height all the time. The trees must not start again.
        if (lit && isLight() && innerWidth === wide && Math.abs(innerHeight - high) < 160) return
        fsize()
        fdraw(performance.now())
      }, 200)
    },
    listeners,
  )
  return {
    draw: fdraw,
    setDilation(value) {
      dil = value
    },
    destroy() {
      controls.abort()
      clearTimeout(resizeTimer)
    },
  }
}
