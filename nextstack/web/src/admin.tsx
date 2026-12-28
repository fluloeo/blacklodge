import { type ReactNode, useCallback, useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import './style.css'
import { ApiError, api, errorText, setAccount, write } from './api'
import { Picker } from './choice'
import { Dialog } from './dialog'
import { Menu, type MenuItem } from './menu'
import { signInWithPasskey } from './passkeys'
import { megabytes } from './size'
import { Toasts, toast } from './toast'
import { HeaderMenu, WorkspaceChrome } from './workspaceChrome'

type Key = {
  id: string
  note: string
  state: 'active' | 'used' | 'revoked' | 'expired'
  created_at: string
  expires_at: string | null
  used_at: string | null
  used_by: string | null
  used_name: string | null
  team_name: string | null
  workspace_id: string | null
  max_people: number
  max_bytes: number
}
type Member = { id: string; name: string; role: string; active: boolean; last_visit: string | null }
type Team = {
  id: string
  name: string
  created_at: string | null
  closed_at: string | null
  last_activity: string | null
  tasks: number
  papers: number
  bytes: number
  members: Member[]
  people: number
  max_people: number
  max_bytes: number
}
type Account = {
  id: string
  name: string
  last_login_at: number | null
  passkeys: number
  sessions: number
  blocked: boolean
  waiting: boolean // the sign-in service has not confirmed the last change yet
  teams: { id: string; name: string; role: string }[]
}
type Overview = { keys: Key[]; teams: Team[]; accounts: Account[] }
type User = { id: string; name: string }
type Act = (work: () => Promise<unknown>, done?: string) => Promise<boolean>

const day = (value: string | number) =>
  new Date(value).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })
const moment = (value: string | number) =>
  day(value) + ', ' + new Date(value).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
const count = (number: number, one: string, many = one + 's') => number + ' ' + (number === 1 ? one : many)
/** The usual choices, and the present value when it is another one. */
const choices = (usual: number[], now: number, label: (value: number) => string) =>
  [...new Set([...usual, now])].sort((a, b) => a - b).map(value => ({ value, label: label(value) }))

function LimitPickers({
  people,
  bytes,
  change,
}: {
  people: number
  bytes: number
  change: (people: number, bytes: number) => void
}) {
  return (
    <>
      <Picker
        label="People"
        value={people}
        change={value => change(value, bytes)}
        options={choices([4, 6, 8, 12, 16], people, value => 'Up to ' + count(value, 'person', 'people'))}
      />
      <Picker
        label="Files"
        value={bytes}
        change={value => change(people, value)}
        options={choices([5e8, 1e9, 2e9, 3e9, 5e9], bytes, value => megabytes(value) + ' for files')}
      />
    </>
  )
}
const line = (...parts: (string | false | null)[]) => parts.filter(Boolean).join(' · ')

function RowMenu({ label, items, disabled }: { label: string; items: MenuItem[]; disabled: boolean }) {
  const button = useRef<HTMLButtonElement>(null)
  const [open, setOpen] = useState(false)
  return (
    <>
      <button
        type="button"
        className="person-menu"
        ref={button}
        disabled={disabled}
        aria-label={label + ': options'}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        ⋯
      </button>
      {open && <Menu anchor={button.current!} label={label} close={() => setOpen(false)} items={items} />}
    </>
  )
}

function Confirm({
  title,
  action,
  ready = true,
  run,
  close,
  children,
}: {
  title: string
  action: string
  ready?: boolean
  run: () => void
  close: () => void
  children: ReactNode
}) {
  return (
    <Dialog className="small-dialog" label={title} close={close}>
      <h2>{title}</h2>
      <form
        onSubmit={event => {
          event.preventDefault()
          if (ready) {
            close()
            run()
          }
        }}
      >
        {children}
        <div className="actions">
          <button type="submit" disabled={!ready}>
            {action}
          </button>
          <button type="button" onClick={close}>
            Cancel
          </button>
        </div>
      </form>
    </Dialog>
  )
}

