import { useCallback, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import './style.css'
import { ApiError, api, errorText, lastSeen, readAhead, setAccount, write } from './api'
import { Contact } from './contact'
import { CreateTeam, type Workspace } from './createTeam'
import { setDraftOwner } from './drafts.mjs'
import { Home } from './home'
import { TaskLibrary } from './library'
import { McpAccess } from './mcpAccess'
import { Members } from './members'
import { AskName } from './menu'
import { Notion } from './notion'
import { GraphView } from './paperGraph'
import { Passkeys } from './passkeys'
import { RoadmapView } from './roadmap'
import { leavePaper, navigate, useRoute } from './route'
import { Notice, real } from './server'
import { Toasts, toast } from './toast'
import { HeaderMenu, WorkspaceChrome, WorkspaceRail } from './workspaceChrome'

type Identity = { id: string; name: string; accounts_admin: boolean }
function InviteScreen({
  token,
  joined,
  onExpired,
}: {
  token: string
  joined: (id: string) => void
  onExpired: () => void
}) {
  const [name, setName] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    let current = true
    write<{ name: string }>('invitations/preview', { token })
      .then(data => {
        if (current) setName(data.name)
      })
      .catch(error => {
        if (!current) return
        if (error.status === 401) onExpired()
        else setError(error.message)
      })
    return () => {
      current = false
    }
  }, [token, onExpired])

  async function accept() {
    setBusy(true)
    setError('')
    try {
      const result = await write<{ workspace_id: string }>('invitations/accept', { token })
      joined(result.workspace_id)
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) onExpired()
      else setError(error instanceof Error ? error.message : 'Could not join the team')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section>
      <h1>{name ? 'Join ' + name : 'Team invitation'}</h1>
      {error && <p role="alert">{error}</p>}
      {name && (
        <button type="button" disabled={busy} onClick={() => void accept()}>
          Join team
        </button>
      )}
      {!name && !error && <p role="status">Checking invitation…</p>}{' '}
      <button type="button" onClick={() => joined('')}>
        Back to teams
      </button>
    </section>
  )
}

