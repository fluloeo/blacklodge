import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, apiKept, errorText, keep, lastSeen, useArrival, write } from './api'
import { Assignees, hueOf, isEveryone, peopleOf, rim, savePeople, withPeople } from './assignees'
import { ConfirmButton, InlineText, persist } from './autosave'
import { CheckpointCalendar, MeetingWidget } from './countdown'
import { Dialog } from './dialog'
import { type Person, PersonMenu } from './people'
import type { Stage } from './roadmap'
import { navigate } from './route'
import { type Attached, TaskExtras } from './taskExtras'
import { TaskMaterials } from './taskMaterials'
import { type SourceLine, TaskSource } from './taskSource'
import { toast } from './toast'

type Task = {
  id: string
  title: string
  done: boolean
  revision: number
  meeting_id: number | null
  assignee_label: string | null
  assignee_user_id: string | null
  helpers: { id: string | null; name: string }[]
  created_at: number | null
  state: string
  stays: boolean // what is deleted with it, and whether it remains on Roadmap without its meeting
} & Attached
type Meeting = {
  id: number
  scheduled_at: number
  original_at: number
  status: 'active' | 'done' | 'replaced'
  reschedules: { id: number; from_at: number; to_at: number; created_at: number }[]
}
type Data = { tasks: Task[]; meetings: Meeting[]; roadmap: Stage[]; people: Person[] }

const shortTime = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  hour: '2-digit',
  minute: '2-digit',
})
const timeOf = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit' })
const dayOf = (date: number) =>
  new Date(date).toLocaleDateString('en-GB', {
    day: 'numeric',
    month: 'short',
    year: Math.abs(Date.now() - date) < 300 * 86400000 ? undefined : '2-digit',
  }) // the year only where the day alone could mislead
const shortJournal = 5 // the latest meetings, the others come on request

/** Someone is typing: new data from the server must wait. */
export function isTyping() {
  const element = document.activeElement
  return (
    element instanceof HTMLTextAreaElement ||
    (element instanceof HTMLInputElement && element.type !== 'checkbox') ||
    (element instanceof HTMLElement && element.isContentEditable)
  )
}

/** Call refresh every 30 seconds while the page is visible and nobody types, when the page is shown again and when the connection is back. */
export function useRefresh(refresh: () => void) {
  useEffect(() => {
    const run = () => {
      if (!document.hidden && !isTyping()) refresh()
    }
    const timer = window.setInterval(run, 30000)
    document.addEventListener('visibilitychange', run)
    addEventListener('online', run)
    return () => {
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', run)
      removeEventListener('online', run)
    }
  }, [refresh])
}

const byAge = (tasks: Task[]) => [...tasks].sort((a, b) => (a.created_at ?? 0) - (b.created_at ?? 0))
const linkedTasks = (data: Data | null) =>
  new Set(data?.roadmap.flatMap(stage => stage.items.map(item => item.task_id)))