function Keys({ keys, act, busy }: { keys: Key[]; act: Act; busy: boolean }) {
  const [note, setNote] = useState('')
  const [days, setDays] = useState<number | null>(14)
  const [limits, setLimits] = useState({ max_people: 8, max_bytes: 1e9 })
  const [issued, setIssued] = useState<{ id: string; key: string; expires_at: string | null } | null>(null)
  const [revoke, setRevoke] = useState<Key | null>(null)
  const active = keys.filter(key => key.state === 'active')
  const past = keys.filter(key => key.state !== 'active')
  const copy = (text: string) =>
    navigator.clipboard.writeText(text).then(
      () => toast('Copied'),
      () => toast('Select the key and copy it by hand'),
    )
  const message =
    issued &&
    `Your key for blacklodge: ${issued.key}\nOpen ${location.origin}/#workspace, sign in with Notion and enter it to create your team. ` +
      `It works once${issued.expires_at ? ', until ' + day(issued.expires_at) : ''}.`

  return (
    <>
      <form
        className="library-form admin-key"
        onSubmit={event => {
          event.preventDefault()
          void act(async () => {
            setIssued(await write('admin/keys', { note: note.trim(), days, ...limits }))
            setNote('')
          })
        }}
      >
        <label>
          For whom{' '}
          <input
            value={note}
            maxLength={120}
            placeholder="A name, so that you recognise the key later"
            onChange={event => setNote(event.target.value)}
          />
        </label>
        <div className="actions">
          <Picker
            label="Valid for"
            value={days}
            change={setDays}
            options={[
              { value: 7, label: 'Valid for 7 days' },
              { value: 14, label: 'Valid for 14 days' },
              { value: 30, label: 'Valid for 30 days' },
              { value: null, label: 'No time limit' },
            ]}
          />
          <LimitPickers
            people={limits.max_people}
            bytes={limits.max_bytes}
            change={(max_people, max_bytes) => setLimits({ max_people, max_bytes })}
          />
          <button type="submit" className="primary" disabled={busy}>
            Issue a key
          </button>
        </div>
      </form>
      {issued && (
        <div className="admin-issued">
          <p>Copy the key now: it is shown only once.</p>
          <input readOnly aria-label="New key" value={issued.key} onFocus={event => event.currentTarget.select()} />
          <div className="actions">
            <button type="button" onClick={() => void copy(issued.key)}>
              Copy key
            </button>
            <button type="button" onClick={() => void copy(message!)}>
              Copy with instructions
            </button>
            <button type="button" onClick={() => setIssued(null)}>
              Hide
            </button>
          </div>
        </div>
      )}
      <h3>Waiting to be used</h3>
      {active.length === 0 && <p>No keys.</p>}
      <ul className="members">
        {active.map(key => (
          <li key={key.id}>
            <div className="member">
              <strong>{key.note || 'Without a name'}</strong>
              <button type="button" className="person-menu" disabled={busy} onClick={() => setRevoke(key)}>
                Revoke
              </button>
            </div>
            <small>
              {line(
                'issued ' + day(key.created_at),
                key.expires_at ? 'valid until ' + moment(key.expires_at) : 'no time limit',
                'up to ' + count(key.max_people, 'person', 'people') + ', ' + megabytes(key.max_bytes),
              )}
            </small>
          </li>
        ))}
      </ul>
      {past.length > 0 && (
        <details className="former">
          <summary>
            Used and closed <small>{past.length}</small>
          </summary>
          <ul className="members">
            {past.map(key => (
              <li key={key.id}>
                <div className="member">
                  <strong>{key.note || 'Without a name'}</strong>
                  <i>{key.state}</i>
                </div>
                <small>
                  {key.state === 'used'
                    ? line(
                        `${key.used_name} created “${key.team_name}”`,
                        moment(key.used_at!),
                        !key.workspace_id && 'the team is deleted',
                      )
                    : line(
                        'issued ' + day(key.created_at),
                        key.state === 'expired' && 'expired ' + moment(key.expires_at!),
                      )}
                </small>
              </li>
            ))}
          </ul>
        </details>
      )}
      {revoke && (
        <Confirm
          title="Revoke this key?"
          action="Revoke"
          close={() => setRevoke(null)}
          run={() =>
            void act(async () => {
              await write(`admin/keys/${revoke.id}/revoke`)
              if (issued?.id === revoke.id) setIssued(null)
            }, 'Key revoked')
          }
        >
          <p>
            {revoke.note ? `The key for ${revoke.note} stops working.` : 'It stops working.'} You can issue another one.
          </p>
        </Confirm>
      )}
    </>
  )
}

