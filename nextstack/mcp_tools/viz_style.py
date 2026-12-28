"""The house style of method visualizations: the guide for agents and the check."""

import re

from nextstack.slides import viz_outline

STYLE_ID = "blacklodge-2026-12"

VIZ_GUIDE = r"""# Method visualizations on blacklodge

A visualization is a short slide show that explains HOW a paper's method works: the problem, the idea, each step of the
method as an animation, the result. It is one HTML file played by the site's player. It runs in a sandbox: no network
requests (fetch is blocked), no access to the site; scripts from cdn.jsdelivr.net / unpkg.com / cdnjs.cloudflare.com
may be loaded with <script src>. Up to 15 MB, but a few tens of KB is typical. Write in the language that the team
uses in its other presentations and notes.

## File format

<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Method: how it works</title>
<script src="/static/viz.js?v=2"></script>
</head><body>

<script data-part="common">
// optional: helpers shared by several slides (functions, constants, data). Use viz.X etc. inside them.
</script>

<script data-slide="idea">
slide({
  title: 'The idea of the method',
  sub: String.raw`The line under the title; formulas as in markdown: $\lambda v_s$`,
  fx: String.raw`$$\tilde h = h + \lambda v_s$$`,   // line under the scene: text and/or formulas (optional)
  dur: 12,                                          // seconds before the next slide
  ctl: [{id: 'lam', label: 'λ', min: 0, max: 1, step: .01, value: .3},          // a slider -> v.P.lam
        {id: 'mode', label: 'mode', type: 'seg', opts: ['A', 'B'], value: 0}],  // buttons  -> v.P.mode (index)
  draw(t, v) {                     // canvas animation; t = seconds since the slide began; called every frame
    const {X, W, H, P, N, C, txt, mtxt, wrap, box, arrow, ph, foot, clamp} = v;
    const bottom = foot('Numbers for illustration.', {hide: N, a: clamp((t - 6) / 1.5)});
    txt('h', 40, 40, {size: N ? 12 : 14, c: C.txt});
    arrow(40, 60, 40 + 200 * ph(t, 0, 2), 60, {c: C.ink});   // grows from 0 to 1 between t=0 s and t=2 s
  }
  // or instead of draw: html: '<div style="padding:20px"> Text with a formula $E=mc^2$</div>'
});
</script>
<!-- more slides: one <script data-slide="id"> each, in the order they are shown -->
</body></html>

Slide ids: lowercase latin, digits, - and _ (e.g. problem, vsv, steering, results). Keep them stable: they are how
slides are edited later.

## What draw(t, v) gets
- v.X — CanvasRenderingContext2D, already scaled for the screen; v.W, v.H — size in CSS pixels (the stage between the
  header and the formula line; it changes with the window, so lay out from W and H every frame).
- v.P — slider / button values by id. v.DPR — pixel ratio.
- txt(s, x, y, {size, w, c, a, al:'left|center|right', bl, font, bg}) — text, returns its width; bg: true puts a dark
  plate under it, for labels that sit on lines or charts; keep: true shifts it to stay inside the stage.
- mtxt(s, x, y, {...same}) — text with a little TeX on the canvas: h_t, o_{aug}, v^{l}_{s}, \lambda, \gamma, \tilde h.
- wrap(s, x, y, maxW, {size, c, a, up, dry}) — text in several lines; up: lines go up from y; dry: only measure.
  Returns the height. Use it for every long caption so nothing runs out of the frame or onto other things.
- box(x, y, w, h, {r, fill, stroke, lw, dash}), rr(x, y, w, h, r) (path), arrow(x1, y1, x2, y2, {c, lw, head, dash, a}).
- C — the house palette (below); N — true when the stage is narrow (W < 560).
- foot(s, {hide, a}) — a footnote at the bottom of the stage; returns the y above it, so the scene ends there.
- ph(t, a, b) — eased 0..1 between moments a and b; lerp, clamp, ease, noise(i) (stable pseudo-random), F(size, weight)
  and MONO(size) — fonts.
- viz.math(), viz.setText(el, s) — render formulas in your own HTML elements.

## Formulas
In sub, fx and html write LaTeX as in markdown: $…$ inline, $$…$$ displayed, \$ for a dollar sign. Rendered by KaTeX.
Write the strings with String.raw`…` so backslashes stay single. On the canvas use mtxt for short labels.

## House style (style id: blacklodge-2026-12)
All presentations on the site look and move alike. Follow this exactly; the team will compare them side by side.
The write tools (library_viz_set with html, library_viz_slide_put, library_viz_edit) take style="blacklodge-2026-12":
it says that you have read this guide and follow it. Without it the call is refused.

Story
- 5-8 slides, one idea each, in this order: the problem (why the obvious approach fails) -> the key observation
  -> the method, one step per slide -> what it gives (the paper's real numbers) -> limits / what stays open.
- Slide ids in latin: problem, observation, step1..., results, limits.
- Visualization title: "<Method>: how it works" (e.g. "VISTA: how it works", in Russian "VISTA: как работает").

Text (terms like VLM, logit lens, residual stream stay in English in any language; symbols as in the paper)
- title: a statement, not a label, up to ~60 characters: “A right answer does not mean that the model has looked”,
  not “The problem”.
- sub: 1-2 sentences, up to ~220 characters: what the viewer should notice on this slide.
- fx: the one formula of the slide (if any) and, after it, a short gloss in words. Not a second paragraph.
- On the canvas: short labels only (2-5 words). Longer explanations go to sub or to the footnote.
- A footnote (foot) for sources, caveats and "the numbers here are illustrative".

Look (the player sets the page; you draw only the stage)
- Monochrome on near-black. Use the palette v.C: C.ink / C.txt for main strokes and text, C.mut for secondary text,
  C.dim for guides and inactive things, C.line for thin rules and axes, C.soft for plates, C.hi as the one filled
  highlight (with dark text C.on on it).
- Emphasis by brightness, weight, size, solid vs dashed (dash [4, 4]) and motion, never by hue.
- Hue only when the colour is the content (a red cup in a pictured scene): muted, at most two hues per slide.
- Fonts: only F(size, weight) and MONO(size) (tokens, code, ids). Sizes: labels 13-14 (11-12 when narrow), captions
  12, footnote 12/11, big numbers 24-34 with weight 300. Weights 300-600; no bold walls of text.
- Lines 1-1.5 px, corners r 6-10, arrows with arrow(). No shadows, gradients only as faint fades, no emoji, no images
  bigger than ~200 KB (draw schemes instead of pasting figures).
- Layout from W and H every frame. Padding 24 (14 when narrow). Labels that sit on lines: bg: true. Labels near the
  edge: keep: true. Long text: wrap(). Nothing may overlap anything, at any slider value and any width.
- Narrow (v.N, i.e. W < 560; a phone stage is about 330 x 260): stack vertically, keep the main scene only, hide
  footnotes (foot(s, {hide: v.N})), smaller fonts. Check both layouts.

Motion
- dur 12-18 s per slide (more only for a dense slide, at most 25).
- At t = dur the slide shows its whole result: nothing important has faded out by then. The site has a Static
  mode that shows every slide as this one picture.
- 0-4 s: the scene builds up in reading order, element after element, with ph(t, a, b), staggered 0.3-0.6 s.
  Then a calm steady state: slow continuous motion that shows the mechanism (dots flowing along arrows, a vector
  turning, bars settling), at most about one cycle per 2 s. No flashing, no shaking, no fast loops.
- By t = 6 s the whole idea is on screen: a pause at any later moment must read as a finished picture.
- The footnote fades in last (a: clamp((t - 6) / 1.5)).
- Stable frames: noise(i) instead of Math.random (random noise flickers every frame).

Controls
- At most two per slide, only for the method's own knobs (λ, γ, layer, number of tokens) or for discrete cases
  (seg). The scene responds at once; label with the paper's symbol or a short word.

Honesty
- Only the paper's real numbers, with where they come from: “(table 2 of the paper)”. Numbers that only show a shape are
  marked on the slide: “numbers for illustration”.
- No invented results, models or datasets.

Technical
- The file starts from the template above; the common part holds helpers shared by slides.
- Keep each frame cheap (no heavy loops over thousands of items per frame; cache what does not change).
- A slide that throws shows its error in place of the scene; the other slides keep working. After saving, open the
  link from the answer and check every slide, wide and narrow, if you can.
- Link to a slide: the link from the answer, then in the player #3 opens slide 3 (#3@5 pauses it at 5 s).

## How to change an existing one
1. library_viz_get(id, viz_id) -> rev, the list of slides and parts. Add slide='<id>' to get one slide's code.
2. Change only what is needed:
   - library_viz_edit: exact text replacements inside one slide (slide='<id>') or the whole file;
   - library_viz_slide_put: replace one slide's whole code, or add a new slide (after / before another one);
   - library_viz_slide_move, library_viz_slide_delete.
   Pass base_rev = the rev you read: if someone changed it meanwhile you get a conflict instead of overwriting.
   Add a short note (what changed) to each change.
3. library_viz_history / library_viz_restore to look back or undo.
An old visualization without data-slide blocks can only be edited with library_viz_edit or replaced as a whole.
"""


