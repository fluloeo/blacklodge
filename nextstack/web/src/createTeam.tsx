import { useRef, useState } from 'react'
import { ApiError, api, errorText } from './api'
import { Contact, nobodyNamed } from './contact'

export type Workspace = { id: string; name: string; role: string; display_name?: string | null; closed?: boolean }

/** A new team needs a one-time key. Without any team this is the first thing a person sees after sign-in. */
export function CreateTeam({
  first,
  created,
  cancel,
  onExpired,
}: {
  first: boolean
  created: (team: Workspace) => void
  cancel: () => void
  onExpired: () => void
}) {
  const [name, setName] = useState('')
  const [key, setKey] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  // A repeated request after a lost answer returns the same team and does not need a second key.
  const request = useRef<{ name: string; id: string } | null>(null)

  async function create() {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      const label = name.trim()
      if (request.current?.name !== label) request.current = { name: label, id: crypto.randomUUID() }
      created(
        await api<Workspace>('workspaces', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'Idempotency-Key': request.current.id },
          body: JSON.stringify({ name: label, key: key.trim() }),
        }),
      )
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) onExpired()
      else setError(errorText(failure, 'Could not create the team'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="workspace-panel create-team">
      <h1 className="workspace-title">{first ? 'You have no team yet' : 'Create team'}</h1>
      {first && (
        <p>
          This site is open by invitation. If you would like to try it, write to <Contact where /> and you will get a
          key for your own team.
        </p>
      )}
      <form
        className="library-form"
        onSubmit={event => {
          event.preventDefault()
          void create()
        }}
      >
        <label>
          Team key{' '}
          <input
            value={key}
            onChange={event => setKey(event.target.value)}
            required
            maxLength={100}
            placeholder="BLACKLODGE-…"
            autoComplete="off"
            autoCapitalize="characters"
            spellCheck={false}
            autoFocus={!first}
          />
        </label>
        <label>
          Team name <input value={name} onChange={event => setName(event.target.value)} required maxLength={80} />
        </label>
        {error && <p role="alert">{error}</p>}
        <div className="actions">
          <button type="submit" className="primary" disabled={busy || !name.trim() || !key.trim()}>
            Create team
          </button>
          {!first && (
            <button type="button" onClick={cancel}>
              Cancel
            </button>
          )}
        </div>
      </form>
      <p>
        {first ? (
          'Is your team already here? Ask it for an invite link, then no key is needed.'
        ) : (
          <>
            A key works once. To get one, write to <Contact where />.
          </>
        )}
      </p>
      {first && nobodyNamed && (
        <p>
          Is this site yours? Add a passkey in the menu under your name, then make a team key in the administrator
          panel. The steps are in docs/self-hosting.md.
        </p>
      )}
    </section>
  )
}