function Teams({ teams, act, busy }: { teams: Team[]; act: Act; busy: boolean }) {
  const [asked, ask] = useState<{ team: Team; what: 'close' | 'transfer' | 'delete' | 'limits' } | null>(null)
  const [member, setMember] = useState<string | null>(null)
  const [name, setName] = useState('')
  const [limits, setLimits] = useState({ max_people: 8, max_bytes: 1e9 })
  const close = () => ask(null)
  const open = (team: Team, what: 'close' | 'transfer' | 'delete' | 'limits') => {
    setMember(null)
    setName('')
    setLimits({ max_people: team.max_people, max_bytes: team.max_bytes })
    ask({ team, what })
  }
  const change = (team: Team, body: object, done: string) => void act(() => write('admin/teams/' + team.id, body), done)
  const others = asked?.team.members.filter(person => person.active && person.role !== 'owner') ?? []

  return (
    <>
      <ul className="members">
        {teams.map(team => {
          const people = team.members.filter(person => person.active)
          const owner = people.find(person => person.role === 'owner')
          const items: MenuItem[] = [
            team.closed_at
              ? { label: 'Open again', run: () => change(team, { action: 'open' }, 'The team is open') }
              : { label: 'Close…', run: () => open(team, 'close') },
          ]
          items.push({ label: 'Limits…', run: () => open(team, 'limits') })
          if (people.length > (owner ? 1 : 0)) items.push({ label: 'Change owner…', run: () => open(team, 'transfer') })
          if (team.closed_at) items.push(null, { label: 'Delete…', run: () => open(team, 'delete') })
          return (
            <li key={team.id}>
              <div className="member">
                <strong>{team.name}</strong>
                {team.closed_at && <i>Closed {day(team.closed_at)}</i>}
                <RowMenu label={team.name} disabled={busy} items={items} />
              </div>
              <small>
                {line(
                  `${team.people} of ${team.max_people} people`,
                  count(team.papers, 'paper') +
                    ', ' +
                    (team.bytes ? megabytes(team.bytes) : '0') +
                    ' of ' +
                    megabytes(team.max_bytes),
                  count(team.tasks, 'task'),
                  team.last_activity ? 'last activity ' + moment(team.last_activity) : 'no activity yet',
                  team.created_at && 'created ' + day(team.created_at),
                )}
              </small>
              <small>
                {people.map(person => person.name + (person.role === 'member' ? '' : ` (${person.role})`)).join(', ') ||
                  'No members'}
              </small>
            </li>
          )
        })}
      </ul>
      {teams.length === 0 && <p>No teams yet.</p>}
      {asked?.what === 'close' && (
        <Confirm
          title={`Close ${asked.team.name}?`}
          action="Close the team"
          close={close}
          run={() => change(asked.team, { action: 'close' }, 'The team is closed')}
        >
          <p>
            Its members lose access at once, MCP tokens and invite links stop working. Nothing is deleted, and you can
            open the team again.
          </p>
        </Confirm>
      )}
      {asked?.what === 'limits' && (
        <Confirm
          title={`Limits of ${asked.team.name}`}
          action="Save"
          close={close}
          run={() =>
            void act(() => write(`admin/teams/${asked.team.id}/limits`, limits, 'PUT'), 'The limits are saved')
          }
        >
          <p>
            Now {count(asked.team.people, 'person', 'people')}, {megabytes(asked.team.bytes)}. A lower limit removes
            nobody and nothing, it only stops new additions. People without an account count too.
          </p>
          <div className="actions">
            <LimitPickers
              people={limits.max_people}
              bytes={limits.max_bytes}
              change={(max_people, max_bytes) => setLimits({ max_people, max_bytes })}
            />
          </div>
        </Confirm>
      )}
      {asked?.what === 'transfer' && (
        <Confirm
          title={`New owner of ${asked.team.name}`}
          action="Change owner"
          ready={member !== null}
          close={close}
          run={() => change(asked.team, { action: 'transfer', member }, 'The owner is changed')}
        >
          <p>The present owner becomes an admin.</p>
          <Picker
            label="New owner"
            value={member}
            change={setMember}
            options={others.map(person => ({ value: person.id, label: person.name }))}
          />
        </Confirm>
      )}
      {asked?.what === 'delete' && (
        <Confirm
          title={`Delete ${asked.team.name}?`}
          action="Delete forever"
          ready={name === asked.team.name}
          close={close}
          run={() => void act(() => write('admin/teams/' + asked.team.id, { name }, 'DELETE'), 'The team is deleted')}
        >
          <p>
            {count(asked.team.papers, 'paper')} with files, {count(asked.team.tasks, 'task')}, Roadmap and history
            disappear for everybody. This cannot be undone. Pages in Notion stay.
          </p>
          <label className="library-form">
            Type the name of the team to confirm
            <input data-focus value={name} autoComplete="off" onChange={event => setName(event.target.value)} />
          </label>
        </Confirm>
      )}
    </>
  )
}

