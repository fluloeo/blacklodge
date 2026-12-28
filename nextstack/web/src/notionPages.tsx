import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ApiError, api, errorText, write } from './api'
import { ConfirmButton } from './autosave'
import { Dialog } from './dialog'
import { SearchField } from './glassTabs'
import { type Choice, type Listed, needed, statesOf } from './notionTree.mjs'
import { toast } from './toast'

export type Connection = {
  id: string
  kind: 'server' | 'key' | 'oauth'
  name: string
  ready: boolean
  connected_by: string | null
}
export type Connected = { connections: Connection[]; may_connect: boolean; by_button: boolean; may_choose: boolean }

/** What the team sees of its Notion. Nothing changes until Save. */
export function NotionPages({
  base,
  first,
  connect,
  saved,
  close,
  onExpired,
}: {
  base: string
  first?: string
  connect: () => void
  saved: () => void
  close: () => void
  onExpired: () => void
}) {
  const [connected, setConnected] = useState<Connected | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    api<Connected>(base + '/connections').then(setConnected, failure => {
      if (failure instanceof ApiError && failure.status === 401) onExpired()
      else setError(errorText(failure))
    })
  }, [base, onExpired])
  const ready = connected?.connections.filter(one => one.ready) ?? []
  const [picked, show] = useState(first)
  const shown = ready.find(one => one.id === picked)?.id ?? ready[0]?.id
  const [changed, setChanged] = useState(false)
  return (
    <Dialog className="small-dialog notion-choice" label="Pages of Notion" close={close}>
      <h2>Pages of Notion</h2>
      <p>What the whole team sees here. A page opens with everything inside it. Notion itself does not change.</p>
      {ready.length > 1 && (
        <div className="choice-names" role="group" aria-label="Notion">
          {ready.map(one => (
            <button
              type="button"
              key={one.id}
              aria-pressed={one.id === shown}
              disabled={changed && one.id !== shown}
              onClick={() => show(one.id)}
            >
              {one.name}
            </button>
          ))}
        </div>
      )}
      {error && <p role="alert">{error}</p>}
      {!connected && !error && <p role="status">Looking in Notion…</p>}
      {connected && !connected.connections.length && (
        <p>This team has no Notion yet.{!connected.may_connect && ' The owner of the team can connect it.'}</p>
      )}
      {connected?.connections
        .filter(one => !one.ready)
        .map(one => (
          <p key={one.id} role="alert">
            The site cannot read “{one.name}” any more.{' '}
            {connected.may_connect ? (
              <button type="button" className="link" onClick={connect}>
                Connect it again
              </button>
            ) : (
              'The owner of the team can connect it again.'
            )}
          </p>
        ))}
      {shown && (
        <Tree
          key={shown}
          base={base}
          path={`${base}/connections/${shown}/pages`}
          changed={setChanged}
          close={close}
          onExpired={onExpired}
          saved={here => {
            saved()
            if (!here) return
            if (ready.length === 1) close()
            else setChanged(false)
          }}
        />
      )}
      {connected?.may_connect && (
        <p className="notion-links">
          <button type="button" className="quiet" onClick={connect}>
            Connect another Notion…
          </button>
          {connected.connections
            .filter(one => one.kind !== 'server' && (one.id === shown || !one.ready))
            .map(one => (
              <ConfirmButton
                key={one.id}
                className="quiet"
                label={'Disconnect ' + one.name}
                ask="Disconnect? Its pages close for the team"
                run={() =>
                  void write(`${base}/connections/${one.id}`, {}, 'DELETE').then(
                    () => {
                      toast('Disconnected. Tasks and articles stay')
                      saved()
                      close()
                    },
                    failure => setError(errorText(failure, 'Not disconnected')),
                  )
                }
              >
                {connected.connections.length > 1 ? 'Disconnect ' + one.name : 'Disconnect'}
              </ConfirmButton>
            ))}
        </p>
      )}
    </Dialog>
  )
}

