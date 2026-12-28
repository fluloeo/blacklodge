/* blacklodge: a simple, fast PDF reader on pdf.js.
   Pages are blank boxes of the right size; only the ones near the screen get a canvas, the far ones give it back.
   Zoom is instant (the canvas stretches) and turns sharp a moment later. Text can be selected, searched and copied. */
const BASE = new URL('./pdfjs/', import.meta.url).href
const UNIT = 96 / 72 // PDF points -> CSS pixels
const GAP = 14
const KEEP = 8 // canvases alive at once
const MAXPX = 16e6 // canvas pixels cap (Safari limit)
let PDF = null

async function pdfjs() {
  if (!PDF) {
    PDF = await import(BASE + 'pdf.min.mjs')
    PDF.GlobalWorkerOptions.workerSrc = BASE + 'pdf.worker.min.mjs'
  }
  return PDF
}

const CSS = `
.rdr{color-scheme:dark;--r-bg:#0b0b0b;--r-bar:rgba(14,14,14,.92);--r-edge:rgba(255,255,255,.05);--r-ink:#d6d6d6;--r-title:#bdbdbd;--r-mut:#9a9a9a;--r-low:#777;--r-strong:#fff;--r-hover:rgba(255,255,255,.08);--r-field:rgba(255,255,255,.07);--r-on:rgba(255,255,255,.88);--r-on-ink:#050505;--r-prog:rgba(255,255,255,.7);--r-shadow:0 10px 40px rgba(0,0,0,.5)}
/* The site in its light theme: the desk around the pages and the bar are light too. Night pages keep the dark bar. */
:root[data-theme=light] .rdr:not(.night){color-scheme:light;--r-bg:#dcdddc;--r-bar:rgba(231,232,231,.92);--r-edge:rgba(28,34,38,.07);--r-ink:#1f2122;--r-title:#3d4245;--r-mut:#54585a;--r-low:#5f6466;--r-strong:#1f2122;--r-hover:rgba(28,34,38,.07);--r-field:rgba(28,34,38,.06);--r-on:rgba(28,34,38,.12);--r-on-ink:#1f2122;--r-prog:rgba(28,34,38,.45);--r-shadow:0 8px 30px rgba(24,28,30,.13)}
.rdr{position:fixed;inset:0;z-index:40;display:flex;flex-direction:column;background:var(--r-bg);color:var(--r-ink);font:14px/1.4 "Inter Tight",system-ui,-apple-system,sans-serif;animation:rdrin .22s ease-out}
@keyframes rdrin{from{opacity:0}}
.rdr-bar{flex:none;display:flex;align-items:center;gap:4px;padding:8px 10px;background:var(--r-bar);-webkit-backdrop-filter:blur(16px);backdrop-filter:blur(16px);box-shadow:0 1px 0 var(--r-edge);z-index:2}
.rdr-bar button,.rdr-bar a{font:inherit;font-size:13.5px;min-width:34px;height:34px;padding:0 10px;border:0;border-radius:10px;background:none;color:var(--r-mut);cursor:pointer;text-decoration:none;display:inline-flex;align-items:center;justify-content:center;white-space:nowrap;transition:color .15s,background .15s}
.rdr-bar button:hover,.rdr-bar a:hover{color:var(--r-strong);background:var(--r-hover)}
.rdr-bar button.on{color:var(--r-on-ink);background:var(--r-on)}
.rdr-t{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--r-title);padding:0 8px}
.rdr-pg{display:flex;align-items:center;gap:4px;color:var(--r-low);font-variant-numeric:tabular-nums}
.rdr-pg input,.rdr-q input{font:inherit;height:30px;border:0;border-radius:9px;background:var(--r-field);color:var(--r-ink);outline:none;padding:0 8px}
.rdr-pg input{width:46px;text-align:center}
.rdr .rdr-bar label input,.rdr .rdr-bar .rdr-q input{border:0;box-shadow:none;outline:none;background:var(--r-field);color:var(--r-ink);transition:background .15s}
.rdr .rdr-bar label input:focus,.rdr .rdr-bar .rdr-q input:focus{background:var(--r-hover)}
.rdr-q input::placeholder{color:var(--r-low);opacity:1}
.rdr-q input::-webkit-search-cancel-button{-webkit-appearance:none;appearance:none}
.rdr-z{min-width:52px;text-align:center;color:var(--r-low);font-variant-numeric:tabular-nums;font-size:12.5px}
.rdr-q{display:none;align-items:center;gap:4px}
.rdr.q .rdr-q{display:flex}
.rdr-q input{width:180px}
.rdr-q span{color:var(--r-low);font-size:12.5px;min-width:52px;text-align:center;font-variant-numeric:tabular-nums}
.rdr-sep{width:1px;height:20px;background:var(--r-hover);margin:0 4px}
.rdr-prog{position:absolute;left:0;top:0;height:2px;background:var(--r-prog);width:0;transition:width .2s,opacity .4s;z-index:3}
.rdr-sc{flex:1;overflow:auto;overscroll-behavior:contain;outline:none;touch-action:pan-x pan-y;-webkit-overflow-scrolling:touch}
.rdr-pages{display:flex;flex-direction:column;align-items:center;gap:${GAP}px;padding:22px 16px 40vh;width:max-content;min-width:100%;box-sizing:border-box;transform-origin:0 0}
.rdr-p{position:relative;flex:none;background:#fff;box-shadow:var(--r-shadow);border-radius:2px;overflow:hidden;contain:strict}
.rdr-p canvas{position:absolute;inset:0;width:100%;height:100%;display:block}
.rdr-p .rdr-n{position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);color:#bbb;font-size:13px}
.rdr.night{--r-bg:#050505}
.rdr.night .rdr-p{background:#151515}
.rdr.night .rdr-p canvas{filter:invert(.9) hue-rotate(180deg) contrast(.95)}
.rdr-links{position:absolute;inset:0;z-index:2;pointer-events:none}
.rdr-links a{position:absolute;pointer-events:auto;border-radius:2px}
.rdr-links a:hover{background:rgba(255,220,0,.18)}
.rdr .textLayer{position:absolute;text-align:initial;inset:0;overflow:clip;opacity:1;line-height:1;letter-spacing:normal;word-spacing:normal;-webkit-text-size-adjust:none;text-size-adjust:none;forced-color-adjust:none;transform-origin:0 0;caret-color:CanvasText;z-index:1;
  --min-font-size:1;--text-scale-factor:calc(var(--total-scale-factor) * var(--min-font-size));--min-font-size-inv:calc(1 / var(--min-font-size))}
.rdr .textLayer :is(span,br){color:transparent;position:absolute;white-space:pre;cursor:text;transform-origin:0% 0%}
.rdr .textLayer > :not(.markedContent),.rdr .textLayer .markedContent span:not(.markedContent){z-index:1;--font-height:0;font-size:calc(var(--text-scale-factor) * var(--font-height));--scale-x:1;--rotate:0deg;transform:rotate(var(--rotate)) scaleX(var(--scale-x)) scale(var(--min-font-size-inv))}
.rdr .textLayer .markedContent{display:contents}
.rdr .textLayer ::selection{background:rgba(0,90,255,.28);color:transparent}
.rdr .textLayer br::selection{background:transparent}
.rdr .textLayer .endOfContent{display:block;position:absolute;inset:100% 0 0;z-index:0;cursor:default;user-select:none}
.rdr .textLayer.selecting .endOfContent{top:0}
.rdr .textLayer span.hl{background:rgba(255,210,0,.38);border-radius:2px}
.rdr .textLayer span.hl.cur{background:rgba(255,140,0,.6)}
.rdr-err{margin:18vh auto;text-align:center;color:var(--r-low);max-width:420px}
.rdr-err a{color:var(--r-title)}
@media(max-width:700px){
  .rdr{flex-direction:column-reverse}
  .rdr-bar{flex-wrap:wrap;padding:6px 6px calc(6px + env(safe-area-inset-bottom));gap:2px}
  .rdr-t{display:none}
  .rdr-hide-m{display:none!important}
  .rdr-q input{width:120px}
  .rdr-pages{padding:10px 6px 30vh}
}`

