/* blacklodge viz: the player for method visualizations (slides).
   A visualization is one HTML file:

     <!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Method X</title>
     <script src="/static/viz.js"></script></head><body>
     <script data-part="common"> …helpers shared by slides (optional)… </script>
     <script data-slide="intro">
     slide({
       title: 'Title of the slide',
       sub: 'The line under the title, formulas as in markdown: $\\lambda v_s$',
       fx: '$$\\tilde h = h + \\lambda v_s$$',        // the line under the scene (text and formulas), optional
       dur: 12,                                       // seconds before the next slide
       ctl: [{id:'lam', label:'λ', min:0, max:1, step:.01, value:.3},
             {id:'kind', label:'kind', type:'seg', opts:['a','b'], value:0}],
       draw(t, v) { … }    // canvas: t is the seconds since the slide began, v holds (v.X, v.W, v.H, v.P.lam, v.txt …)
       // or html: '<div class="card">…</div>'   — a slide in HTML (formulas $…$ work too)
     });
     </script>
     …more slides…
     </body></html>

   Each slide lives in its own <script data-slide="id">, so a slide can be added, replaced, moved or removed
   without touching the others. The player builds the header, the formula line, the controls and the timeline.
   In the light theme of the site the player repaints the whole show itself: write slides for the dark one only.
   Static (the button in the footer, ?static=1 in the address): every slide at once as it is at the end of its dur, and it does not turn itself.
   Deep link: #3 opens slide 3, #3@8.5 opens it paused at 8.5 s. */
