import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { api, errorText, write } from './api'
import { ConfirmButton } from './autosave'
import { Choice } from './choice'
import { AddLine, pageActions } from './notionActions'
import {
  type Block,
  Blocks,
  type Cell,
  Conflict,
  type DataTable,
  draftKeys,
  findBlock,
  headingsOf,
  look,
  NotionContext,
  Rich,
  type Row,
  TasksOf,
  useNotion,
  useNotionText,
} from './notionBlocks'
import { addRows, type Document, originalOf, rowsAfter, synced, withRows } from './notionCopy'
import { bestView, inOrder, leadColumn, MANY, numberColumn, SHORT } from './notionShape.mjs'
import { findPaper } from './papers'
import { navigate } from './route'

const plain = (cell?: Cell) =>
  (cell?.text ?? [])
    .map(part => part.text)
    .join('')
    .replace(/\s+/g, ' ')
    .trim()
const nameOf = (row: Row) => row.head?.title || row.name || plain(row.cells[0]) || 'Untitled'
/** The column that gives the names of these rows. It is not shown once more beside them. */
const titleColumn = (table: DataTable, rows: Row[]) =>
  rows.some(row => row.name)
    ? Math.max(
        0,
        table.columns.findIndex(column => column.name === table.setup?.title),
      )
    : 0
const host = (url: string) => {
  try {
    return new URL(url).hostname.replace(/^www\./, '')
  } catch {
    return ''
  }
}

/** A Notion database as a list: the title, the other columns below, the link at the right. */
export function Database({ table, title }: { table: DataTable; title: string }) {
  const { path, editing, openRows, addRow, change, fail } = useNotion()
  const [busy, setBusy] = useState(false)
  const [picked, setPicked] = useState(() => readView(table.id))
  const view = editing ? 'cards' : (picked ?? bestView(table))
  const rows = inOrder(table).filter(row => row.cells.some(cell => plain(cell)) || openRows.has(row.id))
  const drafts = new Set(draftKeys(path).map(key => key.split('|')[0]))

  const latest = useRef(table)
  latest.current = table
  async function more() {
    setBusy(true)
    try {
      // The page may be read again meanwhile. Rows go only after the beginning that they were asked for.
      for (let left = 3, cursor = ''; left && latest.current.next && latest.current.next !== cursor; left--) {
        cursor = latest.current.next
        const next = await rowsAfter(path, latest.current)
        if (latest.current.next !== cursor) continue
        change(blocks => {
          const found = findBlock(blocks, item => item.id === table.id)?.item as DataTable | undefined
          if (found?.next === cursor) addRows(found, next)
        })
        break
      }
    } catch (error) {
      fail(error)
    }
    setBusy(false)
  }

  return (
    <section className="notion-database">
      <h4>
        <span>{title}</span>
        <small>
          {rows.length}
          {table.next && '+'} {rows.length === 1 ? 'entry' : 'entries'}
        </small>
        {!editing && rows.length > 0 && table.columns.length > 2 && (
          <Choice
            label="View"
            value={view}
            options={[
              { value: 'cards', label: 'Cards' },
              { value: 'table', label: 'Table' },
            ]}
            change={next => {
              setPicked(next)
              try {
                localStorage.setItem(viewKey + table.id, next)
              } catch {
                /* storage unavailable */
              }
            }}
          />
        )}
        {editing && (
          <button
            type="button"
            disabled={busy}
            onClick={() => {
              setBusy(true)
              void addRow(table.id).finally(() => setBusy(false))
            }}
          >
            + Row
          </button>
        )}
      </h4>
      {rows.length && view === 'table' ? (
        <WholeTable table={table} rows={rows} />
      ) : rows.length ? (
        <ul>
          {rows.map(row => (
            <Entry
              key={row.id}
              table={table}
              row={row}
              title={title}
              open={editing && (openRows.has(row.id) || drafts.has(row.id))}
            />
          ))}
        </ul>
      ) : (
        <p>Nothing here yet.</p>
      )}
      {table.next && table.missed && (
        <p className="notion-note" role="status">
          Not all the rows that were open could be read again.
        </p>
      )}
      {table.next && (
        <button type="button" disabled={busy} onClick={() => void more()}>
          {busy ? 'Loading…' : 'More rows'}
        </button>
      )}
    </section>
  )
}

const viewKey = 'blacklodge-notion-view:'
function readView(table: string): 'cards' | 'table' | null {
  try {
    const saved = localStorage.getItem(viewKey + table)
    return saved === 'cards' || saved === 'table' ? saved : null
  } catch {
    return null
  }
}

