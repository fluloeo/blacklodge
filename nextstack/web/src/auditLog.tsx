import { useCallback, useEffect, useState } from 'react'
import type { Agent } from './agents'
import { ApiError, api, errorText } from './api'
import { Picker } from './choice'
import { Clock, dayName } from './when'

type Audit = {
  id: number
  actor: string
  subject: string | null
  action: string
  happened_at: string
  task_id: string | null
  task_done: boolean | null
}
type Day = { day: string; records: number }

/** The records of the log in plain words. What is not here is clear as it is. */
const words: Record<string, string> = {
  'opened workspace': 'was here',
  transfer: 'handed the team over',
  promote: 'gave admin rights',
  demote: 'took admin rights away',
  curator: 'made a curator',
  member: 'made a member',
  remove: 'removed a member',
  restore: 'let a member in again',
  suspend: 'suspended a member',
  rename: 'renamed a member',
  'added person without account': 'added a person',
  'removed person without account': 'removed a person',
  'linked person to member': 'linked a person to a member',
  'updated task': 'changed a task',
  'renamed task': 'renamed a task',
  'created task': 'added a task',
  'deleted task': 'deleted a task',
  'added task assignee': 'added a person to a task',
  'removed task assignee': 'took a person off a task',
  'changed task assignee': 'gave a task to another person',
  'linked a page': 'added a link to a task',
  'unlinked a page': 'removed a link from a task',
  'wrote result of task': 'wrote the result of a task',
  'took task off the meeting': 'took a task off the meeting',
  'put task on a meeting': 'put a task on a meeting',
  'kept the text of Roadmap': 'kept the text of Roadmap, at the meeting it was',
  'deleted past meeting': 'deleted a meeting from the journal',
  'attached library PDF': 'added a PDF',
  'linked Notion text': 'linked a description to a task',
  'unlinked Notion text': 'took a description off a task',
  'chose task source': 'chose the page with tasks',
  'renamed team': 'gave the team another name',
  'ordered Notion tabs': 'changed the order of Notion tabs',
  'named Notion columns': 'said what the columns of a table are',
  'connected Notion': 'connected Notion',
  'disconnected Notion': 'disconnected Notion',
  'chose Notion pages': 'chose which Notion pages the team sees',
  'linked library article': 'added an article to a task',
  'created library article': 'added an article',
  'saved library Markdown': 'saved a document',
  'scheduled meeting': 'set a meeting',
  'rescheduled meeting': 'moved the meeting',
  'created invitation': 'made an invite link',
  'revoked invitation': 'revoked an invite link',
}
const grants: Record<string, string> = { created: 'connected', revoked: 'disconnected' }
/** An agent is written with its number. While it is connected, its name stands here. */
export function inWords(action: string, agents: Agent[] | null, done: boolean | null = null): string {
  const [, base, id] = /^(.*) via MCP \((.*)\)$/.exec(action) ?? []
  const name = (id: string) => agents?.find(agent => agent.id === id)?.label ?? 'an agent'
  if (base) return inWords(base, agents, done) + ' through ' + name(id)
  if (done !== null) return done ? 'finished a task' : 'opened a task again'
  const [, change, grant] = /^(\w+) MCP grant(?: \((.*)\))?/.exec(action) ?? []
  return change ? (grants[change] ?? change) + ' ' + name(grant) : (words[action] ?? action)
}

const zone = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'
const page = 30,
  part = 300 // the server gives so many days, and records of one day, at a time