function Accounts({ accounts, me, act, busy }: { accounts: Account[]; me: string; act: Act; busy: boolean }) {
  const [asked, ask] = useState<{ account: Account; what: 'block' | 'sign_out' } | null>(null)
  const change = (account: Account, action: string, done: string) =>
    void act(async () => {
      const late = await write<{ waiting: boolean } | undefined>('admin/accounts/' + encodeURIComponent(account.id), {
        action,
      })
      toast(late ? done + '. The sign-in service has not confirmed it yet: open this page again a bit later' : done)
    })
  return (
    <>
      <ul className="members">
        {accounts.map(account => (
          <li key={account.id}>
            <div className="member">
              <strong>{account.name}</strong>
              {(account.blocked || account.id === me) && <i>{account.blocked ? 'Blocked' : 'You'}</i>}
              {account.id !== me && (
                <RowMenu
                  label={account.name}
                  disabled={busy}
                  items={[
                    account.blocked
                      ? { label: 'Unblock', run: () => change(account, 'unblock', 'The account is unblocked') }
                      : { label: 'Block…', run: () => ask({ account, what: 'block' }) },
                    { label: 'Sign out everywhere…', run: () => ask({ account, what: 'sign_out' }) },
                  ]}
                />
              )}
            </div>
            <small>
              {account.teams.map(team => team.name + (team.role === 'member' ? '' : ` (${team.role})`)).join(', ') ||
                'No team'}
            </small>
            <small>
              {line(
                account.last_login_at ? 'last sign-in ' + moment(account.last_login_at) : 'has not signed in yet',
                account.waiting && 'waiting for the sign-in service',
                count(account.sessions, 'open session'),
                account.passkeys > 0 && count(account.passkeys, 'passkey'),
              )}
            </small>
            <small className="account-id">{account.id}</small>
          </li>
        ))}
      </ul>
      {accounts.length === 0 && <p>Nobody is found.</p>}
      {asked?.what === 'block' && (
        <Confirm
          title={`Block ${asked.account.name}?`}
          action="Block"
          close={() => ask(null)}
          run={() => change(asked.account, 'block', 'The account is blocked')}
        >
          <p>
            All sessions end at once, MCP tokens stop working and signing in is refused. The person’s teams, tasks and
            documents stay. You can unblock the account later.
          </p>
        </Confirm>
      )}
      {asked?.what === 'sign_out' && (
        <Confirm
          title={`Sign ${asked.account.name} out everywhere?`}
          action="Sign out"
          close={() => ask(null)}
          run={() => change(asked.account, 'sign_out', 'All sessions are closed')}
        >
          <p>Every browser has to sign in again. Access stays the same.</p>
        </Confirm>
      )}
    </>
  )
}

type Tab = 'keys' | 'teams' | 'accounts'
const tabs: { id: Tab; label: string }[] = [
  { id: 'keys', label: 'Keys' },
  { id: 'teams', label: 'Teams' },
  { id: 'accounts', label: 'Accounts' },
]
const readTab = () => tabs.find(tab => '#' + tab.id === location.hash)?.id ?? 'keys'

