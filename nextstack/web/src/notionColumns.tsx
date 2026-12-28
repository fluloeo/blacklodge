import { useEffect, useRef, useState } from 'react'
import { ApiError, errorText } from './api'
import { Picker } from './choice'
import { Dialog } from './dialog'
import type { TableSetup } from './notionBlocks'
import { toast } from './toast'

const parts = [
  ['title', 'Title'],
  ['url', 'Link'],
  ['authors', 'Authors'],
  ['year', 'Year'],
  ['note', 'Note'],
] as const
/** Setups that are being saved. A window opened again waits for them, so it never shows what is out of date. */
const underway = new Map<string, Promise<unknown>>()

type Props = {
  id: string
  columns: { name: string; type: string }[]
  known?: TableSetup | null
  guess: Record<(typeof parts)[number][0], string>
  source: string
  save: (setup: TableSetup) => Promise<unknown>
  reload: () => Promise<unknown>
  close: () => void
}

/** The site guesses what the columns are. Here the team corrects it, the table itself stays as it is.
    guess: in words, what the site takes by itself. */
export function Columns(props: Props) {
  const [waiting, wait] = useState(() => underway.has(props.id))
  useEffect(() => {
    let here = true
    void underway.get(props.id)?.then(() => {
      if (here) wait(false)
    })
    return () => {
      here = false
    }
  }, [props.id])
  return (
    <Dialog className="small-dialog notion-columns" label="Columns" close={props.close}>
      <h2>Columns</h2>
      <p>
        The site finds by itself what each column is. If it is wrong, correct it here. {props.source} does not change.
      </p>
      {waiting ? <p role="status">Saving the last change…</p> : <Form {...props} />}
    </Dialog>
  )
}

function Form({ id, columns, known, guess, save: send, reload, close }: Props) {
  const there = (name: string | null | undefined) => (columns.some(column => column.name === name) ? name! : null) // it may have another name now
  const read = (from?: TableSetup | null): TableSetup => ({
    revision: from?.revision ?? 0,
    papers: from?.papers ?? true,
    title: there(from?.title),
    url: there(from?.url),
    authors: there(from?.authors),
    year: there(from?.year),
    note: there(from?.note),
  })
  const [base, setBase] = useState(() => read(known)) // what was here when the window opened
  const [mine, setMine] = useState<Partial<TableSetup>>({})
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const latest = useRef(known)
  latest.current = known
  const here = useRef(true)
  useEffect(() => {
    here.current = true
    return () => {
      here.current = false
    }
  }, [])
  const setup = { ...base, ...mine },
    edited = Object.keys(mine).length > 0
  const change = (next: Partial<TableSetup>) => setMine({ ...mine, ...next })

  async function save() {
    setBusy(true)
    setError('')
    const work = send(setup).then(reload)
    const end = work
      .then(
        () => {},
        () => {},
      )
      .then(() => {
        if (underway.get(id) === end) underway.delete(id)
      })
    underway.set(id, end)
    try {
      await work
      toast('Saved for the whole team')
      if (here.current) close()
    } catch (failure) {
      if (!here.current) return toast('Columns are not saved. ' + errorText(failure, ''))
      if (failure instanceof ApiError && failure.status === 409) {
        await reload()
        // The page has been drawn anew by now: their change is under mine.
        requestAnimationFrame(() => {
          if (here.current) {
            setBase(read(latest.current))
            setError(
              'Someone else has just changed these columns. Their change is here now, and yours is kept. Look and save once more.',
            )
            setBusy(false)
          }
        })
        return
      }
      setError(errorText(failure, 'Not saved'))
      setBusy(false)
    }
  }

  return (
    <>
      <label className="notion-kind">
        <input
          type="checkbox"
          className="blacklodge-check"
          checked={setup.papers}
          disabled={busy}
          onChange={event => change({ papers: event.target.checked })}
        />
        <span>Rows are articles and can go to the library</span>
      </label>
      <dl>
        {parts
          .filter(([part]) => setup.papers || part === 'title')
          .map(([part, name]) => (
            <div key={part}>
              <dt>{name}</dt>
              <dd>
                <Picker
                  label={name}
                  value={setup[part]}
                  disabled={busy}
                  change={value => change({ [part]: value })}
                  options={[
                    { value: null, label: 'Auto · ' + guess[part] },
                    null,
                    ...columns
                      .filter(
                        column => part !== 'url' || ['url', 'rich_text', 'title', 'formula'].includes(column.type),
                      )
                      .map(column => ({ value: column.name, label: column.name || 'No name' })),
                  ]}
                />
              </dd>
            </div>
          ))}
      </dl>
      {error && <p role="alert">{error}</p>}
      <div className="actions">
        <button type="button" disabled={busy || !edited} onClick={() => void save()}>
          {busy ? 'Saving…' : 'Save'}
        </button>
        <button type="button" onClick={close}>
          {edited && !busy ? 'Cancel' : 'Close'}
        </button>
      </div>
    </>
  )
}

/** The tables of a page or a document by name, for a menu. Tables of the same name get a number. */
export function tableNames(tables: { title: string; columns: { name: string }[] }[]) {
  const names = tables.map(
    table =>
      (table.title || 'Table') +
      ': ' +
      table.columns
        .slice(0, 3)
        .map(column => column.name)
        .join(', '),
  )
  return names.map((name, index) =>
    names.indexOf(name) === names.lastIndexOf(name)
      ? name
      : `${name} (${names.slice(0, index + 1).filter(other => other === name).length})`,
  )
}
