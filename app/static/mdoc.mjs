/* blacklodge: markdown documents in the library. Rendering (markdown-it + LaTeX via KaTeX) and the editor.
   Formulas as in markdown: $…$ inline, $$…$$ (or \[…\]) on their own lines, \(…\) inline too; \$ is a plain dollar.
   Raw HTML in a document is shown as text, never run: the page has the site's cookies. */
const BASE = new URL('./', import.meta.url).href
const KOPT = { throwOnError: false, errorColor: '#d77', strict: 'ignore', trust: false, maxExpand: 500, maxSize: 20 }
const esc = s =>
  String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c])

function script(src, ready) {
  return new Promise((ok, fail) => {
    if (ready()) return ok()
    const s = document.createElement('script')
    s.src = src
    s.onload = () => ok()
    s.onerror = () => fail(new Error('Could not load ' + src))
    document.head.append(s)
  })
}

/* ---------- markdown-it with math ---------- */
function mathPlugin(md) {
  md.inline.ruler.before('escape', 'math_inline', (st, silent) => {
    const s = st.src,
      p = st.pos,
      c = s[p]
    let a, b, d
    if (c === '\\' && (s[p + 1] === '(' || s[p + 1] === '[')) {
      d = s[p + 1] === '['
      const e = s.indexOf(d ? '\\]' : '\\)', p + 2)
      if (e < 0 || !s.slice(p + 2, e).trim()) return false
      a = p + 2
      b = e
      st.pos = e + 2
    } else if (c === '$') {
      if (s[p - 1] === '\\') return false
      if (s[p + 1] === '$') {
        const e = s.indexOf('$$', p + 2)
        if (e < 0 || !s.slice(p + 2, e).trim()) return false
        a = p + 2
        b = e
        d = true
        st.pos = e + 2
      } else {
        // $x$: no space right inside, no digit right after the closing one (so "$5 and $6" stays text)
        if (!s[p + 1] || /\s/.test(s[p + 1])) return false
        let j = p + 1
        while ((j = s.indexOf('$', j)) > 0 && s[j - 1] === '\\') j++
        if (j < 0 || /\s/.test(s[j - 1]) || /\d/.test(s[j + 1] || '')) return false
        a = p + 1
        b = j
        d = false
        st.pos = j + 1
      }
    } else return false
    if (!silent) {
      const t = st.push('math_inline', '', 0)
      t.content = s.slice(a, b)
      t.meta = { d }
    }
    return true
  })
  md.block.ruler.before(
    'fence',
    'math_block',
    (st, start, end, silent) => {
      if (st.sCount[start] - st.blkIndent >= 4) return false
      const line = i => st.src.slice(st.bMarks[i] + st.tShift[i], st.eMarks[i])
      const first = line(start)
      const open = first.startsWith('$$') ? '$$' : first.startsWith('\\[') ? '\\[' : null
      if (!open) return false
      const close = open === '$$' ? '$$' : '\\]'
      let rest = first.slice(2),
        body,
        last = start
      const k = rest.indexOf(close)
      if (k >= 0) {
        // all on one line: only if nothing follows the closing mark
        if (rest.slice(k + 2).trim()) return false
        body = rest.slice(0, k)
      } else {
        const parts = [rest]
        for (let i = start + 1; ; i++) {
          if (i >= end) return false
          const l = line(i)
          if (!l.trim()) return false // a blank line ends the attempt: not a formula
          const e = l.indexOf(close)
          if (e >= 0) {
            if (l.slice(e + 2).trim()) return false
            parts.push(l.slice(0, e))
            last = i
            break
          }
          parts.push(l)
        }
        body = parts.join('\n')
      }
      if (!body.trim()) return false
      if (silent) return true
      st.line = last + 1
      const t = st.push('math_block', 'div', 0)
      t.block = true
      t.content = body
      t.map = [start, st.line]
      return true
    },
    { alt: ['paragraph', 'reference', 'blockquote', 'list'] },
  )
  const holder = (tex, d, tag) =>
    `<${tag} class="${d ? 'mth mthd' : 'mth'}" data-tex="${esc(tex)}"${d ? ' data-display' : ''}>${esc(d ? '$$' + tex + '$$' : '$' + tex + '$')}</${tag}>`
  md.renderer.rules.math_inline = (T, i) => holder(T[i].content, T[i].meta.d, 'span')
  md.renderer.rules.math_block = (T, i) => holder(T[i].content.trim(), true, 'div') + '\n'
}

let MD = null,
  K = null
const kcache = new Map()
export async function ready() {
  if (MD && K) return
  await Promise.all([
    script(BASE + 'markdown-it/markdown-it.min.js?v=15.1.1', () => window.markdownit),
    script(BASE + 'math.js?v=2', () => window.blacklodgeMath),
  ])
  if (!MD) {
    MD = window.markdownit({ html: false, linkify: true, typographer: false, breaks: false })
    MD.use(mathPlugin)
    MD.validateLink = u =>
      !/^\s*(javascript|vbscript|file|data):/i.test(u) || /^\s*data:image\/(png|gif|jpeg|webp);/i.test(u)
  }
  if (!K) K = await window.blacklodgeMath.load()
}

