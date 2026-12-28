import { useCallback, useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { ApiError, api, errorText, write } from './api'
import { Dialog } from './dialog'
import { MarkdownView } from './documents'
import { Menu } from './menu'
import type { TableSetup } from './notionBlocks'
import { Columns, tableNames } from './notionColumns'
import { duplicateToast } from './papers'
import { navigate } from './route'
import { toast } from './toast'

type Paper = { title: string; url: string; note: string; authors?: string; year?: number }
type Table = {
  id: string
  title: string
  columns: { name: string; type: string }[]
  setup: TableSetup | null
  links: boolean
  width: number
  height: number
  read: number
  guess: Record<'title' | 'url' | 'authors' | 'year' | 'note', string | null>
  rows: { paper: Paper; in_library: number | null }[]
}

const host = (url: string) => {
  try {
    return new URL(url).hostname.replace(/^www\./, '')
  } catch {
    return ''
  }
}
const papersOf = (table: Table) => table.rows.map(row => ({ ...row.paper, id: row.in_library }))

/** A document of the library. Under a table with links to papers stands a quiet line that opens them.
    base: the library, path: the article with the document, reread: somebody has changed the text. */
export function DocumentView({
  text,
  base,
  path,
  group,
  revision,
  changed,
  reread,
  onExpired,
}: {
  text: string
  base: string
  path: string
  group: number | null
  revision: number
  changed: () => void
  reread: () => void
  onExpired: () => void
}) {
  const [read, setRead] = useState<{ revision: number; tables: Table[] }>({ revision: 0, tables: [] })
  const tables = read.revision === revision ? read.tables : [] // the tables of the text on the screen, not of another one
  const [places, setPlaces] = useState<{ holder: HTMLElement; width: number; height: number }[]>([])
  const [open, setOpen] = useState(''),
    [naming, setNaming] = useState(''),
    [listing, list] = useState(false)
  const button = useRef<HTMLButtonElement>(null)
  const latest = useRef({ asked: 0, revision, reread })
  latest.current.revision = revision
  latest.current.reread = reread
  const load = useCallback(async () => {
    const asked = ++latest.current.asked
    try {
      const data = await api<{ revision: number; tables: Table[] }>(path + '/md/tables')
      if (asked !== latest.current.asked) return // a later answer is on its way
      setRead(data)
      if (data.revision > latest.current.revision) latest.current.reread()
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) onExpired() // without the list the document is still read
    }
  }, [path, onExpired])
  const has = /^[^\n]*\|[^\n]*\n[\s|:-]*-/m.test(text)
  useEffect(() => {
    if (has) void load()
    return () => {
      latest.current.asked++
    }
  }, [load, has, revision])

  /** The place under every table on the screen. */
  const shown = useCallback(
    (root: HTMLElement) =>
      setPlaces(
        [...root.querySelectorAll<HTMLElement>('.mdtw')].map(frame => {
          const holder = window.document.createElement('div'),
            rows = frame.querySelectorAll('tbody tr')
          holder.className = 'table-papers'
          frame.after(holder)
          return { holder, width: frame.querySelectorAll('thead th').length, height: rows.length }
        }),
      ),
    [],
  )
  // The page and the server read the same text. A table that one of them does not know is passed over.
  let from = 0
  const lines = tables.map(table => {
    const index = places.findIndex(
      (place, at) => at >= from && place.width === table.width && place.height === table.height,
    )
    if (index >= 0) from = index + 1
    return { table, holder: places[index]?.holder, papers: papersOf(table) }
  })
  const linked = has ? read.tables.filter(table => table.links || table.setup) : [],
    opened = read.tables.find(table => table.id === open),
    named = read.tables.find(table => table.id === naming) // these stay while the text is read again

  return (
    <>
      {linked.length > 0 && (
        <p className="table-setup">
          <button
            type="button"
            className="quiet"
            ref={button}
            aria-haspopup={linked.length > 1 ? 'menu' : undefined}
            title="Which column of a table is the title, the link, the note"
            onClick={() => {
              if (linked.length > 1) list(true)
              else setNaming(linked[0].id)
            }}
          >
            Columns…
          </button>
        </p>
      )}
      {listing && linked.length > 0 && button.current && (
        <Menu
          anchor={button.current}
          label="Tables"
          close={() => list(false)}
          items={tableNames(linked).map((label, index) => ({
            label,
            run: () => setNaming(linked[index].id),
          }))}
        />
      )}
      <MarkdownView text={text} shown={shown} />
      {lines.map(
        ({ table, holder, papers }) =>
          holder &&
          papers.length > 0 &&
          createPortal(
            <button type="button" className="quiet" onClick={() => setOpen(table.id)}>
              {papers.length === 1 ? '1 article' : papers.length + ' articles'}
              {table.read < table.height && ` in the first ${table.read} rows`}
              {papers.every(paper => paper.id) ? ' · all in the library' : '…'}
            </button>,
            holder,
            table.id,
          ),
      )}
      {opened && (
        <Papers
          papers={papersOf(opened)}
          title={opened.title}
          rest={opened.height - opened.read}
          base={base}
          group={group}
          close={() => setOpen('')}
          reload={load}
          changed={changed}
          onExpired={onExpired}
        />
      )}
      {named && (
        <Columns
          key={named.id}
          id={path + named.id}
          columns={named.columns}
          known={named.setup}
          source="The document"
          close={() => setNaming('')}
          guess={{
            title: named.guess.title ?? 'none',
            url: named.guess.url ?? 'none',
            authors: named.guess.authors ?? 'not taken',
            year: named.guess.year ?? 'not taken',
            note: 'all other columns',
          }}
          save={setup => write(`${path}/md/tables/${named.id}/columns`, setup, 'PUT')}
          reload={load}
        />
      )}
    </>
  )
}

