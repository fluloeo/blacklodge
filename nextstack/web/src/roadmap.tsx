import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { ApiError, api, apiKept, errorText, lastSeen, useArrival, write } from './api'
import { Assignees, hueOf, isEveryone, peopleOf, rim, savePeople, withPeople } from './assignees'
import { ConfirmButton, InlineText, MathText, persist, useAutosave } from './autosave'
import { Dialog } from './dialog'
import { dropDraft, keepDraft, readDraft } from './drafts.mjs'
import { useRefresh } from './home'
import type { Person } from './people'
import { companies, road } from './roadLine.mjs'
import { hrefFor, navigate } from './route'
import { type Attached, TaskExtras } from './taskExtras'
import { TaskMaterials } from './taskMaterials'
import { toast } from './toast'

type RoadmapItem = {
  id: number
  text: string
  done: boolean
  task_id: string
  meeting_id: number | null
  placed: boolean // placed: it stands in this stage by itself, not because of its meeting
  assignee_label: string | null
  assignee_user_id: string | null
  synced: boolean
  helpers: { id: string | null; name: string }[]
  state: string
} & Attached
type StageFields = { title: string; status: 'done' | 'now' | 'next'; period: string; note: string }
export type Stage = StageFields & {
  id: number
  revision: number
  meeting_id: number | null
  synced: boolean
  people: string[]
  state: string
  items: RoadmapItem[]
}

const statusNames = { done: 'Done', now: 'In progress', next: 'Ahead' }
/** Stages keep names. The menu of people works with ids. */
const known = (people: string[], team: Person[]) => {
  const [first, ...others] = people.map(name => ({ id: team.find(person => person.name === name)?.id ?? null, name }))
  return {
    assignee_user_id: first?.id ?? null,
    assignee_label: first?.name ?? null,
    helpers: others.map(item => ({ id: item.id ?? item.name, name: item.name })),
  }
}
/** Who went through a stage. What the whole team does belongs to the road itself, not to the ways beside it. */
function walkers(stage: Stage, team: Person[]) {
  const groups = [
    stage.people.map(name => ({ id: team.find(person => person.name === name)?.id ?? null, name })),
    ...stage.items.map(item =>
      peopleOf(item, team).map(person => ({
        ...person,
        id: person.id ?? team.find(member => member.name === person.name)?.id ?? null,
      })),
    ),
  ]
  return [
    ...new Set(
      groups
        .filter(group => !isEveryone(group, team))
        .flat()
        .map(person => person.name),
    ),
  ]
}
/** Who works together at a stage: on one point of several people, or on the whole stage. */
const together = (stage: Stage, team: Person[]) =>
  companies(
    [stage.people, ...stage.items.map(item => peopleOf(item, team).map(person => person.name))].filter(
      people => people.length > 1,
    ),
  )
const share = (items: RoadmapItem[]) =>
  items.length ? `${items.filter(item => item.done).length}/${items.length}` : ''

const hasMore = (item: Attached) =>
  item.papers.length + item.reports.length + item.links.length + item.descriptions.length > 0 || item.result !== null

/** A pinned stage or point keeps its state. Otherwise it follows the meeting and its tasks. */
function Pin({
  pinned,
  label,
  disabled,
  change,
}: {
  pinned: boolean
  label: string
  disabled: boolean
  change: (pinned: boolean) => void
}) {
  const hint = pinned ? 'Pinned. Press to follow the tasks again' : 'Pin: keep as it is, whatever happens to the tasks'
  return (
    <button
      type="button"
      className="pin"
      aria-pressed={pinned}
      aria-label={'Pin ' + label}
      title={hint}
      disabled={disabled}
      onClick={() => change(!pinned)}
    >
      <svg viewBox="0 0 16 16" width="15" height="15" aria-hidden="true">
        <path d="M5.5 2h5M6.3 2v4.2L4 9h8L9.7 6.2V2M8 9v5" />
      </svg>
    </button>
  )
}