/** The key of an internal connection that the owner makes in their own Notion. */
export function ConnectNotion({
  base,
  done,
  close,
  onExpired,
}: {
  base: string
  done: (id: string) => void
  close: () => void
  onExpired: () => void
}) {
  const [key, setKey] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [way, setWay] = useState<'' | 'button' | 'key'>('')
  useEffect(() => {
    api<Connected>(base + '/connections').then(
      data => setWay(data.by_button ? 'button' : 'key'),
      () => setWay('key'),
    )
  }, [base])

  async function agree() {
    setBusy(true)
    setError('')
    try {
      location.assign((await write<{ url: string }>(base + '/connect')).url)
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) onExpired()
      else setError(errorText(failure, 'Not connected'))
      setBusy(false)
    }
  }

  async function connect() {
    setBusy(true)
    setError('')
    try {
      const made = await write<{ id: string; name: string; shared: boolean }>(base + '/connections', {
        key: key.trim(),
      })
      setKey('')
      toast(made.name + ' is connected. Choose what the team sees')
      done(made.id)
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) onExpired()
      else setError(errorText(failure, 'Not connected'))
      setBusy(false)
    }
  }

  return (
    <Dialog className="small-dialog notion-connect" label="Connect Notion" close={close}>
      <h2>Connect Notion</h2>
      {way === 'button' && (
        <>
          <p>
            Notion will ask which pages the site may read. Then you choose here what the team sees. Until then it sees
            nothing.
          </p>
          {error && <p role="alert">{error}</p>}
          <div className="actions">
            <button type="button" data-focus disabled={busy} onClick={() => void agree()}>
              {busy ? 'Opening Notion…' : 'Continue in Notion'}
            </button>
            <button type="button" onClick={close}>
              Cancel
            </button>
          </div>
          <p className="notion-links">
            <button
              type="button"
              className="quiet"
              onClick={() => {
                setError('')
                setWay('key')
              }}
            >
              Connect with a key instead
            </button>
          </p>
        </>
      )}
      {way === 'key' && (
        <>
          <p>You need to be an owner of the Notion workspace. It is free.</p>
          <ol>
            <li>
              Open{' '}
              <a href="https://app.notion.com/developers/connections" target="_blank" rel="noopener noreferrer">
                Notion connections ↗
              </a>{' '}
              and press <b>New connection</b>. Any name, authentication method <b>API token</b>.
            </li>
            <li>
              On the tab <b>Content access</b> press <b>Edit access</b> and select the pages that the site may read.
            </li>
            <li>
              On the tab <b>Configuration</b> copy the <b>API token</b> and paste it here.
            </li>
          </ol>
          <form
            onSubmit={event => {
              event.preventDefault()
              if (key.trim() && !busy) void connect()
            }}
          >
            <input
              type="password"
              aria-label="API token"
              placeholder="API token"
              value={key}
              maxLength={400}
              autoComplete="off"
              spellCheck={false}
              data-focus
              onChange={event => setKey(event.target.value)}
            />
            {error && <p role="alert">{error}</p>}
            <p>
              The site keeps it encrypted and never shows it again. The team sees nothing until you choose the pages.
            </p>
            <div className="actions">
              <button type="submit" disabled={!key.trim() || busy}>
                {busy ? 'Checking…' : 'Connect'}
              </button>
              <button type="button" onClick={close}>
                Cancel
              </button>
            </div>
          </form>
        </>
      )}
    </Dialog>
  )
}

/** Instead of the pages while there are none. */
export function NoNotion({
  base,
  role,
  connect,
  choose,
}: {
  base: string
  role: string
  connect: () => void
  choose: () => void
}) {
  const [connected, setConnected] = useState<Connected | null>(null)
  useEffect(() => {
    api<Connected>(base + '/connections').then(setConnected, () => {})
  }, [base])
  if (!connected) return null
  const has = connected.connections.some(one => one.ready)
  return (
    <div className="notion-none">
      <h2>{has ? 'No pages are open yet' : 'Your Notion can be here'}</h2>
      <p>
        {has
          ? 'Notion is connected. ' +
            (connected.may_choose
              ? 'Choose what the team sees.'
              : 'The owner or an admin of the team chooses what is seen here.')
          : 'Pages and tables of your Notion open on the site, tasks are taken from them, articles go to the library. ' +
            (role === 'owner' ? '' : 'The owner of the team can connect it.')}
      </p>
      {has && connected.may_choose && (
        <button type="button" onClick={choose}>
          Choose pages…
        </button>
      )}
      {!has && connected.may_connect && (
        <button type="button" onClick={connect}>
          Connect Notion…
        </button>
      )}
    </div>
  )
}

/** Choices that are being saved. A window opened again waits for them, so it never shows what is out of date. */
const underway = new Map<string, Promise<unknown>>()

