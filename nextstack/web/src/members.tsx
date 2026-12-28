import { useEffect, useRef, useState } from 'react'
import { AgentList, useAgents } from './agents'
import { apiKept, lastSeen, write } from './api'
import { hueOf } from './assignees'
import { AuditLog, inWords } from './auditLog'
import { Contact } from './contact'
import { Dialog } from './dialog'
import { GlassDrop } from './glassTabs'
import { Home } from './home'
import { JournalCleaner } from './journal'
import { AskName, Menu, type MenuItem } from './menu'
import { AddPerson, type Person, PersonMenu } from './people'
import { navigate } from './route'
import { megabytes } from './size'
import { useSlide } from './slide'
import { Ago, Clock, day } from './when'

type Member = {
  user_id: string
  name: string
  role: string
  active: boolean
  removed: boolean
  last_visit: string | null
  last_action: string | null
  last_action_at: string | null
}
type Limits = { people: number; max_people: number; bytes: number; max_bytes: number }
type Invite = { id: string; expires_at: string; person?: string | null }

const roles: Record<string, string> = { owner: 'Owner', admin: 'Admin', member: 'Member', curator: 'Curator' }

/** What can be done with a member. Removing and handing the team over ask first. */
function MemberMenu({
  person,
  owner,
  disabled,
  act,
}: {
  person: Member
  owner: boolean
  disabled: boolean
  act: (action: string, name?: string) => void
}) {
  const button = useRef<HTMLButtonElement>(null)
  const [open, setOpen] = useState<'' | 'menu' | 'rename' | 'remove' | 'transfer'>('')
  const managed = person.role !== 'owner' && (person.role !== 'admin' || owner)
  if (!managed && !owner) return null
  const close = () => setOpen('')
  const items: MenuItem[] = [{ label: 'Rename…', run: () => setOpen('rename') }]
  // A curator has the rights of a member and no tasks: no column on the main page.
  if (managed && person.role !== 'admin')
    items.push(
      person.role === 'curator'
        ? { label: 'Make member', run: () => act('member') }
        : { label: 'Make curator', run: () => act('curator') },
    )
  if (managed && owner)
    items.push({
      label: person.role === 'admin' ? 'Make member' : 'Make admin',
      run: () => act(person.role === 'admin' ? 'demote' : 'promote'),
    })
  if (managed) items.push(null, { label: 'Remove…', run: () => setOpen('remove') })
  if (managed && owner) items.push({ label: 'Transfer ownership…', run: () => setOpen('transfer') })
  return (
    <>
      <button
        type="button"
        className="person-menu"
        ref={button}
        disabled={disabled}
        aria-label={person.name + ': options'}
        aria-haspopup="menu"
        aria-expanded={open === 'menu'}
        onClick={() => setOpen(open ? '' : 'menu')}
      >
        ⋯
      </button>
      {open === 'menu' && <Menu anchor={button.current!} label={person.name} close={close} items={items} />}
      {open === 'rename' && (
        <AskName title="Rename" value={person.name} max={80} close={close} save={name => act('rename', name)} />
      )}
      {(open === 'remove' || open === 'transfer') && (
        <Dialog
          className="small-dialog"
          close={close}
          label={open === 'remove' ? 'Remove member' : 'Transfer ownership'}
        >
          <h2>{open === 'remove' ? `Remove ${person.name}?` : `Make ${person.name} the owner?`}</h2>
          <p>
            {open === 'remove'
              ? 'Access ends at once, MCP tokens stop working. Tasks stay. You can restore access later.'
              : 'You become an admin. Only the new owner can hand the team back.'}
          </p>
          <div className="actions">
            <button
              type="button"
              onClick={() => {
                close()
                act(open)
              }}
            >
              {open === 'remove' ? 'Remove' : 'Transfer'}
            </button>
            <button type="button" onClick={close}>
              Cancel
            </button>
          </div>
        </Dialog>
      )}
    </>
  )
}

type Panel = 'people' | 'agents' | 'meetings' | 'audit'

