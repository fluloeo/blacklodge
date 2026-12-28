import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, api, apiKept, errorText, forget, keep, lastSeen, write } from './api'
import { Choice } from './choice'
import { GlassDrop } from './glassTabs'
import { useRefresh } from './home'
import { AskName, Menu, type MenuItem } from './menu'
import { AddLine, pageActions } from './notionActions'
import {
  type Block,
  Blocks,
  type DataTable,
  draftKeys,
  dropDraft,
  findBlock,
  headingPlace,
  headingsOf,
  type LinkedTask,
  NotionContext,
  type NotionEditor,
  readDraft,
  unfold,
} from './notionBlocks'
import { Columns, tableNames } from './notionColumns'
import { type Document, originalOf, synced, tablesOf, withRows } from './notionCopy'
import { ConnectNotion, NoNotion, NotionPages } from './notionPages'
import { NotionParts } from './notionParts'
import { partsOf } from './notionShape.mjs'
import { Inside } from './notionTables'
import { addNotionPaper, duplicateToast, type PaperSummary } from './papers'
import type { Person } from './people'
import { navigate } from './route'
import { real } from './server'
import { fitting, useSlide } from './slide'
import { arrange, TabOrder, useTabs } from './tabOrder'
import { toast } from './toast'

type Page = { id: string; title: string; table: boolean; icon: string | null }
const editKey = 'blacklodge-nxedit'

/** How the visit to Notion has ended. It stands in the address once: a reload does not say it again. */
function fromNotion() {
  const query = new URLSearchParams(location.search),
    result = query.get('notion')
  if (result) {
    query.delete('notion')
    history.replaceState(history.state, '', location.pathname + (query.size ? '?' + query : '') + location.hash)
  }
  return result
}
/** What the site takes by itself from a table of Notion. */
function guessOf({ columns, rows }: DataTable) {
  const links = columns.filter(column => column.type === 'url')
  return {
    title: columns[0].name,
    url:
      links.length === 1
        ? links[0].name
        : links.length
          ? 'a column with links'
          : rows.some(row => row.paper)
            ? 'from the title'
            : 'none',
    authors: 'not taken',
    year: 'not taken',
    note: 'all columns with text',
  }
}
const endings: Record<string, string> = {
  cancelled: 'Notion was not connected: you have cancelled it there',
  expired: 'Too much time has passed. Connect Notion once more',
  full: 'A team can connect up to 5 Notion workspaces. Disconnect one first',
  failed: 'Notion was not connected. Try once more',
}