export function RoadmapView({
  teamId,
  onExpired,
  task,
}: {
  teamId: string
  onExpired: () => void
  task: string | null
}) {
  const path = 'workspaces/' + teamId + '/roadmap'
  const [stages, setStages] = useState(() => lastSeen<Stage[]>(path) ?? null)
  const [team, setTeam] = useState(() => lastSeen<Person[]>('workspaces/' + teamId + '/task-assignees') ?? [])
  const [meeting, setMeeting] = useState(
    () =>
      lastSeen<{ id: number; status: string }[]>('workspaces/' + teamId + '/meetings')?.find(
        meeting => meeting.status === 'active',
      )?.id ?? null,
  )
  const arrival = useArrival(stages !== null)
  const [error, setError] = useState('')
  const attempt = useRef(0)
  const load = useCallback(async () => {
    const started = ++attempt.current
    try {
      const [next, people, meetings] = await Promise.all([
        apiKept<Stage[]>(path),
        apiKept<Person[]>('workspaces/' + teamId + '/task-assignees'),
        apiKept<{ id: number; status: string }[]>('workspaces/' + teamId + '/meetings'),
      ])
      if (started !== attempt.current) return
      setMeeting(meetings.find(meeting => meeting.status === 'active')?.id ?? null)
      setTeam(people)
      setStages(next)
      setError('')
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) onExpired()
      else if (started === attempt.current) setError(errorText(failure, 'Could not load the roadmap'))
    }
  }, [path, teamId, onExpired])
  useEffect(() => {
    void load()
    return () => {
      attempt.current++
    }
  }, [load])
  useRefresh(load)
  const count = (status: Stage['status']) => stages?.filter(stage => stage.status === status).length

  return (
    <section className={'workspace-panel view-roadmap' + arrival} aria-label="Roadmap">
      <div className="page-title">
        <h1 className="workspace-title tab-name">Roadmap</h1>
        {!!stages?.length && (
          <small>
            {count('done')} done · {count('now')} in progress · {count('next')} ahead
          </small>
        )}
      </div>
      <p className="lede">What we have already figured out, and where we are heading.</p>
      {error && (
        <p role="alert">
          {error}{' '}
          <button type="button" onClick={() => void load()}>
            Refresh
          </button>
        </p>
      )}
      {stages ? (
        <Roadmap
          stages={stages}
          team={team}
          meeting={meeting}
          task={task}
          path={path}
          onExpired={onExpired}
          refresh={load}
          show={change => {
            attempt.current++
            setStages(stages => stages && change(stages))
          }}
        />
      ) : (
        !error && <p role="status">Loading roadmap…</p>
      )}
    </section>
  )
}

