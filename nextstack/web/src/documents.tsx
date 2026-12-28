import { useEffect, useRef, useState } from 'react'
import { ApiError, api, errorText, write } from './api'
import { dropDraft, keepDraft, readDraft } from './drafts.mjs'
import { fileUrl, statics } from './server'
import { placeToasts, toast } from './toast'

// The Markdown editor and the PDF reader are shared with the first version of the site.
type Answer = { status: number; ok: boolean; j: Record<string, unknown> }
type Editor = {
  render(element: HTMLElement, text: string): Promise<void>
  openEditor(options: {
    id: number | null
    title: string
    text: string | null
    rev: number
    view?: string
    parent: HTMLElement
    request(method: string, path: string, body?: Record<string, unknown>, keep?: boolean): Promise<Answer>
    download(id: number): string
    signIn(): void
    onClose(): void
    onCreated(result: { id: number }): void
    onTheirs(result: { rev: number }): void
  }): Promise<HTMLElement>
}
type Reader = {
  openReader(options: { id: string; title: string; url: string; parent: HTMLElement; onClose(): void }): Promise<void>
}
type SavedDocument = { revision: number; text: string }
type SavedVersion = { revision: number; current: boolean; edited_by: string; happened_at: number; size: number }

const shared = <T,>(file: string) => import(/* @vite-ignore */ statics + file) as Promise<T>
let editor: Promise<Editor> | undefined
const getEditor = () =>
  (editor ??= shared<Editor>('mdoc.mjs?v=10').catch(error => {
    editor = undefined
    throw error
  }))

/** Rendered Markdown. The previous text stays on screen until the new one is ready. */
export function MarkdownView({ text, shown }: { text: string; shown?: (root: HTMLElement) => void }) {
  const element = useRef<HTMLDivElement>(null)
  const latest = useRef(shown)
  latest.current = shown
  useEffect(() => {
    const target = element.current
    if (!target) return
    let here = true
    getEditor()
      .then(module => module.render(target, text))
      .then(() => {
        if (here) latest.current?.(target)
      })
      .catch(() => {
        target.textContent = text
        target.style.whiteSpace = 'pre-wrap'
      })
    return () => {
      here = false
    }
  }, [text])
  return <div className="markdown-view" ref={element} />
}

/* Typed text is also kept in this browser until the server has it. A new document has its own place until it gets a number. */
type DocumentDraft = SavedDocument & { sent?: string; request?: string }
const place = (library: string, id: number | null) => ['md', library, id ?? 'new']

function readDocument(library: string, id: number | null) {
  const saved = readDraft<DocumentDraft>(place(library, id))
  return typeof saved?.text === 'string' && Number.isInteger(saved.revision) ? saved : null
}

/** Translate the requests of the shared editor to the team API. */
function documentRequests(
  library: string,
  groupId: number | null,
  created: { text: string; request: string },
  sending: (text: string) => void,
  saved: (id: number, revision: number, text: string) => void,
  at?: string,
) {
  return async (method: string, path: string, body: Record<string, unknown> = {}, keep = false): Promise<Answer> => {
    const [, id, , , version] = path.split('/')
    const document = at ?? `${library}/${id}/md`
    const text = String(body.text ?? '')
    const leaving = keep && new Blob([text]).size < 50000
    try {
      if (path === 'library/md') {
        if (created.text !== text || !created.request) Object.assign(created, { text, request: crypto.randomUUID() })
        sending(text)
        const paper = await write<{ id: number; revision: number }>(
          library + '/md',
          { request_id: created.request, text, group_id: groupId },
          'POST',
          leaving,
        )
        saved(paper.id, paper.revision, text)
        return { status: 201, ok: true, j: { id: paper.id, rev: paper.revision } }
      }
      if (method === 'POST') {
        sending(text)
        const next = await write<SavedDocument>(
          document,
          { text, revision: body.base_rev, keep_previous: Boolean(body.keep_old) },
          'PUT',
          leaving,
        )
        saved(Number(id), next.revision, text)
        return { status: 200, ok: true, j: { rev: next.revision } }
      }
      if (path.endsWith('/versions')) {
        const versions = await api<SavedVersion[]>(document + '/versions')
        return {
          status: 200,
          ok: true,
          j: {
            versions: versions.map(item => ({
              rev: item.revision,
              by: item.edited_by,
              at: item.happened_at,
              size: item.size,
              current: item.current,
            })),
          },
        }
      }
      const found = await api<SavedDocument>(document + (version ? '/versions/' + version : ''))
      return { status: 200, ok: true, j: { rev: found.revision, text: found.text } }
    } catch (error) {
      if (!(error instanceof ApiError)) throw error
      return { status: error.status, ok: false, j: { error: error.message } }
    }
  }
}

/** The full-screen editor or reader. It opens above the article, so the article does not flash when it closes. */
function FullWindow({ label, open }: { label: string; open: (parent: HTMLElement) => Promise<() => void> }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const latest = useRef(open)
  useEffect(() => {
    const element = dialog.current
    if (!element) return
    let closed = false
    let finish: (() => void) | undefined
    element.showModal()
    placeToasts()
    void latest.current(element).then(done => {
      if (closed) done()
      else finish = done
    })
    return () => {
      closed = true
      finish?.()
      element.close()
      requestAnimationFrame(placeToasts)
    }
  }, [])
  return <dialog ref={dialog} className="full-window" aria-label={label} onCancel={event => event.preventDefault()} />
}