export function Members({
  team,
  onExpired,
  refreshTeams,
  onRoadmap,
}: {
  onRoadmap: (id: string) => void
  team: { id: string; role: string }
  onExpired: () => void
  refreshTeams: () => void
}) {
  const path = 'workspaces/' + team.id
  const [people, setPeople] = useState(() => lastSeen<Member[]>(path + '/members') ?? [])
  const [roster, setRoster] = useState(() => lastSeen<Person[]>(path + '/task-assignees') ?? [])
  const [invites, setInvites] = useState(() => lastSeen<Invite[]>(path + '/invites') ?? [])
  const [link, setLink] = useState<{ id: string; url: string; person?: string } | null>(null)
  const [panel, setPanel] = useState<Panel>('people')
  const row = useRef<HTMLDivElement>(null)
  const [openTask, setOpenTask] = useState<string | null>(null)
  const {
    agents,
    error: agentsError,
    load: loadAgents,
    change: manage,
    base: agentsPath,
  } = useAgents(team.id, onExpired)
  const [busy, setBusy] = useState(false)
  const [cleaning, setCleaning] = useState(false)
  const [revision, reload] = useState(0)
  const [limits, setLimits] = useState(() => lastSeen<Limits>(path + '/limits') ?? null)
  const [message, setMessage] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    const options = { signal: controller.signal }
    Promise.all([
      apiKept<Member[]>(path + '/members', options),
      apiKept<Invite[]>(path + '/invites', options),
      apiKept<Person[]>(path + '/task-assignees', options),
      apiKept<Limits>(path + '/limits', options),
    ])
      .then(([people, invites, roster, limits]) => {
        if (controller.signal.aborted) return
        setPeople(people)
        setInvites(invites)
        setRoster(roster)
        setLimits(limits)
      })
      .catch(error => {
        if (controller.signal.aborted) return
        if (error.status === 401) onExpired()
        else setMessage(error.message)
      })
    return () => controller.abort()
  }, [path, revision, onExpired])

  async function run(work: () => Promise<void>) {
    setBusy(true)
    setMessage('')
    try {
      await work()
      reload(value => value + 1)
    } catch (error) {
      if ((error as { status?: number }).status === 401) onExpired()
      else setMessage(error instanceof Error ? error.message : 'Request failed')
    } finally {
      setBusy(false)
    }
  }

  async function createInvite(person?: string) {
    const invitation = await write<Invite & { token: string }>(path + '/invites', { person })
    const url = new URL('/workspace/', location.origin)
    url.hash = 'invite/' + invitation.token
    setLink({ id: invitation.id, url: url.href, person })
  }

  async function update(id: string, action: string, name?: string) {
    await write(path + '/members/' + encodeURIComponent(id), { action, ...(name ? { name: { name } } : {}) }, 'PATCH')
    if (action === 'transfer') refreshTeams()
  }

  const panels: [Panel, string][] = [
    ['people', 'People'],
    ['agents', 'Agents' + (agents?.length ? ' ' + agents.length : '')],
    ['meetings', 'Meetings'],
    ['audit', 'Audit log'],
  ]
  const former = people.filter(person => !person.active)
  const linkField = link && (
    <div className="actions">
      <input aria-label="Invite link" value={link.url} readOnly onFocus={event => event.currentTarget.select()} />
      <button
        type="button"
        onClick={() =>
          void navigator.clipboard
            ?.writeText(link.url)
            .then(() => setMessage('Link copied.'))
            .catch(() => setMessage('Select the link to copy it.'))
        }
      >
        Copy link
      </button>
    </div>
  )

  const show = (id: Panel) => {
    setPanel(id)
    if (id === 'agents') void loadAgents()
  }
  const slide = useSlide<HTMLDivElement>(
    row,
    panels.map(([, name]) => name),
    index => show(panels[index][0]),
  )

  return (
    <section className="members-page">
      <h2 className="workspace-title tab-name">Members</h2>
      <div className="actions members-tabs slide" ref={row} {...slide.row}>
        {panels.map(([id, name], index) => (
          <button
            key={id}
            data-chip={id}
            aria-pressed={panel === id}
            {...slide.tab(index)}
            onClick={event => {
              if (!slide.answered(event)) show(id)
            }}
          >
            <span>{name}</span>
          </button>
        ))}
        {slide.more}
        <GlassDrop />
        {slide.name}
      </div>
      <p className="library-open" aria-hidden="true">
        {panels.find(([id]) => id === panel)?.[1]}
      </p>
      {panel === 'agents' ? (
        <p className="team-limits">
          Programs such as Claude Code. Each works in the name of the person who connected it.
        </p>
      ) : (
        panel !== 'meetings' && (
          <div className="team-line">
            {limits && (
              <p className="team-limits">
                <span>
                  {limits.people} of {limits.max_people} people
                </span>{' '}
                ·{' '}
                <span title="Files of the team">
                  {limits.bytes ? megabytes(limits.bytes) : '0'} of {megabytes(limits.max_bytes)}
                </span>
                {limits.people >= limits.max_people && (
                  <>
                    . The team is full. For more places write to <Contact />.
                  </>
                )}
              </p>
            )}
            {panel === 'people' && (
              <button type="button" disabled={busy} onClick={() => void run(() => createInvite())}>
                Create invite link
              </button>
            )}
          </div>
        )
      )}
      {message && <p role="status">{message}</p>}
      {panel === 'people' && !link?.person && linkField}
      {panel === 'people' ? (
        <>
          <ul className="members people">
            {people
              .filter(person => person.active)
              .map(person => (
                <li key={person.user_id}>
                  <div className="person-name">
                    <i
                      className="person-dot"
                      style={
                        person.role === 'curator'
                          ? { background: 'var(--mut)' }
                          : ({ '--hue': hueOf(person.name, roster) } as React.CSSProperties)
                      }
                    />
                    <strong>{person.name}</strong>
                    <small>{roles[person.role] ?? person.role}</small>
                  </div>
                  <span>
                    {person.last_visit ? (
                      <>
                        here <Ago value={person.last_visit} />
                      </>
                    ) : (
                      'not here yet'
                    )}
                  </span>
                  <span>
                    {person.last_action && person.last_action_at && (
                      <>
                        <b>{inWords(person.last_action, agents)}</b> <Ago value={person.last_action_at} />
                      </>
                    )}
                  </span>
                  <MemberMenu
                    person={person}
                    owner={team.role === 'owner'}
                    disabled={busy}
                    act={(action, name) => void run(() => update(person.user_id, action, name))}
                  />
                </li>
              ))}
          </ul>
          <h3>Without an account</h3>
          <p>
            They can have tasks before they join. A personal invite link hands the tasks over when the person signs in.
          </p>
          <ul className="members">
            {roster
              .filter(person => !person.invited)
              .map(person => (
                <li key={person.id} className="sectionHead">
                  <strong>{person.name}</strong>
                  <div className="actions">
                    <button type="button" disabled={busy} onClick={() => void run(() => createInvite(person.id))}>
                      Create invite link
                    </button>
                    <PersonMenu
                      path={path}
                      person={person}
                      people={roster}
                      run={operation =>
                        run(async () => {
                          await operation()
                        })
                      }
                    />
                  </div>
                  {link?.person === person.id && linkField}
                </li>
              ))}
          </ul>
          <AddPerson
            path={path}
            run={operation =>
              run(async () => {
                await operation()
              })
            }
          />
          {former.length > 0 && (
            <details className="former">
              <summary>
                Former members <small>{former.length}</small>
              </summary>
              <p>They have no access, their tasks stay. A personal invite link lets them in again, too.</p>
              <ul className="members">
                {former.map(person => (
                  <li key={person.user_id} className="sectionHead">
                    <strong>{person.name}</strong>
                    <div className="actions">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void run(() => createInvite(person.user_id))}
                      >
                        Create invite link
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void run(() => update(person.user_id, 'restore'))}
                      >
                        Restore
                      </button>
                    </div>
                    {link?.person === person.user_id && linkField}
                  </li>
                ))}
              </ul>
            </details>
          )}
          {invites.length > 0 && <h3>Active invitations</h3>}
          <ul className="members">
            {invites.map(invite => (
              <li key={invite.id} className="sectionHead">
                <span>
                  <strong>{invite.person ?? 'Anyone with the link'}</strong>
                  <small>
                    until {day(invite.expires_at)}, <Clock value={invite.expires_at} />
                  </small>
                </span>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() =>
                    void run(async () => {
                      await write(path + '/invites/' + invite.id + '/revoke')
                      if (link?.id === invite.id) setLink(null)
                    })
                  }
                >
                  Revoke
                </button>
              </li>
            ))}
          </ul>
        </>
      ) : panel === 'agents' ? (
        <>
          {agentsError && (
            <p role="alert">
              {agentsError}{' '}
              <button type="button" onClick={() => void loadAgents()}>
                Refresh
              </button>
            </p>
          )}
          {agents?.length === 0 && <p className="team-limits">None yet.</p>}
          {agents && <AgentList agents={agents} base={agentsPath} change={manage} named manages />}
          <div className="actions">
            <button type="button" onClick={() => navigate({ view: 'mcp' })}>
              Connect an agent
            </button>
          </div>
        </>
      ) : panel === 'meetings' ? (
        <>
          <Home
            key={revision}
            history
            teamId={team.id}
            onExpired={onExpired}
            selectedTask={openTask}
            selectTask={setOpenTask}
            onRoadmap={onRoadmap}
          />
          {team.role === 'owner' && (
            <div className="actions">
              <button type="button" onClick={() => setCleaning(true)}>
                Clean the journal…
              </button>
            </div>
          )}
          {cleaning && (
            <JournalCleaner
              path={path}
              onExpired={onExpired}
              close={() => {
                setCleaning(false)
                reload(value => value + 1)
              }}
            />
          )}
        </>
      ) : (
        <AuditLog
          key={revision}
          path={path}
          agents={agents}
          onExpired={onExpired}
          people={[
            ...people.map(person => ({ id: person.user_id, name: person.name })),
            ...roster.filter(person => !person.invited),
          ]}
        />
      )}
    </section>
  )
}