function Roadmap({
  stages,
  team,
  meeting,
  task,
  path,
  refresh,
  show,
  onExpired,
}: {
  show: (change: (stages: Stage[]) => Stage[]) => void // what was pressed is seen before the server has answered
  meeting: number | null
  task: string | null // the next meeting, and the task that somebody came for
  stages: Stage[]
  team: Person[]
  path: string
  refresh: () => Promise<void>
  onExpired: () => void
}) {
  const host = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(0)
  const [selectedId, setSelectedId] = useState(
    () => stages.find(stage => stage.items.some(item => item.task_id === task))?.id ?? null,
  )
  const [opened, setOpened] = useState(task) // the point with its window of materials
  const teamPath = path.replace(/\/roadmap$/, '')
  const [editor, setEditor] = useState<{ stage?: Stage } | null>(null)
  const [busy, setBusy] = useState(false)
  const panelId = useId()
  useLayoutEffect(() => {
    const element = host.current
    if (!element) return
    setWidth(element.clientWidth)
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width))
    observer.observe(element)
    return () => observer.disconnect()
  }, [])

  const narrow = width < 520
  const margin = 100
  const columns = Math.max(1, Math.min(stages.length, Math.floor((width - 2 * margin) / 150) + 1))
  const step = columns > 1 ? (width - 2 * margin) / (columns - 1) : 0
  const rowHeight = narrow ? 84 : 134
  const points = stages.map((_, index) => {
    const row = narrow ? index : Math.floor(index / columns)
    const column = row % 2 ? columns - 1 - (index % columns) : index % columns
    return { x: narrow ? 30 : columns === 1 ? width / 2 : margin + column * step, y: 30 + row * rowHeight, row }
  })
  const height = points.length > 0 ? points[points.length - 1].y + (narrow ? 64 : 100) : 0
  const map = road(
    points,
    stages.map(stage => walkers(stage, team)),
    { narrow, rowHeight, tail: narrow ? 35 : 56, shared: stages.map(stage => together(stage, team)) },
  )
  const hue = (name: string) => hueOf(name, team)
  const [lit, setLit] = useState('')
  const selected = stages.find(stage => stage.id === selectedId)
  // "Today" sits right after the last stage that has already started.
  const here = stages.reduce((last, stage, index) => (stage.status === 'next' ? last : index), -1)
  const today = width > 0 && here >= 0 ? map.at(here) : null

  const showItem = (id: number, change: (item: RoadmapItem) => RoadmapItem) =>
    show(stages =>
      stages.map(stage =>
        stage.items.some(item => item.id === id)
          ? { ...stage, items: stage.items.map(item => (item.id === id ? change(item) : item)) }
          : stage,
      ),
    )

  async function change(operation: () => Promise<unknown>) {
    if (busy) return false
    setBusy(true)
    const undo = () => show(() => stages) // the lists may not come either
    try {
      if ((await operation()) === false) undo()
      return true
    } catch (failure) {
      undo()
      if (failure instanceof ApiError && failure.status === 401) onExpired()
      else toast(errorText(failure, 'Could not save Roadmap'))
      return false
    } finally {
      await refresh()
      setBusy(false)
    }
  }

  useEffect(() => {
    setLit('')
    if (selectedId === null) return
    const close = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !document.querySelector('dialog[open]')) setSelectedId(null)
    }
    addEventListener('keydown', close)
    return () => removeEventListener('keydown', close)
  }, [selectedId])

  return (
    <>
      <div className="roadmap-toolbar">
        <button type="button" disabled={busy} onClick={() => setEditor({})}>
          + Add stage
        </button>
      </div>
      {stages.length === 0 && (
        <p>The road is empty. Add the first stage: something you have already figured out, or where you are heading.</p>
      )}
      <div
        ref={host}
        className={narrow ? 'roadmap-map narrow' : 'roadmap-map'}
        style={{ height }}
        hidden={stages.length === 0}
      >
        {width > 0 && points.length > 0 && (
          <>
            <svg className="roadmap-path" width={width} height={height} aria-hidden="true">
              {map.segments.map((line, index) => (
                <path
                  key={index}
                  d={line}
                  data-status={index === here || index === stages.length - 1 ? 'next' : stages[index + 1].status}
                />
              ))}
              {map.ways.map(way => (
                <g
                  key={way.name}
                  className="way"
                  data-lit={lit === way.name || undefined}
                  data-faded={(lit !== '' && lit !== way.name) || undefined}
                  style={{ '--hue': hue(way.name) } as React.CSSProperties}
                >
                  {way.layers.map((line, level) => line && <path key={level} d={line} />)}
                </g>
              ))}
            </svg>
            <ol aria-label="Roadmap stages">
              {stages.map((stage, index) => (
                <li key={stage.id} style={{ left: map.nodes[index].x, top: map.nodes[index].y }}>
                  <button
                    className="roadmap-node"
                    type="button"
                    data-status={stage.status}
                    aria-expanded={selected?.id === stage.id}
                    aria-controls={selected?.id === stage.id ? panelId : undefined}
                    onClick={() => setSelectedId(selected?.id === stage.id ? null : stage.id)}
                  >
                    <span className="roadmap-dot" aria-hidden="true" />
                    <span className="roadmap-caption">
                      <strong>{stage.title}</strong>
                      {(stage.period || stage.items.length > 0) && (
                        <small>{[stage.period, share(stage.items)].filter(Boolean).join(' · ')}</small>
                      )}
                    </span>
                  </button>
                </li>
              ))}
            </ol>
            {today && (
              <i className="roadmap-today" style={{ left: today.x, top: today.y }}>
                today
              </i>
            )}
          </>
        )}
      </div>
      {selected && (
        <section
          className="roadmap-detail"
          id={panelId}
          key={selected.id}
          ref={bringIntoView}
          onPointerOver={event =>
            setLit((event.target as Element).closest<HTMLElement>('[data-person]')?.dataset.person ?? '')
          }
          onPointerLeave={() => setLit('')}
        >
          <div className="sectionHead">
            <h2>{selected.title}</h2>
            <div className="actions">
              <small className="chip" data-status={selected.status}>
                {statusNames[selected.status]}
              </small>
              <small>{[selected.period, share(selected.items)].filter(Boolean).join(' · ')}</small>
              {selected.meeting_id !== null && (
                <Pin
                  pinned={!selected.synced}
                  label="stage"
                  disabled={busy}
                  change={pinned => void change(() => write(path + '/stages/' + selected.id + '/pin', { pinned }))}
                />
              )}
              <Assignees
                work={known(selected.people, team)}
                team={team}
                hue={hue}
                disabled={busy}
                save={ids =>
                  void change(() => {
                    show(stages =>
                      stages.map(stage =>
                        stage.id === selected.id
                          ? { ...stage, people: ids.flatMap(id => team.find(person => person.id === id)?.name ?? []) }
                          : stage,
                      ),
                    )
                    return write(path + '/stages/' + selected.id + '/people', { assignee_ids: ids }, 'PUT')
                  })
                }
              />
              <button type="button" disabled={busy} onClick={() => setEditor({ stage: selected })}>
                Edit stage
              </button>
              {(['earlier', 'later'] as const).map((direction, index) => (
                <button
                  type="button"
                  key={direction}
                  aria-label={'Move ' + direction}
                  disabled={busy || stages[index === 0 ? 0 : stages.length - 1].id === selected.id}
                  onClick={() =>
                    void change(() =>
                      write(path + '/stages/' + selected.id + '/move', {
                        revision: selected.revision,
                        direction,
                      }),
                    )
                  }
                >
                  {index === 0 ? '←' : '→'}
                </button>
              ))}
              <ConfirmButton
                className=""
                label="Delete stage"
                ask="Delete with its points?"
                disabled={busy}
                run={() =>
                  void change(async () => {
                    await write(
                      path + '/stages/' + selected.id,
                      { revision: selected.revision, state: selected.state },
                      'DELETE',
                    )
                    setSelectedId(null)
                    toast('Stage removed.')
                  })
                }
              >
                Delete
              </ConfirmButton>
            </div>
          </div>
          {selected.meeting_id !== null && (
            <small className="roadmap-link">
              {selected.synced
                ? 'Follows the meeting: its tasks appear here and are ticked in both places.'
                : 'Pinned: the meeting and its tasks no longer change this stage.'}
            </small>
          )}
          {selected.note && (
            <p>
              <MathText text={selected.note} />
            </p>
          )}
          <ul className="task-list roadmap-points">
            {selected.items.map(item => (
              <li
                key={item.id}
                style={rim(peopleOf(item, team), team)}
                className={'task-row' + (item.done ? ' done' : '') + (peopleOf(item, team).length > 1 ? ' shared' : '')}
              >
                <div className="task-line">
                  <input
                    className="blacklodge-check"
                    type="checkbox"
                    checked={item.done}
                    disabled={busy}
                    aria-label={item.text}
                    onChange={() =>
                      void change(() => {
                        showItem(item.id, now => ({ ...now, done: !item.done }))
                        return write(path + '/items/' + item.id, { done: !item.done }, 'PATCH')
                      })
                    }
                  />
                  <div className="task-title">
                    <InlineText
                      value={item.text}
                      label="Point"
                      max={300}
                      place={[teamOf(path), 'point', item.id, 'text']}
                      save={async (text, leaving, previous) => {
                        try {
                          await persist(() => write(path + '/items/' + item.id, { text, previous }, 'PATCH', leaving))
                          if (!leaving) await refresh()
                        } catch (failure) {
                          if (failure instanceof ApiError && failure.status === 401) onExpired()
                          throw failure
                        }
                      }}
                    />
                  </div>
                  <Assignees
                    work={item}
                    team={team}
                    hue={hue}
                    disabled={busy}
                    save={(ids, base) => {
                      const save = (from: string[]) =>
                        void change(() => {
                          showItem(item.id, now => withPeople(now, ids, team))
                          return savePeople(teamPath, item.task_id, ids, from, save)
                        })
                      save(base)
                    }}
                  />
                  {selected.synced && !item.placed && (
                    <Pin
                      pinned={!item.synced}
                      label="point"
                      disabled={busy}
                      change={pinned => void change(() => write(path + '/items/' + item.id + '/pin', { pinned }))}
                    />
                  )}
                  <ConfirmButton
                    label="Delete point"
                    disabled={busy}
                    ask={item.meeting_id === null && hasMore(item) ? 'With its materials?' : 'Delete?'}
                    run={() => void change(() => write(path + '/items/' + item.id, { state: item.state }, 'DELETE'))}
                  />
                </div>
                <div className="task-tools">
                  <button
                    type="button"
                    aria-expanded={opened === item.task_id}
                    onClick={() => setOpened(opened === item.task_id ? null : item.task_id)}
                  >
                    Materials
                  </button>
                  {item.meeting_id === null
                    ? meeting !== null &&
                      !item.done && (
                        <button
                          type="button"
                          disabled={busy}
                          title="Bring it to the next meeting too"
                          onClick={() =>
                            void change(async () => {
                              await write(`${teamPath}/tasks/${item.task_id}/meeting`, { meeting_id: meeting }, 'PUT')
                              toast('It is among the tasks of the next meeting too.', {
                                label: 'Open',
                                run: () => navigate({ view: 'tasks' }),
                              })
                            })
                          }
                        >
                          To the meeting
                        </button>
                      )
                    : item.meeting_id === meeting &&
                      selected.meeting_id !== meeting && (
                        <a
                          href={hrefFor({ view: 'tasks' })}
                          title="Among the tasks of the next meeting"
                          onClick={event => {
                            event.preventDefault()
                            navigate({ view: 'tasks' })
                          }}
                        >
                          At the meeting
                        </a>
                      )}
                </div>
                {opened === item.task_id ? (
                  <TaskMaterials
                    path={teamPath}
                    taskId={item.task_id}
                    title={item.text}
                    known={item}
                    version={item.state}
                    changed={() => void refresh()}
                    close={() => setOpened(null)}
                    openPaper={paper => navigate({ view: 'library', paper })}
                    onExpired={onExpired}
                  />
                ) : (
                  <TaskExtras
                    path={teamPath}
                    id={item.task_id}
                    title={item.text}
                    task={item}
                    all={() => setOpened(item.task_id)}
                    changed={() => void refresh()}
                    onExpired={onExpired}
                  />
                )}
              </li>
            ))}
          </ul>
          <NewPoint
            stage={selected.title}
            add={text => change(() => write(path + '/stages/' + selected.id + '/items', { text }))}
          />
        </section>
      )}
      {!selected && stages.length > 0 && (
        <p className="lede">
          Pick a point on the line to see what is inside.
          {map.ways.length > 1 &&
            ' Coloured lines are people: they come together at shared tasks and part where everyone has their own.'}
        </p>
      )}
      {editor && (
        <StageEditor
          stage={editor.stage}
          path={path}
          onExpired={onExpired}
          added={setSelectedId}
          close={() => {
            setEditor(null)
            void refresh()
          }}
        />
      )}
    </>
  )
}