/** Text at the start of a line chooses the kind of the block, as in Notion. */
export function Notion({
  teamId,
  role,
  page,
  part,
  openTask,
  onExpired,
}: {
  teamId: string
  role: string
  page: string
  part: string
  openTask: (id: string) => void
  onExpired: () => void
}) {
  const team = 'workspaces/' + teamId
  const base = team + '/notion'
  const [pages, setPages] = useState(() => lastSeen<{ pages: Page[] }>(base)?.pages ?? null)
  const selected = page || pages?.[0]?.id || ''
  const path = base + '/pages/' + selected
  const [loaded, setLoaded] = useState<{ path: string; document: Document } | null>(null)
  // The page as it was seen the last time, with what has been changed here since, until Notion answers.
  const before = loaded?.path === path ? undefined : lastSeen<Document>(path)
  if (before) setLoaded({ path, document: before })
  const document = before ?? (loaded?.path === path ? loaded.document : null)
  const seen = useRef(loaded)
  useEffect(() => {
    seen.current = loaded
    if (loaded) keep(loaded.path, loaded.document)
  }, [loaded])
  const [error, setError] = useState('')
  const [gone, setGone] = useState<{ path: string; reason: string } | null>(null) // the page that is closed for the team or is not in Notion any more
  const missing = gone?.path === path
  const [wantsEditing, setEditing] = useState(() => {
    try {
      return localStorage.getItem(editKey) === '1'
    } catch {
      return false
    }
  })
  const editing = wantsEditing && !document?.read_only // some pages are open only for reading
  const [adding, setAdding] = useState(false)
  const [choosing, setChoosing] = useState<true | string | false>(false) // or the Notion whose pages are chosen first
  const [connecting, setConnecting] = useState(false)
  const returned = useRef(false)
  useEffect(() => {
    if (returned.current) return
    returned.current = true
    const result = fromNotion()
    if (!result) return
    if (/^[0-9a-f-]{36}$/.test(result)) {
      toast('Notion is connected. Choose what the team sees')
      setChoosing(result)
    } else toast(endings[result] ?? endings.failed)
  }, [])
  const [papers, setPapers] = useState<PaperSummary[] | null>(null)
  const [focused, focus] = useState('')
  const [openRows, setOpenRows] = useState<ReadonlySet<string>>(new Set())
  const [, tick] = useState(0)
  const attempt = useRef(0)

  const fail = useCallback(
    (failure: unknown, fallback?: string) => {
      if (failure instanceof ApiError && failure.status === 401) onExpired()
      else toast(errorText(failure, fallback))
    },
    [onExpired],
  )

  const [asking, setAsking] = useState(false)
  const [acting, setActing] = useState(false)
  const [ordering, setOrdering] = useState(false)
  const [picking, setPicking] = useState(false) // of several tables
  const [naming, setNaming] = useState('') // the table whose columns are explained
  const more = useRef<HTMLButtonElement>(null)
  const [closed, setClosed] = useState<{ link: string; reason: string } | null>(null)
  async function openLink(link: string) {
    try {
      const { id } = await api<{ id: string }>(base + '/find?' + new URLSearchParams({ link }))
      setClosed(null)
      askAgain(value => value + 1)
      navigate({ view: 'notion', page: id })
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) onExpired()
      else setClosed({ link, reason: errorText(failure) })
    }
  }

  const [asked, askAgain] = useState(0)
  const manages = role === 'owner' || role === 'admin'
  useEffect(() => {
    const controller = new AbortController()
    ;(asked
      ? api<{ pages: Page[] }>(base + '?fresh=true', { signal: controller.signal })
      : apiKept<{ pages: Page[] }>(base, { signal: controller.signal })
    )
      .then(data => setPages(data.pages))
      .catch(failure => {
        if (controller.signal.aborted) return
        if (failure instanceof ApiError && failure.status === 401) onExpired()
        else setError(errorText(failure))
      })
    return () => controller.abort()
  }, [base, onExpired, asked])

  const load = useCallback(
    async (fresh = false) => {
      if (!selected) return
      const started = ++attempt.current
      try {
        const data = await (fresh ? api<Document>(path + '?fresh=true') : apiKept<Document>(path))
        const next = await withRows(path, seen.current?.path === path ? seen.current.document : null, data, fresh)
        if (started !== attempt.current) return
        setLoaded({ path, document: next })
        setGone(null)
        setError('')
      } catch (failure) {
        if (started !== attempt.current) return
        if (failure instanceof ApiError && failure.status === 401) onExpired()
        else {
          const away = failure instanceof ApiError && [403, 404].includes(failure.status) // Notion or the team closed the page
          if (away) {
            forget(path)
            setLoaded(null)
            setGone({ path, reason: errorText(failure) })
          }
          setError(away ? '' : errorText(failure))
        }
      }
    },
    [path, selected, onExpired],
  )
  useEffect(() => {
    void load()
    return () => {
      attempt.current++
    }
  }, [load])
  useRefresh(load)
  const reload = useRef(load) // the choice of pages may be saved after another page was opened
  reload.current = load
  const updating = document?.updating,
    wait = document?.retry_after ?? 3
  useEffect(() => {
    if (!updating) return
    // A newer version is being read from Notion. Typing must not be interrupted by it.
    const timer = window.setTimeout(() => {
      if (!window.document.activeElement?.closest('.notion-content')) void load()
    }, wait * 1000)
    return () => window.clearTimeout(timer)
  }, [updating, wait, loaded, load])
  useEffect(() => {
    const timer = window.setInterval(() => tick(value => value + 1), 30000)
    return () => window.clearInterval(timer)
  }, [])

  const hasPapers = Boolean(document && findBlock(document.blocks, item => Boolean('paper' in item && item.paper)))
  const loadPapers = useCallback(
    () =>
      api<{ papers: PaperSummary[] }>(team + '/library')
        .then(data => setPapers(data.papers))
        .catch(() => {}),
    [team],
  )
  useEffect(() => {
    if (hasPapers) void loadPapers()
  }, [hasPapers, loadPapers])

  function change(edit: (blocks: Block[]) => void) {
    attempt.current++ // an answer that is on its way does not have this change
    setLoaded(current => {
      if (!current || current.path !== path) return current
      const blocks = structuredClone(current.document.blocks)
      edit(blocks)
      return { path, document: { ...current.document, blocks } }
    })
  }

  function toggleEditing() {
    setEditing(!editing)
    try {
      localStorage.setItem(editKey, editing ? '0' : '1')
    } catch {
      /* storage unavailable */
    }
  }

  const toggleRow = (id: string, open: boolean) =>
    setOpenRows(rows => {
      const next = new Set(rows)
      if (open) next.add(id)
      else next.delete(id)
      return next
    })

  // Tasks and their descriptions on this page.
  const [described, setDescribed] = useState<{ path: string; lines: string[]; links: LinkedTask[] } | null>(null)
  const loadLinks = useCallback(
    () =>
      api<{ lines: string[]; links: LinkedTask[] }>(path + '/tasks').then(
        data => setDescribed({ path, ...data }),
        () => {},
      ),
    [path],
  )
  const readAt = document?.synced_at
  useEffect(() => {
    if (readAt !== undefined) void loadLinks()
  }, [readAt, loadLinks])
  const known = described?.path === path ? described : null
  const linked = new Map<string, LinkedTask[]>()
  for (const link of known?.links ?? []) linked.set(link.block_id, [...(linked.get(link.block_id) ?? []), link])
  const [offer, setOffer] = useState<{ anchor: HTMLElement; items: MenuItem[] } | null>(null)

  /** The tasks of the next meeting to choose from, and a new one for each person. */
  async function offerTasks(block: Pick<Block, 'id' | 'text'>, anchor: HTMLElement) {
    const has = new Set(linked.get(block.id)?.map(task => task.id))
    const join = (task: string, on: boolean) =>
      write(`${team}/tasks/${task}/descriptions/${block.id}`, on ? { page_id: selected } : {}, on ? 'PUT' : 'DELETE')
    const run = (work: () => Promise<unknown>) =>
      void work()
        .catch(failure => fail(failure, 'Could not link the task'))
        .then(loadLinks)
    try {
      const [tasks, meetings, people] = await Promise.all([
        api<{ id: string; title: string; done: boolean; meeting_id: number | null }[]>(team + '/tasks'),
        api<{ id: number; status: string }[]>(team + '/meetings'),
        api<Person[]>(team + '/task-assignees'),
      ])
      const next = meetings.find(meeting => meeting.status === 'active')
      if (!next) return toast('Set the next meeting first: tasks belong to a meeting')
      const own = tasks.filter(task => task.meeting_id === next.id && (!task.done || has.has(task.id)))
      const taken = own.some(task => has.has(task.id))
      setOffer({
        anchor,
        items: [
          ...people.map(person => ({
            label: (taken ? 'Also for ' : 'New task for ') + person.name,
            run: () =>
              run(async () => {
                const { id } = await write<{ id: string }>(`${team}/notion/lines/${block.id}/task`, {
                  page_id: selected,
                  person: person.id,
                })
                toast('The task is with ' + person.name, { label: 'Open', run: () => openTask(id) })
              }),
          })),
          ...(own.length
            ? [
                null,
                ...own.map(task => ({
                  label: task.title.length > 74 ? task.title.slice(0, 72).trimEnd() + '…' : task.title,
                  checked: has.has(task.id),
                  run: () => run(() => join(task.id, !has.has(task.id))),
                })),
              ]
            : []),
        ],
      })
    } catch (failure) {
      fail(failure)
    }
  }

  const editor: NotionEditor = {
    path,
    headings: document ? headingsOf(document.blocks) : [],
    editing,
    focused,
    focus,
    change,
    papers,
    openRows,
    toggleRow,
    fail,
    lines: new Set(known?.lines),
    linked,
    target: part,
    openTask,
    offerTasks: (block, anchor) => void offerTasks(block, anchor),
    ...pageActions({ path, change, focus, toggleRow, fail }),
    needPapers: () => {
      if (!papers) void loadPapers()
    },
    addPaper: async row => {
      try {
        await addNotionPaper(team + '/library', row)
        toast('Added to the library')
      } catch (failure) {
        if (failure instanceof ApiError && failure.status === 401) onExpired()
        else duplicateToast(failure)
      }
      await loadPapers()
    },
  }
  const drafts = document ? draftKeys(path) : []
  const lost = document ? drafts.filter(id => !findBlock(document.blocks, item => item.id === id.split('|')[0])) : []

  const root = pages?.find(item => item.id === selected)
  const table = root?.table
  const inNotion = originalOf(selected)
  // Many tables on one page are read one at a time.
  const parts = document && !table ? arrange(partsOf(document.blocks, editing), document.order) : []
  const shown =
    parts.find(item => item.id === part) ??
    parts.find(item => findBlock(item.blocks, found => found.id === part)) ??
    parts[0]
  const tables = tablesOf(shown?.blocks ?? document?.blocks ?? []).filter(item => item.columns.length > 1),
    named = tables.find(item => item.id === naming)
  /** What is open stays open, though another tab is the first one now. */
  async function reorder(items: string[], inside: boolean) {
    navigate({ view: 'notion', page: selected, part: inside ? shown?.id : part }, { replace: true })
    const before = { pages, order: document?.order }
    const showPages = (pages: Page[]) => {
      setPages(pages)
      keep(base, { pages })
    }
    const showParts = (order?: string[]) =>
      setLoaded(now => (now?.path === path ? { path, document: { ...now.document, order } } : now))
    if (inside) showParts(items)
    else if (pages) showPages(arrange(pages, items))
    try {
      await write(base + '/order', inside ? { page: selected, items } : { items }, 'PUT')
    } catch (failure) {
      if (inside) showParts(before.order)
      else if (before.pages) showPages(before.pages)
      fail(failure, 'Could not save the order')
    }
  }
  const {
    row: pagesRow,
    order: pageOrder,
    tab,
    wasDragged,
  } = useTabs<HTMLElement>(pages?.map(item => item.id) ?? [], items => void reorder(items, false))
  const { seen: tabs, rest } = fitting(arrange(pages ?? [], pageOrder), item => item.id === selected)
  const openPage = (id: string) => {
    if (selected === id) return
    setAdding(false)
    setError('')
    navigate({ view: 'notion', page: id })
  }
  const slide = useSlide<HTMLElement>(
    pagesRow,
    tabs.map(item => item.title),
    index => openPage(tabs[index].id),
    rest.map(item => ({ label: item.title, run: () => openPage(item.id) })),
  )
  // A task leads to one line of the page: unfold what hides it, bring it to the middle and light it up for a moment.
  const arrived = useRef('')
  useEffect(() => {
    if (!document) return
    if (!/^[0-9a-f-]{36}$/.test(part) || parts.some(item => item.id === part)) {
      arrived.current = ''
      return
    }
    if (arrived.current === path + part) return
    const line =
      window.document.querySelector<HTMLElement>(`.notion-blocks [data-block="${part}"]`) ?? headingPlace(part)
    if (!line) {
      if (!document.updating && !findBlock(document.blocks, item => item.id === part)) {
        arrived.current = path + part
        toast('This text is no longer on the page')
      }
      return
    }
    arrived.current = path + part
    unfold(line)
    line.scrollIntoView({ block: 'center' })
    line.classList.add('found')
    window.setTimeout(() => line.classList.remove('found'), 3000)
  })
  const unsaved = new Set(drafts.map(id => id.split('|')[0]))

  return (
    <section className="workspace-panel notion">
      <div className="page-title">
        <h1 className="workspace-title tab-name">Notion</h1>
      </div>
      <div className="library-tools">
        {pages && pages.length > 1 && (
          <nav className="notion-pages slide" ref={pagesRow} aria-label="Notion pages" {...slide.row}>
            {tabs.map((item, index) => (
              <button
                key={item.id}
                {...tab(item.id)}
                aria-pressed={selected === item.id}
                {...slide.tab(index)}
                onClick={event => {
                  if (!wasDragged(event) && !slide.answered(event)) openPage(item.id)
                }}
              >
                <span>
                  {item.icon && <span aria-hidden="true">{item.icon} </span>}
                  {item.title}
                </span>
              </button>
            ))}
            {slide.more}
            <GlassDrop />
            {slide.name}
          </nav>
        )}
        <span className="space" />
        {(document?.stale || document?.read_only) && (
          <small role="status" className="notion-synced" data-stale={document.stale || undefined}>
            {[document.stale && synced(document), document.read_only && 'Only for reading'].filter(Boolean).join(' · ')}
          </small>
        )}
        {/* Everything that can be done waits behind one sign. What is going on now (Done, Cancel) stays in sight. */}
        {adding && !missing && (
          <button type="button" onClick={() => setAdding(false)}>
            Cancel
          </button>
        )}
        {editing && !missing && (
          <button type="button" className="notion-edit" aria-pressed="true" onClick={toggleEditing}>
            Done
          </button>
        )}
        {pages && pages.length > 0 && (
          <button
            type="button"
            className="notion-more"
            ref={more}
            title="Edit, refresh and settings"
            aria-label="Notion: actions"
            aria-haspopup="menu"
            aria-expanded={acting}
            onClick={() => setActing(!acting)}
          >
            ⋯
          </button>
        )}
        {acting && (
          <Menu
            anchor={more.current!}
            label="Notion"
            close={() => setActing(false)}
            items={[
              ...(selected && !missing && !editing && !document?.read_only
                ? [
                    {
                      label: 'Edit',
                      run: () => {
                        if (document) toggleEditing()
                      },
                    },
                  ]
                : []),
              ...(selected && !missing && !table && !adding && !document?.read_only
                ? [
                    {
                      label: 'New table…',
                      run: () => {
                        if (document) setAdding(true)
                      },
                    },
                  ]
                : []),
              { label: 'Open by link…', run: () => setAsking(true) },
              ...(manages ? [{ label: 'Pages…', run: () => setChoosing(true) }] : []),
              ...(selected
                ? [
                    {
                      label: 'Refresh' + (document?.synced_at ? ' · ' + synced(document).split(' · ').pop() : ''),
                      run: () => {
                        askAgain(value => value + 1)
                        void load(true)
                      },
                    },
                    ...(tables.length
                      ? [
                          {
                            label: 'Columns…',
                            run: () => {
                              if (tables.length > 1) setPicking(true)
                              else setNaming(tables[0].id)
                            },
                          },
                        ]
                      : []),
                    ...((pages?.length ?? 0) > 1 || parts.length > 1
                      ? [{ label: 'Order of tabs…', run: () => setOrdering(true) }]
                      : []),
                    ...(missing || !real
                      ? []
                      : [
                          {
                            label: 'Open in Notion ↗',
                            run: () => {
                              window.open(inNotion, '_blank', 'noopener')
                            },
                          },
                        ]),
                  ]
                : []),
            ]}
          />
        )}
      </div>
      {ordering && (
        <TabOrder
          close={() => setOrdering(false)}
          rows={[
            { name: 'Pages', tabs: pages ?? [], reorder: items => void reorder(items, false) },
            {
              name: root?.title ?? document?.title ?? 'This page',
              tabs: parts,
              reorder: items => void reorder(items, true),
            },
          ]}
        />
      )}
      {picking && (
        <Menu
          anchor={more.current!}
          label="Tables"
          close={() => setPicking(false)}
          items={tableNames(tables).map((label, index) => ({ label, run: () => setNaming(tables[index].id) }))}
        />
      )}
      {named && (
        <Columns
          key={named.id}
          id={path + named.id}
          columns={named.columns}
          known={named.setup}
          guess={guessOf(named)}
          source="Notion"
          close={() => setNaming('')}
          save={setup => write(`${base}/tables/${named.id}/columns`, { page: selected, ...setup }, 'PUT')}
          reload={() => reload.current()}
        />
      )}
      {connecting && (
        <ConnectNotion
          base={base}
          onExpired={onExpired}
          close={() => setConnecting(false)}
          done={id => {
            setConnecting(false)
            setChoosing(id)
            askAgain(value => value + 1)
          }}
        />
      )}
      {choosing && (
        <NotionPages
          base={base}
          first={choosing === true ? undefined : choosing}
          connect={() => {
            setChoosing(false)
            setConnecting(true)
          }}
          onExpired={onExpired}
          close={() => setChoosing(false)}
          saved={() => {
            askAgain(value => value + 1)
            void reload.current()
          }}
        />
      )}
      {asking && (
        <AskName
          title="Open by link"
          label="Link to a Notion page or table"
          action="Open"
          max={2000}
          close={() => setAsking(false)}
          save={link => void openLink(link)}
        />
      )}
      {closed && (
        <div className="notion-closed" role="alert">
          <p>{closed.reason}</p>
          <div className="actions">
            <button type="button" onClick={() => void openLink(closed.link)}>
              Check again
            </button>
            {/^https:\/\/([\w-]+\.)*notion\.(so|com|site)\//.test(closed.link) && (
              <a href={closed.link} target="_blank" rel="noopener noreferrer">
                Open in Notion ↗
              </a>
            )}
            <button type="button" className="quiet" onClick={() => setClosed(null)}>
              Close
            </button>
          </div>
        </div>
      )}
      {error && <p role="alert">{error}</p>}
      {missing && <p role="alert">{gone.reason}</p>}
      {missing && page && Boolean(pages?.length) && !pages!.some(item => item.id === page) && (
        <p>
          <button type="button" onClick={() => navigate({ view: 'notion' })}>
            Open the pages of the team
          </button>
        </p>
      )}
      {!error && !missing && (!pages || (selected && !document)) && <p role="status">Loading Notion…</p>}
      {pages?.length === 0 && (!page || missing) && (
        <NoNotion
          key={asked}
          base={base}
          role={role}
          connect={() => setConnecting(true)}
          choose={() => setChoosing(true)}
        />
      )}
      {adding && (
        <NewTable
          key={selected}
          path={path + '/tables'}
          onExpired={onExpired}
          created={() => {
            toast('Table created in Notion')
            setAdding(false)
            void load(true)
          }}
        />
      )}
      {!editing && drafts.length > lost.length && (
        <p>
          There are edits that Notion has not confirmed.{' '}
          <button type="button" onClick={toggleEditing}>
            Show them
          </button>
        </p>
      )}
      {lost.map(id => (
        <details key={id} className="notion-draft">
          <summary>Not saved: the place of this text is gone from the page</summary>
          <textarea readOnly rows={4} value={readDraft(path, id)?.text ?? ''} aria-label="Unsaved text" />
          <button
            type="button"
            onClick={() => {
              dropDraft(path, id)
              tick(value => value + 1)
            }}
          >
            Discard
          </button>
        </details>
      ))}
      {document && (
        <article
          className={
            'notion-content' + (editing ? ' editing' : '') + (table || shown?.blocks.length === 1 ? ' single' : '')
          }
          key={selected}
        >
          {pages && !root && (
            <button
              type="button"
              className="link notion-back"
              onClick={() => {
                if (history.state?.inside) history.back()
                else navigate({ view: 'notion' })
              }}
            >
              ← Back
            </button>
          )}
          {/* The tab above already names the page. A page opened by a link has no tab, so it keeps its title. */}
          <h2 className={root && pages!.length > 1 ? 'tab-name' : undefined}>
            {document.icon && <span aria-hidden="true">{document.icon} </span>}
            {document.title}
          </h2>
          {document.partial && (
            <p>
              This is only a part of the page.{' '}
              <a href={inNotion} target="_blank" rel="noopener noreferrer">
                Open it in Notion ↗
              </a>{' '}
              to see the rest.
            </p>
          )}
          <NotionContext value={editor}>
            {parts.length > 0 && (
              <NotionParts
                parts={parts}
                shown={shown?.id}
                unsaved={id =>
                  unsaved.size > 0 &&
                  Boolean(findBlock(parts.find(item => item.id === id)!.blocks, found => unsaved.has(found.id)))
                }
                reorder={items => void reorder(items, true)}
                open={id => navigate({ view: 'notion', page: selected, part: id }, { replace: true })}
              />
            )}
            <div className="notion-blocks" key={shown?.id}>
              {shown?.page ? (
                <>
                  <Blocks blocks={shown.blocks.slice(0, -1)} />
                  <Inside row={shown.id} page />
                </>
              ) : document.blocks.length ? (
                <Blocks blocks={shown?.blocks ?? document.blocks} />
              ) : (
                <p>{root ? 'Empty page.' : 'There is no text on this page yet.'}</p>
              )}
            </div>
          </NotionContext>
          {offer && <Menu anchor={offer.anchor} label="Tasks" close={() => setOffer(null)} items={offer.items} />}
          {editing && !table && (!shown || shown.id === 'text') && (
            <AddLine add={editor.addBlock} title={document.title} />
          )}
        </article>
      )}
    </section>
  )
}