const ROWS = 100 // seen at once in the window

function Tree({
  base,
  path,
  changed,
  saved,
  close,
  onExpired,
}: {
  base: string
  path: string
  changed: (value: boolean) => void
  saved: (here: boolean) => void
  close: () => void
  onExpired: () => void
}) {
  const [listed, setListed] = useState<Listed | null>(null)
  const [own, setOwn] = useState<ReadonlyMap<string, Choice>>(new Map())
  const [showNew, setShowNew] = useState(false)
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set())
  const [search, setSearch] = useState('')
  const [source, setSource] = useState<{ page_id: string; title: string } | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [edited, setEdited] = useState(false)
  const [rows, setRows] = useState(ROWS)
  const here = useRef(true)
  useEffect(() => {
    here.current = true
    return () => {
      here.current = false
    }
  }, [])

  const load = useCallback(async () => {
    try {
      await underway.get(path)
      const next = await api<Listed>(path)
      setListed(next)
      setShowNew(next.show_new)
      // A page at the top keeps its state whatever happens to "Show new pages".
      // Right after connecting, the pages that were given in Notion are ticked already. The team sees them after Save.
      // Not when some of them are out of sight: nobody opens what they have not seen.
      const first =
        next.revision === 1 &&
        !next.show_new &&
        !next.partial &&
        !next.pages.some(page => page.own) &&
        next.pages.length > 0 &&
        next.pages.filter(page => !page.parent).length <= ROWS
      setOwn(
        new Map(
          next.pages
            .filter(page => page.own || !page.parent)
            .map(page => [page.id, { shown: page.shown || first, read_only: page.read_only }]),
        ),
      )
      if (first) {
        setEdited(true)
        changed(true)
      }
      // What differs from the page above it must be seen at once.
      const above = new Set<string>(),
        known = new Map(next.pages.map(page => [page.id, page]))
      for (const page of next.pages)
        if (page.own) for (let up = page.parent; up && !above.has(up); up = known.get(up)?.parent ?? null) above.add(up)
      setOpen(above)
      setError('')
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) onExpired()
      else setError(errorText(failure, 'Notion did not give the list'))
    }
  }, [path, changed, onExpired])
  useEffect(() => {
    void load()
  }, [load])
  useEffect(() => {
    api<{ source: { page_id: string; title: string } | null }>(base + '/task-source').then(
      data => setSource(data.source),
      () => {},
    )
  }, [base])

  const pages = listed?.pages ?? []
  const states = useMemo(() => statesOf(pages, showNew, own), [pages, showNew, own])
  const inside = useMemo(() => {
    const found = new Map<string | null, typeof pages>()
    for (const page of pages) found.set(page.parent, [...(found.get(page.parent) ?? []), page])
    return found
  }, [pages])
  const opened = pages.map(page => states.get(page.id)!).filter(state => state.shown)
  const wanted = search.trim().toLowerCase()
  const known = useMemo(() => new Map(pages.map(page => [page.id, page])), [pages])
  const touch = () => {
    setEdited(true)
    changed(true)
  }
  const set = (id: string, change: Partial<Choice>) => {
    touch()
    setOwn(new Map(own).set(id, { ...states.get(id)!, ...change }))
  }
  const closesTasks = source && states.get(source.page_id)?.shown === false && known.get(source.page_id)?.shown

  async function save() {
    setBusy(true)
    try {
      const request = write(path, { revision: listed!.revision, show_new: showNew, pages: needed(pages, own) }, 'PUT')
      const end = request
        .then(
          () => {},
          () => {},
        )
        .then(() => {
          if (underway.get(path) === end) underway.delete(path)
        })
      underway.set(path, end)
      await request
      toast('Saved for the whole team')
      setEdited(false)
      saved(here.current)
      if (here.current) await load()
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) onExpired()
      else if (here.current) setError(errorText(failure, 'Not saved'))
      else toast('Pages of Notion are not saved. ' + errorText(failure, ''))
    }
    setBusy(false)
  }

  const row = (page: (typeof pages)[number], depth: number): React.ReactNode => {
    const state = states.get(page.id)!,
      within = inside.get(page.id) ?? [],
      unfolded = open.has(page.id) && !wanted
    return (
      <li key={page.id}>
        <div style={{ paddingLeft: depth * 20 }}>
          {within.length > 0 && !wanted ? (
            <button
              type="button"
              className="tree-fold"
              aria-expanded={unfolded}
              aria-label={(unfolded ? 'Fold ' : 'Unfold ') + page.title}
              onClick={() =>
                setOpen(now => {
                  const next = new Set(now)
                  if (!next.delete(page.id)) next.add(page.id)
                  return next
                })
              }
            >
              ›
            </button>
          ) : (
            <span className="tree-fold" />
          )}
          <label>
            <input
              type="checkbox"
              className="blacklodge-check"
              checked={state.shown}
              disabled={busy}
              onChange={event => set(page.id, { shown: event.target.checked })}
            />
            <span>
              {page.icon && <span aria-hidden="true">{page.icon} </span>}
              {page.title}
              {(page.table || page.gone || (wanted && page.parent)) && (
                <small>
                  {[
                    page.gone ? 'not in Notion any more' : page.table && 'table',
                    wanted && page.parent && 'in ' + known.get(page.parent)?.title,
                  ]
                    .filter(Boolean)
                    .join(' ')}
                </small>
              )}
            </span>
          </label>
          {state.shown && !page.gone && (
            <button
              type="button"
              className="tree-right"
              disabled={busy}
              data-less={state.read_only || undefined}
              aria-label={`${page.title}: ${state.read_only ? 'only for reading' : 'can be edited'}. Change`}
              onClick={() => set(page.id, { read_only: !state.read_only })}
            >
              {state.read_only ? 'Only read' : 'Can edit'}
            </button>
          )}
        </div>
        {unfolded && within.length > 0 && <ul>{within.map(item => row(item, depth + 1))}</ul>}
      </li>
    )
  }
  const top = wanted ? pages.filter(page => page.title.toLowerCase().includes(wanted)) : (inside.get(null) ?? [])

  return (
    <>
      {!listed && !error && <p role="status">Looking in Notion…</p>}
      {listed && pages.length > 8 && (
        <SearchField
          aria-label="Find a page"
          placeholder="Find a page"
          value={search}
          autoComplete="off"
          onChange={event => {
            setSearch(event.target.value)
            setRows(ROWS)
          }}
        />
      )}
      {listed &&
        (pages.length ? (
          <ul className="tree">
            {top.slice(0, rows).map(page => row(page, 0))}
            {top.length > rows && (
              <li>
                <button type="button" className="tree-more" onClick={() => setRows(rows + ROWS)}>
                  Show more · {top.length - rows} left
                </button>
              </li>
            )}
          </ul>
        ) : (
          <p>
            Notion has not given any page to the site yet. In Notion, open a page, press •••, then Connections, and add
            this connection. Then open this window again.
          </p>
        ))}
      {listed && pages.length > 0 && !top.length && <p>Nothing like that here.</p>}
      {pages.length > 8 && (
        <p className="tree-count" role="status">
          {opened.length
            ? `Open for the team: ${opened.length} of ${pages.length} · can be edited: ${opened.filter(state => !state.read_only).length}`
            : `${pages.length} in the list, none is open for the team`}
        </p>
      )}
      {listed?.partial && (
        <p>
          Notion has more here than fits: rows of tables count too.{' '}
          {showNew
            ? 'A page at the top that is not listed may open for the team later by itself. Untick “Show new pages” to open only what is chosen.'
            : 'What is not listed follows the page above it; at the top it stays closed. New pages cannot be shown by themselves here.'}
        </p>
      )}
      {closesTasks && (
        <p className="tree-warning" role="status">
          The team takes its tasks from “{source.title}”. The list of tasks closes with this page; tasks that were taken
          stay.
        </p>
      )}
      {error && <p role="alert">{error}</p>}
      {listed && (
        <footer>
          <label>
            <input
              type="checkbox"
              className="blacklodge-check"
              checked={showNew}
              disabled={busy || (listed.partial && !listed.show_new)}
              onChange={event => {
                touch()
                setShowNew(event.target.checked)
              }}
            />{' '}
            <span>Show new pages by themselves</span>
          </label>
          <div className="actions">
            <button type="button" disabled={busy || !edited} onClick={() => void save()}>
              {busy ? 'Saving…' : 'Save'}
            </button>
            <button type="button" onClick={close}>
              {edited && !busy ? 'Cancel' : 'Close'}
            </button>
          </div>
        </footer>
      )}
    </>
  )
}