// With several rows the details can open below the screen.
function bringIntoView(panel: HTMLElement | null) {
  const box = panel?.getBoundingClientRect()
  if (panel && box && (box.bottom > innerHeight - 80 || box.top < 0)) {
    panel.scrollIntoView({
      behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth',
      block: 'nearest',
    })
  }
}

function NewPoint({ stage, add }: { stage: string; add: (text: string) => Promise<boolean> }) {
  const [text, setText] = useState('')
  return (
    <form
      className="task-entry"
      onSubmit={event => {
        event.preventDefault()
        const point = text.trim()
        if (point)
          void add(point).then(saved => {
            if (saved) setText(current => (current.trim() === point ? '' : current))
          })
      }}
    >
      <input
        aria-label={'New point for ' + stage}
        placeholder="Add a point"
        value={text}
        maxLength={300}
        autoComplete="off"
        enterKeyHint="done"
        onChange={event => setText(event.target.value)}
      />
    </form>
  )
}

const fieldsOf = (stage?: StageFields): StageFields => ({
  title: stage?.title ?? '',
  status: stage?.status ?? 'next',
  period: stage?.period ?? '',
  note: stage?.note ?? '',
})
const same = (a: StageFields, b: StageFields) => JSON.stringify(a) === JSON.stringify(b)

