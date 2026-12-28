import { type DragEvent, type FormEvent, type PointerEvent, useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, api, apiKept, errorText, forget, lastSeen, useArrival, write } from './api'
import { type Article, ArticleDetails } from './article'
import { ConfirmButton } from './autosave'
import { Dialog } from './dialog'
import { DocumentEditor, PdfReader } from './documents'
import { GlassDrop, GlassPane, SearchField } from './glassTabs'
import { useRefresh } from './home'
import { useLibrarySearch } from './librarySearch'
import { AskName, Menu, type MenuItem } from './menu'
import {
  type ArxivResult,
  addNotionPaper,
  duplicateToast,
  findPaper,
  isArxiv,
  isLink,
  megabytes,
  type NotionPaper,
  PaperCard,
  type PaperSummary,
  Results,
  type Section,
  type Status,
  statusNames,
} from './papers'
import { navigate, type PaperMode } from './route'
import { real } from './server'
import { fitting, useSlide } from './slide'
import { arrange, useTabs } from './tabOrder'
import { toast } from './toast'

type Catalog = { groups: Section[]; papers: PaperSummary[] }
type Shelf = number | 'none' | null // a section, papers without one, or everything
type Filter = '' | 'work' | 'dropped' | 'viz'
type View = { shelf: Shelf; filter: Filter; look: '' | 'section' | 'date' } // '' is one list, the papers of many tasks first
type Drag = { x: number; y: number; started: boolean; papers: number[] }
type SearchResults = { arxiv: string; items: ArxivResult[] | null } | { notion: NotionPaper[] | null }

/** What the team works with comes first: the more tasks a paper is attached to, the higher it is. Then by name. */
const byName = new Intl.Collator('en', { numeric: true, ignorePunctuation: true })
const byUse = (a: PaperSummary, b: PaperSummary) =>
  b.task_count - a.task_count || byName.compare(a.title, b.title) || a.id - b.id

const plural = (count: number, word: string) => `${count} ${word}${count === 1 ? '' : 's'}`
const pause = (time: number) => new Promise(resolve => window.setTimeout(resolve, time))

function readView(key: string): View {
  // The filter is not kept: a forgotten one looks as if papers have disappeared.
  try {
    return { shelf: null, look: '', ...JSON.parse(localStorage.getItem(key) ?? '{}'), filter: '' }
  } catch {
    return { shelf: null, filter: '', look: '' }
  }
}

function dayName(time?: number) {
  if (!time) return 'Earlier'
  const day = new Date(time),
    today = new Date()
  const days = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(time).setHours(0, 0, 0, 0)) / 86400000)
  if (days < 2) return days === 1 ? 'Yesterday' : 'Today'
  return day.toLocaleDateString('en-GB', {
    day: 'numeric',
    month: 'long',
    ...(days < 7 && { weekday: 'long' }),
    ...(day.getFullYear() !== today.getFullYear() && { year: 'numeric' }),
  })
}

/** Load a resource again on demand. The previous data stays on the screen meanwhile. */
export function useResource<T>(path: string | null, onExpired: () => void) {
  // What was here the last time is shown at once, the new answer replaces it.
  const [state, setState] = useState<{ path: string; data?: T; error?: string } | null>(null)
  const seen = path === null ? undefined : lastSeen<T>(path)
  const attempt = useRef(0)
  const load = useCallback(async () => {
    const started = ++attempt.current
    if (path === null) return
    try {
      const data = await apiKept<T>(path)
      if (started === attempt.current) setState({ path, data })
    } catch (error) {
      if (started !== attempt.current) return
      if (error instanceof ApiError && error.status === 401) onExpired()
      else {
        const gone = error instanceof ApiError && error.status === 404
        if (gone) forget(path)
        setState(current => {
          const data = (current?.path === path ? current.data : undefined) ?? lastSeen<T>(path)
          return data && !gone ? { path, data } : { path, error: errorText(error, 'Could not load library') }
        })
      }
    }
  }, [path, onExpired])
  useEffect(() => {
    void load()
    return () => {
      attempt.current++
    }
  }, [load])
  return { data: state?.path === path ? state.data : seen, error: state?.path === path ? state.error : undefined, load }
}