function NewTable({ path, created, onExpired }: { path: string; created: () => void; onExpired: () => void }) {
  const [kind, setKind] = useState<'simple' | 'database'>('simple')
  const [rows, setRows] = useState('3')
  const [columns, setColumns] = useState('3')
  const [header, setHeader] = useState(true)
  const [title, setTitle] = useState('')
  const [names, setNames] = useState('')
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [unknown, setUnknown] = useState(false)

  async function create() {
    if (saving || unknown) return
    setSaving(true)
    setError('')
    try {
      await write(
        path,
        kind === 'simple'
          ? { kind, rows: Number(rows), columns: Number(columns), header }
          : {
              kind,
              title: title.trim(),
              columns: names
                .split(',')
                .map(name => name.trim())
                .filter(Boolean),
            },
      )
      created()
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) onExpired()
      else {
        const uncertain = !(failure instanceof ApiError) || failure.status >= 500
        setUnknown(uncertain)
        setError(
          uncertain ? 'Notion did not confirm the result. Refresh the page before submitting again.' : failure.message,
        )
      }
    } finally {
      setSaving(false)
    }
  }

  return (
    <form
      className="library-form notion-form"
      onSubmit={event => {
        event.preventDefault()
        void create()
      }}
    >
      <div className="field">
        Table type{' '}
        <Choice
          label="Table type"
          value={kind}
          change={setKind}
          options={[
            { value: 'simple', label: 'Simple table' },
            { value: 'database', label: 'Database' },
          ]}
        />
      </div>
      {kind === 'simple' ? (
        <>
          <label>
            Rows{' '}
            <input
              type="number"
              min="1"
              max="20"
              required
              value={rows}
              onChange={event => setRows(event.target.value)}
            />
          </label>
          <label>
            Columns{' '}
            <input
              type="number"
              min="1"
              max="10"
              required
              value={columns}
              onChange={event => setColumns(event.target.value)}
            />
          </label>
          <label className="notion-header-check">
            <input
              className="blacklodge-check"
              type="checkbox"
              checked={header}
              onChange={event => setHeader(event.target.checked)}
            />{' '}
            First row is a header
          </label>
        </>
      ) : (
        <>
          <label>
            Name <input value={title} required maxLength={120} onChange={event => setTitle(event.target.value)} />
          </label>
          <label>
            Extra text columns{' '}
            <input value={names} placeholder="Method, Result" onChange={event => setNames(event.target.value)} />
          </label>
        </>
      )}
      {error && <p role="alert">{error}</p>}
      <button type="submit" disabled={saving || unknown}>
        {saving ? 'Creating…' : 'Create table'}
      </button>
    </form>
  )
}
