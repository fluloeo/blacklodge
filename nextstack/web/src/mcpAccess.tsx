import { useState } from 'react'
import { AgentList, type Rights, RightsFields, useAgents } from './agents'
import { ApiError, write } from './api'
import { toast } from './toast'

const none: Rights = {
  can_update_tasks: false,
  can_edit_meetings: false,
  can_edit_library: false,
  can_edit_notion: false,
  can_choose_notion: false,
  can_delete: false,
}

export function McpAccess({
  teamId,
  teamName,
  manages,
  onExpired,
}: {
  teamId: string
  teamName: string
  manages: boolean
  onExpired: () => void
}) {
  const base = 'workspaces/' + teamId
  const { agents, error, load, change: manage, base: path } = useAgents(teamId, onExpired)
  const [label, setLabel] = useState('')
  const [allowed, setAllowed] = useState(none)
  const [issued, setIssued] = useState<{ token: string } | null>(null)
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const endpoint = location.origin + '/api/v2/' + base + '/mcp'

  function copy(text: string) {
    navigator.clipboard.writeText(text).then(
      () => toast('Copied'),
      () => setMessage('The browser did not let it copy. Select the text and copy it by hand.'),
    )
  }

  async function change(operation: () => Promise<void>) {
    if (busy) return
    setBusy(true)
    setMessage('')
    try {
      await operation()
      await load()
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) onExpired()
      else setMessage(error instanceof Error ? error.message : 'Could not update MCP access')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="workspace-panel mcp-access">
      <h2 className="workspace-title">MCP access</h2>
      <p>
        A program such as Claude Code can work with {teamName} in your name. It reads what you see. What else it may do,
        you choose here.
      </p>
      {message && <p role="alert">{message}</p>}
      {issued ? (
        <div className="mcp-card">
          <p>The token is shown only once. Copy it now.</p>
          <input
            type="password"
            aria-label="MCP token"
            readOnly
            value={issued.token}
            onFocus={event => event.currentTarget.select()}
          />
          <div className="actions">
            <button
              type="button"
              onClick={() =>
                copy(
                  `claude mcp add --transport http blacklodge ${endpoint} --header "Authorization: Bearer ${issued.token}"`,
                )
              }
            >
              Copy command for Claude Code
            </button>
            <button type="button" onClick={() => copy(issued.token)}>
              Copy token
            </button>
            <button type="button" onClick={() => setIssued(null)}>
              Done
            </button>
          </div>
          <small>
            Claude in the browser: add a custom connector with the address below, choose <b>API key</b> for the sign-in
            and paste the token. It then works on the phone, too.
            <br />
            Other programs send it in the header “Authorization: Bearer …”.
          </small>
        </div>
      ) : (
        <form
          className="mcp-card"
          onSubmit={event => {
            event.preventDefault()
            void change(async () => {
              setIssued(await write<{ token: string }>(base + '/mcp-grants', { label: label.trim(), ...allowed }))
              setLabel('')
              setAllowed(none)
            })
          }}
        >
          <input
            required
            maxLength={80}
            aria-label="Name of the agent"
            placeholder="Name, such as Claude Code"
            value={label}
            onChange={event => setLabel(event.target.value)}
          />
          <RightsFields value={allowed} change={setAllowed} manages={manages} />
          <button type="submit" disabled={busy || !label.trim()}>
            Create token
          </button>
        </form>
      )}
      <p className="mcp-address">
        <span>Address</span> <code>{endpoint}</code>
        <button type="button" className="quiet" onClick={() => copy(endpoint)}>
          Copy
        </button>
      </p>
      {error && (
        <p role="alert">
          {error}{' '}
          <button type="button" onClick={() => void load()}>
            Refresh
          </button>
        </p>
      )}
      {agents?.some(agent => agent.mine) && (
        <>
          <h3>Your agents</h3>
          <AgentList agents={agents.filter(agent => agent.mine)} base={path} change={manage} manages={manages} />
        </>
      )}
    </section>
  )
}