function Admin() {
  const [user, setUser] = useState<User | null>(null)
  const [data, setData] = useState<Overview | null>(null)
  const [refused, setRefused] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [tab, setTab] = useState<Tab>(readTab)
  const [filter, setFilter] = useState('')

  const failed = useCallback((failure: unknown) => {
    if (failure instanceof ApiError && (failure.status === 401 || failure.status === 403)) {
      setData(null)
      setRefused(true)
    } else setError(errorText(failure))
  }, [])

  const load = useCallback(async () => {
    try {
      const person = await api<User>('me')
      setAccount(person.id)
      setData(await api<Overview>('admin'))
      setUser(person)
      setRefused(false)
      setError('')
    } catch (failure) {
      failed(failure)
    }
  }, [failed])

  useEffect(() => {
    void load()
  }, [load])
  useEffect(() => {
    const changed = () => {
      setTab(readTab())
      setFilter('')
    }
    addEventListener('hashchange', changed)
    return () => removeEventListener('hashchange', changed)
  }, [])

  const act: Act = async (work, done) => {
    setBusy(true)
    setError('')
    try {
      await work()
      if (done) toast(done)
      setData(await api<Overview>('admin'))
      return true
    } catch (failure) {
      failed(failure)
      return false
    } finally {
      setBusy(false)
    }
  }

  async function signIn() {
    setBusy(true)
    setError('')
    try {
      await signInWithPasskey()
      setAccount('')
      await load()
    } catch (failure) {
      const name = failure instanceof Error ? failure.name : ''
      if (name !== 'NotAllowedError' && name !== 'AbortError') setError(errorText(failure, 'Could not sign in'))
    } finally {
      setBusy(false)
    }
  }

  async function signOut() {
    try {
      const response = await fetch('/auth/logout', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: '{}',
      })
      if (!response.ok) throw new Error()
      if ('BroadcastChannel' in window) new BroadcastChannel('blacklodge-session').postMessage('logout')
      location.replace('/')
    } catch {
      setError('Could not sign out. Try again.')
    }
  }

  const words = filter.trim().toLowerCase()
  const teams =
    data?.teams.filter(
      team =>
        !words ||
        [team.name, ...team.members.map(person => person.name)].some(text => text.toLowerCase().includes(words)),
    ) ?? []
  const accounts =
    data?.accounts.filter(
      account =>
        !words ||
        [account.name, account.id, ...account.teams.map(team => team.name)].some(text =>
          text.toLowerCase().includes(words),
        ),
    ) ?? []

  return (
    <main className="workspace-wrap">
      <WorkspaceChrome>
        <div className="account">
          <a className="admin-back" href="/workspace/">
            Workspace
          </a>
          {user && data && (
            <HeaderMenu
              label={
                <>
                  <span className="account-label">{user.name}</span>
                  <span aria-hidden="true">⌄</span>
                </>
              }
            >
              {() => (
                <button type="button" onClick={() => void signOut()}>
                  Sign out
                </button>
              )}
            </HeaderMenu>
          )}
        </div>
      </WorkspaceChrome>
      <div className="workspace-content">
        <section className="workspace-panel admin">
          <h1 className="workspace-title">Admin</h1>
          {refused && (
            <>
              <p>This page opens only with the passkey of the site administrator.</p>
              <div className="actions">
                <button type="button" className="primary" disabled={busy} onClick={() => void signIn()}>
                  Sign in with passkey
                </button>
              </div>
            </>
          )}
          {error && <p role="alert">{error}</p>}
          {!data &&
            !refused &&
            (error ? (
              <button type="button" onClick={() => void load()}>
                Retry
              </button>
            ) : (
              <p role="status">Loading…</p>
            ))}
          {data && (
            <>
              <div className="actions">
                {tabs.map(item => (
                  <button
                    type="button"
                    key={item.id}
                    aria-pressed={tab === item.id}
                    onClick={() => {
                      history.replaceState(null, '', '#' + item.id)
                      setTab(item.id)
                      setFilter('')
                    }}
                  >
                    {item.label}
                    {item.id !== 'keys' && (
                      <>
                        {' '}
                        <span className="admin-count">{data[item.id].length}</span>
                      </>
                    )}
                  </button>
                ))}
              </div>
              {tab !== 'keys' && data[tab].length > 6 && (
                <input
                  className="admin-search"
                  aria-label="Search"
                  placeholder="Search by a name or a team"
                  value={filter}
                  onChange={event => setFilter(event.target.value)}
                />
              )}
              {tab === 'keys' ? (
                <Keys keys={data.keys} act={act} busy={busy} />
              ) : tab === 'teams' ? (
                <Teams teams={teams} act={act} busy={busy} />
              ) : (
                <Accounts accounts={accounts} me={user!.id} act={act} busy={busy} />
              )}
            </>
          )}
        </section>
      </div>
      <Toasts />
    </main>
  )
}

createRoot(document.getElementById('root')!).render(<Admin />)
