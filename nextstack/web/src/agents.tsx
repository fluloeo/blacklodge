import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, api, errorText, write } from './api'
import { Dialog } from './dialog'
import { AskName, Menu } from './menu'
import { toast } from './toast'
import { ago, day } from './when'

export const rights = [
  { key: 'can_update_tasks', name: 'Tasks', allow: 'Edit tasks' },
  { key: 'can_edit_meetings', name: 'Meetings and Roadmap', allow: 'Edit meetings and Roadmap' },
  { key: 'can_edit_library', name: 'Library', allow: 'Edit the library' },
  { key: 'can_edit_notion', name: 'Notion', allow: 'Edit Notion' },
  { key: 'can_choose_notion', name: 'Notion pages', allow: 'Choose which Notion pages are open' },
  { key: 'can_delete', name: 'Deleting', allow: 'Delete in these sections' },
] as const
export type Rights = Record<(typeof rights)[number]['key'], boolean>
export type Agent = Rights & {
  id: string
  user_id: string
  name: string
  label: string
  expires_at: string | null
  mine: boolean
  created_at: string | null
  last_used_at: string | null
  paused: boolean
}

/** The connections that this person may see: their own, and all of the team for its administrators. */
export function useAgents(teamId: string, onExpired: () => void) {
  const base = 'workspaces/' + teamId + '/mcp-grants'
  const [agents, setAgents] = useState<Agent[] | null>(null)
  const [error, setError] = useState('')
  const load = useCallback(async () => {
    try {
      setAgents(await api<Agent[]>(base))
      setError('')
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) onExpired()
      else setError(errorText(failure, 'Could not load the agents'))
    }
  }, [base, onExpired])
  useEffect(() => {
    void load()
  }, [load])
  const change = async (operation: () => Promise<unknown>, done: string) => {
    try {
      await operation()
      toast(done)
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) return onExpired()
      toast(errorText(failure, 'Could not change the agent'))
    }
    await load()
  }
  return { agents, error, load, change, base }
}
type Change = ReturnType<typeof useAgents>['change']

/** manages: the person is an owner or an admin. An agent of another person could not choose pages of Notion even with the right. */
export function RightsFields({
  value,
  change,
  most,
  manages,
}: {
  value: Rights
  change: (value: Rights) => void
  most?: Rights
  manages: boolean
}) {
  const editing = rights.some(
    right => right.key !== 'can_delete' && right.key !== 'can_choose_notion' && value[right.key],
  )
  return (
    <fieldset className="agent-rights" aria-label="What it may change">
      {rights
        .filter(right => right.key !== 'can_choose_notion' || manages || value.can_choose_notion)
        .map(right => (
          <label key={right.key}>
            <input
              className="blacklodge-check"
              type="checkbox"
              checked={value[right.key] && (editing || right.key !== 'can_delete')}
              disabled={(most && !most[right.key]) || (right.key === 'can_delete' && !editing)}
              onChange={event => change({ ...value, [right.key]: event.target.checked })}
            />{' '}
            <span>{right.allow}</span>
          </label>
        ))}
    </fieldset>
  )
}

export function AgentList({
  agents,
  base,
  change,
  named,
  manages,
}: {
  agents: Agent[]
  base: string
  change: Change
  named?: boolean
  manages: boolean
}) {
  return (
    <ul className="members agents">
      {agents.map(agent => (
        <AgentRow key={agent.id} agent={agent} base={base} change={change} named={named} manages={manages} />
      ))}
    </ul>
  )
}

function AgentRow({
  agent,
  base,
  change,
  named,
  manages,
}: {
  agent: Agent
  base: string
  change: Change
  named?: boolean
  manages: boolean
}) {
  const button = useRef<HTMLButtonElement>(null)
  const [open, setOpen] = useState<'' | 'menu' | 'rename' | 'rights' | 'revoke'>('')
  const [chosen, setChosen] = useState<Rights>(agent)
  const close = () => setOpen('')
  const save = (fields: Partial<Agent>, done: string) => {
    const next = { ...agent, ...fields }
    void change(
      () =>
        write(
          base + '/' + agent.id,
          { label: next.label, paused: next.paused, ...Object.fromEntries(rights.map(({ key }) => [key, next[key]])) },
          'PATCH',
        ),
      done,
    )
  }
  const allowed = rights.filter(right => agent[right.key]).map(right => right.name)
  return (
    <li data-paused={agent.paused || undefined}>
      <div className="member">
        <strong>{agent.label}</strong>
        {agent.paused && <i>Paused</i>}
        <button
          type="button"
          className="person-menu"
          ref={button}
          aria-label={agent.label + ': options'}
          aria-haspopup="menu"
          aria-expanded={open === 'menu'}
          onClick={() => setOpen(open ? '' : 'menu')}
        >
          ⋯
        </button>
      </div>
      <small>
        {[
          named && (agent.mine ? 'Yours' : 'Connected by ' + agent.name),
          agent.last_used_at ? 'Last here ' + ago(agent.last_used_at) : 'Not used yet',
          agent.created_at && 'since ' + day(agent.created_at),
          agent.expires_at && 'until ' + day(agent.expires_at),
        ]
          .filter(Boolean)
          .join(' · ')}
      </small>
      <small>{allowed.length ? 'Reads everything, changes: ' + allowed.join(', ') : 'Only reads'}</small>
      {open === 'menu' && (
        <Menu
          anchor={button.current!}
          label={agent.label}
          close={close}
          items={[
            {
              label: 'Rights…',
              run: () => {
                setChosen(agent)
                setOpen('rights')
              },
            },
            { label: 'Rename…', run: () => setOpen('rename') },
            {
              label: agent.paused ? 'Resume' : 'Pause',
              run: () =>
                save(
                  { paused: !agent.paused },
                  agent.paused ? 'The agent can work again' : 'Paused. Its token does not work until you resume it',
                ),
            },
            null,
            { label: 'Disconnect…', run: () => setOpen('revoke') },
          ]}
        />
      )}
      {open === 'rename' && (
        <AskName
          title="Rename the agent"
          value={agent.label}
          max={80}
          close={close}
          save={label => save({ label }, 'Renamed')}
        />
      )}
      {open === 'rights' && (
        <Dialog className="small-dialog agent-dialog" label="Rights of the agent" close={close}>
          <h2>What may {agent.label} do?</h2>
          <p>
            It can always read what {agent.mine ? 'you see' : agent.name + ' sees'} in this team.
            {!agent.mine &&
              ` You can take rights away. Only ${agent.name} can give more, because the agent acts in their name.`}
          </p>
          <form
            onSubmit={event => {
              event.preventDefault()
              close()
              save(chosen, 'Saved')
            }}
          >
            <RightsFields
              value={chosen}
              change={setChosen}
              most={agent.mine ? undefined : agent}
              manages={manages && agent.mine}
            />
            <div className="actions">
              <button type="submit">Save</button>
              <button type="button" onClick={close}>
                Cancel
              </button>
            </div>
          </form>
        </Dialog>
      )}
      {open === 'revoke' && (
        <Dialog className="small-dialog agent-dialog" label="Disconnect the agent" close={close}>
          <h2>Disconnect {agent.label}?</h2>
          <p>Its token stops working at once and cannot be brought back. What the agent has done stays.</p>
          <div className="actions">
            <button
              type="button"
              onClick={() => {
                close()
                void change(() => write(base + '/' + agent.id, {}, 'DELETE'), 'Disconnected')
              }}
            >
              Disconnect
            </button>
            <button type="button" onClick={close}>
              Cancel
            </button>
          </div>
        </Dialog>
      )}
    </li>
  )
}
