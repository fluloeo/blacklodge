import { type FormEvent, useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, api, apiKept, errorText, lastSeen, write } from './api'
import { ConfirmButton, InlineText, MathText, persist } from './autosave'
import { DocumentEditor } from './documents'
import { SearchField } from './glassTabs'
import { useLibrarySearch } from './librarySearch'
import { Menu, type MenuItem } from './menu'
import { type ArxivResult, isArxiv, isLink, isNote, type PaperSummary, shortAuthors } from './papers'
import { navigate } from './route'
import { fileUrl, real } from './server'
import { type Attached, ResultEditor } from './taskExtras'
import { toast } from './toast'

export type Paper = { id: number; title: string }
type Place = { page_id: string; block_id: string; title: string }
type Outline = { pages: { id: string; title: string; lines: { id: string; title: string; section: string }[] }[] }
type Materials = {
  descriptions: Place[]
  papers: Paper[]
  reports: { id: string; filename: string }[]
  links: { id: string; url: string; title: string }[]
}
const suggested = 7
const none: PaperSummary[] = []
const firstLine = (text: string) =>
  text
    .trim()
    .split('\n')[0]
    .replace(/^#+\s*/, '')

/** Articles, documents and files of one task. The page knows them already, so they are here at once; the rest comes a moment later. */
export function TaskMaterials({
  path,
  taskId,
  title,
  known,
  version,
  openPaper,
  changed,
  close,
  onExpired,
}: {
  path: string
  taskId: string
  title: string
  known: Attached
  version: string // another one: somebody has changed the task
  openPaper: (id: number) => void
  changed: () => void
  close: () => void
  onExpired: () => void
}) {
  const taskPath = path + '/tasks/' + taskId
  const library = path + '/library'
  const [materials, setMaterials] = useState<Materials>(known)
  const [catalog, setCatalog] = useState(() => lastSeen<{ papers: PaperSummary[] }>(library)?.papers)
  const [result, setResult] = useState<{ revision: number; text: string } | null>(null)
  const [writing, setWriting] = useState(false)
  const outcome = useRef<HTMLDivElement>(null)
  const [early, setEarly] = useState(false) // pressed before the whole text has come: it opens as soon as it is here
  useEffect(() => {
    if (!early || !result) return
    setEarly(false)
    outcome.current?.querySelector<HTMLElement>('.inline-text')?.click()
  }, [early, result])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [search, setSearch] = useState('')
  const [found, setFound] = useState<{ text: string; items: ArxivResult[] | null } | null>(null)
  const [editor, setEditor] = useState<{ paper: Paper | null } | null>(null)
  const [places, setPlaces] = useState<MenuItem[] | null>(null)
  const notion = useRef<HTMLButtonElement>(null)
  const file = useRef<HTMLInputElement>(null)
  const pendingUpload = useRef<{ file: File; id: string } | null>(null)

  const fail = useCallback(
    (failure: unknown) => {
      if (failure instanceof ApiError && failure.status === 401) onExpired()
      else toast(errorText(failure, 'Could not save materials'))
    },
    [onExpired],
  )
  const load = useCallback(async () => {
    try {
      const [next, result] = await Promise.all([
        api<Materials>(taskPath + '/materials'),
        api<{ revision: number; text: string }>(taskPath + '/result'),
      ])
      setMaterials(next)
      if (!outcome.current?.querySelector('textarea')) setResult(result) // the line that is being written keeps what it began from
      setError('')
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) onExpired()
      else setError(errorText(failure))
    }
  }, [taskPath, onExpired])
  useEffect(() => {
    void load()
  }, [load, version])
  // The whole library is only for the search, so nothing waits for it.
  const refreshCatalog = useCallback(
    () =>
      apiKept<{ papers: PaperSummary[] }>(library).then(
        next => setCatalog(next.papers),
        failure => {
          if (failure instanceof ApiError && failure.status === 401) onExpired()
          else setCatalog(before => before ?? [])
        },
      ),
    [library, onExpired],
  )
  useEffect(() => {
    void refreshCatalog()
  }, [refreshCatalog])
  const papers = catalog ?? none

  const section = useRef<HTMLElement>(null)
  const leave = useRef(() => {})
  leave.current = () => {
    if (editor || writing) return // Esc belongs to the document that is open above
    section.current?.parentElement
      ?.querySelector<HTMLElement>('.task-tools [aria-expanded=true]')
      ?.focus({ preventScroll: true })
    close()
  }
  useEffect(() => {
    const key = (event: KeyboardEvent) => {
      const at = event.target instanceof HTMLElement ? event.target : null
      const writing =
        at instanceof HTMLTextAreaElement || (at instanceof HTMLInputElement && at.type === 'search' && at.value !== '')
      if (event.key === 'Escape' && !writing && !at?.closest('.ask') && !document.querySelector('dialog[open],.menu'))
        leave.current()
    }
    document.addEventListener('keydown', key, true) // first, while the state is still as the person sees it
    return () => document.removeEventListener('keydown', key, true)
  }, [])

  async function change(operation: () => Promise<unknown>) {
    if (busy) return
    setBusy(true)
    try {
      await operation()
    } catch (failure) {
      fail(failure)
    }
    await load()
    changed()
    setBusy(false)
  }
  const link = (id: number) => write(taskPath + '/papers/' + id, {}, 'PUT')
  const attach = (id: number) =>
    change(async () => {
      await link(id)
      setSearch('')
      setFound(null)
    })

  /** The same line as in the library: words filter it, Enter searches arXiv, a link or an arXiv id adds the paper. */
  async function submit(event: FormEvent) {
    event.preventDefault()
    const text = search.trim()
    if (!text || busy) return
    if (isArxiv(text) || isLink(text)) return addPaper(text)
    setFound({ text, items: null })
    try {
      const items = await api<ArxivResult[]>(
        library + '/arxiv/search?' + new URLSearchParams({ q: text.slice(0, 200) }),
      )
      setFound(current => (current?.text === text ? { text, items } : current))
    } catch (failure) {
      setFound(null)
      fail(failure)
    }
  }
  const attachLink = async (source: string) => {
    await write(taskPath + '/links/' + crypto.randomUUID(), { url: source }, 'PUT')
    setSearch(typed => (typed.trim() === source ? '' : typed))
  }
  const addPaper = (source: string) =>
    change(async () => {
      toast('Fetching the paper…')
      const place = { request_id: crypto.randomUUID() }
      let id: number
      try {
        ;({ id } = await (isLink(source)
          ? write<{ id: number }>(library + '/link', { ...place, url: source })
          : write<{ id: number }>(library + '/arxiv', { ...place, arxiv_id: source })))
      } catch (failure) {
        if (failure instanceof ApiError && failure.duplicate)
          id = failure.duplicate.id // the team has it already: only link it
        else if (failure instanceof ApiError && failure.status !== 401 && isLink(source) && !isArxiv(source)) {
          if (failure.status !== 415)
            // The paper is there, it only did not come: a link instead of it is for the person to choose.
            return toast('The paper is not added. ' + errorText(failure), {
              label: 'Attach the link',
              run: () => void change(() => attachLink(source)),
            })
          await attachLink(source)
          return toast('There is no PDF, so the link itself is attached')
        } else throw failure
      }
      await link(id)
      void refreshCatalog()
      setSearch('')
      setFound(null)
      toast('In the library and in this task')
    })

  const describe = (place: { page: string; block: string }, on: boolean) =>
    change(() =>
      write(taskPath + '/descriptions/' + place.block, on ? { page_id: place.page } : {}, on ? 'PUT' : 'DELETE'),
    )
  /** The beginnings of descriptions in Notion, section after section. */
  async function choosePlace() {
    if (places) return setPlaces(null)
    try {
      const { pages } = await api<Outline>(path + '/notion/outline')
      const items: MenuItem[] = [],
        has = new Set(materials.descriptions.map(place => place.block_id))
      let before = ''
      for (const page of pages)
        for (const line of page.lines) {
          const section = page.id + line.section
          if (items.length && section !== before) items.push(null)
          before = section
          items.push({
            label: line.title.length > 74 ? line.title.slice(0, 72).trimEnd() + '…' : line.title,
            checked: has.has(line.id),
            run: () => void describe({ page: page.id, block: line.id }, !has.has(line.id)),
          })
        }
      if (items.length) setPlaces(items)
      else toast('The Notion pages of the team have no headings to link to yet')
    } catch (failure) {
      fail(failure)
    }
  }

  const upload = (chosen: File) =>
    change(async () => {
      if (chosen.size > 10 * 1024 * 1024) throw new Error('A report can be up to 10 MiB')
      if (pendingUpload.current?.file !== chosen) pendingUpload.current = { file: chosen, id: crypto.randomUUID() }
      await api(taskPath + '/reports/' + pendingUpload.current.id + '?filename=' + encodeURIComponent(chosen.name), {
        method: 'PUT',
        headers: { 'Content-Type': 'text/markdown' },
        body: chosen,
      })
      pendingUpload.current = null
    })

  const linked = new Set(materials.papers.map(paper => paper.id))
  const matching = useLibrarySearch(library, isLink(search.trim()) ? '' : search, papers, [])
  // Papers close in meaning come a moment later. They go below: what is on the screen does not move under the finger.
  const shown = useRef<{ text: string; ids: number[] }>({ text: '', ids: [] })
  const before = shown.current.text === search ? shown.current.ids : []
  const place = (paper: PaperSummary) => before.indexOf(paper.id) + 1 || before.length + 1
  const matches = (matching?.papers.filter(paper => !linked.has(paper.id)) ?? []).sort((a, b) => place(a) - place(b))
  shown.current = { text: search, ids: matches.slice(0, suggested).map(paper => paper.id) }
  const summaries = new Map(papers.map(paper => [paper.id, paper]))
  const notes = new Set(known.papers.filter(paper => paper.note).map(paper => paper.id))
  const kind = (id: number) => {
    const paper = summaries.get(id)
    return paper ? isNote(paper) : notes.has(id)
  }

  return (
    <section ref={section} aria-label="Task materials" className="task-materials">
      <header>
        <span>Materials</span>
        <button type="button" aria-label="Close materials" title="Close" onClick={close}>
          ×
        </button>
      </header>
      {error && <p role="alert">{error}</p>}

      <div className="task-outcome" ref={outcome}>
        <i>Result</i>
        {!result ? (
          known.result?.document ? (
            <button type="button" className="link" onClick={() => setWriting(true)}>
              {known.result.line}
            </button>
          ) : (
            <span
              className={'inline-text' + (known.result ? '' : ' empty')}
              role="button"
              tabIndex={0}
              onClick={() => setEarly(true)}
              onKeyDown={event => {
                if (event.key === 'Enter') setEarly(true)
              }}
            >
              {known.result ? <MathText text={known.result.line} /> : 'What came out of it'}
            </span>
          )
        ) : result.text.trim().includes('\n') ? (
          <button type="button" className="link" onClick={() => setWriting(true)}>
            {firstLine(result.text)}
          </button>
        ) : (
          <InlineText
            value={result.text.trim()}
            label="Result"
            max={2000}
            canBeEmpty
            placeholder="What came out of it"
            place={[taskPath, 'result', 'line']}
            save={async (text, leaving) => {
              const saved = await persist(() =>
                write<{ revision: number; text: string }>(
                  taskPath + '/result',
                  { text, revision: result.revision },
                  'PUT',
                  leaving,
                ),
              )
              // Also when the page was only left for a while: the next save goes on from this revision.
              setResult(saved)
              if (!leaving) changed()
            }}
          />
        )}
        <button type="button" className="quiet" title="Write it as a document" onClick={() => setWriting(true)}>
          .md
        </button>
      </div>
      {materials.descriptions.length + materials.papers.length + materials.reports.length + materials.links.length >
        0 && (
        <ul>
          {materials.descriptions.map(place => (
            <li key={place.block_id}>
              <i>Notion</i>
              <button
                type="button"
                className="link"
                onClick={() => navigate({ view: 'notion', page: place.page_id, part: place.block_id })}
              >
                {place.title}
              </button>
              <ConfirmButton
                label={'Remove from the task: ' + place.title}
                ask="Remove?"
                disabled={busy}
                run={() => void describe({ page: place.page_id, block: place.block_id }, false)}
              />
            </li>
          ))}
          {materials.papers.map(paper => (
            <li key={paper.id}>
              <i>{kind(paper.id) ? 'MD' : 'Article'}</i>
              <button
                type="button"
                className="link"
                onClick={() => (kind(paper.id) ? setEditor({ paper }) : openPaper(paper.id))}
              >
                {paper.title}
              </button>
              <ConfirmButton
                label={'Remove from the task: ' + paper.title}
                ask="Remove?"
                disabled={busy}
                run={() => void change(() => write(taskPath + '/papers/' + paper.id, {}, 'DELETE'))}
              />
            </li>
          ))}
          {materials.links.map(link => (
            <li key={link.id}>
              <i>Link</i>
              <a href={link.url} target="_blank" rel="noreferrer" title={link.url}>
                {link.title}
              </a>
              <ConfirmButton
                label={'Remove from the task: ' + link.title}
                ask="Remove?"
                disabled={busy}
                run={() => void change(() => write(taskPath + '/links/' + link.id, {}, 'DELETE'))}
              />
            </li>
          ))}
          {materials.reports.map(report => {
            const url = fileUrl(taskPath + '/reports/' + report.id)
            return (
              <li key={report.id}>
                <i>File</i>
                <a href={url} target="_blank" rel="noreferrer">
                  {report.filename}
                </a>
                <a
                  className="quiet"
                  href={url + '?download=true'}
                  aria-label={'Download ' + report.filename}
                  title="Download"
                >
                  ↓
                </a>
                <ConfirmButton
                  label={'Delete the file ' + report.filename}
                  disabled={busy}
                  run={() => void change(() => write(taskPath + '/reports/' + report.id, {}, 'DELETE'))}
                />
              </li>
            )
          })}
        </ul>
      )}
      <form className="task-search" onSubmit={event => void submit(event)}>
        <SearchField
          aria-label="Find a paper or a document"
          placeholder={real ? 'Library, arXiv or a link' : 'A paper or a link'}
          value={search}
          autoComplete="off"
          enterKeyHint="search"
          onChange={event => {
            setSearch(event.target.value)
            setFound(null)
          }}
          onKeyDown={event => {
            if (event.key !== 'Escape' || !search) return
            event.stopPropagation()
            setSearch('')
            setFound(null)
          }}
        />
      </form>
      {search.trim() && (
        <div className="task-found">
          {matches.length > 0 && (
            <ul aria-label="In the library">
              {matches.slice(0, suggested).map(paper => (
                <li key={paper.id}>
                  <button type="button" disabled={busy} onClick={() => void attach(paper.id)}>
                    <span>{paper.title}</span>
                    <small>
                      {[isNote(paper) ? 'MD document' : shortAuthors(paper.metadata.authors), paper.metadata.year]
                        .filter(Boolean)
                        .join(' · ')}
                    </small>
                  </button>
                </li>
              ))}
            </ul>
          )}
          {matches.length > suggested && <p>and {matches.length - suggested} more: keep typing</p>}
          {!found && (
            <p>
              {catalog &&
                matching &&
                !matches.length &&
                !isLink(search.trim()) &&
                !isArxiv(search.trim()) &&
                'Nothing in the library. '}
              {isArxiv(search.trim())
                ? 'Enter adds this paper to the library and to the task'
                : isLink(search.trim())
                  ? 'Enter adds the paper, or the link itself when there is no PDF'
                  : real
                    ? 'Enter searches arXiv'
                    : ''}
            </p>
          )}
          {found &&
            (!found.items ? (
              <p role="status">Searching arXiv…</p>
            ) : !found.items.length ? (
              <p role="status">arXiv found nothing.</p>
            ) : (
              <ul aria-label="From arXiv">
                {found.items.map(item => (
                  <li key={item.arxiv_id}>
                    <button type="button" disabled={busy} onClick={() => void addPaper(item.arxiv_id)}>
                      <span>{item.title}</span>
                      <small>{['arXiv', shortAuthors(item.authors), item.year].filter(Boolean).join(' · ')}</small>
                    </button>
                  </li>
                ))}
              </ul>
            ))}
        </div>
      )}
      <div className="task-add">
        <button type="button" disabled={busy} onClick={() => setEditor({ paper: null })}>
          + New .md
        </button>
        <button type="button" disabled={busy} onClick={() => file.current?.click()}>
          Attach a file
        </button>
        <button
          type="button"
          ref={notion}
          disabled={busy}
          aria-haspopup="menu"
          aria-expanded={places !== null}
          onClick={() => void choosePlace()}
        >
          Link to Notion
        </button>
        {places && (
          <Menu anchor={notion.current!} label="Descriptions in Notion" close={() => setPlaces(null)} items={places} />
        )}
        <input
          ref={file}
          type="file"
          accept=".md"
          hidden
          aria-label="Markdown file"
          onChange={event => {
            const chosen = event.target.files?.[0]
            event.target.value = ''
            if (chosen) void upload(chosen)
          }}
        />
      </div>
      {writing && (
        <ResultEditor
          taskPath={taskPath}
          title={title}
          reading={false}
          close={() => setWriting(false)}
          onExpired={onExpired}
          changed={() => {
            void load()
            changed()
          }}
        />
      )}
      {editor && (
        <DocumentEditor
          library={library}
          paper={editor.paper}
          reading={false}
          groupId={null}
          onExpired={onExpired}
          created={id => {
            link(id).then(load, fail).then(changed)
            void refreshCatalog()
          }}
          changed={() => {
            void load()
            void refreshCatalog()
            changed()
          }}
          close={() => setEditor(null)}
        />
      )}
    </section>
  )
}