function initialInvite() {
  const match = location.hash.match(/^#invite\/([A-Za-z0-9_-]{43})$/)
  try {
    if (match) sessionStorage.setItem('blacklodge-invite', match[1])
    return match?.[1] ?? sessionStorage.getItem('blacklodge-invite') ?? ''
  } catch {
    return match?.[1] ?? ''
  }
}

// Sign-in happens on another page. Come back to the article or section that was asked for.
const RETURN_KEY = 'blacklodge-return'

function rememberPlace() {
  try {
    sessionStorage.setItem(RETURN_KEY, location.search + location.hash)
  } catch {
    /* storage unavailable */
  }
}

function restorePlace() {
  try {
    const place = sessionStorage.getItem(RETURN_KEY)
    sessionStorage.removeItem(RETURN_KEY)
    if (place && /^[?#]/.test(place) && !location.hash && !location.search) {
      history.replaceState(null, '', location.pathname + place)
    }
  } catch {
    /* storage unavailable */
  }
}

restorePlace()

// The sign-in screen returns people who are signed in to this page. If the two ever disagree, stop here and do not go round.
let leaving = false
function goToSignIn() {
  if (leaving) return true
  try {
    const last = Number(sessionStorage.getItem('blacklodge-sign-in'))
    sessionStorage.setItem('blacklodge-sign-in', String(Date.now()))
    if (Date.now() - last < 10_000) return false
  } catch {
    return false
  }
  leaving = true
  location.replace('/#workspace')
  return true
}

const sessions = 'BroadcastChannel' in window ? new BroadcastChannel('blacklodge-session') : null

function App() {
  const [state, setState] = useState<{ user: Identity; teams: Workspace[] } | null>(null)
  const route = useRoute()
  const screen = route.view
  const [error, setError] = useState('')
  const [expired, setExpired] = useState(false)
  const [attempt, retry] = useState(0)
  const [invite, setInvite] = useState(initialInvite)
  const [passkeys, setPasskeys] = useState(false)
  const [renaming, setRenaming] = useState(false)
  const [selectedTask, setSelectedTask] = useState<string | null>(null)
  const [roadTask, setRoadTask] = useState<string | null>(null) // a task to show on Roadmap, until somebody leaves it
  const showOnRoadmap = useCallback((id: string) => {
    setSelectedTask(null)
    setRoadTask(id)
    navigate({ view: 'roadmap' }, { replace: true })
  }, [])
  useEffect(() => {
    if (screen !== 'roadmap') setRoadTask(null)
  }, [screen])
  const [blocked, setBlocked] = useState(false)
  const [onExpired] = useState(() => () => {
    rememberPlace()
    if (!goToSignIn()) setExpired(true)
  })
  const teams = state?.teams ?? []
  // A link names its team. An article with the same number in another team is another article, so nothing opens instead.
  const closed = Boolean(route.team) && !teams.some(team => team.id === route.team)
  const wanted = closed
    ? undefined
    : (teams.find(team => team.id === route.team) ??
      teams.find(team => team.role === 'owner' && !team.closed) ??
      teams.find(team => !team.closed) ??
      teams[0])
  const selected = wanted && !wanted.closed ? wanted.id : ''

  // Links stay unambiguous for people in several teams.
  useEffect(() => {
    if (selected && !invite && teams.length > 1 && route.team !== selected)
      navigate(route, { team: selected, replace: true })
  }, [selected, invite, teams.length, route])

  // Signing out in another tab closes this one too, and "Back" never shows a page of a closed session.
  useEffect(() => {
    const signedOut = () => location.reload()
    const restored = (event: PageTransitionEvent) => {
      if (event.persisted) location.reload()
    }
    sessions?.addEventListener('message', signedOut)
    addEventListener('pageshow', restored)
    return () => {
      sessions?.removeEventListener('message', signedOut)
      removeEventListener('pageshow', restored)
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    const options = { signal: controller.signal }
    Promise.all([api<Identity>('me', options), api<Workspace[]>('workspaces', options)])
      .then(([user, teams]) => {
        if (controller.signal.aborted) return
        setAccount(user.id)
        setDraftOwner(user.id, !real)
        setState({ user, teams })
      })
      .catch(error => {
        if (controller.signal.aborted) return
        if (error.status === 401) onExpired()
        else if (error.status === 403) setBlocked(true)
        else setError(error.message)
      })
    return () => controller.abort()
  }, [attempt, onExpired])

  useEffect(() => {
    if (!selected || invite || expired) return
    write('workspaces/' + selected + '/enter').catch(error => {
      if (error.status === 401) onExpired()
      else if (error.status === 404 || error.status === 403) retry(value => value + 1)
    })
  }, [selected, invite, expired, onExpired])

  // Once this tab is full, the others are read quietly, so they open without waiting.
  const role = teams.find(team => team.id === selected)?.role
  useEffect(() => {
    if (!selected || invite || expired) return
    let left = false
    const team = 'workspaces/' + selected,
      stopped = () => left
    const timer = window.setTimeout(async () => {
      await readAhead(
        [
          '/tasks',
          '/meetings',
          '/roadmap',
          '/task-assignees',
          '/library',
          '/library/graph',
          '/notion',
          ...(role === 'owner' || role === 'admin' ? ['/members', '/invites', '/limits'] : []),
        ].map(path => team + path),
        stopped,
      )
      const page = lastSeen<{ pages: { id: string }[] }>(team + '/notion')?.pages[0]
      if (page) await readAhead([team + '/notion/pages/' + page.id], stopped)
    }, 1500)
    return () => {
      left = true
      window.clearTimeout(timer)
    }
  }, [selected, role, invite, expired])

  async function finishInvite(id: string) {
    if (id) {
      try {
        const teams = await api<Workspace[]>('workspaces') // the new team must be known before its address opens
        setState(current => current && { ...current, teams })
      } catch {
        retry(value => value + 1)
      }
    }
    try {
      sessionStorage.removeItem('blacklodge-invite')
    } catch {
      /* storage unavailable */
    }
    navigate({ view: 'tasks' }, { team: id || undefined, replace: true })
    setInvite('')
  }

  function openTeam(id: string) {
    setSelectedTask(null)
    navigate({ view: 'tasks' }, { team: id })
  }

  async function signOut() {
    try {
      const response = await fetch('/auth/logout', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: '{}',
      })
      if (!response.ok) throw new Error()
      sessions?.postMessage('logout')
      location.replace('/')
    } catch {
      setError('Could not sign out. Try again.')
    }
  }

  if (expired)
    return (
      <main className="starting">
        <p>{invite ? 'Sign in to accept the invitation.' : 'Sign in to open your teams.'}</p>
        <a href="/#workspace">Sign in</a>
      </main>
    )
  if (blocked)
    return (
      <main className="workspace-wrap">
        <WorkspaceChrome>
          <div className="account" />
        </WorkspaceChrome>
        <div className="workspace-content">
          <section className="workspace-panel">
            <h1 className="workspace-title">This account is blocked</h1>
            <p>
              The site administrator has blocked it. Questions: <Contact where />.
            </p>
            {error && <p role="alert">{error}</p>}
            <div className="actions">
              <button type="button" onClick={() => void signOut()}>
                Sign out
              </button>
            </div>
          </section>
        </div>
      </main>
    )
  if (!state)
    return (
      <main className="starting">
        {error ? (
          <>
            <p role="alert">{error}</p>
            <button
              type="button"
              onClick={() => {
                setError('')
                retry(value => value + 1)
              }}
            >
              Retry
            </button>
          </>
        ) : (
          <p role="status" className="late">
            Loading workspace…
          </p>
        )}
      </main>
    )

  const workspace = state.teams.find(team => team.id === selected)
  const admin = workspace && ['owner', 'admin'].includes(workspace.role)
  return (
    <main className="workspace-wrap">
      <WorkspaceChrome>
        <div className="account">
          {teams.length > 0 && (
            <HeaderMenu
              label={
                <>
                  <span className="team-mark" aria-hidden="true" />
                  <span className="account-label">{wanted?.name ?? 'Teams'}</span>
                  <span aria-hidden="true">⌄</span>
                </>
              }
            >
              {close => (
                <>
                  {state.teams.map(team => (
                    <button
                      type="button"
                      key={team.id}
                      aria-current={team.id === wanted?.id ? 'true' : undefined}
                      onClick={() => {
                        close()
                        openTeam(team.id)
                      }}
                    >
                      <span>{team.name}</span>
                      <small>{team.closed ? 'closed' : team.role}</small>
                    </button>
                  ))}
                  {workspace?.role === 'owner' && (
                    <button
                      type="button"
                      onClick={() => {
                        close()
                        setRenaming(true)
                      }}
                    >
                      Rename team…
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => {
                      close()
                      setError('')
                      navigate({ view: 'create' })
                    }}
                  >
                    Create team
                  </button>
                </>
              )}
            </HeaderMenu>
          )}
          <HeaderMenu
            label={
              <>
                <span className="account-label">{workspace?.display_name ?? state.user.name}</span>
                <span aria-hidden="true">⌄</span>
              </>
            }
          >
            {close => (
              <>
                {workspace && (
                  <button
                    type="button"
                    onClick={() => {
                      close()
                      navigate({ view: 'mcp' })
                    }}
                  >
                    MCP access
                  </button>
                )}
                {real && (
                  <button
                    type="button"
                    onClick={() => {
                      close()
                      setPasskeys(true)
                    }}
                  >
                    Passkeys…
                  </button>
                )}
                {state.user.accounts_admin && <a href="/admin">Admin</a>}
                {real && (
                  <button
                    type="button"
                    onClick={() => {
                      close()
                      void signOut()
                    }}
                  >
                    Sign out
                  </button>
                )}
              </>
            )}
          </HeaderMenu>
        </div>
      </WorkspaceChrome>
      {workspace && !invite && screen !== 'create' && <WorkspaceRail view={screen} isAdmin={Boolean(admin)} />}
      <div className="workspace-content">
        {Notice && <Notice />}
        {passkeys && <Passkeys close={() => setPasskeys(false)} />}
        {renaming && workspace && (
          <AskName
            title="Rename team"
            value={workspace.name}
            max={80}
            close={() => setRenaming(false)}
            save={name => {
              write('workspaces/' + workspace.id, { name }, 'PATCH')
                .then(
                  () => toast('The team has a new name'),
                  failure => {
                    if (failure instanceof ApiError && failure.status === 401) onExpired()
                    else toast(errorText(failure, 'Could not rename the team'))
                  },
                )
                .finally(() => retry(value => value + 1))
            }}
          />
        )}
        {error && <p role="alert">{error}</p>}
        {invite ? (
          <InviteScreen token={invite} joined={finishInvite} onExpired={onExpired} />
        ) : screen === 'create' || (!closed && !wanted) ? (
          <CreateTeam
            first={teams.length === 0}
            cancel={() => navigate({ view: 'tasks' })}
            onExpired={onExpired}
            created={team => {
              setState(
                current =>
                  current && { ...current, teams: [...current.teams.filter(other => other.id !== team.id), team] },
              )
              navigate({ view: 'tasks' }, { team: team.id })
              retry(value => value + 1)
            }}
          />
        ) : workspace ? (
          admin && screen === 'members' ? (
            <Members
              key={workspace.id}
              team={workspace}
              onExpired={onExpired}
              refreshTeams={() => retry(value => value + 1)}
              onRoadmap={showOnRoadmap}
            />
          ) : screen === 'mcp' ? (
            <McpAccess
              key={workspace.id}
              teamId={workspace.id}
              teamName={workspace.name}
              manages={Boolean(admin)}
              onExpired={onExpired}
            />
          ) : screen === 'notion' ? (
            <Notion
              key={workspace.id}
              teamId={workspace.id}
              role={workspace.role}
              page={route.page}
              part={route.part}
              onExpired={onExpired}
              openTask={id => {
                setSelectedTask(id)
                navigate({ view: 'tasks' })
              }}
            />
          ) : screen === 'roadmap' ? (
            <RoadmapView key={workspace.id + roadTask} teamId={workspace.id} task={roadTask} onExpired={onExpired} />
          ) : screen === 'graph' ? (
            <GraphView
              key={workspace.id}
              path={'workspaces/' + workspace.id}
              selected={route.paper}
              other={route.part ? Number(route.part) : null}
              canIndex={Boolean(admin)}
              onExpired={onExpired}
            />
          ) : screen === 'library' ? (
            <TaskLibrary
              key={workspace.id}
              path={'workspaces/' + workspace.id}
              selected={route.paper}
              mode={route.mode}
              onExpired={onExpired}
              openPaper={id => {
                if (id === null) leavePaper()
                else navigate({ view: 'library', paper: id })
              }}
              openTask={id => {
                setSelectedTask(id)
                navigate({ view: 'tasks' })
              }}
            />
          ) : (
            <Home
              key={workspace.id}
              teamId={workspace.id}
              onExpired={onExpired}
              selectedTask={selectedTask}
              selectTask={setSelectedTask}
              onRoadmap={showOnRoadmap}
            />
          )
        ) : closed ? (
          <section className="workspace-panel closed-team">
            <h1 className="workspace-title">This team is not open to you</h1>
            <p>
              The link leads to a team that you are not in, or access to it was withdrawn. Ask its owner for an invite.
            </p>
            {teams.length > 0 && (
              <>
                <p>Your teams:</p>
                <div className="actions">
                  {teams.map(team => (
                    <button type="button" key={team.id} onClick={() => openTeam(team.id)}>
                      {team.name}
                    </button>
                  ))}
                </div>
              </>
            )}
          </section>
        ) : (
          <section className="workspace-panel closed-team">
            <h1 className="workspace-title">{wanted?.name} is closed</h1>
            <p>
              The site administrator has closed this team. Nothing is deleted, and it comes back as it was once the team
              is open again. Questions: <Contact where />.
            </p>
          </section>
        )}
      </div>
      <footer className="site-version" title="Version of the site">
        v{__VERSION__}
      </footer>
      <Toasts />
    </main>
  )
}

createRoot(document.getElementById('root')!).render(<App />)
