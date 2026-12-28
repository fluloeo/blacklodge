import { useRef, useState } from 'react'
import { ApiError, api, errorText, write } from './api'
import { ConfirmButton } from './autosave'
import { Picker } from './choice'
import { Dialog } from './dialog'
import { AskName, Menu } from './menu'
import { fileUrl } from './server'
import { ShowFrame } from './showFrame'
import { toast } from './toast'

export type Visualization = { id: number; title: string; revision: number }
type Version = { revision: number; current: boolean; edited_by: string; happened_at: number; note: string }
const when = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })

/** The method visualization plays right in the article, sealed off from the rest of the site. */
export function Visualizations({
  path,
  items,
  changed,
  onExpired,
}: {
  path: string
  items: Visualization[]
  changed: () => Promise<unknown>
  onExpired: () => void
}) {
  const [selected, setSelected] = useState<number | null>(null)
  const [plays, setPlays] = useState(0)
  const [renaming, setRenaming] = useState(false)
  const [versions, setVersions] = useState<Version[] | null>(null)
  const [viewed, setViewed] = useState<number | null>(null)
  const [busy, setBusy] = useState(false)
  const [options, setOptions] = useState(false)
  const [removing, setRemoving] = useState(false)
  const more = useRef<HTMLButtonElement>(null)
  const file = useRef<HTMLInputElement>(null)
  const replacing = useRef<Visualization | null>(null)
  const frame = useRef<HTMLIFrameElement>(null)
  const current = items.find(item => item.id === selected) ?? items[0]

  async function run(operation: () => Promise<unknown>, done: string) {
    if (busy) return
    setBusy(true)
    try {
      await operation()
      toast(done)
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) return onExpired()
      toast(errorText(error, 'Could not save the visualization'))
    } finally {
      setVersions(null)
      setViewed(null)
      await changed()
      setBusy(false)
    }
  }

  function choose(target: Visualization | null) {
    replacing.current = target
    file.current?.click()
  }

  function upload(html: File) {
    const target = replacing.current
    if (!/\.html?$/i.test(html.name) && !html.type.includes('html')) return toast('A visualization is one .html file')
    if (html.size > 100 * 1024 * 1024) return toast('An HTML file can be up to 100 MB')
    toast('Uploading the visualization…')
    const title =
      html.name
        .replace(/\.html?$/i, '')
        .replace(/[_-]+/g, ' ')
        .trim()
        .slice(0, 120) || 'Method'
    const metadata = target
      ? { revision: target.revision, note: 'replaced' }
      : { title, request_id: crypto.randomUUID() }
    void run(
      async () => {
        const saved = await api<{ id?: number }>(path + (target ? '/' + target.id : ''), {
          method: target ? 'PUT' : 'POST',
          body: html,
          headers: {
            'Content-Type': 'text/html',
            'X-Visualization-Metadata': encodeURIComponent(JSON.stringify(metadata)),
          },
        })
        if (saved.id) setSelected(saved.id)
      },
      target ? 'Visualization replaced' : 'Visualization added',
    )
  }

  async function toggleHistory() {
    if (versions) {
      setVersions(null)
      setViewed(null)
      return
    }
    try {
      setVersions(await api<Version[]>(path + '/' + current.id + '/versions'))
    } catch (error) {
      toast(errorText(error))
    }
  }

  const input = (
    <input
      ref={file}
      type="file"
      accept=".html,.htm,text/html"
      hidden
      aria-label="Visualization file"
      onChange={event => {
        const html = event.target.files?.[0]
        event.target.value = ''
        if (html) upload(html)
      }}
    />
  )
  if (!current)
    return (
      <div className="visualization none">
        <b>No method visualization yet</b>
        <span>
          One HTML file that animates how the method works. It plays here, sealed off from the rest of the site.
        </span>
        <button type="button" disabled={busy} onClick={() => choose(null)}>
          Add visualization
        </button>
        {input}
      </div>
    )

  const revision = viewed ?? current.revision
  const remove = () => void run(() => write(path + '/' + current.id, {}, 'DELETE'), 'Visualization removed')
  return (
    <div className="visualization">
      <div className="bar">
        {items.map(item => (
          <button
            type="button"
            key={item.id}
            aria-pressed={item.id === current.id}
            onClick={() => {
              setSelected(item.id)
              setVersions(null)
              setViewed(null)
            }}
          >
            {item.title}
          </button>
        ))}
        <span className="space" />
        <button type="button" title="Play from the start" aria-label="Restart" onClick={() => setPlays(plays + 1)}>
          ↺ <span>Restart</span>
        </button>
        <button
          type="button"
          aria-label="Full screen"
          onClick={() => {
            const open = frame.current?.requestFullscreen
            if (open) open.call(frame.current).catch(() => toast('Full screen is not available here'))
            else window.open(path && frame.current?.src, '_blank', 'noopener')
          }}
        >
          ⛶ <span>Full screen</span>
        </button>
        <button
          type="button"
          className="bar-more"
          ref={more}
          disabled={busy}
          aria-label="Presentation: options"
          aria-haspopup="menu"
          aria-expanded={options}
          onClick={() => setOptions(!options)}
        >
          ⋯
        </button>
        {options && (
          <Menu
            anchor={more.current!}
            label="Presentation"
            close={() => setOptions(false)}
            items={[
              { label: 'Rename…', run: () => setRenaming(true) },
              { label: 'Replace…', run: () => choose(current) },
              { label: versions ? 'Hide history' : 'History', run: () => void toggleHistory() },
              { label: 'Add another…', run: () => choose(null) },
              null,
              { label: 'Remove…', run: () => setRemoving(true) },
            ]}
          />
        )}
        <span className="bar-rest">
          <button type="button" disabled={busy} onClick={() => setRenaming(true)}>
            Rename
          </button>
          <button type="button" disabled={busy} onClick={() => choose(current)}>
            Replace
          </button>
          <button type="button" aria-expanded={Boolean(versions)} onClick={() => void toggleHistory()}>
            History
          </button>
          <ConfirmButton
            className=""
            label="Remove visualization"
            ask="Remove for everyone?"
            disabled={busy}
            run={remove}
          >
            Remove
          </ConfirmButton>
          <button type="button" disabled={busy} onClick={() => choose(null)}>
            + Add
          </button>
        </span>
      </div>
      {versions && (
        <div className="bar">
          <Picker
            label="Version"
            value={revision}
            change={setViewed}
            options={versions.map(item => ({
              value: item.revision,
              label: [
                item.current ? 'Now' : 'rev ' + item.revision,
                item.edited_by,
                when.format(item.happened_at),
                item.note,
              ]
                .filter(Boolean)
                .join(' · '),
            }))}
          />
          {revision !== current.revision && (
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                void run(
                  () => write(path + '/' + current.id + '/restore', { revision: current.revision, version: revision }),
                  'Version restored',
                )
              }
            >
              Restore this version
            </button>
          )}
        </div>
      )}
      <ShowFrame
        ref={frame}
        key={current.id + ':' + revision + ':' + plays}
        title={current.title}
        src={fileUrl(`${path}/${current.id}/versions/${revision}`)}
        sandbox="allow-scripts allow-pointer-lock allow-downloads"
        allow="fullscreen"
      />
      {input}
      {removing && (
        <Dialog className="small-dialog" label="Remove the presentation" close={() => setRemoving(false)}>
          <h2>Remove “{current.title}”?</h2>
          <p>It goes away for everyone.</p>
          <div className="actions">
            <button
              type="button"
              onClick={() => {
                setRemoving(false)
                remove()
              }}
            >
              Remove
            </button>
            <button type="button" onClick={() => setRemoving(false)}>
              Cancel
            </button>
          </div>
        </Dialog>
      )}
      {renaming && (
        <AskName
          title="Rename the visualization"
          value={current.title}
          max={120}
          close={() => setRenaming(false)}
          save={title => void run(() => write(path + '/' + current.id, { title }, 'PATCH'), 'Visualization renamed')}
        />
      )}
    </div>
  )
}