/** One block a day. Only an open day is loaded, so the page is the same after a month and after years. */
export function AuditLog({
  path,
  people,
  agents,
  onExpired,
}: {
  path: string
  people: { id: string; name: string }[]
  agents: Agent[] | null
  onExpired: () => void
}) {
  const [person, setPerson] = useState('')
  const [days, setDays] = useState<Day[] | null>(null)
  const [more, setMore] = useState(false)
  const [titles, setTitles] = useState<ReadonlyMap<string, string> | null>(null)
  const [error, setError] = useState('')
  const fail = useCallback(
    (failure: unknown) => {
      if (failure instanceof ApiError && failure.status === 401) onExpired()
      else setError(errorText(failure, 'Could not load the log'))
    },
    [onExpired],
  )
  const ask = useCallback(
    (before: string) =>
      api<Day[]>(
        path + '/events/days?' + new URLSearchParams({ zone, ...(person && { person }), ...(before && { before }) }),
      ),
    [path, person],
  )
  useEffect(() => {
    let left = false
    ask('').then(
      days => {
        if (!left) {
          setDays(days)
          setMore(days.length === page)
        }
      },
      failure => {
        if (!left) fail(failure)
      },
    )
    return () => {
      left = true
    }
  }, [ask, fail])
  useEffect(() => {
    api<{ id: string; title: string }[]>(path + '/tasks').then(
      tasks => setTitles(new Map(tasks.map(task => [task.id, task.title]))),
      fail,
    )
  }, [path, fail])

  return (
    <>
      <div className="actions">
        <Picker
          label="Participant"
          value={person}
          change={person => {
            setDays(null)
            setPerson(person)
          }}
          options={[
            { value: '', label: 'Everyone' },
            ...[...people]
              .sort((a, b) => a.name.localeCompare(b.name))
              .map(({ id, name }) => ({ value: id, label: name })),
          ]}
        />
      </div>
      {error && <p role="alert">{error}</p>}
      {days?.length === 0 && <p className="team-limits">Nothing here yet.</p>}
      {titles &&
        days?.map(({ day, records }, index) => (
          <LogDay
            key={person + day}
            path={path}
            day={day}
            records={records}
            person={person}
            agents={agents}
            titles={titles}
            first={index === 0}
            fail={fail}
          />
        ))}
      {more && days && (
        <button
          type="button"
          className="log-more"
          onClick={() => {
            ask(days.at(-1)!.day).then(earlier => {
              setDays([...days, ...earlier])
              setMore(earlier.length === page)
            }, fail)
          }}
        >
          Earlier
        </button>
      )}
    </>
  )
}

function LogDay({
  path,
  day,
  records,
  person,
  agents,
  titles,
  first,
  fail,
}: {
  path: string
  day: string
  records: number
  person: string
  agents: Agent[] | null
  titles: ReadonlyMap<string, string>
  first: boolean
  fail: (failure: unknown) => void
}) {
  const [open, setOpen] = useState(first)
  const [events, setEvents] = useState<Audit[] | null>(null)
  const [more, setMore] = useState(false)
  const [busy, setBusy] = useState(false)
  const wanted = open && !events
  const ask = useCallback(
    (before?: number) =>
      api<Audit[]>(
        path +
          '/events?' +
          new URLSearchParams({ day, zone, ...(person && { person }), ...(before && { before: String(before) }) }),
      ),
    [path, day, person],
  )
  useEffect(() => {
    if (!wanted) return
    let left = false
    ask().then(
      events => {
        if (!left) {
          setEvents(events)
          setMore(events.length === part)
        }
      },
      failure => {
        if (!left) fail(failure)
      },
    )
    return () => {
      left = true
    }
  }, [wanted, ask, fail])

  // The same thing done several times in a row is one line.
  const rows: { event: Audit; text: string; about: string; times: number }[] = []
  for (const event of (open && events) || []) {
    const text = inWords(event.action, agents, event.task_done),
      last = rows.at(-1)
    const about = event.task_id ? (titles.get(event.task_id) ?? 'that is deleted now') : (event.subject ?? '')
    if (last && last.event.actor === event.actor && last.text === text && last.about === about) last.times++
    else rows.push({ event, text, about, times: 1 })
  }
  return (
    <details className="log" open={open} onToggle={event => setOpen(event.currentTarget.open)}>
      <summary>
        <span>{dayName(day + 'T00:00')}</span>
        <small>{records}</small>
      </summary>
      {rows.length > 0 && (
        <ol>
          {rows.map(({ event, text, about, times }, index) => (
            <li key={event.id}>
              <Clock value={event.happened_at} />
              <strong data-same={event.actor === rows[index - 1]?.event.actor || undefined}>{event.actor}</strong>
              <span>
                {text}
                {about && <i> {about}</i>}
                {times > 1 && <small> ×{times}</small>}
              </span>
            </li>
          ))}
        </ol>
      )}
      {open && more && events && (
        <button
          type="button"
          className="log-more"
          disabled={busy}
          onClick={() => {
            setBusy(true)
            ask(events.at(-1)!.id)
              .then(earlier => {
                setEvents([...events, ...earlier])
                setMore(earlier.length === part)
              }, fail)
              .finally(() => setBusy(false))
          }}
        >
          Earlier this day
        </button>
      )}
    </details>
  )
}