/** The page of the next meeting. With history: what was before it, a panel of the team's page for the owner and admins. */
export function Home({
  teamId,
  onExpired,
  selectedTask,
  selectTask,
  onRoadmap,
  history = false,
}: {
  history?: boolean
  onRoadmap: (id: string) => void // the task is not at any meeting
  teamId: string
  onExpired: () => void
  selectedTask: string | null
  selectTask: (id: string | null) => void
}) {
  const path = 'workspaces/' + teamId
  const [data, setData] = useState<Data | null>(() => {
    const [tasks, meetings, roadmap, people] = [
      lastSeen<Task[]>(path + '/tasks'),
      lastSeen<Meeting[]>(path + '/meetings'),
      lastSeen<Stage[]>(path + '/roadmap'),
      lastSeen<Person[]>(path + '/task-assignees'),
    ]
    return tasks && meetings && roadmap && people ? { tasks: byAge(tasks), meetings, roadmap, people } : null
  })
  const [first, setFirst] = useState<Meeting[] | null>(null) // the clock does not wait for the tasks
  const arrival = useArrival(data !== null)
  const [error, setError] = useState('')
  const [pending, setPending] = useState<ReadonlySet<string>>(new Set())
  const [calendar, setCalendar] = useState(false)
  const [wholeJournal, setWholeJournal] = useState(false)
  const [openIn, setOpenIn] = useState('') // a shared task has several rows, its materials open in one of them
  const [takingFor, setTakingFor] = useState<Person | null>(null)
  const latest = useRef(data)
  latest.current = data
  const writes = useRef(0)

  const load = useCallback(async () => {
    const started = ++writes.current
    try {
      const [tasks, meetings, roadmap, people] = await Promise.all([
        apiKept<Task[]>(path + '/tasks'),
        apiKept<Meeting[]>(path + '/meetings').then(meetings => {
          setFirst(meetings)
          return meetings
        }),
        apiKept<Stage[]>(path + '/roadmap'),
        apiKept<Person[]>(path + '/task-assignees'),
      ])
      if (started !== writes.current) return // something was saved or reloaded meanwhile
      const next = { tasks: byAge(tasks), meetings, roadmap, people }
      latest.current = next
      setData(next)
      setError('')
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) onExpired()
      else if (started === writes.current) setError(errorText(failure, 'Could not load workspace'))
    }
  }, [path, onExpired])
  useEffect(() => {
    void load()
    return () => {
      writes.current++
    }
  }, [load])
  useRefresh(load)

  const elsewhere = selectedTask !== null && data?.tasks.find(task => task.id === selectedTask)?.meeting_id === null
  useEffect(() => {
    if (elsewhere && selectedTask) onRoadmap(selectedTask)
  }, [elsewhere, selectedTask, onRoadmap])

  /** Only the row or window named by key is blocked while it is being saved. When the operation fails or answers false,
      the task named by key looks again as it did: the lists may not come either. */
  async function run(key: string, operation: () => Promise<unknown>) {
    if (pending.has(key)) return false
    setPending(keys => new Set(keys).add(key))
    writes.current++
    const before = latest.current?.tasks.find(task => task.id === key)
    const undo = () => {
      if (before)
        show(tasks =>
          tasks.map(task =>
            task.id === key
              ? {
                  ...task,
                  done: before.done,
                  helpers: before.helpers,
                  assignee_user_id: before.assignee_user_id,
                  assignee_label: before.assignee_label,
                }
              : task,
          ),
        )
    }
    try {
      if ((await operation()) === false) undo()
      return true
    } catch (failure) {
      undo()
      if (failure instanceof ApiError && failure.status === 401) onExpired()
      else toast(errorText(failure, 'Could not save'))
      return false
    } finally {
      setPending(keys => {
        const next = new Set(keys)
        next.delete(key)
        return next
      })
      await load()
    }
  }

  /** What was pressed is seen at once. The answer of the server comes after it, and after a refusal the page shows what is saved. */
  function show(change: (tasks: Task[]) => Task[]) {
    if (!latest.current) return
    const next = { ...latest.current, tasks: change(latest.current.tasks) }
    latest.current = next
    setData(next)
    keep(path + '/tasks', next.tasks)
  }

  async function rename(id: string, title: string, leaving: boolean) {
    const task = latest.current?.tasks.find(item => item.id === id)
    if (!task) return
    writes.current++
    try {
      const saved = await persist(() =>
        write<Task>(`${path}/tasks/${id}/title`, { title, revision: task.revision }, 'PATCH', leaving),
      )
      const next = latest.current && {
        ...latest.current,
        tasks: latest.current.tasks.map(item => (item.id === id ? saved : item)),
      }
      latest.current = next // the next save may start before the page is drawn again
      setData(next)
      if (next) keep(path + '/tasks', next.tasks)
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) onExpired()
      throw failure
    }
  }

  const meetings = data?.meetings ?? first ?? []
  const active = meetings.find(meeting => meeting.status === 'active')
  const past = meetings.filter(meeting => meeting.status !== 'active')
  const linked = linkedTasks(data)
  const meeting = active && path + '/meetings/' + active.id

  async function assign(id: string, ids: string[], base: string[]) {
    let saved = false
    await run(id, async () => {
      show(tasks => tasks.map(task => (task.id === id ? withPeople(task, ids, latest.current?.people ?? []) : task)))
      return (saved = await savePeople(path, id, ids, base, newer => void assign(id, ids, newer)))
    })
    if (
      saved &&
      isEveryone(
        ids.map(person => ({ id: person })),
        latest.current?.people ?? [],
      )
    )
      toast('Now it is a task for everyone, at the top of the list')
  }

  async function check(task: Task) {
    const known = linkedTasks(data).has(task.id)
    const saved = await run(task.id, () => {
      show(tasks => tasks.map(item => (item.id === task.id ? { ...item, done: !task.done } : item)))
      return write(path + '/tasks/' + task.id, { done: !task.done, revision: task.revision }, 'PATCH')
    })
    // A task of a past meeting comes to Roadmap by itself when it is done.
    if (saved && !task.done && !known && linkedTasks(latest.current).has(task.id))
      toast('Done. It is in the roadmap now.', { label: 'Open', run: () => navigate({ view: 'roadmap' }) })
  }

  /** Tasks of the next meeting that were taken from this line of the team's list. */
  const takenFrom = (line: SourceLine) =>
    (data?.tasks ?? []).filter(
      task => task.meeting_id === active?.id && task.descriptions.some(place => place.block_id === line.id),
    )
  function noteOf(line: SourceLine, person: Person) {
    const tasks = takenFrom(line),
      names = tasks.flatMap(task => peopleOf(task, data?.people ?? []).map(item => item.name))
    return {
      own: tasks.some(task => peopleOf(task, data?.people ?? []).some(item => item.id === person.id)),
      text: names.length ? '✓ ' + [...new Set(names)].join(', ') : '',
    }
  }
  /** A new task with its description. When someone has it already, the person joins them. */
  function take(line: SourceLine, page: string, person: Person) {
    // The server decides: this list may be older than what somebody else has just taken.
    return run('new:' + person.id, () =>
      write(`${path}/notion/lines/${line.id}/task`, { page_id: page, person: person.id }),
    )
  }

  /* A task of several people has an equal row in the column of each of them. */
  function row(task: Task, column = '', main = true) {
    const source = meetings.find(item => item.id === task.meeting_id)
    const busy = pending.has(task.id),
      shared = column !== '' && task.helpers.length > 0
    const open = selectedTask === task.id && (openIn ? openIn === column : main)
    return (
      <li
        className={'task-row' + (task.done ? ' done' : '') + (shared ? ' shared' : '')}
        id={main ? 'task-' + task.id : undefined}
        key={task.id}
        style={shared ? rim(peopleOf(task, data?.people ?? []), data?.people ?? []) : undefined}
        data-task={shared ? task.id : undefined}
        onPointerEnter={() => lightUp(task.id, true)}
        onPointerLeave={() => lightUp(task.id, false)}
      >
        <div className="task-line">
          <input
            className="blacklodge-check"
            type="checkbox"
            checked={task.done}
            disabled={busy}
            aria-label={task.title}
            onChange={() => void check(task)}
          />
          <div className="task-title">
            <InlineText
              value={task.title}
              label="Task"
              max={300}
              place={[teamId, 'task', task.id, 'title']}
              save={(title, leaving) => rename(task.id, title, leaving)}
            />
          </div>
          <ConfirmButton
            label={task.stays ? 'Take off the meeting' : 'Delete task'}
            ask={task.stays ? 'Only from here?' : shared ? 'Delete for all?' : 'Delete?'}
            disabled={busy}
            run={() =>
              void run(task.id, async () => {
                if (!task.stays) await write(path + '/tasks/' + task.id, { state: task.state }, 'DELETE')
                else await write(path + '/tasks/' + task.id + '/meeting', { meeting_id: null }, 'PUT')
                show(tasks =>
                  task.stays
                    ? tasks.map(item => (item.id === task.id ? { ...item, meeting_id: null } : item))
                    : tasks.filter(item => item.id !== task.id),
                )
                if (!task.stays) return
                toast('It stays on Roadmap.', { label: 'Open', run: () => onRoadmap(task.id) })
              })
            }
          />
        </div>
        <div className="task-tools">
          <Assignees
            work={task}
            team={data?.people ?? []}
            hue={name => hueOf(name, data?.people ?? [])}
            disabled={busy}
            save={(ids, base) => assign(task.id, ids, base)}
          />
          <button
            type="button"
            aria-expanded={open}
            onClick={() => {
              setOpenIn(column)
              selectTask(open ? null : task.id)
            }}
          >
            Materials
          </button>
          {/* Tasks are on Roadmap by themselves. The button is for one that was taken off it, or stayed with a past meeting. */}
          {!linked.has(task.id) && source && (task.done || source.status !== 'replaced') && (
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                void run(task.id, async () => {
                  await write(path + '/tasks/' + task.id + '/roadmap')
                  toast('In the roadmap now', { label: 'Open', run: () => navigate({ view: 'roadmap' }) })
                })
              }
            >
              To roadmap
            </button>
          )}
          {!task.done && active && source && source.status !== 'active' && source.id < active.id && (
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                void run(task.id, () =>
                  write(path + '/tasks/' + task.id + '/carry', {
                    meeting_id: active.id,
                    revision: task.revision,
                  }),
                )
              }
            >
              Move to active checkpoint
            </button>
          )}
        </div>
        {!open && (
          <TaskExtras
            path={path}
            id={task.id}
            title={task.title}
            task={task}
            brief
            all={() => {
              setOpenIn(column)
              selectTask(task.id)
            }}
            changed={() => void load()}
            onExpired={onExpired}
          />
        )}
        {open && (
          <TaskMaterials
            key={task.id}
            path={path}
            taskId={task.id}
            title={task.title}
            known={task}
            version={task.state}
            changed={() => void load()}
            close={() => selectTask(null)}
            openPaper={paper => navigate({ view: 'library', paper })}
            onExpired={onExpired}
          />
        )}
      </li>
    )
  }

  function columns() {
    if (!data || !active) return null
    const all = data.tasks.filter(task => task.meeting_id === active.id)
    // A task of the whole team stands once, above the columns. A task of several people is in the column of each of them.
    const common = (task: Task) => isEveryone(peopleOf(task, data.people), data.people)
    const together = all.filter(common)
    const current = all.filter(task => !common(task))
    const known = new Set(data.people.map(person => person.id))
    type Group = { key: string; name: string; person: Person | null; tasks: Task[] }
    const groups: Group[] = data.people.map(person => ({
      key: person.id,
      name: person.name,
      person,
      // The shared ones go last and in the same order everywhere, so the same task is easy to find in the next column.
      tasks: [
        ...current.filter(task => task.assignee_user_id === person.id && !task.helpers.length),
        ...current.filter(
          task => task.helpers.length > 0 && peopleOf(task, data.people).some(item => item.id === person.id),
        ),
      ],
    }))
    for (const task of current) {
      if (peopleOf(task, data.people).some(person => person.id && known.has(person.id))) continue
      const name = peopleOf(task, data.people)[0]?.name ?? 'Unassigned'
      const group = groups.find(item => item.key === 'label:' + name)
      if (group) group.tasks.push(task)
      else groups.push({ key: 'label:' + name, name, person: null, tasks: [task] })
    }
    const change = (operation: () => Promise<unknown>) => run('people', operation)
    return (
      <>
        {together.length > 0 && (
          <section className="task-person together">
            <h3>
              <span>Everyone</span>
              <small>
                {together.filter(task => task.done).length} of {together.length}
              </small>
            </h3>
            <ul className="task-list">{together.map(task => row(task, 'everyone'))}</ul>
          </section>
        )}
        {groups.map(group => (
          <section className="task-person" key={group.key}>
            <h3>
              <span>
                {group.name}
                {group.person && !group.person.invited && (
                  <>
                    <i>no account yet</i>
                    <PersonMenu path={path} person={group.person} people={data.people} run={change} />
                  </>
                )}
              </span>
              {group.tasks.length > 0 && (
                <small>
                  {group.tasks.filter(task => task.done).length} of {group.tasks.length}
                </small>
              )}
            </h3>
            <ul className="task-list">
              {group.tasks.map(task => row(task, group.key, groups.find(item => item.tasks.includes(task)) === group))}
            </ul>
            {(group.person || group.tasks.every(task => !task.assignee_user_id)) && (
              <NewTask
                name={group.name}
                fromNotion={group.person ? () => setTakingFor(group.person) : undefined}
                add={(id, title) =>
                  run('new:' + group.key, async () => {
                    // Imported tasks may carry only a name. The first new task turns it into a person.
                    const person =
                      group.person ??
                      (group.name === 'Unassigned'
                        ? null
                        : await write<Person>(path + '/people', { id, name: group.name }))
                    const made = await persist(() =>
                      write<Task>(path + '/tasks', {
                        id,
                        title,
                        meeting_id: active.id,
                        assignee_ids: person ? [person.id] : [],
                      }),
                    )
                    show(tasks => [...tasks.filter(task => task.id !== made.id), made])
                  })
                }
              />
            )}
          </section>
        ))}
      </>
    )
  }

  if (history)
    return (
      <section className={'history' + arrival} aria-label="Past meetings">
        {error && (
          <p role="alert">
            {error}{' '}
            <button type="button" onClick={() => void load()}>
              Refresh
            </button>
          </p>
        )}
        {!data && !error && <p role="status">Loading…</p>}
        {data && (
          <>
            {active && (
              <section className="checkpoint-history">
                <h2>Reschedules</h2>
                {active.reschedules.length > 0 ? <Reschedules meeting={active} /> : <p>No reschedules yet. Yet.</p>}
              </section>
            )}
            <section className="checkpoint-history">
              <h2>Journal</h2>
              {!past.length && <p>No past meetings yet.</p>}
              <ol className="journal">
                {(wholeJournal
                  ? past
                  : past.filter(
                      (item, index) =>
                        index < shortJournal ||
                        data.tasks.some(task => task.meeting_id === item.id && task.id === selectedTask),
                    )
                ).map(item => {
                  const tasks = data.tasks.filter(task => task.meeting_id === item.id),
                    status = item.status === 'done' ? 'happened' : item.status
                  return (
                    <li key={item.id}>
                      <JournalEntry
                        forceOpen={tasks.some(task => task.id === selectedTask)}
                        summary={
                          <>
                            <span>{dayOf(item.scheduled_at)}</span>
                            <small>{status}</small>
                            {tasks.length > 0 && (
                              <small>
                                {tasks.filter(task => task.done).length} of {tasks.length}
                              </small>
                            )}
                          </>
                        }
                      >
                        <p>
                          {[
                            timeOf.format(item.scheduled_at),
                            !item.reschedules.length && 'no reschedules',
                            !tasks.length && 'no tasks',
                          ]
                            .filter(Boolean)
                            .join(' · ')}
                        </p>
                        {item.reschedules.length > 0 && <Reschedules meeting={item} />}
                        {tasks.length > 0 && <ul className="task-list">{tasks.map(task => row(task))}</ul>}
                      </JournalEntry>
                    </li>
                  )
                })}
              </ol>
              {past.length > shortJournal && !wholeJournal && (
                <button type="button" className="quiet" onClick={() => setWholeJournal(true)}>
                  Show all {past.length}
                </button>
              )}
            </section>
          </>
        )}
      </section>
    )

  // An article or a Notion page may lead to a task of a past meeting. It stands here alone while it is open.
  const old = data?.tasks.find(task => task.id === selectedTask && past.some(item => item.id === task.meeting_id))
  const oldMeeting = past.find(item => item.id === old?.meeting_id)

  return (
    <section className={'workspace-panel view-tasks' + arrival} aria-label="Next meeting and tasks">
      {error && (
        <p role="alert">
          {error}{' '}
          <button type="button" onClick={() => void load()}>
            Refresh
          </button>
        </p>
      )}
      {!data && !first && !error && <p role="status">Loading workspace…</p>}
      {(data || first) && (
        <MeetingWidget
          scheduled={active?.scheduled_at ?? null}
          busy={pending.has('meeting')}
          open={() => setCalendar(true)}
          finish={() => {
            if (active)
              void run('meeting', async () => {
                await write(meeting + '/finish')
                toast('You woke up. It is all in the journal.', {
                  label: 'Undo',
                  run: () => void run('meeting', () => write(meeting + '/reopen')),
                })
              })
          }}
        />
      )}
      {data && (
        <>
          {calendar && (
            <Dialog label="Meeting time" className="calendar-dialog" close={() => setCalendar(false)}>
              <CheckpointCalendar
                scheduled={active?.scheduled_at ?? null}
                last={past[0]?.scheduled_at ?? null}
                rescheduleCount={active?.reschedules.length ?? 0}
                busy={pending.has('meeting')}
                save={scheduled =>
                  void run('meeting', async () => {
                    if (active)
                      await write(meeting!, { expected_at: active.scheduled_at, scheduled_at: scheduled }, 'PATCH')
                    else await write(path + '/meetings', { scheduled_at: scheduled })
                    toast(
                      !active
                        ? 'Scheduled.'
                        : scheduled < active.scheduled_at
                          ? 'Closer now. Something in the dark smiled.'
                          : 'Time shifted: ' + shortTime.format(scheduled),
                    )
                  })
                }
                startOver={scheduled =>
                  void run('meeting', async () => {
                    await write(meeting + '/replace', { scheduled_at: scheduled })
                    toast(
                      data.tasks.some(task => task.meeting_id === active?.id && !task.done)
                        ? 'Scheduled anew. What is not done yet came along.'
                        : 'Scheduled anew. The past went into the journal.',
                    )
                  })
                }
                undo={() =>
                  void run('meeting', async () => {
                    await write(meeting + '/undo', { expected_at: active?.scheduled_at })
                    toast('Reschedule undone.')
                  })
                }
              />
            </Dialog>
          )}
          {takingFor && active && (
            <TaskSource
              path={path}
              person={takingFor.name}
              note={line => noteOf(line, takingFor)}
              take={(line, page) => take(line, page, takingFor)}
              close={() => setTakingFor(null)}
              onExpired={onExpired}
            />
          )}
          {active ? (
            <section className="tasks-section">
              <h2 id="tasks" className="tab-name">
                What to bring
              </h2>
              <div className="task-people">{columns()}</div>
            </section>
          ) : (
            <section className="tasks-section">
              <h2>Quiet for now</h2>
              <p>Pick a date and the story begins here.</p>
            </section>
          )}
          {old && oldMeeting && (
            <section className="task-person from-before">
              <h3>
                <span>Meeting of {dayOf(oldMeeting.scheduled_at)}</span>
              </h3>
              <ul className="task-list">{row(old)}</ul>
            </section>
          )}
        </>
      )}
    </section>
  )
}