/** All filled columns side by side. It suits any table, whatever its columns are. A long text is cut until its row is opened. */
function WholeTable({ table, rows }: { table: DataTable; rows: Row[] }) {
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set())
  const order = numberColumn(table),
    lead = titleColumn(table, rows)
  const shown = table.columns
    .map((column, index) => ({ ...column, index }))
    .filter(
      column => column.index !== lead && column.index !== order && rows.some(row => plain(row.cells[column.index])),
    )
  // Only a row that has the button is cut, so no text can be hidden without a way to open it
  const long = (row: Row) =>
    shown.some(column => {
      const text = words(row.cells[column.index])
      return text.length > 150 || text.split('\n').length > 4
    })
  function toggle(id: string) {
    setOpen(current => {
      const next = new Set(current)
      if (!next.delete(id)) next.add(id)
      return next
    })
  }
  return (
    // biome-ignore lint/a11y/noNoninteractiveTabindex: a wide table is scrolled with the arrow keys
    <div className="notion-grid whole" tabIndex={0} role="region" aria-label={table.title || 'Table'}>
      <table>
        <thead>
          <tr>
            <th scope="col">{table.columns[lead]?.name || 'Title'}</th>
            {shown.map(column => (
              <th scope="col" key={column.name}>
                {column.name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map(row => {
            const name = nameOf(row),
              whole = open.has(row.id)
            const link = row.head?.fields.find(field => field.url)?.url
            // What does not fit beside the title waits for More, as the long cells do.
            const kept =
                row.head?.fields.filter(field => (field.url ? field.url !== link : field.text.length > SHORT)) ?? [],
              cut = long(row) || kept.length > 0
            return (
              <tr key={row.id} data-block={row.id} className={cut && !whole ? 'cut' : undefined}>
                <th scope="row">
                  <div>
                    {order >= 0 && <span className="notion-number">{words(row.cells[order])}</span>}
                    {link ? (
                      <a href={link} target="_blank" rel="noopener noreferrer">
                        {name}
                      </a>
                    ) : (
                      name
                    )}
                    <TasksOf id={row.id} text={asText(name)} />
                    {row.head && (
                      <small>
                        {row.head.fields
                          .filter(field => !field.url && field.text.length <= SHORT)
                          .map(field => field.text)
                          .join(' · ')}
                      </small>
                    )}
                    {whole &&
                      kept.map((field, index) => (
                        <small key={index} className="notion-kept">
                          {field.name && field.name + ': '}
                          {field.url ? (
                            <a href={field.url} target="_blank" rel="noopener noreferrer">
                              {host(field.url)} ↗
                            </a>
                          ) : (
                            field.text
                          )}
                        </small>
                      ))}
                    {cut && (
                      <button
                        type="button"
                        className="quiet notion-more"
                        aria-expanded={whole}
                        onClick={() => toggle(row.id)}
                      >
                        {whole ? 'Less' : 'More'}
                      </button>
                    )}
                  </div>
                </th>
                {shown.map(column => {
                  const cell = row.cells[column.index],
                    text = words(cell)
                  return (
                    <td
                      key={column.name}
                      className={
                        column.type === 'rich_text' && text.length > SHORT
                          ? 'long'
                          : column.type === 'number'
                            ? 'number'
                            : undefined
                      }
                    >
                      {column.type === 'url' && cell?.text[0]?.url ? (
                        <a href={cell.text[0].url} target="_blank" rel="noopener noreferrer">
                          {host(cell.text[0].url)} ↗
                        </a>
                      ) : ['select', 'multi_select', 'status'].includes(column.type) ? (
                        text && (
                          <div className="notion-tags">
                            {text.split(', ').map(tag => (
                              <span className="notion-tag" key={tag}>
                                {tag}
                              </span>
                            ))}
                          </div>
                        )
                      ) : (
                        <div>
                          <Rich parts={look(cell)} />
                        </div>
                      )}
                    </td>
                  )
                })}
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

const asText = (text: string) => [{ text, url: null, marks: [] }]
const words = (cell?: Cell) =>
  (cell?.text ?? [])
    .map(part => part.text)
    .join('')
    .trim()

function Entry({ table, row, title, open }: { table: DataTable; row: Row; title: string; open: boolean }) {
  const { editing, toggleRow, papers, addPaper } = useNotion()
  const [adding, setAdding] = useState(false)
  const [inside, setInside] = useState(false)
  const { head } = row
  const name = nameOf(row),
    titleAt = titleColumn(table, [row])
  const order = numberColumn(table),
    number = order < 0 ? '' : words(row.cells[order])
  const filled = table.columns
    .map((column, index) => ({ ...column, cell: row.cells[index], text: words(row.cells[index]) }))
    .filter((column, index) => index !== titleAt && index !== order && column.text)
  const links = filled.flatMap(column =>
    column.type === 'url' && column.cell.text[0]?.url ? [{ name: column.name, url: column.cell.text[0].url }] : [],
  )
  for (const field of head?.fields ?? [])
    if (field.url && !links.some(link => link.url === field.url)) links.push({ name: field.name, url: field.url })
  const tags = filled.filter(column => ['select', 'multi_select', 'status'].includes(column.type))
  const facts = filled.filter(
    column =>
      !['url', 'select', 'multi_select', 'status'].includes(column.type) &&
      (column.type !== 'rich_text' || (column.text.length <= SHORT && !column.text.includes('\n'))),
  )
  const texts = filled.filter(column => column.type === 'rich_text' && !facts.includes(column))
  // With many long texts the card shows the summary, the others wait for a click.
  const many = texts.length > MANY,
    lead = many ? (texts.find(column => column.name === table.columns[leadColumn(table)]?.name) ?? texts[0]) : undefined
  const about = head?.fields.filter(field => !field.url) ?? []
  // A link to this library names the article itself.
  const own = links.map(link => /#library\/(\d+)/.exec(link.url)?.[1]).find(Boolean)
  const paper =
    (own && papers?.find(item => item.id === Number(own))) || (row.paper && papers && findPaper(papers, row.paper))
  const address = row.paper?.url ?? links[0]?.url ?? row.url
  return (
    <li data-block={row.id}>
      <div className="notion-entry">
        <button
          type="button"
          className="quiet notion-open"
          aria-expanded={inside}
          title={many ? 'Show all fields' : 'Show the text inside this entry'}
          aria-label={(inside ? 'Hide the ' : 'Show the ') + (many ? 'fields of ' : 'text of ') + name}
          onClick={() => setInside(!inside)}
        >
          ›
        </button>
        <div className="notion-entry-text">
          {number && <span className="notion-number">{number}</span>}
          {address ? (
            <a href={address} target="_blank" rel="noopener noreferrer">
              {name}
            </a>
          ) : (
            name
          )}
          <TasksOf id={row.id} text={asText(name)} />
          {(tags.length > 0 || facts.length > 0 || about.length > 0) && (
            <div className="notion-facts">
              {tags.flatMap(column =>
                column.text.split(', ').map(tag => (
                  <span className="notion-tag" title={column.name} key={column.name + tag}>
                    {tag}
                  </span>
                )),
              )}
              {about.map((field, index) => (
                <span
                  key={index}
                  className={inside ? undefined : 'notion-cut'}
                  title={[field.name, field.text].filter(Boolean).join(': ')}
                >
                  {field.text}
                </span>
              ))}
              {facts.map(column => (
                <span key={column.name} title={column.name}>
                  <Rich parts={look(column.cell)} />
                </span>
              ))}
            </div>
          )}
          {!lead ? (
            texts.map(column => <LongText key={column.name} name={column.name} cell={column.cell} />)
          ) : (
            <>
              <LongText
                key={String(inside)}
                name={inside ? lead.name : ''}
                cell={lead.cell}
                whole={inside}
                more={false}
              />
              {inside && (
                <div className="notion-fields">
                  {texts
                    .filter(column => column !== lead)
                    .map(column => (
                      <LongText key={column.name} name={column.name} cell={column.cell} whole />
                    ))}
                </div>
              )}
              <button
                type="button"
                className="quiet notion-all"
                aria-expanded={inside}
                onClick={() => setInside(!inside)}
              >
                {inside ? 'Show less' : `All ${texts.length} fields`}
              </button>
            </>
          )}
        </div>
        {links
          .filter(link => !paper || !/#library\/\d+/.test(link.url))
          .map(link => (
            <a
              className="notion-host"
              key={link.name}
              href={link.url}
              title={link.name}
              target="_blank"
              rel="noopener noreferrer"
            >
              {host(link.url)} ↗
            </a>
          ))}
        {(paper || (row.paper && papers)) &&
          (paper ? (
            <button
              type="button"
              className="quiet"
              title="Open in the library"
              onClick={() => navigate({ view: 'library', paper: paper.id })}
            >
              In library
            </button>
          ) : (
            <button
              type="button"
              disabled={adding}
              title="Add to the library"
              onClick={() => {
                setAdding(true)
                void addPaper({ ...row.paper!, table: title }).finally(() => setAdding(false))
              }}
            >
              {adding ? 'Adding…' : '+ Library'}
            </button>
          ))}
        {editing && (
          <button
            type="button"
            aria-expanded={open}
            aria-label={open ? 'Close ' + name : 'Edit ' + name}
            onClick={() => toggleRow(row.id, !open)}
          >
            {open ? 'Done' : '✎'}
          </button>
        )}
      </div>
      {inside && <Inside row={row.id} quiet={many} />}
      {open && <RowForm table={table} row={row} />}
    </li>
  )
}

/** A text column. A long one is folded to three lines, a click opens it. */
function LongText({
  name,
  cell,
  whole = false,
  more = true,
}: {
  name: string
  cell: Cell
  whole?: boolean
  more?: boolean
}) {
  const [wide, setWide] = useState(whole)
  const [cut, setCut] = useState(false)
  const text = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const element = text.current
    if (element && !wide) setCut(element.scrollHeight > element.clientHeight + 2)
  }, [cell, wide])
  return (
    <div className="notion-long">
      {name.trim() && <small>{name}</small>}
      <div ref={text} className={wide ? undefined : 'folded'}>
        <Rich parts={cell.text} />
      </div>
      {more && !whole && (cut || wide) && (
        <button type="button" className="quiet" aria-expanded={wide} onClick={() => setWide(!wide)}>
          {wide ? 'Less' : 'More'}
        </button>
      )}
    </div>
  )
}

/** Every row of a Notion table is also a page. Its text is read when the row is opened. */
export function Inside({ row, page, quiet }: { row: string; page?: boolean; quiet?: boolean }) {
  const editor = useNotion()
  const path = editor.path.replace(/[^/]+$/, row)
  const [found, setFound] = useState<Document | null>(null)
  const seen = useRef(found)
  useEffect(() => {
    seen.current = found
  }, [found])
  const blocks = found?.blocks
  const [error, setError] = useState('')
  const edits = useRef(0)
  // Papers of a page inside a page are compared with the library too.
  const hasPapers = Boolean(blocks && findBlock(blocks, item => Boolean('paper' in item && item.paper)))
  // biome-ignore lint/correctness/useExhaustiveDependencies: asks once; the editor is a new object at every edit
  useEffect(() => {
    if (hasPapers) editor.needPapers()
  }, [hasPapers])
  useEffect(() => {
    let timer = 0,
      current = true
    const load = () => {
      const before = edits.current
      return api<Document>(path)
        .then(page => withRows(path, seen.current, page))
        .then(
          page => {
            if (!current) return
            if (edits.current !== before) return void again() // this answer does not have the change that was just saved
            setFound(page)
            // A newer version is being read from Notion.
            if (page.updating) timer = window.setTimeout(again, (page.retry_after ?? 3) * 1000)
          },
          failure => {
            if (current) setError(errorText(failure))
          },
        )
    }
    // Typing is not interrupted by it.
    const again = () => {
      if (document.activeElement?.closest('.notion-content')) timer = window.setTimeout(again, 3000)
      else void load()
    }
    void load()
    return () => {
      current = false
      window.clearTimeout(timer)
    }
  }, [path])
  const change = (edit: (blocks: Block[]) => void) => {
    edits.current++
    setFound(current => {
      if (!current) return current
      const next = structuredClone(current.blocks)
      edit(next)
      return { ...current, blocks: next }
    })
  }
  const editing = editor.editing && !found?.read_only
  const own = {
    ...editor,
    editing,
    path,
    headings: headingsOf(blocks ?? []),
    change,
    ...pageActions({ ...editor, path, change }),
  }
  const empty = blocks?.every(block => block.type === 'paragraph' && !block.text.length && !block.children)
  if (quiet && !error && (!blocks || (empty && !found?.partial))) return null // its fields are the text
  return (
    <div className={page ? 'notion-subpage' : 'notion-inside'}>
      {found?.stale && (
        <p className="notion-note" role="status">
          {synced(found)}
        </p>
      )}
      {found?.partial && (
        <p className="notion-note">
          This is only a part of the text.{' '}
          <a href={originalOf(row)} target="_blank" rel="noopener noreferrer">
            Open it in Notion ↗
          </a>{' '}
          to see the rest.
        </p>
      )}
      {error ? (
        <p role="alert">{error}</p>
      ) : !blocks ? (
        <p role="status">Loading…</p>
      ) : empty && !editing ? (
        !found?.partial && <p>{page ? 'There is no text on this page yet.' : 'There is no text inside this entry.'}</p>
      ) : (
        <NotionContext value={own}>
          <Blocks blocks={blocks} />
        </NotionContext>
      )}
      {blocks && editing && <AddLine add={own.addBlock} title="this page" />}
      {blocks && (
        <button type="button" className="quiet" onClick={() => navigate({ view: 'notion', page: row })}>
          Open as a page →
        </button>
      )}
    </div>
  )
}

function RowForm({ table, row }: { table: DataTable; row: Row }) {
  const { removeRow } = useNotion()
  return (
    <div className="notion-row">
      {table.columns.map((column, index) => {
        const cell = row.cells[index]
        return cell?.edit == null ? (
          <div className="notion-cell" key={column.name}>
            <span>{column.name}</span>
            <span>
              {look(cell).length ? <Rich parts={look(cell)} /> : '—'} <small>edit in Notion</small>
            </span>
          </div>
        ) : (
          <CellField
            key={column.name}
            table={table.id}
            row={row.id}
            column={column}
            value={cell.edit}
            first={index === 0}
          />
        )
      })}
      <ConfirmButton className="" label="Delete the row" ask="Delete it?" run={() => void removeRow(row.id)}>
        Delete row
      </ConfirmButton>
    </div>
  )
}

/** Notion makes a new choice of every word it does not know, and refuses a half of a date. These are saved when the field is left. */
const finished = ['select', 'multi_select', 'status', 'date', 'number']

function CellField({
  table,
  row,
  column,
  value,
  first,
}: {
  table: string
  row: string
  column: DataTable['columns'][number]
  value: string
  first: boolean
}) {
  const { path, change } = useNotion()
  const field = useRef<HTMLTextAreaElement>(null)
  const edit = useNotionText(
    row + '|' + column.name,
    value,
    async (text, base, leaving) => {
      const saved = await write<{
        cells: Record<string, Cell>
        paper: Row['paper'] | null
        head: Row['head'] | null
        name: string | null
      }>(path + '/rows/' + row, { column: column.name, value: text, base }, 'PATCH', leaving)
      change(blocks => {
        const list = findBlock(blocks, item => item.id === table)?.item as DataTable | undefined
        const found = list?.rows.find(item => item.id === row)
        if (!list || !found) return
        found.cells = list.columns.map((item, index) => saved.cells[item.name] ?? found.cells[index])
        found.paper = saved.paper ?? undefined
        found.head = saved.head ?? undefined
        found.name = saved.name ?? undefined
      })
      return saved.cells[column.name]?.edit ?? text
    },
    () => finished.includes(column.type),
  )
  useLayoutEffect(() => {
    if (!field.current) return
    field.current.style.height = 'auto'
    field.current.style.height = field.current.scrollHeight + 'px'
  }, [edit.text])
  const leave = () => {
    edit.flush().catch(() => {})
  }
  const shared = { 'aria-label': column.name, onBlur: leave }
  return (
    // biome-ignore lint/a11y/noLabelWithoutControl: the field inside depends on the kind of the column
    <label className="notion-cell">
      <span>{column.name}</span>
      <span>
        {column.type === 'checkbox' ? (
          <input
            type="checkbox"
            className="blacklodge-check"
            {...shared}
            checked={Boolean(edit.text)}
            onChange={event => {
              edit.type(event.target.checked ? '✓' : '')
              leave()
            }}
          />
        ) : column.type === 'title' || column.type === 'rich_text' ? (
          <textarea
            ref={field}
            rows={1}
            maxLength={20000}
            {...shared}
            autoFocus={first && !value}
            value={edit.text}
            onChange={event => edit.type(event.target.value)}
          />
        ) : (
          <input
            {...shared}
            value={edit.text}
            maxLength={2000}
            onChange={event => edit.type(event.target.value)}
            onKeyDown={event => {
              if (event.key === 'Enter') leave()
            }}
            placeholder={column.type === 'date' ? '2026-12-19' : column.type === 'multi_select' ? 'a, b' : undefined}
          />
        )}
        {edit.state && <small aria-live="polite">{edit.state}</small>}
        <Conflict edit={edit} done={() => {}} />
      </span>
    </label>
  )
}
