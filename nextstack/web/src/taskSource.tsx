import { useCallback, useEffect, useState } from 'react'
import { ApiError, api, errorText, write } from './api'
import { Dialog } from './dialog'
import { SearchField } from './glassTabs'
import { navigate } from './route'

type Source = { page_id: string; block_id: string | null; title: string; closed: boolean }
export type SourceLine = { id: string; title: string; section: string }
type Listed = { source: Source | null; lines: SourceLine[]; partial: boolean }
type Option = { page_id: string; block_id: string | null; title: string; table: boolean; inside: string }

/** The page or table of Notion where the team keeps its detailed tasks. The team chooses it once, then tasks are taken from it. */
export function TaskSource({
  path,
  person,
  note,
  take,
  close,
  onExpired,
}: {
  path: string
  person: string
  close: () => void
  onExpired: () => void
  note: (line: SourceLine) => { text: string; own: boolean } // who has this task already
  take: (line: SourceLine, page: string) => Promise<boolean>
}) {
  const [listed, setListed] = useState<Listed | null>(null)
  const [options, setOptions] = useState<Option[] | null>(null)
  const [choosing, setChoosing] = useState(false)
  const [search, setSearch] = useState('')
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const base = path + '/notion/task-source'

  const fail = useCallback(
    (failure: unknown) => {
      if (failure instanceof ApiError && failure.status === 401) onExpired()
      else setError(errorText(failure))
    },
    [onExpired],
  )
  const choose = useCallback(() => {
    setChoosing(true)
    api<Option[]>(base + '/choices').then(setOptions, fail)
  }, [base, fail])
  const load = useCallback(async () => {
    try {
      const next = await api<Listed>(base)
      setListed(next)
      setError('')
      if (!next.source || next.source.closed) choose()
    } catch (failure) {
      fail(failure)
    }
  }, [base, choose, fail])
  useEffect(() => {
    void load()
  }, [load])

  async function assign(option: Option) {
    setBusy(option.page_id + option.block_id)
    try {
      await write(base, { page_id: option.page_id, block_id: option.block_id }, 'PUT')
      setListed(null)
      setSearch('')
      setChoosing(false)
      await load()
    } catch (failure) {
      fail(failure)
    }
    setBusy('')
  }

  const source = listed?.source,
    wanted = search.trim().toLowerCase()
  const lines = listed?.lines.filter(line => (line.title + ' ' + line.section).toLowerCase().includes(wanted)) ?? []

  return (
    <Dialog
      className="small-dialog task-source"
      label={choosing ? 'Where the tasks are' : 'Tasks for ' + person}
      close={close}
    >
      {choosing ? (
        <>
          <h2>Where are your detailed tasks?</h2>
          {source?.closed && <p>“{source.title}” is no longer open to the site.</p>}
          {options?.length === 0 ? (
            <p>No pages of Notion are open to this team yet. The owner connects Notion on its tab.</p>
          ) : (
            <p>
              Choose a Notion page or table for the whole team. Its headings, numbered lines and rows become tasks to
              take.
            </p>
          )}
          {!options && !error && <p role="status">Looking in Notion…</p>}
          {options && (
            <ul>
              {options.map(option => (
                <li key={option.page_id + option.block_id}>
                  <button type="button" disabled={busy !== ''} onClick={() => void assign(option)}>
                    <span>{option.title}</span>
                    <small>
                      {[option.table ? 'table' : 'page', option.inside && 'in ' + option.inside]
                        .filter(Boolean)
                        .join(' ')}
                    </small>
                  </button>
                </li>
              ))}
            </ul>
          )}
          {source && !source.closed && (
            <button type="button" className="quiet" onClick={() => setChoosing(false)}>
              ← Back
            </button>
          )}
        </>
      ) : (
        <>
          <h2>Tasks for {person}</h2>
          {source && (
            <p>
              From{' '}
              <button
                type="button"
                className="link"
                onClick={() =>
                  navigate({ view: 'notion', page: source.page_id, ...(source.block_id && { part: source.block_id }) })
                }
              >
                {source.title}
              </button>
              <button type="button" className="quiet" onClick={choose}>
                Change
              </button>
            </p>
          )}
          {!listed && !error && <p role="status">Loading the tasks…</p>}
          {listed && listed.lines.length > 8 && (
            <SearchField
              aria-label="Find a task"
              placeholder="Find a task"
              value={search}
              autoComplete="off"
              onChange={event => setSearch(event.target.value)}
            />
          )}
          {listed && !lines.length && (
            <p>
              {wanted
                ? 'Nothing like that here.'
                : 'There is nothing to take yet. A task begins with a heading, a numbered line or a row of a table.'}
            </p>
          )}
          <ul>
            {lines.map((line, index) => {
              const { text, own } = note(line),
                before = lines[index - 1]
              const heads = Boolean(lines[index + 1]?.section) && line.title.slice(0, 60) === lines[index + 1].section
              return (
                <li key={line.id}>
                  {line.section && line.section !== before?.section && line.section !== before?.title.slice(0, 60) && (
                    <h3>{line.section}</h3>
                  )}
                  <button
                    type="button"
                    className={heads ? 'heads' : undefined}
                    disabled={own || busy !== ''}
                    onClick={() => {
                      setBusy(line.id)
                      void take(line, source!.page_id).finally(() => setBusy(''))
                    }}
                  >
                    <span>{line.title}</span>
                    <small>{busy === line.id ? 'adding…' : text}</small>
                  </button>
                </li>
              )
            })}
          </ul>
          {listed?.partial && <p>Only the first part is here, the rest is in Notion.</p>}
        </>
      )}
      {error && <p role="alert">{error}</p>}
    </Dialog>
  )
}
