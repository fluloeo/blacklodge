import { useCallback, useEffect, useState } from 'react'
import { ApiError, api, errorText, write } from './api'
import { ConfirmButton } from './autosave'
import { Dialog } from './dialog'
import { toast } from './toast'
import { day } from './when'

type Entry = { id: number; scheduled_at: number; state: string; stay: number; go: number; things: number }

/** Past meetings are deleted here and only by the owner of the team: on the main page one press could lose everybody's tasks. */
export function JournalCleaner({ path, close, onExpired }: { path: string; close: () => void; onExpired: () => void }) {
  const [past, setPast] = useState<Entry[] | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const fail = useCallback(
    (failure: unknown) => {
      if (failure instanceof ApiError && failure.status === 401) onExpired()
      else setError(errorText(failure))
    },
    [onExpired],
  )
  const load = useCallback(async () => {
    try {
      setPast(await api<Entry[]>(path + '/journal'))
      setError('')
    } catch (failure) {
      fail(failure)
    }
  }, [path, fail])
  useEffect(() => {
    void load()
  }, [load])

  async function remove(work: () => Promise<unknown>, done: string) {
    setBusy(true)
    try {
      await work()
      toast(done)
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) onExpired()
      else toast(errorText(failure))
    }
    await load()
    setBusy(false)
  }
  const lost = past?.reduce((sum, entry) => sum + entry.go, 0) ?? 0

  return (
    <Dialog className="small-dialog journal-cleaner" label="Journal of meetings" close={close}>
      <h2>Journal of meetings</h2>
      <p>
        Past meetings are deleted for everybody and for good. Tasks that are on Roadmap stay there with everything
        attached to them, the others go with their meeting.
      </p>
      {error && <p role="alert">{error}</p>}
      {!past && !error && <p role="status">Loading…</p>}
      {past?.length === 0 && <p>The journal is empty.</p>}
      <ul className="members">
        {past?.map(meeting => {
          const { stay, go, things, state } = meeting
          return (
            <li key={meeting.id}>
              <span>
                <strong>{day(new Date(meeting.scheduled_at).toISOString())}</strong>
                <small>
                  {[
                    stay && `${stay} stay on Roadmap`,
                    go &&
                      `${go} deleted with it` +
                        (things
                          ? `, with ${things} ${things === 1 ? 'result, file or link' : 'results, files and links'}`
                          : ''),
                  ]
                    .filter(Boolean)
                    .join(' · ') || 'no tasks'}
                </small>
              </span>
              <ConfirmButton
                label={'Delete the meeting of ' + day(new Date(meeting.scheduled_at).toISOString())}
                disabled={busy}
                run={() =>
                  void remove(
                    () => write(path + '/meetings/' + meeting.id, { state }, 'DELETE'),
                    'Removed from the journal.',
                  )
                }
              />
            </li>
          )
        })}
      </ul>
      {past && past.length > 1 && (
        <div className="actions">
          <ConfirmButton
            className=""
            label="Delete all past meetings"
            disabled={busy}
            ask={lost ? `Delete all, with ${lost} ${lost === 1 ? 'task' : 'tasks'}?` : 'Delete all?'}
            run={() =>
              void remove(
                () =>
                  write(path + '/journal/clear', {
                    meetings: Object.fromEntries(past.map(entry => [entry.id, entry.state])),
                  }),
                'The journal is empty.',
              )
            }
          >
            Delete all
          </ConfirmButton>
        </div>
      )}
    </Dialog>
  )
}
