import { type CSSProperties, useRef, useState } from 'react'
import { ApiError, api, write } from './api'
import { Menu } from './menu'
import type { Person } from './people'
import { toast } from './toast'

type Work = {
  assignee_user_id: string | null
  assignee_label: string | null
  helpers?: { id: string | null; name: string }[]
  people?: string[]
}

/** People of a task. An imported task or an old Roadmap point may have only names. */
export function peopleOf(work: Work, team: Person[]): { id: string | null; name: string }[] {
  const first = team.find(person => person.id === work.assignee_user_id)?.name ?? work.assignee_label
  const found = first
    ? [{ id: work.assignee_user_id, name: first }, ...(work.helpers ?? [])]
    : (work.people ?? []).map(name => ({ id: null, name }))
  return found
}

/** The same task with these people, as the server is about to answer. Names without an account stay while anybody is chosen. */
export function withPeople<T extends Work>(work: T, ids: string[], team: Person[]): T {
  const [first, ...others] = ids.flatMap(id => team.find(person => person.id === id) ?? [])
  return {
    ...work,
    assignee_user_id: first?.id ?? null,
    assignee_label: first?.name ?? null,
    helpers: [
      ...others.map(({ id, name }) => ({ id, name })),
      ...(first ? (work.helpers ?? []).filter(helper => helper.id === null) : []),
    ],
  }
}

export const isEveryone = (people: { id: string | null }[], team: Person[]) =>
  team.length > 1 && team.every(person => people.some(item => item.id === person.id))

const hues = [25, 210, 135, 300, 75, 250, 170, 345]
/** The colour of a person: the same on the tags, on the check boxes of shared tasks and on the road of Roadmap. */
export const hueOf = (name: string, team: Person[]) =>
  hues[
    Math.max(
      0,
      team.findIndex(person => person.name === name),
    ) % hues.length
  ]

/** The rim of the check box of a shared task runs through the colours of its people, so all its rows look the same. */
export function rim(people: { name: string }[], team: Person[]) {
  if (people.length < 2) return undefined
  const colours = people.map(person => `oklch(var(--thread) ${hueOf(person.name, team)})`)
  return { '--ring': colours.join(','), '--from': colours[0], '--to': colours[colours.length - 1] } as CSSProperties
}

/** Save the people of a task. base is the list that the choice started from: when someone changed it meanwhile,
    nothing is overwritten, and the choice can be repeated over the new list. */
export async function savePeople(
  team: string,
  task: string,
  ids: string[],
  base: string[],
  again: (base: string[]) => void,
) {
  try {
    await write(team + '/tasks/' + task + '/assignees', { assignee_ids: ids, base_ids: base }, 'PUT')
    return true
  } catch (failure) {
    if (!(failure instanceof ApiError) || failure.status !== 409 || failure.current === undefined) throw failure
    const now = (await api<(Work & { id: string })[]>(team + '/tasks')).find(item => item.id === task)
    if (!now) throw failure
    toast(`Someone changed the people meanwhile. Now: ${failure.current || 'nobody'}.`, {
      label: 'Set my choice',
      run: () =>
        again([now.assignee_user_id, ...(now.helpers ?? []).map(helper => helper.id)].filter(id => id !== null)),
    })
    return false
  }
}

/** Soft tags with the names, one tag when it is everybody. With save they open a list where several people can be chosen. */
export function Assignees({
  work,
  team,
  save,
  disabled,
  hue,
}: {
  hue?: (name: string) => number // the tag takes the colour of the person's line
  work: Work
  team: Person[]
  save?: (ids: string[], base: string[]) => void
  disabled?: boolean
}) {
  const button = useRef<HTMLButtonElement>(null)
  const [chosen, setChosen] = useState<string[] | null>(null)
  const opened = useRef<string[]>([]) // the list may be refreshed while it is open
  const people = peopleOf(work, team)
  const names = isEveryone(people, team) ? ['Everyone'] : people.map(person => person.name)
  const tags = names.map(name => (
    <span
      className="person-tag"
      key={name}
      {...(hue && name !== 'Everyone' && { 'data-person': name, style: { '--hue': hue(name) } as CSSProperties })}
    >
      {name}
    </span>
  ))
  if (!save) return tags.length > 0 ? <span className="person-tags">{tags}</span> : null

  const now = people.flatMap(person => (person.id && team.some(item => item.id === person.id) ? [person.id] : []))
  function close() {
    const before = opened.current
    if (chosen && (chosen.length !== before.length || chosen.some(id => !before.includes(id)))) save!(chosen, before)
    setChosen(null)
  }
  const all = chosen?.length === team.length
  return (
    <>
      <button
        type="button"
        className="person-tags"
        ref={button}
        disabled={disabled}
        aria-haspopup="menu"
        aria-expanded={chosen !== null}
        aria-label={'People: ' + (names.join(', ') || 'nobody') + '. Change'}
        onClick={() => {
          if (chosen) close()
          else {
            opened.current = now
            setChosen(now)
          }
        }}
      >
        {tags.length ? tags : <span className="person-tag empty">+ person</span>}
      </button>
      {chosen && (
        <Menu
          anchor={button.current!}
          label="People"
          close={close}
          items={[
            {
              label: 'Everyone',
              checked: all,
              stay: true,
              run: () => setChosen(all ? [] : team.map(person => person.id)),
            },
            null,
            ...team.map(person => ({
              label: person.name,
              checked: chosen.includes(person.id),
              stay: true,
              run: () =>
                setChosen(chosen.includes(person.id) ? chosen.filter(id => id !== person.id) : [...chosen, person.id]),
            })),
          ]}
        />
      )}
    </>
  )
}