/* ---------- a second line of defence: only plain document markup survives ---------- */
const TAGS = new Set(
  'A B BLOCKQUOTE BR CODE DEL DIV EM H1 H2 H3 H4 H5 H6 HR I IMG LI OL P PRE S SPAN STRONG SUB SUP TABLE TBODY TD TH THEAD TR UL'.split(
    ' ',
  ),
)
const ATTRS = {
  A: ['href', 'title'],
  IMG: ['src', 'alt', 'title'],
  OL: ['start'],
  TH: ['style'],
  TD: ['style'],
  CODE: ['class'],
  SPAN: ['class', 'data-tex', 'data-display'],
  DIV: ['class', 'data-tex', 'data-display'],
}
function clean(root) {
  for (const el of [...root.querySelectorAll('*')]) {
    if (!el.isConnected && !root.contains(el)) continue
    if (!TAGS.has(el.tagName)) {
      el.replaceWith(document.createTextNode(el.textContent))
      continue
    }
    const ok = ATTRS[el.tagName] || []
    for (const at of [...el.attributes]) {
      const n = at.name,
        v = at.value
      if (!ok.includes(n)) {
        el.removeAttribute(n)
        continue
      }
      if (n === 'style' && !/^text-align:\s*(left|center|right);?$/.test(v)) el.removeAttribute(n)
      if (n === 'class' && !/^(mth|mthd|mth mthd|language-[\w+#-]+)$/.test(v)) el.removeAttribute(n)
      if (n === 'href' && !/^(https?:|mailto:|#)/i.test(v)) el.removeAttribute(n)
    }
    if (el.tagName === 'A' && /^https?:/i.test(el.getAttribute('href') || '')) {
      el.target = '_blank'
      el.rel = 'noopener noreferrer'
    }
    if (el.tagName === 'IMG') {
      if (!/^(https:|data:image\/(png|gif|jpeg|webp);)/i.test(el.getAttribute('src') || '')) {
        el.replaceWith(document.createTextNode(el.alt || ''))
        continue
      }
      el.loading = 'lazy'
      el.referrerPolicy = 'no-referrer'
      el.decoding = 'async'
    }
  }
}

const slug = t =>
  'md-' +
  t
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, '-')
    .replace(/^-|-$/g, '')
    .slice(0, 60)
function decorate(root) {
  // [ ] and [x] at the start of a list item: a checkbox
  for (const li of root.querySelectorAll('li')) {
    const host = li.firstElementChild && li.firstElementChild.tagName === 'P' ? li.firstElementChild : li
    const n = host.firstChild
    if (n?.nodeType !== 3) continue
    const m = /^\[( |x|X)\]\s+/.exec(n.data)
    if (!m) continue
    n.data = n.data.slice(m[0].length)
    const b = document.createElement('span')
    b.className = 'mdck' + (m[1] !== ' ' ? ' on' : '')
    b.setAttribute('aria-label', m[1] !== ' ' ? 'done' : 'not done')
    host.prepend(b)
    li.classList.add('mdtask')
  }
  const seen = {}
  for (const h of root.querySelectorAll('h1,h2,h3,h4')) {
    let id = slug(h.textContent) || 'md-h'
    if (seen[id]) id += '-' + ++seen[id]
    else seen[id] = 1
    h.id = id
  }
  for (const t of root.querySelectorAll('table')) {
    // wide tables scroll on their own
    const w = document.createElement('div')
    w.className = 'mdtw'
    t.replaceWith(w)
    w.append(t)
  }
}

function formulas(root) {
  for (const el of root.querySelectorAll('[data-tex]')) {
    const tex = el.getAttribute('data-tex'),
      d = el.hasAttribute('data-display'),
      key = (d ? 'D' : 'I') + tex
    let h = kcache.get(key)
    if (h === undefined) {
      try {
        h = K.renderToString(tex, { ...KOPT, displayMode: d })
      } catch {
        h = null
      }
      if (kcache.size > 3000) kcache.clear()
      kcache.set(key, h)
    }
    if (h) el.innerHTML = h // KaTeX output with trust:false: markup KaTeX made itself
  }
}

export function toHtmlNode(text) {
  const box = document.createElement('div')
  box.innerHTML = MD.render(text || '')
  clean(box)
  decorate(box)
  formulas(box)
  return box
}

/* render markdown into el (el gets the document typography) */
export async function render(el, text) {
  css()
  await ready()
  const box = toHtmlNode(text)
  el.classList.add('mdx')
  el.replaceChildren(...box.childNodes)
  if (!el.mdNav) {
    el.mdNav = true
    el.addEventListener('click', e => {
      // #anchors would change the site's route: scroll inside instead
      const a = e.target.closest('a[href^="#"]')
      if (!a) return
      e.preventDefault()
      const t = el.querySelector(
        '#' +
          CSS.escape(slug(decodeURIComponent(a.getAttribute('href').slice(1)))) +
          ',#' +
          CSS.escape(decodeURIComponent(a.getAttribute('href').slice(1))),
      )
      if (t) t.scrollIntoView({ behavior: 'smooth', block: 'start' })
    })
  }
}

/* ---------- styles ---------- */
let cssDone = false
function css() {
  if (cssDone) return
  cssDone = true
  const s = document.createElement('style')
  s.textContent = `
.mdx{color:var(--md-ink,#d4d4d4);font-size:15.5px;line-height:1.68;font-weight:300;overflow-wrap:break-word;word-break:normal}
.mdx>:first-child{margin-top:0}.mdx>:last-child{margin-bottom:0}
.mdx h1,.mdx h2,.mdx h3,.mdx h4{color:var(--md-ink,#f0f0f0);font-weight:400;line-height:1.25;letter-spacing:-.01em;margin:1.6em 0 .55em;scroll-margin-top:16px}
.mdx h1{font-size:1.75em;font-weight:300}.mdx h2{font-size:1.38em}.mdx h3{font-size:1.14em}.mdx h4{font-size:1em;color:var(--md-ink,#cfcfcf)}
.mdx p,.mdx ul,.mdx ol,.mdx blockquote,.mdx pre,.mdx .mdtw,.mdx .mthd{margin:0 0 1em}
.mdx ul,.mdx ol{padding-left:1.5em}.mdx li{display:list-item;margin:.22em 0;padding:0;background:none;border-radius:0;gap:0;font-weight:inherit;font-size:inherit}
.mdx li s{text-decoration:line-through;color:inherit}.mdx li s::after{content:none}.mdx li>p{margin:0 0 .4em}
.mdx li.mdtask{list-style:none;margin-left:-1.4em}
.mdck{display:inline-block;width:14px;height:14px;border-radius:4px;box-shadow:inset 0 0 0 1.5px var(--md-mut,#777);margin-right:9px;vertical-align:-2px}
.mdck.on{background:#e8e8e8 url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3E%3Cpath d='M3.5 8.5l3 3 6-7' stroke='%23050505' stroke-width='2' fill='none'/%3E%3C/svg%3E") center/12px no-repeat;box-shadow:none}
.mdx a{color:var(--md-ink,#f2f2f2);text-decoration:underline;text-decoration-color:rgba(var(--md-line,255,255,255),.3);text-underline-offset:3px}
.mdx a:hover{text-decoration-color:var(--md-ink,#fff)}
.mdx strong{color:var(--md-ink,#f0f0f0);font-weight:600}
.mdx code{font:13.5px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace;background:rgba(var(--md-line,255,255,255),.07);border-radius:5px;padding:.1em .35em}
.mdx pre{background:rgba(var(--md-line,255,255,255),.04);border-radius:10px;padding:12px 14px;overflow:auto;box-shadow:inset 0 0 0 1px rgba(var(--md-line,255,255,255),.05)}
.mdx pre code{background:none;padding:0;font-size:13px}
.mdx blockquote{margin-left:0;padding:.1em 0 .1em 1em;color:var(--md-mut,#a9a9a9);box-shadow:inset 2px 0 0 rgba(var(--md-line,255,255,255),.22)}
.mdx hr{border:0;height:1px;background:rgba(var(--md-line,255,255,255),.1);margin:1.8em 0}
.mdx img{max-width:100%;height:auto;border-radius:8px}
.mdx .mdtw{overflow-x:auto}
.mdx table{border-collapse:collapse;font-size:14px;min-width:50%}
.mdx th,.mdx td{padding:6px 12px;border-bottom:1px solid rgba(var(--md-line,255,255,255),.08);text-align:left}
.mdx th{color:var(--md-ink,#eee);font-weight:500;border-bottom-color:rgba(var(--md-line,255,255,255),.2)}
.mdx .mthd{display:block;overflow-x:auto;overflow-y:hidden;padding:2px 0}
.mdx .mthd .katex-display{margin:0}
.mdx .katex{font-size:1.08em}
.mde{position:fixed;inset:0;z-index:40;display:flex;flex-direction:column;background:var(--md-bg,#0a0a0a);color:var(--md-ink,#d6d6d6);font:14px/1.4 "Inter Tight",system-ui,-apple-system,sans-serif;animation:mdein .2s ease-out}
@keyframes mdein{from{opacity:0}}
.mde-bar{flex:none;display:flex;align-items:center;gap:4px;padding:8px 10px;background:var(--md-panel,rgba(14,14,14,.94));box-shadow:0 1px 0 rgba(var(--md-line,255,255,255),.05);overflow-x:auto;scrollbar-width:none}
.mde-bar::-webkit-scrollbar{display:none}
.mde button,.mde a.b{font:inherit;font-size:13.5px;min-width:34px;height:34px;padding:0 10px;border:0;border-radius:10px;background:none;color:var(--md-mut,#9a9a9a);cursor:pointer;text-decoration:none;display:inline-flex;align-items:center;justify-content:center;white-space:nowrap;flex:none;transition:color .15s,background .15s}
.mde .mde-tools svg{width:17px;height:17px;fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round}.mde .mde-tools svg circle{fill:currentColor;stroke-width:1.6}
.mde button:hover,.mde a.b:hover{color:var(--md-ink,#fff);background:rgba(var(--md-line,255,255,255),.08)}
.mde button.on{color:var(--md-on,#050505);background:rgba(var(--md-line,255,255,255),.88)}
.mde button:disabled{opacity:.35;cursor:default;background:none}
.mde-t{flex:1;min-width:90px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--md-ink,#cfcfcf);padding:0 8px}
.mde-st{flex:none;font-size:12.5px;color:var(--md-mut,#6f6f6f);padding:0 8px;font-variant-numeric:tabular-nums;white-space:nowrap}
.mde-st.err{color:#e07a7a}
.mde-sep{flex:none;width:1px;height:20px;background:rgba(var(--md-line,255,255,255),.08);margin:0 4px}
.mde-tools{display:flex;gap:2px}
.mde-tools button{min-width:30px;padding:0 7px;font-size:13px}
.mde-seg{display:flex;gap:2px;background:rgba(var(--md-line,255,255,255),.04);border-radius:11px;padding:2px}
.mde-seg button{height:30px}
.mde-conf{flex:none;display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:8px 16px;background:#1c1414;color:#e6c5c5;font-size:13.5px}
.mde-conf button{height:30px;background:rgba(var(--md-line,255,255,255),.08);color:var(--md-ink,#eee)}
.mde-main{flex:1;min-height:0;display:flex}
.mde-ta{flex:1;min-width:0;border:0;outline:none;resize:none;margin:0;padding:22px clamp(16px,3vw,36px) 40vh;background:var(--md-bg,#0a0a0a);color:var(--md-ink,#e2e2e2);font:14px/1.65 ui-monospace,SFMono-Regular,Menlo,monospace;tab-size:2;caret-color:var(--md-ink,#fff)}
.mde-ta::placeholder{color:var(--md-mut,#555)}
.mde-pv{flex:1;min-width:0;overflow:auto;padding:22px clamp(16px,3vw,40px) 40vh;background:var(--md-bg,#0d0d0d);box-shadow:inset 1px 0 0 rgba(var(--md-line,255,255,255),.06)}
.mde-pv>.mdx{max-width:760px;margin:0 auto}
.mde.v-write .mde-pv,.mde.v-read .mde-ta{display:none}
.mde.v-read .mde-pv{box-shadow:none;background:var(--md-bg,#0a0a0a)}
.mde.v-read :is(.mde-tools,.mde-tsep,[data-k=up]){display:none}
.mde-h{flex:none;width:300px;overflow:auto;background:var(--md-panel,#0f0f0f);box-shadow:inset 1px 0 0 rgba(var(--md-line,255,255,255),.06);padding:12px}
.mde-h[hidden]{display:none}
.mde-h h4{margin:4px 6px 10px;font-weight:400;color:var(--md-mut,#bbb);font-size:13px;letter-spacing:.04em;text-transform:uppercase}
.mde-h button{display:flex;flex-direction:column;align-items:flex-start;width:100%;height:auto;padding:8px 10px;text-align:left;gap:2px}
.mde-h button small{color:var(--md-mut,#666);font-size:12px}
.mde-h .on small{color:var(--md-mut,#333)}
.mde-hb{display:none;align-items:center;gap:8px;padding:8px 16px;background:var(--md-panel,#141414);font-size:13.5px;color:var(--md-mut,#bbb);flex-wrap:wrap}
.mde.hist .mde-hb.show{display:flex}
.mde-hb button{height:30px;background:rgba(var(--md-line,255,255,255),.08);color:var(--md-ink,#eee)}
.mde-bar>*{flex:none}.mde-bar>.mde-t{flex:1 1 auto}
@media(max-width:760px){.mde-bar{flex-wrap:wrap;row-gap:3px;overflow:visible}.mde-bar .mde-sep{display:none}.mde-bar>.mde-t{flex:1 1 0;min-width:0}.mde-seg{order:2}.mde-bar::before{content:"";order:3;flex:none;width:100%;height:0}.mde-tools{order:4;overflow-x:auto;scrollbar-width:none}.mde-bar>.mde-tools{flex:1 1 0;min-width:0}.mde-tools::-webkit-scrollbar{display:none}.mde-bar :is([data-k=up],[data-k=hist],[data-k=dl]){order:5}
.mde .mde-split{display:none}.mde-h{position:absolute;right:0;top:50px;bottom:0;width:min(300px,86vw);z-index:2;box-shadow:-20px 0 60px rgba(0,0,0,.6)}.mde-ta,.mde-pv{padding-left:16px;padding-right:16px}.mdx{font-size:15px}}
`
  document.head.append(s)
}

/* ---------- the editor ---------- */
const when = ms =>
  new Date(ms).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })

async function siteRequest(method, path, body, keep) {
  const data = body ? JSON.stringify(body) : undefined
  // keepalive lets the last save finish when the tab closes (browsers allow it for small bodies only)
  const r = await fetch('api/' + path, {
    method,
    cache: 'no-store',
    headers: body ? { 'Content-Type': 'application/json' } : {},
    body: data,
    keepalive: !!keep && !!data && new TextEncoder().encode(data).length < 60000,
  })
  const j = await r.json().catch(() => ({}))
  return { status: r.status, ok: r.ok, j }
}

/* opts: request(method, path, body, keep) -> {status, ok, j} (instead of this site's own API), download(id) -> address
   of the .md file, parent (an open <dialog>: everything outside it does not react); id (null: a new document, made on the first save), title, view ('split'|'write'|'read'),
   text (current, or null when the paper has no document yet), rev, group (for a new one),
   onCreated(result), onSaved(result, text), onClose(), signIn() */
export async function openEditor(o) {
  const req = o.request || siteRequest,
    fileUrl = o.download || (id => `api/library/${id}/md?raw=1`)
  document.querySelector('.mde')?.closeEditor?.(true)
  css()
  const narrow = matchMedia('(max-width:760px)').matches
  let view = o.view || (narrow ? 'write' : 'split')
  if (narrow && view === 'split') view = 'write'
  const E = document.createElement('div')
  E.className = 'mde v-' + view
  E.setAttribute('role', 'dialog')
  E.setAttribute('aria-label', 'Document: ' + o.title)
  E.innerHTML = `<div class="mde-bar">
    <button data-k="close" title="Back (Esc)" aria-label="Back">←</button>
    <div class="mde-t" title="${esc(o.title)}">${esc(o.title)}</div>
    <span class="mde-st" aria-live="polite"></span>
    <div class="mde-tools" role="toolbar" aria-label="Formatting">
      <button data-f="h" title="Heading">H</button><button data-f="b" title="Bold (⌘B)"><b>B</b></button><button data-f="i" title="Italic (⌘I)"><i>I</i></button>
      <button data-f="code" title="Code" aria-label="Code"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8.5 7L3.5 12l5 5M15.5 7l5 5-5 5"/></svg></button><button data-f="link" title="Link (⌘K)" aria-label="Link"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/></svg></button><button data-f="ul" title="List" aria-label="List"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9.5 6.5H20M9.5 12H20M9.5 17.5H20"/><circle cx="4.8" cy="6.5" r=".6"/><circle cx="4.8" cy="12" r=".6"/><circle cx="4.8" cy="17.5" r=".6"/></svg></button><button data-f="task" title="Checklist" aria-label="Checklist"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="4" width="16" height="16" rx="4"/><path d="M8.5 12.2l2.5 2.5 4.5-5"/></svg></button><button data-f="quote" title="Quote" aria-label="Quote"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6v12M9 8h11M9 12h11M9 16h7"/></svg></button>
      <button data-f="m" title="Inline formula: $…$">$x$</button><button data-f="mm" title="Formula on its own line: $$…$$">∑</button>
    </div>
    <span class="mde-sep mde-tsep"></span>
    <div class="mde-seg" role="group" aria-label="View"><button data-v="write">Write</button><button data-v="split" class="mde-split">Split</button><button data-v="read">Read</button></div>
    <span class="mde-sep"></span>
    <button data-k="hist" title="Earlier versions">History</button>
    <button data-k="up" title="Put the text of an .md file here">↑ .md</button><input data-k="file" type="file" accept=".md,.markdown,.txt,text/markdown,text/plain" hidden aria-label="Markdown file">
    <a class="b" data-k="dl" href="${esc(fileUrl(o.id ?? 0))}" download title="Download the .md file">↓ .md</a>
  </div>
  <div class="mde-conf" hidden></div>
  <div class="mde-hb"></div>
  <div class="mde-main"><textarea class="mde-ta" spellcheck="true" aria-label="Markdown" placeholder="# Title&#10;&#10;Write in markdown. Formulas: $E=mc^2$ inline, or&#10;&#10;$$&#10;\\int_0^1 f(x)\\,dx&#10;$$"></textarea><div class="mde-pv" tabindex="-1"><div class="mdx"></div></div><aside class="mde-h" hidden aria-label="History"></aside></div>`
  ;(o.parent || document.body).append(E)
  document.documentElement.style.overflow = 'hidden'
  if (o.id != null) E.dataset.id = o.id
  const q = s => E.querySelector(s)
  const ta = q('.mde-ta'),
    pv = q('.mde-pv'),
    pvx = q('.mde-pv .mdx'),
    st = q('.mde-st'),
    conf = q('.mde-conf'),
    hb = q('.mde-hb'),
    hist = q('.mde-h')
  const dl = q('[data-k=dl]')

  let base = o.rev || 0,
    saved = o.text == null ? '' : o.text,
    exists = o.text != null,
    closed = false
  let timer = 0,
    inflight = null,
    again = false,
    failing = false,
    showing = null
  ta.value = saved

  const status = (t, err) => {
    st.textContent = t
    st.classList.toggle('err', !!err)
  }
  const dirty = () => ta.value !== saved
  const idle = () => status(dirty() ? 'Edited' : exists ? 'Saved' : 'New')
  const hb2 = q('[data-k=hist]')
  dl.hidden = hb2.hidden = !exists
  idle()

  function setView(v) {
    view = v
    E.classList.remove('v-write', 'v-split', 'v-read')
    E.classList.add('v-' + v)
    for (const b of E.querySelectorAll('[data-v]')) b.classList.toggle('on', b.dataset.v === v)
    if (v !== 'write') preview(true)
    if (v !== 'read') ta.focus({ preventScroll: true })
    else pv.focus({ preventScroll: true })
    try {
      localStorage.setItem('blacklodge-md-view', v)
    } catch {}
  }

  let pvTimer = 0
  function preview(now) {
    clearTimeout(pvTimer)
    if (view === 'write' && !showing) return
    const go = async () => {
      const top = pv.scrollTop
      await render(pvx, showing ? showing.text : ta.value)
      pv.scrollTop = top
    }
    if (now) go()
    else pvTimer = setTimeout(go, ta.value.length > 60000 ? 350 : 120)
  }

  async function save(force, keep) {
    clearTimeout(timer)
    if (inflight) {
      again = true
      return inflight
    }
    if (!dirty() && exists) {
      idle()
      return
    }
    const text = ta.value
    if (!exists && !text.trim()) {
      idle()
      return
    }
    status('Saving…')
    inflight = (async () => {
      let r
      try {
        r =
          o.id == null
            ? await req('POST', 'library/md', { text, group: o.group ?? null }, keep)
            : await req('POST', `library/${o.id}/md`, { text, base_rev: base, keep_old: !!force, compact: true }, keep)
      } catch {
        failing = true
        status('Not saved: offline', true)
        return
      }
      if (r.status === 401) {
        failing = true
        status('Not saved: sign in', true)
        o.signIn?.()
        return
      }
      if (r.status === 409) {
        failing = true
        status('Not saved', true)
        return conflict(r.j.error)
      }
      if (!r.ok) {
        failing = true
        status('Not saved: ' + (r.j.error || 'server error'), true)
        return
      }
      if (o.id == null) {
        o.id = r.j.id
        r.j.rev = r.j.rev || 1
        E.dataset.id = o.id
        dl.href = fileUrl(o.id)
        o.onCreated?.(r.j)
      }
      failing = false
      base = r.j.rev
      saved = text
      exists = true
      dl.hidden = hb2.hidden = false
      conf.hidden = true
      o.onSaved?.(r.j, text)
      idle()
    })()
    try {
      await inflight
    } finally {
      inflight = null
    }
    if (again && !closed) {
      again = false
      return save()
    }
  }

  async function conflict(msg) {
    conf.hidden = false
    conf.innerHTML = `<span>${esc(msg || 'Someone saved this document meanwhile.')}</span><button data-c="mine">Save mine (theirs stays in History)</button><button data-c="theirs">Load theirs</button>`
  }
  conf.addEventListener('click', async e => {
    const c = e.target.closest('[data-c]')
    if (!c) return
    const r = await req('GET', `library/${o.id}/md`)
    if (!r.ok) {
      status('Could not reach the server', true)
      return
    }
    if (c.dataset.c === 'mine') {
      base = r.j.rev
      conf.hidden = true
      save(true)
    } else {
      if (dirty() && !confirm('Your changes since the last save will be lost. Load their version?')) return
      base = r.j.rev
      saved = r.j.text
      ta.value = saved
      exists = true
      conf.hidden = true
      failing = false
      idle()
      preview(true)
      o.onTheirs?.(r.j)
    }
  })

  ta.addEventListener('input', () => {
    idle()
    clearTimeout(timer)
    timer = setTimeout(save, 1200)
    preview()
  })
  // editor and preview scroll together (by proportion)
  let syncing = false
  ta.addEventListener('scroll', () => {
    if (view !== 'split' || syncing) return
    const k = ta.scrollTop / Math.max(1, ta.scrollHeight - ta.clientHeight)
    syncing = true
    pv.scrollTop = k * (pv.scrollHeight - pv.clientHeight)
    requestAnimationFrame(() => {
      syncing = false
    })
  })

  /* formatting */
  function insert(text, selFrom, selTo) {
    const a = ta.selectionStart
    ta.focus()
    if (!document.execCommand('insertText', false, text)) {
      ta.setRangeText(text, ta.selectionStart, ta.selectionEnd, 'end')
      ta.dispatchEvent(new Event('input'))
    }
    if (selFrom != null) ta.setSelectionRange(a + selFrom, a + (selTo ?? selFrom))
  }
  function wrap(l, r, ph) {
    const a = ta.selectionStart,
      b = ta.selectionEnd,
      s = ta.value.slice(a, b) || ph
    insert(l + s + r, l.length, l.length + s.length)
  }
  function lines(prefix) {
    const v = ta.value,
      a = v.lastIndexOf('\n', ta.selectionStart - 1) + 1
    let end = ta.selectionEnd
    if (end > ta.selectionStart && v[end - 1] === '\n') end--
    let b = v.indexOf('\n', end)
    if (b < 0) b = v.length
    const L = v.slice(a, b).split('\n'),
      all = L.every(x => x.startsWith(prefix))
    const strip = x => x.replace(/^(#{1,6} |> |- \[[ xX]\] |- )/, '')
    const out = L.map(x => (all ? x.slice(prefix.length) : prefix + strip(x))).join('\n')
    ta.setSelectionRange(a, b)
    insert(out)
    ta.setSelectionRange(a, a + out.length)
  }
  const F = {
    h: () => lines('## '),
    b: () => wrap('**', '**', 'bold'),
    i: () => wrap('*', '*', 'italic'),
    code: () => wrap('`', '`', 'code'),
    link: () => {
      const a = ta.selectionStart,
        s = ta.value.slice(a, ta.selectionEnd) || 'text'
      insert(`[${s}](https://)`, s.length + 3, s.length + 11)
    },
    ul: () => lines('- '),
    task: () => lines('- [ ] '),
    quote: () => lines('> '),
    m: () => wrap('$', '$', 'x^2'),
    mm: () => {
      const s = ta.value.slice(ta.selectionStart, ta.selectionEnd) || '\\sum_{i=1}^{n} x_i'
      const pre = ta.selectionStart && ta.value[ta.selectionStart - 1] !== '\n' ? '\n\n' : ''
      insert(`${pre}$$\n${s}\n$$\n`, pre.length + 3, pre.length + 3 + s.length)
    },
  }

  /* A file takes the place of the text. What was written here is saved first and stays in History. */
  const pick = q('[data-k=file]')
  async function fromFile(file) {
    if (!file) return
    if (file.size > 1048576) return status('The file is larger than 1 MB', true)
    let text
    try {
      text = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer())
    } catch {
      return status('This is not a text file', true)
    }
    if (!text.trim() || text.includes('\0'))
      return status(text.trim() ? 'This is not a text file' : 'The file is empty', true)
    if (closed) return
    if (!hist.hidden) closeHist()
    const before = ta.value.trim() !== ''
    if (before && dirty()) {
      await save()
      if (inflight) await inflight
      if (closed || failing || dirty()) return
    }
    if (view === 'read') setView(narrow ? 'write' : 'split')
    ta.focus()
    ta.select()
    insert(text)
    ta.setSelectionRange(0, 0)
    ta.scrollTop = 0
    await save(before)
    if (!closed && !failing && !dirty()) status(before ? 'Saved. The former text is in History' : 'Saved')
  }
  pick.addEventListener('change', () => {
    const file = pick.files[0]
    pick.value = ''
    fromFile(file)
  })
  E.addEventListener('dragover', e => {
    if ([...e.dataTransfer.types].includes('Files')) e.preventDefault()
  })
  E.addEventListener('drop', e => {
    if (e.dataTransfer.files.length) {
      e.preventDefault()
      fromFile(e.dataTransfer.files[0])
    }
  })

  /* history */
  async function openHist() {
    if (!hist.hidden) return closeHist()
    hist.hidden = false
    E.classList.add('hist')
    q('[data-k=hist]').classList.add('on')
    hist.innerHTML = '<h4>History</h4><p style="color:#666;margin:6px">Loading…</p>'
    const r = await req('GET', `library/${o.id}/md/versions`)
    if (closed || hist.hidden) return
    const V = (r.ok && r.j.versions) || []
    hist.innerHTML =
      '<h4>History</h4>' +
      (V.length
        ? V.map(
            v =>
              `<button data-r="${v.rev}"${v.current ? ' data-cur' : ''}><span>${v.current ? 'Now' : 'rev ' + v.rev}${v.by ? ' · ' + esc(v.by) : ''}</span><small>${when(v.at)} · ${(v.size / 1024).toFixed(v.size < 10240 ? 1 : 0)} KB</small></button>`,
          ).join('')
        : '<p style="color:#666;margin:6px">No earlier versions yet. Edits one person makes in a row are kept as one version.</p>')
  }
  function closeHist() {
    hist.hidden = true
    E.classList.remove('hist')
    q('[data-k=hist]').classList.remove('on')
    showing = null
    hb.classList.remove('show')
    ta.readOnly = false
    if (view === 'write') pv.style.display = ''
    preview(true)
  }
  hist.addEventListener('click', async e => {
    const b = e.target.closest('[data-r]')
    if (!b) return
    for (const x of hist.querySelectorAll('[data-r]')) x.classList.toggle('on', x === b)
    if (b.hasAttribute('data-cur')) {
      showing = null
      hb.classList.remove('show')
      ta.readOnly = false
      preview(true)
      return
    }
    const r = await req('GET', `library/${o.id}/md/versions/${b.dataset.r}`)
    if (!r.ok) {
      status('Could not load that version', true)
      return
    }
    showing = { rev: +b.dataset.r, text: r.j.text }
    hb.innerHTML = `<span>Showing rev ${showing.rev} (read only)</span><button data-h="restore">Restore this version</button><button data-h="back">Back to now</button>`
    hb.classList.add('show')
    if (view === 'write') setView(narrow ? 'read' : 'split')
    preview(true)
  })
  hb.addEventListener('click', e => {
    const b = e.target.closest('[data-h]')
    if (!b) return
    if (b.dataset.h === 'restore' && showing) {
      const t = showing.text
      closeHist()
      ta.focus()
      ta.select()
      insert(t) // through insertText: ⌘Z brings the text back
      save()
    } else closeHist()
  })

  E.addEventListener('click', e => {
    const b = e.target.closest('button')
    if (!b) return
    if (b.dataset.k === 'close') return close()
    if (b.dataset.k === 'hist') return openHist()
    if (b.dataset.k === 'up') return pick.click()
    if (b.dataset.v) return setView(b.dataset.v)
    if (b.dataset.f && F[b.dataset.f]) {
      if (view === 'read') setView(narrow ? 'write' : 'split')
      F[b.dataset.f]()
    }
  })

  function onKey(e) {
    const mod = e.metaKey || e.ctrlKey
    if (e.key === 'Escape') {
      e.preventDefault()
      e.stopPropagation()
      if (!hist.hidden) closeHist()
      else close()
      return
    }
    if (mod && e.key.toLowerCase() === 's') {
      e.preventDefault()
      save()
      return
    }
    if (e.target !== ta) return
    if (mod && !e.shiftKey && !e.altKey) {
      const k = e.key.toLowerCase()
      if (k === 'b') {
        e.preventDefault()
        F.b()
      } else if (k === 'i') {
        e.preventDefault()
        F.i()
      } else if (k === 'k') {
        e.preventDefault()
        F.link()
      }
    } else if (e.key === 'Tab' && !e.shiftKey && !mod && !e.altKey) {
      e.preventDefault()
      insert('  ')
    }
  }
  addEventListener('keydown', onKey, true)
  const onUnload = e => {
    if (dirty() || inflight) {
      e.preventDefault()
      e.returnValue = ''
    }
  }
  addEventListener('beforeunload', onUnload)
  const onHide = e => {
    if ((e.type === 'pagehide' || document.visibilityState === 'hidden') && dirty()) save(false, true)
  }
  addEventListener('pagehide', onHide)
  document.addEventListener('visibilitychange', onHide)

  async function close(silent) {
    if (closed) return
    if (!silent && (dirty() || inflight)) {
      await save()
      if (dirty() && !confirm('This document is not saved. Close anyway and lose the changes?')) return
    }
    closed = true
    clearTimeout(timer)
    clearTimeout(pvTimer)
    removeEventListener('keydown', onKey, true)
    removeEventListener('beforeunload', onUnload)
    document.removeEventListener('visibilitychange', onHide)
    removeEventListener('pagehide', onHide)
    // closed without asking (the address changed): what is typed still goes to the server
    const last = () => {
      if (dirty()) {
        closed = false
        save(false, true)
        closed = true
      }
    }
    if (silent) {
      if (inflight) inflight.then(last, last)
      else last()
    }
    E.remove()
    document.documentElement.style.overflow = document.querySelector('.lpw,.mde,.rdr') ? 'hidden' : '' // still locked only if another overlay is open
    if (!silent && o.onClose) o.onClose()
  }
  E.closeEditor = close

  setView(view)
  if (view !== 'read') {
    ta.focus({ preventScroll: true })
    ta.setSelectionRange(0, 0)
  }
  return E
}
