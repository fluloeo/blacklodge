import { useEffect, useState } from 'react'
import { errorText } from './api'
import { Dialog } from './dialog'
import { toast } from './toast'

type Passkey = { id: string; label: string; created_at: number; used_at: number | null }

const supported = () => Boolean(window.PublicKeyCredential && navigator.credentials && window.isSecureContext)

function encode(buffer: ArrayBuffer) {
  return btoa(String.fromCharCode(...new Uint8Array(buffer)))
    .replace(/\+/g, '-')
    .replace(/\//g, '_')
    .replace(/=+$/, '')
}

function decode(text: string) {
  const padded = text.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - (text.length % 4)) % 4)
  return Uint8Array.from(atob(padded), char => char.charCodeAt(0))
}

async function post<T>(path: string, body: object = {}): Promise<T> {
  const response = await fetch('/auth/passkey/' + path, {
    method: 'POST',
    cache: 'no-store',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  const data = await response.json().catch(() => ({}))
  // Only people of the main Notion workspace have the kind of session that keys belong to.
  if (response.status === 401 && !path.startsWith('login'))
    throw new Error(
      'Passkeys are for people of the main Notion workspace of this site, after they sign in with Notion. Everybody else signs in with Notion',
    )
  if (!response.ok) throw new Error(data.error || 'The sign-in service did not answer')
  return data
}

function deviceName() {
  const agent = navigator.userAgent
  if (/iPhone/.test(agent)) return 'iPhone'
  if (/iPad/.test(agent) || (/Macintosh/.test(agent) && navigator.maxTouchPoints > 1)) return 'iPad'
  return ['Mac', 'Android', 'Windows', 'Linux'].find(name => agent.includes(name)) ?? 'This device'
}

type CreationOptions = Omit<PublicKeyCredentialCreationOptions, 'challenge' | 'user' | 'excludeCredentials'> & {
  challenge: string
  user: { id: string; name: string; displayName: string }
  excludeCredentials: { id: string; type: 'public-key' }[]
}

async function register() {
  const options = await post<CreationOptions>('register/options')
  const credential = (await navigator.credentials.create({
    publicKey: {
      ...options,
      challenge: decode(options.challenge),
      user: { ...options.user, id: decode(options.user.id) },
      excludeCredentials: options.excludeCredentials.map(item => ({ ...item, id: decode(item.id) })),
    },
  })) as PublicKeyCredential
  const response = credential.response as AuthenticatorAttestationResponse
  return post<{ passkeys: Passkey[] }>('register', {
    id: credential.id,
    label: deviceName(),
    response: {
      clientDataJSON: encode(response.clientDataJSON),
      attestationObject: encode(response.attestationObject),
    },
  })
}

/** Sign in with a passkey without leaving the page. */
export async function signInWithPasskey() {
  if (!supported()) throw new Error('Passkeys are unavailable in this browser')
  const options = await post<{ challenge: string }>('login/options')
  const credential = (await navigator.credentials.get({
    publicKey: { ...options, challenge: decode(options.challenge) },
  })) as PublicKeyCredential
  const response = credential.response as AuthenticatorAssertionResponse
  await post('login', {
    id: credential.id,
    response: {
      clientDataJSON: encode(response.clientDataJSON),
      authenticatorData: encode(response.authenticatorData),
      signature: encode(response.signature),
      userHandle: response.userHandle ? encode(response.userHandle) : null,
    },
  })
}

const day = (time: number | null) =>
  time ? new Date(time).toLocaleDateString('en-GB', { dateStyle: 'medium' }) : 'never'

export function Passkeys({ close }: { close: () => void }) {
  const [keys, setKeys] = useState<Passkey[] | null>(null)
  const [asking, setAsking] = useState('')
  const [error, setError] = useState('')
  useEffect(() => {
    post<{ passkeys: Passkey[] }>('list')
      .then(data => setKeys(data.passkeys))
      .catch(failure => setError(errorText(failure)))
  }, [])

  async function add() {
    try {
      setKeys((await register()).passkeys)
      toast('Passkey added. Next time: Sign in with passkey')
    } catch (failure) {
      const name = failure instanceof Error ? failure.name : ''
      if (name === 'InvalidStateError') toast('This device already has a passkey for blacklodge')
      else if (name !== 'NotAllowedError' && name !== 'AbortError')
        toast(errorText(failure, 'Could not add the passkey'))
    }
  }

  async function remove(id: string) {
    if (asking !== id) return setAsking(id)
    try {
      setKeys((await post<{ passkeys: Passkey[] }>('delete', { id })).passkeys)
      toast('Passkey removed. Other devices that signed in with it are signed out')
    } catch (failure) {
      toast(errorText(failure))
    }
  }

  async function leaveOthers() {
    if (asking !== 'others') return setAsking('others')
    setAsking('')
    try {
      const response = await fetch('/auth/logout', {
        method: 'POST',
        cache: 'no-store',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ others: true }),
      })
      if (!response.ok) throw new Error('The sign-in service did not answer')
      toast('Other devices are signed out')
    } catch (failure) {
      toast(errorText(failure))
    }
  }

  return (
    <Dialog label="Passkeys" className="small-dialog" close={close}>
      <h2>Passkeys</h2>
      <p>
        Sign in with Face ID, Touch ID or the device PIN instead of Notion. On Apple devices a passkey syncs through
        iCloud Keychain to your other devices.
      </p>
      {error && <p role="alert">{error}</p>}
      {keys?.length === 0 && <p>No passkeys yet.</p>}
      <ul className="members">
        {keys?.map(key => (
          <li key={key.id} className="sectionHead">
            <span>
              {key.label}
              <small>
                added {day(key.created_at)} · used {day(key.used_at)}
              </small>
            </span>
            <button type="button" onClick={() => void remove(key.id)}>
              {asking === key.id ? 'Remove?' : 'Remove'}
            </button>
          </li>
        ))}
      </ul>
      <p>
        <small>
          Removing a key stops it from working on the site and signs out other devices that used it. The device may
          still list it until you delete it there too.
        </small>
      </p>
      <div className="actions">
        {keys && supported() && (
          <button type="button" onClick={() => void add()}>
            Add a passkey
          </button>
        )}
        <button type="button" onClick={() => void leaveOthers()}>
          {asking === 'others' ? 'Sign them all out?' : 'Sign out other devices'}
        </button>
      </div>
    </Dialog>
  )
}