export function TaskLibrary({
  path,
  selected,
  mode,
  openPaper,
  openTask,
  onExpired,
}: {
  path: string
  selected: number | null
  mode: PaperMode
  openPaper: (id: number | null) => void
  openTask: (id: string) => void
  onExpired: () => void
}) {
  const base = path + '/library'
  const viewKey = 'blacklodge-library:' + path
  const catalog = useResource<Catalog>(base, onExpired)
  const arrival = useArrival(catalog.data !== undefined)
  const article = useResource<Article>(selected === null ? null : base + '/' + selected, onExpired)
  const [version, setVersion] = useState(0) // the document is read again after an edit
  const [view, storeView] = useState(() => readView(viewKey))
  const [search, setSearch] = useState('')
  const [results, setResults] = useState<SearchResults | null>(null)
  const [adding, setAdding] = useState<ReadonlySet<string>>(new Set())
  const [chosen, setChosen] = useState<ReadonlySet<number> | null>(null)
  const lastChosen = useRef<number | null>(null)
  const [menu, setMenu] = useState<{ anchor: HTMLElement; label: string; items: MenuItem[] } | null>(null)
  const [naming, setNaming] = useState<{ title: string; value?: string; save: (name: string) => void } | null>(null)
  const [writing, setWriting] = useState(false) // a new document
  const [order, setOrder] = useState<number[] | null>(null) // sections move on screen before the server answers
  const moves = useRef({ queue: Promise.resolve(), waiting: 0 })
  const [drag, setDrag] = useState<{ papers: number[]; target: Shelf } | null>(null)
  const pressed = useRef<Drag | null>(null)
  const skipClick = useRef(false)
  const [dropping, setDropping] = useState(false)
  const [removing, setRemoving] = useState<Section | null>(null)
  const file = useRef<HTMLInputElement>(null)
  const query = useRef<HTMLInputElement>(null)
  useEffect(() => {
    const slash = (event: KeyboardEvent) => {
      // By the place of the key too: with the Russian layout it types a dot.
      if (
        (event.key !== '/' && event.code !== 'Slash') ||
        event.shiftKey ||
        event.metaKey ||
        event.ctrlKey ||
        event.altKey
      )
        return
      if (
        (event.target as HTMLElement).closest('input,textarea,select,[contenteditable]') ||
        document.querySelector('dialog[open]')
      )
        return
      if (!query.current) return
      event.preventDefault()
      query.current.focus()
      query.current.select()
    }
    addEventListener('keydown', slash)
    return () => removeEventListener('keydown', slash)
  }, [])

  const setView = (change: Partial<View>) => {
    const next = { ...view, ...change }
    storeView(next)
    try {
      localStorage.setItem(viewKey, JSON.stringify({ shelf: next.shelf, look: next.look }))
    } catch {
      /* storage unavailable */
    }
  }
  const { load: loadCatalog } = catalog
  const { load: loadArticle } = article
  const refresh = useCallback(() => Promise.all([loadCatalog(), loadArticle()]), [loadCatalog, loadArticle])
  useRefresh(refresh)
  const download = article.data?.pdf_download?.state
  useEffect(() => {
    if (article.data?.pdf_size !== null || (download !== 'queued' && download !== 'running')) return
    const timer = window.setInterval(() => void refresh(), 2500)
    return () => window.clearInterval(timer)
  }, [download, article.data?.pdf_size, refresh])

  const papers = catalog.data?.papers ?? []
  const sections = [...(catalog.data?.groups ?? [])]
  if (order) sections.sort((a, b) => order.indexOf(a.id) - order.indexOf(b.id))
  const shelf =
    typeof view.shelf === 'number' && catalog.data && !sections.some(section => section.id === view.shelf)
      ? null
      : view.shelf
  const target = typeof shelf === 'number' ? shelf : null // new papers go to the open section
  const sectionName = (id: number | null) => sections.find(section => section.id === id)?.name ?? ''
  const result = useLibrarySearch(base, isLink(search.trim()) ? '' : search, papers, sections)
  // A search goes through the whole library, whatever is open. When it is cleared, the open section and the filter are back.
  const searching = result !== null
  const chips = useTabs<HTMLDivElement>(searching ? [] : sections.map(section => String(section.id)), (_, id, index) =>
    moveSection(Number(id), index),
  )
  const inRow = arrange(
    sections.map(section => ({ id: String(section.id), section })),
    chips.order,
  ).map(item => item.section)
  const onShelf = (paper: PaperSummary) => shelf === null || paper.group_id === (shelf === 'none' ? null : shelf)
  const shown =
    result?.papers ??
    papers
      .filter(paper => {
        const { status = '', needs_viz } = paper.metadata
        return onShelf(paper) && (view.filter === 'viz' ? needs_viz : !view.filter || status === view.filter)
      })
      .sort(byUse)

  function fail(error: unknown) {
    if (error instanceof ApiError && error.status === 401) onExpired()
    else duplicateToast(error)
  }
  async function act(operation: () => Promise<unknown>, done?: string) {
    try {
      await operation()
      if (done) toast(done)
      return true
    } catch (error) {
      fail(error)
      return false
    } finally {
      await refresh()
    }
  }
  const batch = (ids: number[], change: Record<string, unknown>, done: string) =>
    act(() => write(base + '/batch', { ids, ...change }), done)

  async function newSection(name: string) {
    try {
      const { id } = await write<{ id: number }>(base + '/sections', { name })
      await loadCatalog()
      return id
    } catch (error) {
      fail(error)
      return null
    }
  }
  const move = (ids: number[], section: number | null, name = section === null ? 'no section' : sectionName(section)) =>
    batch(
      ids,
      { action: 'move', group_id: section },
      `${ids.length === 1 ? 'Moved' : `${ids.length} papers moved`} to ${name}`,
    )

  function moveSection(id: number, position: number) {
    const ids = sections.map(section => section.id)
    const from = ids.indexOf(id),
      to = Math.max(0, Math.min(ids.length - 1, position))
    if (from < 0 || from === to) return
    ids.splice(to, 0, ids.splice(from, 1)[0])
    setOrder(ids)
    moves.current.waiting++
    moves.current.queue = moves.current.queue
      .then(() => write(base + '/sections/' + id, { position: to }, 'PATCH'))
      .then(() => {}, fail)
      .finally(async () => {
        if (--moves.current.waiting) return
        await loadCatalog()
        if (!moves.current.waiting) setOrder(null)
      })
  }

  /* one line: a filter, a search in arXiv, a link */
  async function submit(event: FormEvent) {
    event.preventDefault()
    const text = search.trim()
    if (!text) return
    if (isArxiv(text) || isLink(text)) {
      toast('Fetching the paper…')
      if (await addLink(text)) setSearch('')
      return
    }
    setResults({ arxiv: text, items: null })
    try {
      const items = await api<ArxivResult[]>(base + '/arxiv/search?' + new URLSearchParams({ q: text.slice(0, 200) }))
      setResults(current =>
        current && 'arxiv' in current && current.arxiv === text ? { arxiv: text, items } : current,
      )
    } catch (error) {
      setResults(null)
      fail(error)
    }
  }

  function addLink(text: string, extra: Record<string, unknown> = {}) {
    const place = { request_id: crypto.randomUUID(), group_id: target }
    return act(
      () =>
        isLink(text)
          ? write(base + '/link', { ...place, url: text, ...extra })
          : write(base + '/arxiv', { ...place, arxiv_id: text }),
      target ? 'Added to ' + sectionName(target) : 'Added to the library',
    )
  }

  async function addResult(key: string, add: () => Promise<boolean>) {
    setAdding(keys => new Set(keys).add(key))
    await add()
    setAdding(keys => {
      const next = new Set(keys)
      next.delete(key)
      return next
    })
  }

  async function openNotion() {
    setResults({ notion: null })
    try {
      const { papers } = await api<{ papers: NotionPaper[] }>(path + '/notion/papers')
      setResults(current => (current && 'notion' in current ? { notion: papers } : current))
    } catch (error) {
      setResults(null)
      fail(error)
    }
  }
  const inLibrary = (row: NotionPaper) => findPaper(papers, row)
  async function importNotion(rows: NotionPaper[]) {
    let added = 0
    for (const row of rows) {
      toast(`Adding ${row.title.slice(0, 60)}…`)
      try {
        await addNotionPaper(base, row)
        added++
      } catch (error) {
        fail(error)
        if (error instanceof ApiError && error.status === 401) return
        if (rows.length > 1) await pause(error instanceof ApiError && error.duplicate ? 2500 : 1200)
      }
      await loadCatalog()
    }
    if (added > 1) toast(plural(added, 'paper') + ' added')
    else if (added) toast('Added to the library')
  }

  async function upload(files: File[]) {
    const known = files.filter(
      item => /\.(md|markdown|mdown|mkd|pdf)$/i.test(item.name) || /markdown|pdf$/i.test(item.type),
    )
    if (!known.length) return toast('Only PDF or .md files')
    for (const item of known) {
      const markdown = !/\.pdf$/i.test(item.name) && !/pdf$/i.test(item.type)
      if (item.size > (markdown ? 1048576 : 104857600)) {
        toast(`${item.name}: ${markdown ? 'a document can be up to 1 MB' : 'a PDF can be up to 100 MB'}`)
        continue
      }
      toast(`Uploading ${item.name}…`)
      const request_id = crypto.randomUUID()
      try {
        if (markdown)
          await write(base + '/md', { request_id, text: await item.text(), filename: item.name, group_id: target })
        else
          await api(
            base +
              '/pdf?' +
              new URLSearchParams({
                request_id,
                filename: item.name,
                ...(target !== null && { group_id: String(target) }),
              }),
            {
              method: 'POST',
              headers: { 'Content-Type': 'application/pdf' },
              body: item,
            },
          )
        toast('Added: ' + item.name)
      } catch (error) {
        fail(error)
        if (error instanceof ApiError && error.status === 401) return
        if (known.length > 1) await pause(2500)
      }
      await loadCatalog()
    }
  }
  const hasFiles = (event: DragEvent) => event.dataTransfer.types.includes('Files')

  /* choosing several papers */
  function choose(id: number, range: boolean) {
    const next = new Set(chosen)
    const ids = [...document.querySelectorAll<HTMLElement>('[data-paper]')].map(element =>
      Number(element.dataset.paper),
    )
    const from = lastChosen.current === null ? -1 : ids.indexOf(lastChosen.current),
      to = ids.indexOf(id)
    if (range && from >= 0) for (const item of ids.slice(Math.min(from, to), Math.max(from, to) + 1)) next.add(item)
    else if (!next.delete(id)) next.add(id)
    lastChosen.current = id
    setChosen(next)
  }
  const choosing = chosen !== null
  useEffect(() => {
    if (!choosing) return
    const leave = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !event.defaultPrevented && !document.querySelector('dialog[open]')) setChosen(null)
    }
    addEventListener('keydown', leave)
    return () => removeEventListener('keydown', leave)
  }, [choosing])

  function moveMenu(anchor: HTMLElement, ids: number[]) {
    const places = new Set(papers.filter(paper => ids.includes(paper.id)).map(paper => paper.group_id))
    const here = places.size === 1 ? [...places][0] : undefined
    const run = (section: number | null, name?: string) =>
      void move(ids, section, name).then(done => {
        if (done && chosen) setChosen(new Set())
      })
    setMenu({
      anchor,
      label: 'Move to',
      items: [
        ...sections.map(section => ({ label: section.name, checked: here === section.id, run: () => run(section.id) })),
        ...(sections.length ? [null] : []),
        { label: 'No section', checked: here === null, run: () => run(null) },
        {
          label: '+ New section…',
          run: () =>
            setNaming({
              title: 'New section',
              save: name =>
                void newSection(name).then(section => {
                  if (section) run(section, name)
                }),
            }),
        },
      ],
    })
  }
  function markMenu(anchor: HTMLElement, ids: number[]) {
    const [only] = ids.length === 1 && !chosen ? papers.filter(paper => paper.id === ids[0]) : []
    const mark = (change: { status?: Status; needs_viz?: boolean }) =>
      void batch(
        ids,
        { action: 'mark', ...change },
        ids.length > 1
          ? plural(ids.length, 'paper') + ' marked'
          : change.status
            ? 'Marked: ' + statusNames[change.status]
            : change.status === ''
              ? 'Status cleared'
              : change.needs_viz
                ? 'Marked: needs a presentation'
                : 'Unmarked',
      ).then(done => {
        if (done && chosen) setChosen(new Set())
      })
    setMenu({
      anchor,
      label: 'Status and flags',
      items: [
        ...(['', 'work', 'dropped'] as const).map(status => ({
          label: statusNames[status],
          checked: only && (only.metadata.status ?? '') === status,
          run: () => mark({ status }),
        })),
        null,
        {
          label: '▶ Needs presentation',
          checked: Boolean(only?.metadata.needs_viz),
          run: () => mark({ needs_viz: !only?.metadata.needs_viz }),
        },
        ...(only ? [] : [{ label: 'No presentation needed', run: () => mark({ needs_viz: false }) }]),
      ],
    })
  }

  /* dragging a card onto a section; a section goes along its row by useTabs */
  function press(event: PointerEvent<HTMLButtonElement>, what: { papers: number[] }) {
    skipClick.current = false
    if (event.pointerType !== 'mouse' || event.button !== 0 || !sections.length) return
    pressed.current = { x: event.clientX, y: event.clientY, started: false, ...what }
    event.currentTarget.setPointerCapture(event.pointerId)
  }
  function dragTo(event: PointerEvent<HTMLButtonElement>, dropped = false) {
    const start = pressed.current
    if (!start) return
    if (!start.started && Math.hypot(event.clientX - start.x, event.clientY - start.y) < 6) return
    start.started = skipClick.current = true
    const id = document.elementFromPoint(event.clientX, event.clientY)?.closest<HTMLElement>('[data-shelf]')
      ?.dataset.shelf
    const over: Shelf = !id ? null : id === 'none' ? 'none' : Number(id)
    if (!dropped) return setDrag({ papers: start.papers, target: over })
    endDrag()
    if (over === null) return
    void move(start.papers, over === 'none' ? null : over).then(done => {
      if (done && chosen) setChosen(new Set())
    })
  }
  function endDrag() {
    pressed.current = null
    setDrag(null)
  }
  const pointer = (what: { papers: number[] }) => ({
    onPointerDown: (event: PointerEvent<HTMLButtonElement>) => press(event, what),
    onPointerMove: (event: PointerEvent<HTMLButtonElement>) => dragTo(event),
    onPointerUp: (event: PointerEvent<HTMLButtonElement>) => dragTo(event, true),
    onLostPointerCapture: endDrag,
  })

  function copyAgentTask() {
    const list = papers.filter(paper => paper.metadata.needs_viz)
    const text =
      `On the team site ${location.host} (MCP server "blacklodge"): make an interactive method presentation for each of these ` +
      `${plural(list.length, 'library paper')}. First read library_viz_guide. For each paper read library_get (and its PDF or ` +
      `abstract), then create the presentation with library_viz_set; the "needs presentation" mark clears itself. The same list: ` +
      `library_list with needs_viz=true.\n\n` +
      list
        .map(
          paper =>
            `- #${paper.id} ${paper.title}${paper.metadata.arxiv_id ? ` (arXiv ${paper.metadata.arxiv_id})` : ''}`,
        )
        .join('\n')
    navigator.clipboard.writeText(text).then(
      () => toast(`Task copied: ${plural(list.length, 'paper')}. Paste it to the agent`),
      () => toast('Could not copy: the browser does not allow it'),
    )
  }

  /* the open article, its reader and editor */
  const overlay = writing || (selected !== null && mode !== '')
  const edited = () => {
    setVersion(value => value + 1)
    void refresh()
  }
  const windows = (
    <>
      {selected !== null && !writing && (
        <Dialog label="Library article" close={() => openPaper(null)}>
          {article.error ? (
            <p role="alert">{article.error}</p>
          ) : article.data ? (
            <ArticleDetails
              key={selected}
              path={base + '/' + selected}
              article={article.data}
              sections={sections}
              version={version}
              refresh={refresh}
              changed={() => void loadCatalog()}
              reread={edited}
              newSection={newSection}
              close={() => openPaper(null)}
              openTask={openTask}
              onExpired={onExpired}
            />
          ) : (
            <p role="status">Loading article…</p>
          )}
        </Dialog>
      )}
      {overlay &&
        (writing || article.data) &&
        (mode === 'read' && !writing ? (
          article.data!.pdf_size !== null && (
            <PdfReader
              key={'read' + selected}
              library={base}
              paper={article.data!}
              close={() => navigate({ view: 'library', paper: selected }, { replace: true })}
            />
          )
        ) : (
          <DocumentEditor
            key="document"
            library={base}
            paper={writing ? null : article.data!}
            reading={mode === 'doc' && !writing}
            groupId={target}
            onExpired={onExpired}
            changed={edited}
            created={id => navigate({ view: 'library', paper: id, mode: 'edit' }, { replace: true })}
            close={() => {
              setWriting(false)
              if (selected !== null) navigate({ view: 'library', paper: selected }, { replace: true })
            }}
          />
        ))}
      {menu && <Menu {...menu} close={() => setMenu(null)} />}
      {naming && <AskName max={60} {...naming} close={() => setNaming(null)} />}
    </>
  )

  const grid = (list: PaperSummary[]) => (
    <ul className="paper-list">
      {list.map(paper => (
        <PaperCard
          key={paper.id}
          paper={paper}
          base={base}
          byMeaning={result?.meaning.has(paper.id)}
          selected={chosen ? chosen.has(paper.id) : null}
          dragging={Boolean(drag?.papers?.includes(paper.id))}
          pointer={pointer({ papers: chosen?.has(paper.id) ? [...chosen] : [paper.id] })}
          changeStatus={button => markMenu(button, [paper.id])}
          open={event => {
            if (skipClick.current && event.detail > 0) return
            if (chosen) choose(paper.id, event.shiftKey)
            else if (event.metaKey || event.ctrlKey) {
              lastChosen.current = paper.id
              setChosen(new Set([paper.id]))
            } else openPaper(paper.id)
          }}
        />
      ))}
    </ul>
  )
  const found = (id: number | null) => (searching ? shown : papers).filter(paper => paper.group_id === id).length
  const openShelf = (id: Shelf) => {
    setSearch('')
    setView({ shelf: id })
  }
  const heading = (id: Shelf, name: string, count: number) => (
    <h2 className="shelf-name">
      <button type="button" onClick={() => openShelf(id)}>
        {name}
      </button>
      <small>{count}</small>
    </h2>
  )

  function list() {
    if (!papers.length)
      return <p>No papers yet. Search arXiv, paste a link to a PDF, bring them from Notion, or drop a PDF here.</p>
    if (!shown.length)
      return (
        <p>
          {searching
            ? 'Nothing in the library matches.' + (real ? ' Press Enter to search arXiv.' : '')
            : view.filter
              ? 'No papers with this mark here.'
              : 'This section is empty. Choose papers with ⋯ → Select papers and move them here, or drag cards onto its name above.'}
        </p>
      )
    if (searching) return grid(shown) // the best first, whatever their sections are
    if (view.look === 'date') {
      const days = new Map<string, PaperSummary[]>()
      const newest = [...shown].sort(
        (a, b) => (b.metadata.created_at ?? 0) - (a.metadata.created_at ?? 0) || b.id - a.id,
      )
      for (const paper of newest) {
        const day = dayName(paper.metadata.created_at)
        days.set(day, [...(days.get(day) ?? []), paper])
      }
      return [...days].map(([day, list]) => (
        <div key={day}>
          <h2 className="day-name">
            <span>{day}</span>
            <small>{list.length}</small>
          </h2>
          {grid(list)}
        </div>
      ))
    }
    if (view.look !== 'section' || shelf !== null || !sections.length) return grid(shown)
    const loose = shown.filter(paper => paper.group_id === null)
    return (
      <>
        {sections.map(section => {
          const list = shown.filter(paper => paper.group_id === section.id)
          return (
            list.length > 0 && (
              <div key={section.id}>
                {heading(section.id, section.name, list.length)}
                {grid(list)}
              </div>
            )
          )
        })}
        {loose.length > 0 && (
          <div>
            {heading('none', 'No section', loose.length)}
            {grid(loose)}
          </div>
        )}
      </>
    )
  }

  const size = papers.reduce((sum, paper) => sum + (paper.pdf_size ?? 0), 0)
  const place = sections.findIndex(section => section.id === shelf)
  const count = (filter: Filter) =>
    papers.filter(
      paper =>
        onShelf(paper) && (filter === 'viz' ? paper.metadata.needs_viz : (paper.metadata.status ?? '') === filter),
    ).length
  // The row of sections: All, the sections in their order, the papers without one.
  const tabs: { chip: string; shelf: Shelf; name: string; count: number }[] = [
    { chip: 'all', shelf: null, name: searching ? 'Found' : 'All', count: searching ? shown.length : papers.length },
    ...inRow
      .filter(section => !searching || found(section.id) > 0)
      .map(section => ({ chip: String(section.id), shelf: section.id, name: section.name, count: found(section.id) })),
    ...((
      searching
        ? found(null) > 0 && sections.length > 0
        : shelf === 'none' || (sections.length > 0 && found(null) > 0)
    )
      ? [{ chip: 'none', shelf: 'none' as const, name: 'No section', count: found(null) }]
      : []),
  ]
  const openTab = tabs.find(item => item.shelf === (searching ? null : shelf))
  // A finger that comes back to All in a search leaves the search as it is.
  const { seen: inSight, rest } = fitting(tabs, item => item === openTab)
  const slide = useSlide<HTMLDivElement>(
    chips.row,
    inSight.map(item => item.name),
    index => {
      if (inSight[index] !== openTab) openShelf(inSight[index].shelf)
    },
    rest.map(item => ({ label: `${item.name} · ${item.count}`, run: () => openShelf(item.shelf) })),
    tabs.map(item => item.count).join() + Boolean(catalog.data),
  )
  const filterName = (filter: Filter) =>
    filter === 'viz' ? 'Needs presentation' : filter === '' ? 'Any status' : statusNames[filter]
  const waiting = papers.some(paper => paper.metadata.needs_viz)

  const addMenu = (anchor: HTMLElement) =>
    setMenu({
      anchor,
      label: 'Add',
      items: [
        { label: 'Upload PDF or .md…', run: () => file.current?.click() },
        { label: 'New .md document', run: () => setWriting(true) },
        { label: 'From Notion…', run: () => void openNotion() },
      ],
    })
  const filterMenu = (anchor: HTMLElement) =>
    setMenu({
      anchor,
      label: 'Filter',
      items: [
        ...(['', 'work', 'dropped', 'viz'] as const).map(filter => ({
          checked: view.filter === filter,
          label: filterName(filter) + (filter ? ' · ' + count(filter) : ''),
          run: () => {
            setSearch('')
            setView({ filter })
          },
        })),
        null,
        // Pressed again, a mark goes and the usual list is back.
        ...(
          [
            ['section', 'By section'],
            ['date', 'By date added'],
          ] as const
        ).map(([look, label]) => ({
          label,
          checked: view.look === look,
          run: () => setView({ look: view.look === look ? '' : look }),
        })),
      ],
    })
  function moreMenu(anchor: HTMLElement) {
    const open = sections[place]
    setMenu({
      anchor,
      label: 'Library',
      items: [
        {
          label: 'Select papers',
          run: () => {
            lastChosen.current = null
            setChosen(new Set())
          },
        },
        ...(waiting ? [{ label: 'Copy task for an agent', run: copyAgentTask }] : []),
        {
          label: 'New section…',
          run: () =>
            setNaming({
              title: 'New section',
              save: name =>
                void newSection(name).then(section => {
                  if (section) {
                    openShelf(section)
                    toast('Section added')
                  }
                }),
            }),
        },
        ...(open
          ? [
              null,
              {
                label: `Rename “${open.name}”…`,
                run: () =>
                  setNaming({
                    title: 'Rename the section',
                    value: open.name,
                    save: name =>
                      void act(() => write(base + '/sections/' + open.id, { name }, 'PATCH'), 'Section renamed'),
                  }),
              },
              ...(place > 0 ? [{ label: 'Move left', run: () => moveSection(open.id, place - 1) }] : []),
              ...(place < sections.length - 1
                ? [{ label: 'Move right', run: () => moveSection(open.id, place + 1) }]
                : []),
              { label: 'Delete section…', run: () => setRemoving(open) },
            ]
          : []),
      ],
    })
  }
  const missing = results && 'notion' in results ? (results.notion?.filter(row => !inLibrary(row)) ?? []) : []

  return (
    // biome-ignore lint/a11y/noStaticElementInteractions: files can be dropped anywhere on the page; Add does the same without a mouse
    <section
      className={'workspace-panel library' + arrival}
      onDragEnter={event => {
        if (hasFiles(event)) setDropping(true)
      }}
      onDragOver={event => {
        if (hasFiles(event)) event.preventDefault()
      }}
      onDragLeave={event => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDropping(false)
      }}
      onDrop={event => {
        if (!hasFiles(event)) return
        event.preventDefault()
        setDropping(false)
        void upload([...event.dataTransfer.files])
      }}
    >
      <div className="page-title">
        <h1 className="workspace-title tab-name">Library</h1>
      </div>
      <p className="lede">The papers we read, in sections: PDFs, short notes, how the methods work.</p>
      <form className="libq" onSubmit={event => void submit(event)} autoComplete="off">
        <SearchField
          value={search}
          ref={query}
          placeholder={real ? 'Search the library, arXiv, or paste a link' : 'Search the papers or paste a link'}
          enterKeyHint="search"
          title={
            (real
              ? 'Typing searches the whole library by words and by meaning, Enter searches arXiv.'
              : 'Typing searches the papers by words.') +
            ' A link or an arXiv id adds the paper to the open section. Press / to come here'
          }
          aria-label="Search the library or arXiv, or paste a link"
          onChange={event => setSearch(event.target.value)}
          onKeyDown={event => {
            if (event.key !== 'Escape') return
            event.preventDefault()
            if (results) setResults(null)
            else if (search) setSearch('')
            else event.currentTarget.blur()
          }}
        />
        <button
          type="button"
          aria-haspopup="menu"
          title="PDF and .md files can also be dropped anywhere on this page"
          onClick={event => addMenu(event.currentTarget)}
        >
          <GlassPane />+ Add
        </button>
        <input
          ref={file}
          type="file"
          accept="application/pdf,.pdf,.md,.markdown,text/markdown"
          multiple
          hidden
          aria-label="PDF or Markdown files"
          onChange={event => {
            const files = [...(event.target.files ?? [])]
            event.target.value = ''
            void upload(files)
          }}
        />
      </form>

      {catalog.data && (
        <div className={searching ? 'library-row searching' : 'library-row'}>
          <div
            className="library-sections slide"
            role="group"
            aria-label="Library sections"
            ref={chips.row}
            {...slide.row}
          >
            {inSight.map((item, index) => (
              <button
                key={item.chip}
                {...(typeof item.shelf === 'number' ? chips.tab(item.chip) : { 'data-chip': item.chip })}
                data-shelf={item.shelf ?? undefined}
                aria-pressed={item === openTab}
                {...slide.tab(index)}
                title={item === openTab && item.shelf !== null ? 'Press again to see all papers' : undefined}
                data-drop={(item.shelf !== null && drag?.target === item.shelf) || undefined}
                onClick={event => {
                  if (!chips.wasDragged(event) && !slide.answered(event))
                    openShelf(item === openTab ? null : item.shelf)
                }}
              >
                <span>
                  {item.name}
                  <small>{item.count}</small>
                </span>
              </button>
            ))}
            {slide.more}
            <GlassDrop />
            {slide.name}
          </div>
          <p className="library-open" aria-hidden="true">
            {openTab?.name}
            <small>{openTab?.count}</small>
          </p>
          <div className="library-tools">
            {searching && real ? (
              <span className="library-hint">Enter searches arXiv</span>
            ) : view.filter ? (
              <button
                type="button"
                aria-pressed="true"
                aria-label={'Remove the filter: ' + filterName(view.filter)}
                onClick={() => setView({ filter: '' })}
              >
                {filterName(view.filter)} ×
              </button>
            ) : (
              papers.length > 0 && (
                <button type="button" aria-haspopup="menu" onClick={event => filterMenu(event.currentTarget)}>
                  Filter ⌄
                </button>
              )
            )}
            <button
              type="button"
              aria-haspopup="menu"
              aria-label="More"
              onClick={event => moreMenu(event.currentTarget)}
            >
              ⋯
            </button>
          </div>
        </div>
      )}

      {results && 'arxiv' in results && (
        <Results title={'From arXiv: ' + results.arxiv} close={() => setResults(null)}>
          {!results.items ? (
            <p role="status">Searching arXiv…</p>
          ) : !results.items.length ? (
            <p role="status">arXiv found nothing.</p>
          ) : (
            <ul>
              {results.items.map(item => (
                <li key={item.arxiv_id}>
                  <div>
                    <a href={'https://arxiv.org/abs/' + item.arxiv_id} target="_blank" rel="noopener noreferrer">
                      {item.title}
                    </a>
                    <small>{[item.authors, item.year, item.arxiv_id].filter(Boolean).join(' · ')}</small>
                  </div>
                  {papers.some(paper => paper.metadata.arxiv_id === item.arxiv_id) ? (
                    <button type="button" disabled>
                      In library
                    </button>
                  ) : (
                    <button
                      type="button"
                      disabled={adding.has(item.arxiv_id)}
                      onClick={() => void addResult(item.arxiv_id, () => addLink(item.arxiv_id))}
                    >
                      {adding.has(item.arxiv_id) ? 'Adding…' : '+ Add'}
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </Results>
      )}
      {results && 'notion' in results && (
        <Results
          title="From Notion"
          close={() => setResults(null)}
          more={
            missing.length > 1 && (
              <button
                type="button"
                disabled={adding.has('*')}
                onClick={() => void addResult('*', () => importNotion(missing).then(() => true))}
              >
                Add all {missing.length}
              </button>
            )
          }
        >
          {!results.notion ? (
            <p role="status">Reading Notion…</p>
          ) : !results.notion.length ? (
            <p>No Notion tables with links to papers.</p>
          ) : (
            <ul>
              {results.notion.map(row => {
                const paper = inLibrary(row),
                  key = row.notion_url ?? row.url
                return (
                  <li key={key}>
                    <div>
                      <b>{row.title}</b>
                      <small>
                        <em>{row.table}</em>
                        {row.note && ' · ' + row.note.replaceAll('\n', ' ')}
                      </small>
                    </div>
                    {paper ? (
                      <button type="button" onClick={() => openPaper(paper.id)}>
                        In library
                      </button>
                    ) : (
                      <button
                        type="button"
                        disabled={adding.size > 0}
                        onClick={() => void addResult(key, () => importNotion([row]).then(() => true))}
                      >
                        {adding.has(key) ? 'Adding…' : '+ Add'}
                      </button>
                    )}
                  </li>
                )
              })}
            </ul>
          )}
        </Results>
      )}

      {catalog.error ? (
        <p role="alert">
          {catalog.error}{' '}
          <button type="button" onClick={() => void loadCatalog()}>
            Refresh
          </button>
        </p>
      ) : catalog.data ? (
        list()
      ) : (
        <p role="status">Loading library…</p>
      )}
      {papers.length > 0 && (
        <div className="library-look">
          <small>
            {shown.length < papers.length
              ? `${shown.length} of ${plural(papers.length, 'paper')} · ${megabytes(size)} in all`
              : `${plural(papers.length, 'paper')} · ${megabytes(size)}`}
          </small>
        </div>
      )}

      {chosen && (
        <div className="library-bar" role="toolbar" aria-label="Chosen papers">
          <b>{chosen.size} chosen</b>
          <button
            type="button"
            onClick={() =>
              setChosen(shown.every(paper => chosen.has(paper.id)) ? new Set() : new Set(shown.map(paper => paper.id)))
            }
          >
            {shown.length > 0 && shown.every(paper => chosen.has(paper.id)) ? 'None' : 'All'}
          </button>
          <button
            type="button"
            disabled={!chosen.size}
            aria-haspopup="menu"
            onClick={event => moveMenu(event.currentTarget, [...chosen])}
          >
            Move to…
          </button>
          <button
            type="button"
            disabled={!chosen.size}
            aria-haspopup="menu"
            onClick={event => markMenu(event.currentTarget, [...chosen])}
          >
            Mark…
          </button>
          <ConfirmButton
            className=""
            label="Delete the chosen papers"
            ask={`Delete ${chosen.size} for everyone?`}
            disabled={!chosen.size}
            run={() =>
              void batch([...chosen], { action: 'delete' }, plural(chosen.size, 'paper') + ' deleted').then(done => {
                if (done) setChosen(new Set())
              })
            }
          >
            Delete
          </ConfirmButton>
          <button type="button" onClick={() => setChosen(null)}>
            Done
          </button>
        </div>
      )}
      {removing && (
        <Dialog className="small-dialog" label="Delete section" close={() => setRemoving(null)}>
          <h2>Delete “{removing.name}”?</h2>
          <p>The papers stay in the library, under No section.</p>
          <div className="actions">
            <button
              type="button"
              onClick={() => {
                setRemoving(null)
                void act(
                  () => write(base + '/sections/' + removing.id, {}, 'DELETE'),
                  'Section deleted. Its papers are under No section',
                ).then(done => {
                  if (done) setView({ shelf: null })
                })
              }}
            >
              Delete
            </button>
            <button type="button" onClick={() => setRemoving(null)}>
              Cancel
            </button>
          </div>
        </Dialog>
      )}
      {dropping && <div className="library-drop">Drop PDF or .md files to add them</div>}
      {windows}
    </section>
  )
}