def viz_lint(html, whole=False):
    """Errors (only for a new or wholly replaced file) and warnings."""
    o = viz_outline(html)
    err, warn = [], []
    if o["format"] != "slides":
        err.append("no <script data-slide> blocks: use the slide format from the guide")
    if not o["player"]:
        err.append("the file does not load /static/viz.js")
    n = len(o["slides"])
    if o["format"] == "slides" and not 3 <= n <= 10:
        (err if whole else warn).append(f"{n} slides: the house style is 5-8")
    elif o["format"] == "slides" and not 5 <= n <= 8:
        warn.append(f"{n} slides: the house style is 5-8")
    if not re.search(r'<html[^>]*\blang="[a-z]', html):
        warn.append('<html lang="…"> is expected: the language of the texts')
    hues = set()
    for m in re.finditer(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b|rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)", html):
        if m.group(1):
            h = m.group(1)
            if len(h) == 3:
                h = "".join(c * 2 for c in h)
            rgb = [int(h[i : i + 2], 16) for i in (0, 2, 4)]
        else:
            rgb = [int(m.group(i)) for i in (2, 3, 4)]
        if max(rgb) - min(rgb) > 40:
            hues.add(m.group(0))
    if len(hues) > 2:
        warn.append(
            "colours with hue: " + ", ".join(sorted(hues)[:6]) + " - the house style is monochrome (palette v.C); "
            "hue only when the colour is the content, at most two"
        )
    if re.search(r"font-family|['\"]\d+px\s+(?!system-ui|ui-monospace)[A-Za-z]", html):
        warn.append("own fonts: use F(size, weight) and MONO(size) only")
    if "Math.random" in html:
        warn.append("Math.random flickers every frame: use noise(i)")
    if re.search(r"\bfetch\s*\(|XMLHttpRequest", html):
        warn.append("network requests are blocked in the sandbox")
    for m in re.finditer(r"\bdur\s*:\s*(\d+(?:\.\d+)?)", html):
        d = float(m.group(1))
        if not 8 <= d <= 25:
            warn.append(f"dur: {m.group(1)} - slides last 12-18 s (at most 25)")
            break
    if o["format"] == "slides" and "draw(" in html and not re.search(r"\bN\b|W\s*<\s*\d{3}", html):
        warn.append("no narrow layout: branch on v.N (W < 560) so the slides work on a phone")
    return err, warn