const teamOf = (path: string) => path.split('/')[1]
type StageDraft = { fields: StageFields; base: StageFields; sent?: StageFields }
const trimmed = ({ title, status, period, note }: StageFields): StageFields => ({
  title: title.trim(),
  status,
  period: period.trim(),
  note: note.trim(),
})

/** A stage being edited saves itself. A new one is created by the button. */
function StageEditor({
  stage,
  path,
  added,
  close,
  onExpired,
}: {
  stage?: Stage
  path: string
  added: (id: number) => void
  close: () => void
  onExpired: () => void
}) {
  const place = [teamOf(path), 'stage', stage?.id ?? 'new']
  const [lost] = useState(() => {
    const draft = stage ? readDraft<StageDraft>(place) : null
    return draft?.fields && !same(draft.fields, fieldsOf(stage)) ? draft : null
  })
  const known = !lost || same(lost.base, fieldsOf(stage)) || Boolean(lost.sent && same(lost.sent, fieldsOf(stage)))
  const [fields, setFields] = useState(() => lost?.fields ?? fieldsOf(stage))
  const [state, setState] = useState(lost ? 'The text that was not saved last time is back' : '')
  const [conflict, setConflict] = useState<Stage | null>(known ? null : stage!)
  const [requestId] = useState(() => crypto.randomUUID())
  const base = useRef({ fields: fieldsOf(stage), revision: stage?.revision ?? 0 })

  const saver = useAutosave<StageFields>(async (draft, leaving) => {
    const next = trimmed(draft)
    if (!stage || !next.title) return
    if (same(next, base.current.fields)) {
      setState('') // the old text again: there is nothing to save
      return dropDraft(place)
    }
    keepDraft(place, { fields: next, base: base.current.fields, sent: next })
    const send = () =>
      persist(() =>
        write<{ revision: number }>(
          path + '/stages/' + stage.id,
          { ...next, revision: base.current.revision },
          'PATCH',
          leaving,
        ),
      )
    try {
      let saved: { revision: number }
      try {
        saved = await send()
      } catch (failure) {
        if (!(failure instanceof ApiError) || failure.status !== 409) throw failure
        // Only a real change of these fields is a conflict. A new point also changes the revision.
        const fresh = (await api<Stage[]>(path)).find(item => item.id === stage.id)
        if (!fresh || !same(fieldsOf(fresh), base.current.fields)) {
          if (fresh) setConflict(fresh)
          throw failure
        }
        base.current.revision = fresh.revision
        saved = await send()
      }
      base.current = { fields: next, revision: saved.revision }
      const typed = readDraft<StageDraft>(place)
      if (!typed || same(trimmed(typed.fields), next)) {
        dropDraft(place)
        setState('Saved')
      } else keepDraft(place, { ...typed, base: next }) // more has been typed: that is not saved yet
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) onExpired()
      setState('Not saved: ' + errorText(failure))
      throw failure
    }
  })

  // biome-ignore lint/correctness/useExhaustiveDependencies: once, for the fields from last time
  useEffect(() => {
    if (lost && known) saver.later(lost.fields)
    else if (stage && !lost) dropDraft(place) // it reached the server, only the answer did not come
  }, [])

  function edit(change: Partial<StageFields>) {
    const next = { ...fields, ...change }
    setFields(next)
    if (!stage) return
    keepDraft(place, { ...readDraft<StageDraft>(place), fields: next, base: base.current.fields })
    setState('Editing…')
    if (!conflict) saver.later(next)
  }

  async function finish() {
    try {
      if (stage) await saver.flush()
      else if (fields.title.trim()) {
        added((await write<{ id: number }>(path + '/stages', { ...fields, request_id: requestId })).id)
        toast('Stage added.')
      } else return
      close()
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) onExpired()
      else setState('Not saved: ' + errorText(failure))
    }
  }

  function leave() {
    if (stage && !conflict) void finish()
    else if (!(conflict || fields.title || fields.note) || window.confirm('Close without saving?')) close()
  }

  return (
    <Dialog className="small-dialog roadmap-editor" label={stage ? 'Edit stage' : 'Add stage'} close={leave}>
      <h2>{stage ? 'Edit stage' : 'Add stage'}</h2>
      <form
        className="library-form"
        onSubmit={event => {
          event.preventDefault()
          void finish()
        }}
      >
        <label>
          Title{' '}
          <input
            value={fields.title}
            required
            maxLength={200}
            onChange={event => edit({ title: event.target.value })}
          />
        </label>
        <div className="segments" role="group" aria-label="Status">
          {(['done', 'now', 'next'] as const).map(status => (
            <button type="button" key={status} aria-pressed={fields.status === status} onClick={() => edit({ status })}>
              {statusNames[status]}
            </button>
          ))}
        </div>
        <label>
          Period{' '}
          <input
            value={fields.period}
            maxLength={60}
            placeholder="When, e.g. Dec 2026"
            onChange={event => edit({ period: event.target.value })}
          />
        </label>
        <label>
          Notes{' '}
          <textarea
            rows={4}
            value={fields.note}
            maxLength={3000}
            placeholder="What we learned, what is still open"
            onChange={event => edit({ note: event.target.value })}
          />
        </label>
        {conflict && (
          <div role="alert">
            <p>
              Someone else changed this stage: “{conflict.title}”{conflict.note && ', ' + conflict.note.slice(0, 200)}
            </p>
            <div className="actions">
              <button
                type="button"
                onClick={() => {
                  base.current = { fields: fieldsOf(conflict), revision: conflict.revision }
                  setConflict(null)
                  saver.later(fields)
                }}
              >
                Keep my text
              </button>
              <button
                type="button"
                onClick={() => {
                  base.current = { fields: fieldsOf(conflict), revision: conflict.revision }
                  setFields(fieldsOf(conflict))
                  dropDraft(place)
                  setState('')
                  setConflict(null)
                }}
              >
                Take the new text
              </button>
            </div>
          </div>
        )}
        <div className="actions">
          <button type="submit" disabled={!fields.title.trim() || Boolean(conflict)}>
            {stage ? 'Done' : 'Add stage'}
          </button>
          <small role="status">{state}</small>
        </div>
      </form>
    </Dialog>
  )
}