function css() {
  if (document.getElementById('rdr-css')) return
  const s = document.createElement('style')
  s.id = 'rdr-css'
  s.textContent = CSS
  document.head.append(s)
}
const esc = s => String(s).replace(/[&<>"']/g, c => '&#' + c.charCodeAt(0) + ';')
const clamp = (v, a, b) => Math.max(a, Math.min(b, v))
const store = {
  get(k) {
    try {
      return JSON.parse(localStorage.getItem(k) || 'null')
    } catch {
      return null
    }
  },
  set(k, v) {
    try {
      localStorage.setItem(k, JSON.stringify(v))
    } catch {}
  },
}

// paper or night pages: a choice of its own in the light theme of the site
const themeKey = () => 'blacklodge-rdr-theme' + (document.documentElement.dataset.theme === 'light' ? '-light' : '')

export async function openReader({ id, title, url, onClose, parent = document.body }) {
  document.querySelector('.rdr')?.closeReader?.(true)
  css()
  const R = document.createElement('div')
  R.className = 'rdr' + ((store.get(themeKey()) || 'paper') === 'night' ? ' night' : '')
  R.setAttribute('role', 'dialog')
  R.setAttribute('aria-label', 'Reader: ' + title)
  R.innerHTML = `<div class="rdr-prog"></div>
  <div class="rdr-bar">
    <button data-k="close" title="Back (Esc)" aria-label="Back">←</button>
    <div class="rdr-t" title="${esc(title)}">${esc(title)}</div>
    <div class="rdr-q"><input type="search" placeholder="Find in paper" aria-label="Find in paper"><span></span><button data-k="qprev" aria-label="Previous match">↑</button><button data-k="qnext" aria-label="Next match">↓</button></div>
    <button data-k="find" title="Find (⌘F)" aria-label="Find">⌕</button>
    <span class="rdr-sep rdr-hide-m"></span>
    <label class="rdr-pg"><input inputmode="numeric" aria-label="Page" value="1"><span>/ –</span></label>
    <span class="rdr-sep"></span>
    <button data-k="out" aria-label="Zoom out">−</button><span class="rdr-z">100%</span><button data-k="in" aria-label="Zoom in">+</button>
    <button data-k="fit" title="Fit the width">↔</button>
    <button data-k="theme" title="Paper or night" aria-label="Theme">◐</button>
    <a class="rdr-hide-m" href="${esc(url)}" target="_blank" rel="noopener" title="Open the original PDF">↗</a>
  </div>
  <div class="rdr-sc" tabindex="-1"><div class="rdr-pages"></div></div>`
  parent.append(R)
  document.documentElement.style.overflow = 'hidden'
  const $ = s => R.querySelector(s)
  const sc = $('.rdr-sc'),
    box = $('.rdr-pages'),
    prog = $('.rdr-prog'),
    pgIn = $('.rdr-pg input'),
    pgN = $('.rdr-pg span'),
    zl = $('.rdr-z')
  sc.focus({ preventScroll: true })

  let task = null,
    doc = null,
    pages = [],
    scale = 1,
    fitMode = false,
    closed = false,
    cur = 1
  const posKey = 'blacklodge-read-' + id
  const textCache = new Map()

  function close(silent) {
    if (closed) return
    closed = true
    savePos()
    io?.disconnect()
    removeEventListener('keydown', onKey, true)
    removeEventListener('resize', onResize)
    try {
      task?.destroy()
    } catch {}
    R.remove()
    document.documentElement.style.overflow = document.querySelector('.lpw,.mde,.rdr') ? 'hidden' : ''
    if (!silent && onClose) onClose()
  }
  R.closeReader = close

  /* ---------- load ---------- */
  let lib
  try {
    lib = await pdfjs()
    if (closed) return
    task = lib.getDocument({
      url,
      rangeChunkSize: 262144,
      disableAutoFetch: true,
      isEvalSupported: false,
      enableXfa: false,
      cMapUrl: BASE + 'cmaps/',
      cMapPacked: true,
      standardFontDataUrl: BASE + 'standard_fonts/',
      wasmUrl: BASE + 'wasm/',
      iccUrl: BASE + 'iccs/',
    })
    task.onProgress = p => {
      if (p.total) prog.style.width = Math.min(100, (p.loaded / p.total) * 100) + '%'
    }
    doc = await task.promise
  } catch (e) {
    if (closed) return
    const st = e && (e.status || (e.name === 'ResponseException' && e.status))
    box.innerHTML = `<p class="rdr-err">${st === 401 ? 'Sign in with Notion to read the papers.' : 'Could not open this PDF.'}<br><a href="${esc(url)}" target="_blank" rel="noopener">Open the file itself ↗</a></p>`
    prog.style.opacity = 0
    return
  }
  if (closed) {
    doc.destroy()
    return
  }
  setTimeout(() => {
    prog.style.opacity = 0
  }, 600)

  const first = await doc.getPage(1)
  const v1 = first.getViewport({ scale: 1 })
  const N = doc.numPages
  pgN.textContent = '/ ' + N
  for (let i = 1; i <= N; i++) {
    const d = document.createElement('div')
    d.className = 'rdr-p'
    d.dataset.n = i
    d.innerHTML = `<span class="rdr-n">${i}</span>`
    box.append(d)
    pages.push({
      n: i,
      div: d,
      w: v1.width,
      h: v1.height,
      at: 0,
      busy: false,
      canvas: null,
      text: null,
      links: null,
      page: i === 1 ? first : null,
    })
  }

  const fitScale = () => clamp((sc.clientWidth - (innerWidth <= 700 ? 12 : 32)) / (v1.width * UNIT), 0.3, 5)
  const saved = store.get(posKey)
  scale = saved?.s ? clamp(saved.s, 0.3, 5) : Math.min(fitScale(), innerWidth <= 700 ? 5 : 1.5)
  fitMode = !saved && scale === fitScale()
  layout()
  if (saved?.p) {
    const p = pages[clamp(saved.p, 1, N) - 1]
    sc.scrollTop = p.div.offsetTop + (saved.f || 0) * p.div.offsetHeight - 10
  }

  /* ---------- layout and rendering ---------- */
  function sizeOf(p) {
    return { w: Math.floor(p.w * UNIT * scale), h: Math.floor(p.h * UNIT * scale) }
  }
  function layout() {
    for (const p of pages) {
      const { w, h } = sizeOf(p)
      p.div.style.width = w + 'px'
      p.div.style.height = h + 'px'
      p.div.style.setProperty('--scale-factor', scale * UNIT)
      p.div.style.setProperty('--total-scale-factor', scale * UNIT)
    }
    zl.textContent = Math.round(scale * 100) + '%'
    $('[data-k=fit]').classList.toggle('on', fitMode)
  }

  const visible = new Set()
  const io = new IntersectionObserver(
    es => {
      for (const e of es) {
        const n = +e.target.dataset.n
        if (e.isIntersecting) visible.add(n)
        else {
          visible.delete(n)
          pages[n - 1].fail = 0
        }
      }
      pump()
    },
    { root: sc, rootMargin: '120% 0px' },
  )
  for (const p of pages) io.observe(p.div)

  let running = 0
  function pump() {
    if (closed) return
    const want = [...visible].sort((a, b) => Math.abs(a - cur) - Math.abs(b - cur))
    for (const n of want) {
      if (running >= 2) break
      const p = pages[n - 1]
      if (!p.busy && p.at !== scale && (p.fail || 0) < 3) draw(p)
    }
    // give canvases back far from the reader
    const live = pages.filter(p => p.canvas)
    if (live.length > KEEP) {
      live.sort((a, b) => Math.abs(b.n - cur) - Math.abs(a.n - cur))
      for (const p of live.slice(0, live.length - KEEP)) if (!visible.has(p.n)) drop(p)
    }
  }
  function drop(p) {
    if (p.canvas) {
      p.canvas.width = p.canvas.height = 0
      p.canvas.remove()
      p.canvas = null
    }
    if (p.text) {
      p.text.remove()
      p.text = null
    }
    if (p.links) {
      p.links.remove()
      p.links = null
    }
    if (!p.div.querySelector('.rdr-n')) p.div.insertAdjacentHTML('afterbegin', `<span class="rdr-n">${p.n}</span>`)
    p.at = 0
  }
  async function draw(p) {
    p.busy = true
    running++
    const s = scale
    try {
      if (!p.page) p.page = await doc.getPage(p.n)
      const v0 = p.page.getViewport({ scale: 1 })
      if (v0.width !== p.w || v0.height !== p.h) {
        p.w = v0.width
        p.h = v0.height
        const z = sizeOf(p)
        p.div.style.width = z.w + 'px'
        p.div.style.height = z.h + 'px'
      }
      const vp = p.page.getViewport({ scale: s * UNIT })
      let dpr = Math.min(window.devicePixelRatio || 1, 3)
      if (vp.width * vp.height * dpr * dpr > MAXPX) dpr = Math.sqrt(MAXPX / (vp.width * vp.height))
      const c = document.createElement('canvas')
      c.width = Math.floor(vp.width * dpr)
      c.height = Math.floor(vp.height * dpr)
      await p.page.render({
        canvasContext: c.getContext('2d', { alpha: false }),
        viewport: vp,
        transform: dpr !== 1 ? [dpr, 0, 0, dpr, 0, 0] : null,
      }).promise
      if (closed) return
      if (s !== scale) {
        c.width = c.height = 0
        return
      } // zoom changed meanwhile: the next pump draws it again
      if (p.canvas) {
        p.canvas.width = p.canvas.height = 0
        p.canvas.replaceWith(c)
      } else p.div.prepend(c)
      p.canvas = c
      p.at = s
      p.div.querySelector('.rdr-n')?.remove()
      // the picture is what matters: without selectable text or links the page still counts as drawn
      for (const layer of [textLayer, linkLayer])
        try {
          await layer(p, vp)
        } catch (e) {
          console.warn('page', p.n, e)
        }
    } catch (e) {
      if (!(e && e.name === 'RenderingCancelledException')) {
        p.fail = (p.fail || 0) + 1
        console.warn('page', p.n, e)
      }
    } finally {
      p.busy = false
      running--
      if (!closed) requestAnimationFrame(pump)
    }
  }
  async function pageText(n) {
    if (!textCache.has(n)) {
      const pg = pages[n - 1].page || (pages[n - 1].page = await doc.getPage(n))
      textCache.set(n, await pg.getTextContent())
    }
    return textCache.get(n)
  }
  async function textLayer(p, vp) {
    const t = document.createElement('div')
    t.className = 'textLayer'
    const tl = new lib.TextLayer({ textContentSource: await pageText(p.n), container: t, viewport: vp })
    await tl.render()
    if (!p.canvas) return // given back meanwhile
    if (p.text) p.text.replaceWith(t)
    else p.div.append(t)
    p.text = t
    const end = document.createElement('div')
    end.className = 'endOfContent'
    t.append(end)
    t.addEventListener('mousedown', () => t.classList.add('selecting'))
    t.addEventListener('mouseup', () => t.classList.remove('selecting'))
    markHits(p)
  }
  async function linkLayer(p, vp) {
    const an = await p.page.getAnnotations({ intent: 'display' })
    if (!p.canvas) return
    const L = document.createElement('div')
    L.className = 'rdr-links'
    for (const a of an) {
      if (a.subtype !== 'Link' || (!a.url && !a.dest)) continue
      const [x1, y1] = vp.convertToViewportPoint(a.rect[0], a.rect[1]),
        [x2, y2] = vp.convertToViewportPoint(a.rect[2], a.rect[3])
      const el = document.createElement('a')
      el.style.cssText = `left:${Math.min(x1, x2)}px;top:${Math.min(y1, y2)}px;width:${Math.abs(x2 - x1)}px;height:${Math.abs(y2 - y1)}px`
      if (a.url) {
        el.href = a.url
        el.target = '_blank'
        el.rel = 'noopener noreferrer'
        el.title = a.url
      } else {
        el.href = '#'
        el.onclick = e => {
          e.preventDefault()
          goDest(a.dest)
        }
      }
      L.append(el)
    }
    if (p.links) p.links.replaceWith(L)
    else p.div.append(L)
    p.links = L
  }
  async function goDest(dest) {
    try {
      const d = typeof dest === 'string' ? await doc.getDestination(dest) : dest
      if (!d) return
      const idx = typeof d[0] === 'object' ? await doc.getPageIndex(d[0]) : d[0]
      const p = pages[idx]
      const top = d[1] && d[1].name === 'XYZ' && d[3] != null ? (p.h - d[3]) * UNIT * scale : 0
      sc.scrollTo({ top: p.div.offsetTop + Math.max(0, top) - 16, behavior: 'smooth' })
    } catch {}
  }

  /* ---------- zoom, keeping the point under the cursor in place ---------- */
  let redraw = 0
  function zoomTo(ns, ax = sc.clientWidth / 2, ay = sc.clientHeight / 3, fit = false) {
    ns = clamp(ns, 0.3, 5)
    if (Math.abs(ns - scale) < 1e-3) return
    const y = sc.scrollTop + ay,
      x = sc.scrollLeft + ax
    const p = pageAt(y),
      fy = (y - p.div.offsetTop) / p.div.offsetHeight
    const fx = x / Math.max(1, box.scrollWidth)
    scale = ns
    fitMode = fit
    layout()
    sc.scrollTop = p.div.offsetTop + fy * p.div.offsetHeight - ay
    sc.scrollLeft = fx * box.scrollWidth - ax
    clearTimeout(redraw)
    redraw = setTimeout(pump, 160)
    saveSoon()
  }
  function pageAt(y) {
    let lo = 0,
      hi = pages.length - 1
    while (lo < hi) {
      const m = (lo + hi + 1) >> 1
      if (pages[m].div.offsetTop <= y) lo = m
      else hi = m - 1
    }
    return pages[lo]
  }
  sc.addEventListener(
    'wheel',
    e => {
      if (!e.ctrlKey && !e.metaKey) return
      e.preventDefault()
      const r = sc.getBoundingClientRect()
      zoomTo(scale * Math.exp(-e.deltaY * (e.deltaMode ? 0.05 : 0.0025)), e.clientX - r.left, e.clientY - r.top)
    },
    { passive: false },
  )
  // Safari trackpad pinch
  let g0 = 1
  sc.addEventListener('gesturestart', e => {
    e.preventDefault()
    g0 = scale
  })
  sc.addEventListener('gesturechange', e => {
    e.preventDefault()
    const r = sc.getBoundingClientRect()
    zoomTo(g0 * e.scale, e.clientX - r.left, e.clientY - r.top)
  })
  // touch pinch: stretch with CSS while the fingers move, draw sharp when they let go
  let pinch = null
  const dist = t => Math.hypot(t[0].clientX - t[1].clientX, t[0].clientY - t[1].clientY)
  sc.addEventListener(
    'touchstart',
    e => {
      if (e.touches.length !== 2) return
      const r = sc.getBoundingClientRect()
      pinch = {
        d: dist(e.touches),
        s: scale,
        k: 1,
        ax: (e.touches[0].clientX + e.touches[1].clientX) / 2 - r.left,
        ay: (e.touches[0].clientY + e.touches[1].clientY) / 2 - r.top,
      }
    },
    { passive: true },
  )
  sc.addEventListener(
    'touchmove',
    e => {
      if (!pinch || e.touches.length !== 2) return
      e.preventDefault()
      pinch.k = clamp((pinch.s * dist(e.touches)) / pinch.d, 0.3, 5) / pinch.s
      box.style.transformOrigin = `${sc.scrollLeft + pinch.ax}px ${sc.scrollTop + pinch.ay}px`
      box.style.transform = `scale(${pinch.k})`
    },
    { passive: false },
  )
  sc.addEventListener('touchend', () => {
    if (!pinch) return
    const p = pinch
    pinch = null
    box.style.transform = ''
    box.style.transformOrigin = ''
    zoomTo(p.s * p.k, p.ax, p.ay)
  })

  /* ---------- page counter and the place we stopped ---------- */
  let ticking = false,
    saveT = 0
  sc.addEventListener(
    'scroll',
    () => {
      if (ticking) return
      ticking = true
      requestAnimationFrame(() => {
        ticking = false
        const p = pageAt(sc.scrollTop + sc.clientHeight * 0.35)
        if (p.n !== cur) {
          cur = p.n
          if (document.activeElement !== pgIn) pgIn.value = cur
        }
        saveSoon()
      })
    },
    { passive: true },
  )
  function saveSoon() {
    clearTimeout(saveT)
    saveT = setTimeout(savePos, 400)
  }
  function savePos() {
    if (!pages.length) return
    const p = pageAt(sc.scrollTop + 10)
    store.set(posKey, {
      p: p.n,
      f: +((sc.scrollTop + 10 - p.div.offsetTop) / p.div.offsetHeight).toFixed(4),
      s: +scale.toFixed(3),
    })
  }
  function goPage(n) {
    n = clamp(n | 0, 1, N)
    sc.scrollTo({ top: pages[n - 1].div.offsetTop - 10 })
    pgIn.value = n
  }
  pgIn.addEventListener('change', () => goPage(+pgIn.value))
  pgIn.addEventListener('keydown', e => {
    if (e.key === 'Enter') {
      goPage(+pgIn.value)
      sc.focus({ preventScroll: true })
    }
  })
  pgIn.addEventListener('focus', () => pgIn.select())

  /* ---------- find ---------- */
  const qIn = $('.rdr-q input'),
    qN = $('.rdr-q span')
  let q = '',
    hits = [],
    hi = -1,
    qRun = 0
  function openFind() {
    R.classList.add('q')
    qIn.focus()
    qIn.select()
  }
  function closeFind() {
    R.classList.remove('q')
    q = ''
    hits = []
    hi = -1
    qN.textContent = ''
    for (const p of pages) markHits(p)
    sc.focus({ preventScroll: true })
  }
  async function find(text) {
    q = text.trim().toLowerCase()
    hits = []
    hi = -1
    const run = ++qRun
    if (!q) {
      qN.textContent = ''
      for (const p of pages) markHits(p)
      return
    }
    qN.textContent = '…'
    for (let n = 1; n <= N; n++) {
      const tc = await pageText(n)
      if (run !== qRun) return
      let k = 0
      for (const it of tc.items) if (it.str?.toLowerCase().includes(q)) hits.push({ n, k: k++ })
    }
    qN.textContent = hits.length ? '' : '0'
    for (const p of pages) markHits(p)
    if (hits.length) {
      const from = hits.findIndex(h => h.n >= cur)
      step(Math.max(0, from))
    }
  }
  function markHits(p) {
    if (!p.text) return
    let k = 0
    for (const s of p.text.querySelectorAll('span')) {
      if (s.children.length) continue
      const on = !!q && s.textContent.toLowerCase().includes(q)
      s.classList.toggle('hl', on)
      s.classList.toggle('cur', on && hi >= 0 && hits[hi].n === p.n && hits[hi].k === k)
      if (on) k++
    }
  }
  function step(i) {
    if (!hits.length) return
    hi = (i + hits.length) % hits.length
    const h = hits[hi],
      p = pages[h.n - 1]
    qN.textContent = `${hi + 1} / ${hits.length}`
    for (const x of pages) markHits(x)
    const el = p.text?.querySelectorAll('span.hl')[h.k]
    if (el) {
      const r = el.getBoundingClientRect(),
        s = sc.getBoundingClientRect()
      if (r.top < s.top + 40 || r.bottom > s.bottom - 40)
        sc.scrollTo({ top: sc.scrollTop + r.top - s.top - sc.clientHeight / 3 })
    } else {
      sc.scrollTo({ top: p.div.offsetTop - 10 })
      setTimeout(() => {
        if (q) {
          markHits(p)
          const e2 = p.text?.querySelectorAll('span.hl')[h.k]
          if (e2) e2.scrollIntoView({ block: 'center' })
        }
      }, 400)
    }
  }
  let qT = 0
  qIn.addEventListener('input', () => {
    clearTimeout(qT)
    qT = setTimeout(() => find(qIn.value), 250)
  })
  qIn.addEventListener('keydown', e => {
    if (e.key === 'Enter') {
      e.preventDefault()
      if (qIn.value.trim().toLowerCase() !== q) find(qIn.value)
      else step(hi + (e.shiftKey ? -1 : 1))
    }
    if (e.key === 'Escape') {
      e.preventDefault()
      e.stopPropagation()
      closeFind()
    }
  })

  /* ---------- buttons and keys ---------- */
  R.querySelector('.rdr-bar').addEventListener('click', e => {
    const b = e.target.closest('[data-k]')
    if (!b) return
    const k = b.dataset.k
    if (k === 'close') close()
    else if (k === 'in') zoomTo(scale * 1.2)
    else if (k === 'out') zoomTo(scale / 1.2)
    else if (k === 'fit') zoomTo(fitScale(), undefined, undefined, true)
    else if (k === 'theme') {
      R.classList.toggle('night')
      store.set(themeKey(), R.classList.contains('night') ? 'night' : 'paper')
    } else if (k === 'find') R.classList.contains('q') ? closeFind() : openFind()
    else if (k === 'qnext') step(hi + 1)
    else if (k === 'qprev') step(hi - 1)
  })
  function onKey(e) {
    if (closed) return
    if (document.querySelector('.keyd')) return
    const mod = e.metaKey || e.ctrlKey
    if (mod && e.key.toLowerCase() === 'f') {
      e.preventDefault()
      e.stopPropagation()
      openFind()
      return
    }
    if (mod && (e.key === '=' || e.key === '+')) {
      e.preventDefault()
      zoomTo(scale * 1.2)
      return
    }
    if (mod && e.key === '-') {
      e.preventDefault()
      zoomTo(scale / 1.2)
      return
    }
    if (mod && e.key === '0') {
      e.preventDefault()
      zoomTo(fitScale(), undefined, undefined, true)
      return
    }
    if (e.key === 'Escape') {
      e.preventDefault()
      e.stopPropagation()
      if (R.classList.contains('q')) closeFind()
      else close()
      return
    }
    const typing = e.target.closest?.('input')
    if (!typing && !mod && (e.key === 'ArrowRight' || e.key === 'ArrowLeft') && box.scrollWidth <= sc.clientWidth + 2) {
      e.preventDefault()
      goPage(cur + (e.key === 'ArrowRight' ? 1 : -1))
    }
  }
  addEventListener('keydown', onKey, true)
  let rT = 0
  function onResize() {
    clearTimeout(rT)
    rT = setTimeout(() => {
      if (fitMode) zoomTo(fitScale(), undefined, undefined, true)
    }, 150)
  }
  addEventListener('resize', onResize)
  pump()
}
