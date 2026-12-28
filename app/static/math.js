/* blacklodge math: LaTeX formulas as in markdown, rendered with KaTeX.
   $…$ inline, $$…$$ on its own line, \$ for a plain dollar sign. Elements with data-tex="…" are rendered too
   (data-display for a display formula). KaTeX loads only when a page actually has a formula.

   In a visualization:  <script src="/static/math.js" data-auto></script>
     data-auto renders the whole page once it has loaded;
     blacklodgeMath.set(el, 'text with $x^2$') sets the text of an element and renders its formulas;
     blacklodgeMath.render(el) renders formulas already inside el;
     blacklodgeMath.tex(el, '\\frac{a}{b}', true) puts one formula (display when true) into el. */
;(() => {
  if (window.blacklodgeMath) return
  const me = document.currentScript
  const base = new URL('katex/', me?.src ? me.src : location.href).href
  const SKIP = /^(CODE|PRE|SCRIPT|STYLE|TEXTAREA|INPUT|SELECT|OPTION|KBD|SAMP|NOSCRIPT)$/
  const OPT = { throwOnError: false, errorColor: '#d77', strict: 'ignore', trust: false, maxExpand: 500, maxSize: 20 }
  let loading = null

  function load() {
    if (window.katex) return Promise.resolve(window.katex)
    if (!loading)
      loading = new Promise((ok, fail) => {
        const l = document.createElement('link')
        l.rel = 'stylesheet'
        l.href = base + 'katex.min.css'
        document.head.append(l)
        const s = document.createElement('script')
        s.src = base + 'katex.min.js'
        s.onload = () => ok(window.katex)
        s.onerror = () => {
          loading = null
          fail(new Error('KaTeX did not load'))
        }
        document.head.append(s)
      })
    return loading
  }

  // text -> parts [{t}] and [{m, d}], or null when there is no formula
  function split(s) {
    if (s.indexOf('$') < 0) return null
    const out = []
    let i = 0,
      last = 0,
      found = false
    const text = a => {
      if (a) out.push({ t: a.replace(/\\\$/g, '$') })
    }
    while (i < s.length) {
      const k = s.indexOf('$', i)
      if (k < 0) break
      i = k
      if (s[i - 1] === '\\') {
        i++
        continue
      }
      if (s[i + 1] === '$') {
        // $$ display $$
        const j = s.indexOf('$$', i + 2)
        if (j > i + 2 && s.slice(i + 2, j).trim()) {
          text(s.slice(last, i))
          out.push({ m: s.slice(i + 2, j), d: true })
          i = last = j + 2
          found = true
        } else i += 2
        continue
      }
      // $inline$: no space right after the opening one; the next unescaped $ closes it,
      // and only if there is no space right before it and no digit right after it
      let j = i + 1
      while ((j = s.indexOf('$', j)) > 0 && s[j - 1] === '\\') j++
      const a = s[i + 1]
      if (j > i + 1 && a && !/\s/.test(a) && !/\s/.test(s[j - 1]) && !/\d/.test(s[j + 1] || '') && s[j + 1] !== '$') {
        text(s.slice(last, i))
        out.push({ m: s.slice(i + 1, j), d: false })
        i = last = j + 1
        found = true
      } else i++
    }
    if (!found) return null
    text(s.slice(last))
    return out
  }

  function skipped(n, root) {
    for (let e = n.parentElement; e && e !== root.parentElement; e = e.parentElement)
      if (
        SKIP.test(e.tagName) ||
        e.classList.contains('katex') ||
        e.hasAttribute('data-no-math') ||
        e.isContentEditable
      )
        return true
    return false
  }

  function find(root) {
    const jobs = []
    if (root.nodeType === 1 && root.hasAttribute('data-tex') && !root.querySelector('.katex')) jobs.push({ el: root })
    if (root.querySelectorAll)
      for (const el of root.querySelectorAll('[data-tex]')) if (!el.querySelector('.katex')) jobs.push({ el })
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
    for (let n; (n = w.nextNode()); ) {
      if (n.data.indexOf('$') < 0 || skipped(n, root)) continue
      const parts = split(n.data)
      if (parts) jobs.push({ node: n, parts })
    }
    return jobs
  }

  function one(K, el, tex, display) {
    try {
      K.render(tex, el, { ...OPT, displayMode: !!display })
    } catch {
      el.textContent = tex
    }
  }

  async function render(root) {
    if (!root) return 0
    const jobs = find(root)
    if (!jobs.length) return 0
    const K = await load()
    for (const j of jobs) {
      if (j.el) {
        one(K, j.el, j.el.getAttribute('data-tex'), j.el.hasAttribute('data-display'))
        continue
      }
      if (!j.node.parentNode) continue
      const f = document.createDocumentFragment()
      for (const p of j.parts) {
        if (p.t !== undefined) {
          f.append(p.t)
          continue
        }
        const sp = document.createElement('span')
        sp.className = p.d ? 'math math-display' : 'math'
        if (p.d) sp.style.display = 'block'
        one(K, sp, p.m, p.d)
        f.append(sp)
      }
      j.node.replaceWith(f)
    }
    return jobs.length
  }

  function set(el, s) {
    el.textContent = s == null ? '' : String(s)
    return render(el)
  }
  async function tex(el, t, display) {
    const K = await load()
    one(K, el, t, display)
  }

  window.blacklodgeMath = { render, set, tex, split, load }
  if (me?.hasAttribute('data-auto')) {
    const go = () => render(document.body).catch(() => {})
    document.readyState === 'loading' ? addEventListener('DOMContentLoaded', go) : go()
  }
})()