export function PdfReader({
  library,
  paper,
  close,
}: {
  library: string
  paper: { id: number; title: string }
  close: () => void
}) {
  return (
    <FullWindow
      label={'Reader: ' + paper.title}
      open={async parent => {
        try {
          const reader = await shared<Reader>('reader.mjs?v=5')
          await reader.openReader({
            id: library.split('/')[1] + '-' + paper.id,
            title: paper.title,
            parent,
            onClose: close,
            url: fileUrl(`${library}/${paper.id}/pdf`),
          })
        } catch {
          toast('The reader did not load')
          close()
        }
        return () =>
          (parent.querySelector('.rdr') as { closeReader?(silent: boolean): void } | null)?.closeReader?.(true)
      }}
    />
  )
}

/** at: where the text is when it does not belong to a paper of the library. */
export function DocumentEditor({
  library,
  at,
  paper,
  reading,
  groupId,
  created,
  changed,
  close,
  onExpired,
}: {
  at?: string
  library: string
  paper: { id: number; title: string } | null
  reading: boolean
  groupId: number | null
  created: (id: number) => void
  changed: () => void
  close: () => void
  onExpired: () => void
}) {
  const actions = useRef({ created, changed, close, onExpired })
  useEffect(() => {
    actions.current = { created, changed, close, onExpired }
  })
  return (
    <FullWindow
      label={'Document: ' + (paper?.title ?? 'New document')}
      open={async parent => {
        let id = paper?.id ?? null
        let current: SavedDocument | null = null
        let edited = false,
          left = false,
          timer = 0
        let revision = 0
        let field: HTMLTextAreaElement | null = null
        const created = { text: '', request: '' }
        let sent: string | undefined
        /** saved is the text that the server has now. */
        const keep = (saved?: string) => {
          window.clearTimeout(timer)
          if (!field) return
          if (field.value === saved || (id === null && !field.value.trim())) dropDraft(place(library, id))
          else keepDraft(place(library, id), { revision, text: field.value, sent, request: created.request })
        }
        try {
          if (id !== null) {
            current = await api<SavedDocument>(at ?? `${library}/${id}/md`)
              .then(found => (found.revision ? found : null))
              .catch(error => {
                if (error instanceof ApiError && error.status === 404) return null
                throw error
              })
            revision = current?.revision ?? 0
          }
          const draft = readDocument(library, id)
          const restored = draft && draft.text !== (current?.text ?? '') ? draft : null
          // The last request may have been saved although its answer never came.
          if (restored && restored.sent !== undefined && restored.sent === current?.text) restored.revision = revision
          if (id === null && restored?.request && restored.sent === restored.text)
            Object.assign(created, { text: restored.text, request: restored.request })
          let view: string | undefined
          try {
            view = localStorage.getItem('blacklodge-md-view') ?? undefined
          } catch {
            /* storage unavailable */
          }
          if (reading && !restored) view = 'read'
          else if (view === 'read') view = undefined
          const module = await getEditor()
          const element = await module.openEditor({
            id,
            title: paper?.title ?? 'New document',
            text: current?.text ?? null,
            // An old draft keeps its revision: if someone saved meanwhile, the editor shows both choices.
            rev: restored?.revision ?? revision,
            view,
            parent,
            request: documentRequests(
              library,
              groupId,
              created,
              text => {
                sent = text
                keep()
              },
              (saved, next, text) => {
                revision = next
                edited = true
                if (id === null) dropDraft(place(library, null))
                id = saved
                keep(text)
                if (left) actions.current.changed()
              },
              at,
            ),
            download: item => fileUrl((at ?? `${library}/${item}/md`) + '/file'),
            signIn: () => actions.current.onExpired(),
            onCreated: result => {
              id = result.id
              actions.current.created(result.id)
            },
            onTheirs: result => {
              window.clearTimeout(timer)
              revision = result.rev
              edited = true
              dropDraft(place(library, id))
            },
            onClose: () => {
              if (id === null) dropDraft(place(library, null)) // closed without saving, after a question
              actions.current.close()
            },
          })
          field = element.querySelector('textarea')
          if (restored) revision = restored.revision
          field?.addEventListener('input', () => {
            window.clearTimeout(timer)
            timer = window.setTimeout(keep, 300)
          })
          const hide = () => {
            if (field && field.value !== (sent ?? current?.text ?? '')) keep()
          } // the last letters have not waited for the timer
          addEventListener('pagehide', hide)
          document.addEventListener('visibilitychange', hide)
          const typed = () => field?.dispatchEvent(new Event('input'))
          addEventListener('online', typed)
          if (restored && field) {
            field.value = restored.text
            typed()
            toast('The text that was not saved last time is back')
          }
          return () => {
            left = true
            removeEventListener('online', typed)
            removeEventListener('pagehide', hide)
            document.removeEventListener('visibilitychange', hide)
            ;(element as { closeEditor?(silent: boolean): void }).closeEditor?.(true)
            if (edited) actions.current.changed()
          }
        } catch (error) {
          if (error instanceof ApiError && error.status === 401) actions.current.onExpired()
          else toast(errorText(error, 'The editor did not load'))
          actions.current.close()
          return () => {}
        }
      }}
    />
  )
}

/** The document inside an article. */
export function useDocument(path: string | null, refresh: number) {
  const [state, setState] = useState<{ path: string; document?: SavedDocument & SavedVersion; error?: string } | null>(
    null,
  )
  useEffect(() => {
    if (!path) return
    const controller = new AbortController()
    api<SavedDocument & SavedVersion>(path, { signal: controller.signal })
      .then(document => setState({ path, document }))
      .catch(error => {
        if (!controller.signal.aborted) setState({ path, error: errorText(error) })
      })
    return () => controller.abort()
  }, [path, refresh])
  return state?.path === path ? state : null
}