/** Under the pointer all rows of a shared task light up. */
function lightUp(id: string, on: boolean) {
  for (const element of document.querySelectorAll(`[data-task="${id}"]`)) element.toggleAttribute('data-lit', on)
}

function JournalEntry({
  summary,
  forceOpen,
  children,
}: {
  summary: React.ReactNode
  forceOpen: boolean
  children: React.ReactNode
}) {
  const [open, setOpen] = useState(forceOpen)
  useEffect(() => {
    if (forceOpen) setOpen(true)
  }, [forceOpen])
  return (
    <details
      open={open}
      onToggle={event => {
        if (event.target === event.currentTarget) setOpen(event.currentTarget.open)
      }}
    >
      <summary>{summary}</summary>
      {children}
    </details>
  )
}

function NewTask({
  name,
  add,
  fromNotion,
}: {
  name: string
  add: (id: string, title: string) => Promise<boolean>
  fromNotion?: () => void
}) {
  const [title, setTitle] = useState('')
  const draft = useRef<{ id: string; title: string } | null>(null)
  return (
    <form
      className="task-entry"
      onSubmit={event => {
        event.preventDefault()
        const text = title.trim()
        if (!text) return
        if (draft.current?.title !== text) draft.current = { id: crypto.randomUUID(), title: text }
        void add(draft.current.id, text).then(saved => {
          if (!saved) return
          draft.current = null
          setTitle(current => (current.trim() === text ? '' : current))
        })
      }}
    >
      <input
        aria-label={'New task for ' + name}
        placeholder="Add a task"
        value={title}
        maxLength={300}
        autoComplete="off"
        enterKeyHint="done"
        onChange={event => setTitle(event.target.value)}
      />
      {fromNotion && !title && (
        <button
          type="button"
          aria-label={'Take a task for ' + name + ' from Notion'}
          title="Take a task from the team's list in Notion"
          onClick={fromNotion}
        >
          from Notion
        </button>
      )}
    </form>
  )
}

/** One line: every former date is crossed out, the last one stands. When it was moved is in the tooltip. */
function Reschedules({ meeting }: { meeting: Meeting }) {
  const moves = [...meeting.reschedules].reverse() // the server gives the latest first
  return (
    <ol className="moves">
      {moves.map((change, index) => (
        <li key={change.id} title={'Moved on ' + shortTime.format(change.created_at)}>
          <s>{shortTime.format(change.from_at)}</s> → {index === moves.length - 1 && shortTime.format(change.to_at)}
        </li>
      ))}
    </ol>
  )
}