/** The papers of one table. They go to the section of the document. */
function Papers({
  papers,
  title,
  rest,
  base,
  group,
  close,
  reload,
  changed,
  onExpired,
}: {
  papers: (Paper & { id: number | null })[]
  title: string
  rest: number
  base: string
  group: number | null
  close: () => void
  reload: () => Promise<void>
  changed: () => void
  onExpired: () => void
}) {
  const [adding, setAdding] = useState('')
  const missing = papers.filter(paper => !paper.id)
  async function add(chosen: typeof papers) {
    let added = 0
    for (const paper of chosen) {
      setAdding(paper.url)
      try {
        await write(base + '/link', {
          request_id: crypto.randomUUID(),
          url: paper.url,
          title: paper.title.slice(0, 300),
          note: paper.note,
          authors: paper.authors,
          year: paper.year,
          group_id: group,
          keep_without_pdf: true,
        })
        added++
      } catch (failure) {
        if (failure instanceof ApiError && failure.status === 401) {
          onExpired()
          return
        }
        if (chosen.length === 1) duplicateToast(failure)
        else toast(paper.title.slice(0, 60) + ': ' + errorText(failure))
      }
    }
    if (added) toast(added === 1 ? 'Added to the library' : added + ' articles added')
    await reload()
    setAdding('')
    changed()
  }
  return (
    <Dialog className="small-dialog table-list" label="Articles of the table" close={close}>
      <h2>{title || 'Articles of the table'}</h2>
      {rest > 0 && <p>The table is too long: its last {rest} rows are not read.</p>}
      <ul>
        {papers.map((paper, index) => (
          <li key={index}>
            <a href={paper.url} target="_blank" rel="noopener noreferrer">
              <span>{paper.title}</span>
              <small>{[host(paper.url), paper.year].filter(Boolean).join(' · ')}</small>
            </a>
            {paper.id ? (
              <button type="button" className="quiet" onClick={() => navigate({ view: 'library', paper: paper.id! })}>
                In library
              </button>
            ) : (
              <button type="button" disabled={Boolean(adding)} onClick={() => void add([paper])}>
                {adding === paper.url ? 'Adding…' : '+ Library'}
              </button>
            )}
          </li>
        ))}
      </ul>
      {missing.length > 1 && (
        <div className="actions">
          <button type="button" disabled={Boolean(adding)} onClick={() => void add(missing)}>
            Add all {missing.length}
          </button>
        </div>
      )}
    </Dialog>
  )
}