;(() => {
  if (window.viz) return
  const ME = document.currentScript
  const BASE = ME?.src ? ME.src : location.href

  // The page that holds the show says which theme it has: ?show=light in the address, later { blacklodgeTheme } messages.
  const LIGHT = 'invert(1) hue-rotate(180deg) brightness(.9)',
    PHOTO = 'brightness(1.111) hue-rotate(180deg) invert(1)'
  let light = /[?&]show=light\b/.test(location.search)
  const paint = () => document.documentElement.classList.toggle('vz-light', light)
  paint()

  const CSS = `
:root{--bg:#060606;--ink:#e9e9e9;--mut:#8a8a8a;--line:rgba(255,255,255,.1)}
*{box-sizing:border-box}
html,body{margin:0;height:100%;background:var(--bg);color:var(--ink);font:14px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;overflow:hidden;-webkit-font-smoothing:antialiased}
#vz-app{position:absolute;inset:0;display:grid;grid-template-rows:auto minmax(0,1fr) auto auto;grid-template-columns:minmax(0,1fr)}
#vz-app>header{padding:16px 22px 6px;display:flex;align-items:baseline;gap:14px;flex-wrap:wrap}
#vz-num{font-size:11px;letter-spacing:.14em;color:var(--mut);text-transform:uppercase;white-space:nowrap}
#vz-ttl{margin:0;font-weight:400;font-size:clamp(17px,2.2vw,23px);letter-spacing:-.005em}
#vz-sub{flex-basis:100%;margin:2px 0 0;color:#a5a5a5;font-weight:300;font-size:clamp(12.5px,1.4vw,14.5px);max-width:980px}
#vz-stage{position:relative;min-height:0;overflow:hidden}
#vz-cv{position:absolute;inset:0;width:100%;height:100%;display:block}
#vz-html{position:absolute;inset:0;overflow:auto;padding:14px 22px}
#vz-html:empty{display:none}
#vz-bar{position:absolute;left:0;bottom:0;height:2px;background:rgba(255,255,255,.55);width:0}
#vz-fx{padding:9px 22px;border-top:1px solid var(--line);color:#d4d4d4;font-size:14px;text-align:center;overflow-x:auto;overflow-y:hidden}
#vz-fx .katex-display{overflow-x:auto;overflow-y:hidden;padding:2px 0}
#vz-fx:empty{display:none}
#vz-fx .math-display{margin:0}#vz-fx .katex-display{margin:0}#vz-fx .katex{font-size:1.12em}
#vz-app>footer{display:flex;align-items:center;gap:6px;padding:8px 12px 12px;flex-wrap:wrap;border-top:1px solid var(--line)}
#vz-app>footer button{font:inherit;font-size:12.5px;border:0;border-radius:9px;padding:6px 10px;background:rgba(255,255,255,.05);color:var(--mut);cursor:pointer;white-space:nowrap}
#vz-app>footer button:hover{color:var(--ink);background:rgba(255,255,255,.1)}
#vz-app>footer button.on{background:rgba(255,255,255,.9);color:#050505}
#vz-app>footer button.bad{color:#d77}
#vz-dots{display:flex;gap:4px;flex-wrap:wrap}
.vz-sp{flex:1}
#vz-ctl{display:flex;gap:14px;align-items:center;flex-wrap:wrap}
#vz-ctl{min-width:0}#vz-ctl label{display:flex;align-items:center;gap:7px;color:var(--mut);font-size:12.5px;flex-wrap:wrap}
#vz-ctl b{color:var(--ink);font-weight:400;font-variant-numeric:tabular-nums;min-width:34px;display:inline-block}
#vz-app input[type=range]{-webkit-appearance:none;appearance:none;width:110px;height:3px;border-radius:3px;background:rgba(255,255,255,.18);outline:none}
#vz-app input[type=range]::-webkit-slider-thumb{-webkit-appearance:none;width:13px;height:13px;border-radius:50%;background:#eee;cursor:pointer}
#vz-app input[type=range]::-moz-range-thumb{width:13px;height:13px;border:0;border-radius:50%;background:#eee}
.vz-err{color:#d99;font:12.5px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace;white-space:pre-wrap}
@media(max-width:640px){#vz-sub{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;cursor:pointer}#vz-sub.open{display:block}
#vz-ttl{font-size:16px;line-height:1.3}#vz-app>header{display:block;padding:12px 14px 4px}#vz-num{float:right;margin:3px 0 0 12px}#vz-sub{margin-top:5px}#vz-fx{padding:6px 12px;font-size:12.5px}}
/* On a phone everything is one thin line: back, the slides as a strip, forward, pause. Sliders of a slide stand above it. */
@media(max-width:640px),(max-height:330px){
#vz-app>footer{gap:0;padding:0 6px}#vz-app>footer>button{min-width:38px;height:38px;padding:0;background:none}.vz-sp{display:none}
#vz-dots{order:1;flex:1;min-width:0;flex-wrap:nowrap;gap:3px;margin:0 6px}#vz-next{order:2}#vz-play{order:3}#vz-app>footer>#vz-still{order:4;padding:0 7px}#vz-app>footer>#vz-still.on{background:none;color:var(--ink)}
#vz-app>footer #vz-dots button{position:relative;flex:1;min-width:0;height:38px;padding:0;border-radius:0;background:none;font-size:0}
#vz-dots button::before{content:"";position:absolute;left:0;right:0;top:18px;height:2px;border-radius:2px;background:rgba(255,255,255,.17)}
#vz-dots button.on::before{background:rgba(255,255,255,.85)}#vz-dots button.bad::before{background:#d77}
#vz-ctl{order:-1;flex-basis:100%;gap:6px 14px;padding:8px 8px 2px}#vz-ctl:empty{display:none}#vz-ctl button{padding:5px 9px}}
@media(max-height:330px){#vz-app>header{padding:10px 18px 2px}#vz-ttl{font-size:16px}#vz-sub{display:-webkit-box;-webkit-line-clamp:1;-webkit-box-orient:vertical;overflow:hidden;font-size:12.5px;cursor:pointer}#vz-sub.open{display:block}}
.vz-cover :is(#vz-num,#vz-sub,#vz-fx,#vz-bar,#vz-app>footer){display:none}
/* A cover is drawn 960 wide and made smaller as one picture. The room above and below is for the marks of the card. */
.vz-cover #vz-app{padding-bottom:96px}.vz-cover #vz-app>header{display:block;min-height:112px;padding:30px 36px 0}.vz-cover #vz-ttl{font-size:32px;line-height:1.2;max-width:70%}
/* Light theme: the show is turned over as one picture, hues stay. Photos are turned back, see also drawImage. */
.vz-light,.vz-light body{background:#e0e0e0}
.vz-light #vz-app{background:var(--bg);filter:${LIGHT}}
.vz-light #vz-html :is(img,video,image){filter:${PHOTO}}`

  const SL = [] // slides in document order
  const P = {} // control values, shared by all slides
  const v = { P, X: null, W: 0, H: 0, DPR: 1, slides: SL }

  /* ---------- helpers for drawing ---------- */
  const lerp = (a, b, t) => a + (b - a) * t,
    clamp = (x, a = 0, b = 1) => Math.max(a, Math.min(b, x))
  const ease = t => (t < 0.5 ? 4 * t * t * t : 1 - (-2 * t + 2) ** 3 / 2)
  const ph = (t, a, b) => ease(clamp((t - a) / (b - a))) // 0..1 between moments a and b, eased
  const F = (s, w = 400) => `${w} ${s}px system-ui,-apple-system,"Segoe UI",Roboto,sans-serif`
  const MONO = s => `${s}px ui-monospace,SFMono-Regular,Menlo,monospace`
  function txt(s, x, y, o = {}) {
    const X = v.X
    X.save()
    X.font = o.font || F(o.size || 13, o.w || 400)
    X.fillStyle = o.c || '#ddd'
    X.globalAlpha *= o.a ?? 1
    X.textAlign = o.al || 'left'
    X.textBaseline = o.bl || 'middle'
    const m = X.measureText(s).width
    if (o.keep) x = keepX(x, m, o.al)
    if (o.bg) {
      // a dark plate under the text, so lines behind it do not cross it
      const sz = parseFloat(X.font.match(/([\d.]+)px/)?.[1] || 13),
        x0 = o.al === 'center' ? x - m / 2 : o.al === 'right' ? x - m : x
      const y0 = X.textBaseline === 'middle' ? y - sz * 0.62 : X.textBaseline === 'top' ? y - 2 : y - sz
      const f = X.fillStyle
      X.fillStyle = o.bg === true ? 'rgba(6,6,6,.88)' : o.bg
      X.fillRect(x0 - 4, y0, m + 8, sz * 1.25)
      X.fillStyle = f
    }
    X.fillText(s, x, y)
    X.restore()
    return m
  }
  // text with a little TeX: h_t, o_{aug}, x^2, v^{l}_{s}, \\lambda, \\tilde h -> h̃ ; o.al 'center' | 'right' work too
  const SYM = {
    alpha: 'α',
    beta: 'β',
    gamma: 'γ',
    delta: 'δ',
    epsilon: 'ε',
    theta: 'θ',
    lambda: 'λ',
    mu: 'μ',
    pi: 'π',
    rho: 'ρ',
    sigma: 'σ',
    tau: 'τ',
    phi: 'φ',
    psi: 'ψ',
    omega: 'ω',
    Gamma: 'Γ',
    Delta: 'Δ',
    Theta: 'Θ',
    Lambda: 'Λ',
    Sigma: 'Σ',
    Phi: 'Φ',
    Omega: 'Ω',
    cdot: '·',
    times: '×',
    to: '→',
    rightarrow: '→',
    leftarrow: '←',
    sim: '∼',
    approx: '≈',
    ne: '≠',
    le: '≤',
    ge: '≥',
    pm: '±',
    infty: '∞',
    sum: 'Σ',
    in: '∈',
    nabla: '∇',
    partial: '∂',
    ell: 'ℓ',
    dots: '…',
    ldots: '…',
    quad: '  ',
    lVert: '‖',
    rVert: '‖',
    '|': '‖',
  }
  function mparse(s) {
    const out = []
    let i = 0
    const grab = () => {
      if (s[i] === '{') {
        let d = 1,
          j = i + 1
        while (j < s.length && d) {
          if (s[j] === '{') d++
          else if (s[j] === '}') d--
          j++
        }
        const r = s.slice(i + 1, j - 1)
        i = j
        return r
      }
      return s[i++] || ''
    }
    while (i < s.length) {
      const c = s[i]
      if (c === '_' || c === '^') {
        i++
        const g = grab()
        for (const p of mparse(g)) out.push({ t: p.t, k: c === '_' ? -1 : 1 })
        continue
      }
      if (c === '\\') {
        const m = /^\\([A-Za-z]+|.)/.exec(s.slice(i))
        i += m ? m[0].length : 1
        const n = m ? m[1] : ''
        if (n === 'tilde' || n === 'hat' || n === 'bar' || n === 'vec') {
          while (s[i] === ' ') i++
          const g = grab()
          out.push({ t: g + { tilde: '\u0303', hat: '\u0302', bar: '\u0304', vec: '\u20D7' }[n], k: 0 })
          continue
        }
        if (n === 'text' || n === 'mathrm' || n === 'mathbf' || n === 'mathcal' || n === 'operatorname') {
          while (s[i] === ' ') i++
          out.push({ t: grab(), k: 0 })
          continue
        }
        out.push({ t: SYM[n] ?? n, k: 0 })
        continue
      }
      if (c === '{' || c === '}') {
        i++
        continue
      }
      out.push({ t: c, k: 0 })
      i++
    }
    return out
  }
  function mtxt(s, x, y, o = {}) {
    const X = v.X,
      size = o.size || 13,
      segs = []
    let w = 0
    for (const p of mparse(String(s))) {
      const l = segs[segs.length - 1]
      if (l && l.k === p.k) l.t += p.t
      else segs.push({ ...p })
    }
    X.save()
    X.globalAlpha *= o.a ?? 1
    X.fillStyle = o.c || '#ddd'
    X.textBaseline = o.bl || 'middle'
    X.textAlign = 'left'
    const font = k => (o.font ? o.font : F(k ? size * 0.72 : size, o.w || 400))
    for (const g of segs) {
      X.font = font(g.k)
      g.w = X.measureText(g.t).width
      w += g.w
    }
    let xx = o.al === 'center' ? x - w / 2 : o.al === 'right' ? x - w : x
    if (o.keep) xx = keepX(xx, w, 'left')
    for (const g of segs) {
      X.font = font(g.k)
      X.fillText(g.t, xx, y + (g.k < 0 ? size * 0.3 : g.k > 0 ? -size * 0.38 : 0))
      xx += g.w
    }
    X.restore()
    return w
  }
  // text in lines no wider than maxW; o.up: the last line sits at y and the others go up. Returns the height used.
  function wrap(s, x, y, maxW, o = {}) {
    const X = v.X
    X.save()
    X.font = o.font || F(o.size || 13, o.w || 400)
    const words = String(s).split(/\s+/),
      lines = []
    let cur = ''
    for (const w of words) {
      const t = cur ? cur + ' ' + w : w
      if (cur && X.measureText(t).width > maxW) {
        lines.push(cur)
        cur = w
      } else cur = t
    }
    if (cur) lines.push(cur)
    X.restore()
    const lh = o.lh || Math.round((o.size || 13) * 1.35),
      y0 = o.up ? y - (lines.length - 1) * lh : y
    if (!o.dry) lines.forEach((l, i) => txt(l, x, y0 + i * lh, o))
    return lines.length * lh
  }
  function rr(x, y, w, h, r) {
    const X = v.X
    X.beginPath()
    X.roundRect ? X.roundRect(x, y, w, h, r) : X.rect(x, y, w, h)
  }
  function box(x, y, w, h, o = {}) {
    const X = v.X
    rr(x, y, w, h, o.r ?? 8)
    if (o.fill) {
      X.fillStyle = o.fill
      X.fill()
    }
    if (o.stroke) {
      X.strokeStyle = o.stroke
      X.lineWidth = o.lw || 1
      if (o.dash) X.setLineDash(o.dash)
      X.stroke()
      X.setLineDash([])
    }
  }
  function arrow(x1, y1, x2, y2, o = {}) {
    const X = v.X,
      a = Math.atan2(y2 - y1, x2 - x1),
      L = Math.hypot(x2 - x1, y2 - y1)
    if (L < 1) return
    const hs = o.head ?? 7
    X.save()
    X.strokeStyle = X.fillStyle = o.c || '#ddd'
    X.globalAlpha *= o.a ?? 1
    X.lineWidth = o.lw || 1.4
    if (o.dash) X.setLineDash(o.dash)
    X.beginPath()
    X.moveTo(x1, y1)
    X.lineTo(x2 - Math.cos(a) * hs * 0.7, y2 - Math.sin(a) * hs * 0.7)
    X.stroke()
    X.setLineDash([])
    X.beginPath()
    X.moveTo(x2, y2)
    X.lineTo(x2 - Math.cos(a - 0.42) * hs, y2 - Math.sin(a - 0.42) * hs)
    X.lineTo(x2 - Math.cos(a + 0.42) * hs, y2 - Math.sin(a + 0.42) * hs)
    X.closePath()
    X.fill()
    X.restore()
  }
  // o.keep: shift a label so it stays inside the stage
  function keepX(x, m, al) {
    const left = al === 'center' ? x - m / 2 : al === 'right' ? x - m : x,
      sh = Math.max(6 - left, 0) || Math.min(v.W - 6 - (left + m), 0)
    return x + sh
  }
  function noise(i) {
    const s = Math.sin(i * 127.1 + 311.7) * 43758.5453
    return s - Math.floor(s)
  }
  /* the house palette (see library_viz_guide): emphasis by brightness, weight and dash, not by hue */
  const C = {
    bg: '#060606',
    ink: '#e9e9e9',
    txt: '#dddddd',
    mut: '#8d8d8d',
    dim: '#5a5a5a',
    line: 'rgba(255,255,255,.12)',
    soft: 'rgba(255,255,255,.06)',
    mid: 'rgba(255,255,255,.35)',
    hi: 'rgba(255,255,255,.9)',
    on: '#050505',
  }
  // a footnote at the bottom of the stage (source, caveat, "numbers are illustrative"); returns the y above it
  function foot(s, o = {}) {
    const n = v.W < 560,
      pad = n ? 14 : 22,
      opt = { size: n ? 11 : 12, c: C.mut, up: true, ...o }
    const h = wrap(s, pad, v.H - 12, v.W - pad * 2, { ...opt, dry: true })
    if (!o.hide) wrap(s, pad, v.H - 12, v.W - pad * 2, opt)
    return o.hide ? v.H - 8 : v.H - 12 - h - 8
  }
  Object.assign(v, { lerp, clamp, ease, ph, F, MONO, txt, mtxt, wrap, rr, box, arrow, noise, C, foot })

  /* ---------- slides ---------- */
  function slide(def) {
    const el = document.currentScript,
      id = el?.dataset.slide || 'slide-' + (SL.length + 1)
    if (!def || typeof def !== 'object') throw new Error('slide({...}) needs an object')
    const s = Object.assign({ dur: 12 }, def, { id })
    for (const c of s.ctl || []) if (!(c.id in P)) P[c.id] = c.value ?? (c.type === 'seg' ? 0 : (c.min ?? 0))
    const at = SL.findIndex(x => x.id === id)
    if (at >= 0) SL[at] = s
    else SL.push(s)
    return s
  }
  // errors while the slide scripts run (a syntax error, a typo): shown on the slide that did not register
  const errs = []
  addEventListener('error', e => {
    if (started) return
    const sc = document.currentScript
    errs.push({
      id: (sc && (sc.dataset.slide || sc.dataset.part)) || '',
      msg: String(e.message || e.error || 'error') + (e.lineno ? ` (line ${e.lineno})` : ''),
    })
  })
  let started = false
  window.slide = slide
  window.viz = v

  /* ---------- math (formulas as in markdown) ---------- */
  let mathP = null
  function math() {
    if (window.blacklodgeMath) return Promise.resolve(window.blacklodgeMath)
    if (!mathP)
      mathP = new Promise(ok => {
        const s = document.createElement('script')
        s.src = new URL('math.js', BASE).href
        s.onload = () => ok(window.blacklodgeMath || null)
        s.onerror = () => ok(null)
        document.head.append(s)
      })
    return mathP
  }
  function setText(el, s) {
    el.textContent = s || ''
    if (s?.includes('$')) math().then(m => m && el.isConnected && m.render(el).catch(() => {}))
  }
  function setHTML(el, h) {
    el.innerHTML = h || ''
    if (h && /\$|data-tex/.test(h)) math().then(m => m?.render(el).catch(() => {}))
  }
  v.math = math
  v.setText = setText

  /* ---------- player ---------- */
  let still = /[?&]static=1\b/.test(location.search) && !location.hash,
    touched = 0 // still: finished pictures instead of a show
  let cur = 0,
    t0 = 0,
    playing = true,
    held = 0,
    $ = id => document.getElementById(id),
    cv
  function fit() {
    const r = cv.getBoundingClientRect()
    v.DPR = Math.min(devicePixelRatio || 1, 2)
    v.W = r.width
    v.H = r.height
    v.N = v.W < 560
    cv.width = Math.round(v.W * v.DPR)
    cv.height = Math.round(v.H * v.DPR)
    v.X.setTransform(v.DPR, 0, 0, v.DPR, 0, 0)
  }
  function controls() {
    const box = $('vz-ctl')
    box.innerHTML = ''
    for (const c of SL[cur].ctl || []) {
      const l = document.createElement('label')
      if (c.type === 'seg') {
        l.append(c.label + ' ')
        c.opts.forEach((o, i) => {
          const b = document.createElement('button')
          b.textContent = o
          b.className = P[c.id] === i ? 'on' : ''
          b.onclick = () => {
            P[c.id] = i
            controls()
          }
          l.append(b)
        })
      } else {
        const r = document.createElement('input')
        r.type = 'range'
        r.min = c.min ?? 0
        r.max = c.max ?? 1
        r.step = c.step ?? 0.01
        r.value = P[c.id]
        const d = c.step != null && c.step >= 1 ? 0 : 2,
          b = document.createElement('b')
        b.textContent = (+P[c.id]).toFixed(d)
        r.oninput = () => {
          P[c.id] = +r.value
          b.textContent = (+r.value).toFixed(d)
        }
        l.append(c.label, r, b)
      }
      box.append(l)
    }
  }
  function go(i, at) {
    if (!SL.length) return
    cur = (i + SL.length) % SL.length
    const s = SL[cur]
    if (still) {
      at = s.dur || 12
      playing = false
      touched = performance.now()
    }
    t0 = performance.now() - (at || 0) * 1000
    held = at || 0
    $('vz-num').textContent = `${cur + 1} / ${SL.length}`
    $('vz-ttl').textContent = s.title || ''
    setText($('vz-sub'), s.sub)
    setText($('vz-fx'), s.fx)
    $('vz-sub').classList.remove('open')
    const h = $('vz-html')
    if (s.broken)
      h.innerHTML = `<div class="vz-err">The slide “${s.id}” did not start:\n${s.broken.replace(/[<&]/g, c => (c === '<' ? '&lt;' : '&amp;'))}</div>`
    else setHTML(h, typeof s.html === 'function' ? s.html(v) : s.html)
    ;[...$('vz-dots').children].forEach((b, j) => b.classList.toggle('on', j === cur))
    controls()
    if (still) requestAnimationFrame(finish)
  }
  /** What moves by itself in a slide of HTML goes to its end. What never ends stands where it is. */
  function finish() {
    for (const move of document.getAnimations())
      try {
        move.finish()
      } catch {
        move.pause()
      }
  }
  function setStill(on) {
    still = on
    playing = !on
    $('vz-still').classList.toggle('on', on)
    $('vz-still').setAttribute('aria-pressed', on)
    $('vz-play').textContent = on ? '▶' : '❚❚'
    go(cur, 0)
    if (parent !== window) parent.postMessage({ blacklodgeStatic: on }, '*')
  }
  // As a cover (#cover) the show is one still picture. It moves only while the page that holds it asks for it.
  const cover = location.hash === '#cover'
  let moving = !cover
  function frame(now) {
    if (!cover || moving) requestAnimationFrame(frame)
    // A finished picture is drawn again only while someone touches it, and now and then for a photo that has come late.
    if (still && now - touched > 700 && Math.floor(now / 500) === Math.floor((now - 16) / 500)) return
    const s = SL[cur],
      t = playing ? (now - t0) / 1000 : held
    if (playing) held = t
    v.X.clearRect(0, 0, v.W, v.H)
    if (s?.draw && !s.broken) {
      try {
        s.draw(t, v)
      } catch (e) {
        v.X.setTransform(v.DPR, 0, 0, v.DPR, 0, 0)
        v.X.globalAlpha = 1
        wrap('Error in the slide “' + s.id + '”: ' + (e?.message || e), 22, 30, v.W - 44, {
          size: 13,
          c: '#d88',
          font: MONO(12.5),
        })
      }
    }
    if (s) $('vz-bar').style.width = Math.min(100, (t / (s.dur || 12)) * 100) + '%'
    if (s && playing && t > (s.dur || 12) + 1.5 && SL.length > 1) go(cur + 1)
  }
  function start() {
    started = true
    // slides whose script failed: show them as an error card, so the problem is visible
    document.querySelectorAll('script[data-slide]').forEach((el, i) => {
      const id = el.dataset.slide
      if (!SL.some(s => s.id === id)) {
        const own = errs.filter(x => x.id === id),
          loose = errs.filter(x => !x.id)
        SL.splice(Math.min(i, SL.length), 0, {
          id,
          title: id,
          dur: 8,
          broken: (own.length ? own : loose).map(x => x.msg).join('\n') || 'slide({...}) was not called',
        })
      }
    })
    const order = [...document.querySelectorAll('script[data-slide]')].map(e => e.dataset.slide)
    SL.sort((a, b) => order.indexOf(a.id) - order.indexOf(b.id))
    const st = document.createElement('style')
    st.textContent = CSS
    document.head.append(st)
    const app = document.createElement('div')
    app.id = 'vz-app'
    app.innerHTML = `<header><span id="vz-num"></span><h1 id="vz-ttl"></h1><p id="vz-sub"></p></header>
<div id="vz-stage"><canvas id="vz-cv"></canvas><div id="vz-html"></div><div id="vz-bar"></div></div>
<div id="vz-fx"></div>
<footer><button id="vz-prev" aria-label="Back">←</button><button id="vz-play" aria-label="Pause">❚❚</button><button id="vz-next" aria-label="Next">→</button><button id="vz-still" title="Finished slides at once, without animation" aria-pressed="false">Static</button>
<div id="vz-dots"></div><span class="vz-sp"></span><div id="vz-ctl"></div></footer>`
    document.body.prepend(app)
    cv = $('vz-cv')
    v.X = cv.getContext('2d')
    v.X.drawImage = function (source, ...at) {
      const photo =
        light &&
        !(source instanceof HTMLCanvasElement) &&
        !(window.OffscreenCanvas && source instanceof OffscreenCanvas)
      if (photo) {
        this.save()
        this.filter = PHOTO
      }
      CanvasRenderingContext2D.prototype.drawImage.call(this, source, ...at)
      if (photo) this.restore()
    }
    addEventListener('message', e => {
      if (e.source !== parent || !e.data || !e.data.blacklodgeTheme) return
      const next = e.data.blacklodgeTheme === 'light'
      if (next === light) return
      light = next
      touched = performance.now()
      paint()
      if (cover && !moving) requestAnimationFrame(frame)
    })
    new ResizeObserver(fit).observe(cv)
    fit()
    SL.forEach((s, i) => {
      const b = document.createElement('button')
      b.textContent = i + 1
      b.title = s.title || s.id
      if (s.broken) b.className = 'bad'
      b.onclick = () => go(i)
      $('vz-dots').append(b)
    })
    $('vz-sub').onclick = () => $('vz-sub').classList.toggle('open') // on phones the caption folds to two lines
    $('vz-prev').onclick = () => go(cur - 1)
    $('vz-next').onclick = () => go(cur + 1)
    $('vz-still').onclick = () => setStill(!still)
    for (const kind of ['pointerdown', 'pointermove', 'input', 'click', 'keydown', 'resize'])
      addEventListener(
        kind,
        () => {
          touched = performance.now()
        },
        { passive: true, capture: true },
      )
    $('vz-play').onclick = () => {
      if (still) return setStill(false)
      playing = !playing
      $('vz-play').textContent = playing ? '❚❚' : '▶'
      if (playing) t0 = performance.now() - held * 1000
    }
    // A finger turns the slides, except where it moves something sideways itself.
    let finger = null
    const sideways = el => {
      for (; el && el !== app; el = el.parentElement)
        if (el.scrollWidth > el.clientWidth + 1 && /auto|scroll/.test(getComputedStyle(el).overflowX)) return true
      return false
    }
    app.addEventListener(
      'touchstart',
      e => {
        const at = e.touches[0]
        finger =
          e.touches.length === 1 && !e.target.closest('footer,input,button') && !sideways(e.target)
            ? [at.clientX, at.clientY]
            : null
      },
      { passive: true },
    )
    app.addEventListener('touchcancel', () => {
      finger = null
    })
    app.addEventListener('touchend', e => {
      if (!finger) return
      const x = e.changedTouches[0].clientX - finger[0],
        y = e.changedTouches[0].clientY - finger[1],
        to = cur + (x < 0 ? 1 : -1)
      finger = null
      if (Math.abs(x) > 45 && Math.abs(x) > Math.abs(y) * 1.8 && SL[to]) go(to)
    })
    addEventListener('keydown', e => {
      if (e.target.closest?.('input,textarea')) return
      if (e.key === 'ArrowRight') go(cur + 1)
      if (e.key === 'ArrowLeft') go(cur - 1)
      if (e.key === ' ') {
        e.preventDefault()
        $('vz-play').click()
      }
    })
    const m = /^#(\d+)(?:@([\d.]+))?$/.exec(location.hash)
    if (m?.[2]) {
      playing = false
      $('vz-play').textContent = '▶'
    }
    if (still) {
      $('vz-still').classList.add('on')
      $('vz-still').setAttribute('aria-pressed', true)
      $('vz-play').textContent = '▶'
    }
    go(m ? +m[1] - 1 : 0, m?.[2] ? +m[2] : 0)
    if (cover) {
      const still = () => {
        moving = playing = false
        go(0, Math.min(9, (SL[0]?.dur || 12) - 1))
        requestAnimationFrame(frame)
      }
      document.documentElement.classList.add('vz-cover')
      still()
      new ResizeObserver(() => {
        if (!moving) requestAnimationFrame(frame)
      }).observe(cv)
      addEventListener('message', e => {
        if (e.source !== parent || !e.data) return
        if (e.data.blacklodgeCover === 'still') still()
        if (e.data.blacklodgeCover === 'play' && !moving) {
          moving = playing = true
          go(0, 0)
          requestAnimationFrame(frame)
        }
      })
      return
    }
    if (!SL.length)
      $('vz-html').innerHTML =
        '<div class="vz-err">There are no slides in the file: add &lt;script data-slide="id"&gt;slide({...})&lt;/script&gt;</div>'
    requestAnimationFrame(frame)
  }
  document.readyState === 'loading' ? addEventListener('DOMContentLoaded', start) : setTimeout(start)
})()
