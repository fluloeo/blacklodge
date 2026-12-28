import { useRef, useState } from 'react'
import { ApiError, api, errorText, write } from './api'
import { ConfirmButton, InlineText, persist } from './autosave'
import { Picker } from './choice'
import { useDocument } from './documents'
import { DocumentView } from './documentTables'
import { AskName } from './menu'
import { duplicateToast, isNote, megabytes, type PaperSummary, type Section, statusNames } from './papers'
import { navigate, type PaperMode } from './route'
import { fileUrl } from './server'
import { toast } from './toast'
import { type Visualization, Visualizations } from './visualizations'

export type Article = PaperSummary & {
  visualizations: Visualization[]
  used_in_tasks: { id: string; title: string; done: boolean }[]
  pdf_download: { state: 'queued' | 'running' | 'failed' | 'succeeded' | 'superseded'; error: string | null } | null
}

function safeLink(url?: string) {
  if (!url) return undefined
  try {
    const parsed = new URL(url)
    if (['https:', 'http:'].includes(parsed.protocol)) return parsed.href
  } catch {
    /* Ignore malformed legacy URLs. */
  }
}

const when = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short' })

export function ArticleDetails({
  article,
  path,
  sections,
  refresh,
  version,
  changed,
  reread,
  newSection,
  close,
  openTask,
  onExpired,
}: {
  article: Article
  path: string
  sections: Section[]
  version: number
  refresh: () => Promise<unknown>
  changed: () => void
  reread: () => void
  newSection: (name: string) => Promise<number | null>
  close: () => void
  openTask: (id: string) => void
  onExpired: () => void
}) {
  const meta = article.metadata
  const [details, setDetails] = useState(false)
  const [reading, setReading] = useState(false) // on the phone the abstract is folded at first
  const [naming, setNaming] = useState(false)
  const [busy, setBusy] = useState(false)
  const file = useRef<HTMLInputElement>(null)
  const document = useDocument(article.has_markdown ? path + '/md' : null, version)
  const note = isNote(article)
  const source = safeLink(meta.source_url)
  const notion = safeLink(meta.notion_url)
  const open = (mode: PaperMode) => navigate({ view: 'library', paper: article.id, mode })

  async function saveField(change: Record<string, unknown>, leaving = false, seen?: Record<string, unknown>) {
    try {
      await persist(() =>
        write(path, { ...change, ...(seen && { revision: article.metadata_revision, seen }) }, 'PATCH', leaving),
      )
      if (!leaving) await refresh()
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) onExpired()
      if (error instanceof ApiError && error.duplicate) duplicateToast(error)
      else if (error instanceof ApiError && error.status === 409) {
        toast('Someone else changed this text. Copy yours or save it over theirs.', {
          label: 'Save mine',
          run: () => {
            saveField(change).then(
              () => toast('Saved'),
              () => {},
            )
          },
        })
      } else toast(errorText(error, 'Not saved'))
      throw error
    }
  }
  const field =
    (name: 'title' | 'authors' | 'note' | 'abstract') => (text: string, leaving: boolean, previous: string) =>
      saveField({ [name]: text }, leaving, { [name]: previous })

  async function run(operation: () => Promise<unknown>, done: string) {
    if (busy) return
    setBusy(true)
    try {
      await operation()
      toast(done)
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) onExpired()
      else duplicateToast(error)
    } finally {
      await refresh()
      setBusy(false)
    }
  }
  const mark = (change: Record<string, unknown>, done: string) => void run(() => write(path, change, 'PATCH'), done)

  function upload(pdf: File) {
    if (pdf.size > 100 * 1024 * 1024) return toast('A PDF can be up to 100 MB')
    toast(`Uploading ${pdf.name}…`)
    const replace = article.pdf_size !== null
    void run(
      () =>
        api(path + '/pdf' + (replace ? '?replace=true' : ''), {
          method: 'PUT',
          headers: { 'Content-Type': 'application/pdf' },
          body: pdf,
        }),
      replace ? 'PDF replaced' : 'PDF attached',
    )
  }

  const markdown = article.has_markdown && (
    <div className="document-panel">
      <div className="bar">
        <b>{note ? 'Document' : 'Notes'}</b>
        {document?.document && (
          <small>
            {[document.document.edited_by, when.format(document.document.happened_at)].filter(Boolean).join(' · ')}
          </small>
        )}
        <span className="space" />
        <button type="button" className="primary" onClick={() => open('edit')}>
          Edit
        </button>
        <button type="button" onClick={() => open('doc')}>
          Full screen
        </button>
        <a href={fileUrl(path + '/md/file')}>↓ .md</a>
        {!note && (
          <ConfirmButton
            className=""
            label="Remove the notes"
            ask="Remove the notes for everyone?"
            disabled={busy}
            run={() =>
              void run(() => write(path + '/md', { revision: document?.document?.revision }, 'DELETE'), 'Notes removed')
            }
          >
            Remove
          </ConfirmButton>
        )}
      </div>
      {document?.error ? (
        <p role="alert">{document.error}</p>
      ) : !document?.document ? (
        <p role="status">Loading…</p>
      ) : document.document.text.trim() ? (
        <DocumentView
          text={document.document.text}
          revision={document.document.revision}
          path={path}
          base={path.slice(0, path.lastIndexOf('/'))}
          group={article.group_id}
          changed={changed}
          reread={reread}
          onExpired={onExpired}
        />
      ) : (
        <p>Empty so far. Press Edit to write.</p>
      )}
    </div>
  )
  const visualizations = (
    <Visualizations path={path + '/viz'} items={article.visualizations} changed={refresh} onExpired={onExpired} />
  )

  return (
    <div className="article">
      <h2>
        <InlineText value={article.title} label="Title" max={300} place={[path, 'title']} save={field('title')} />
      </h2>
      <div className="article-meta">
        <InlineText
          value={meta.authors ?? ''}
          label="Authors"
          max={2000}
          placeholder="Add authors"
          canBeEmpty
          place={[path, 'authors']}
          save={field('authors')}
        />
        {meta.year && <span>{meta.year}</span>}
        {source && (
          <a href={source} target="_blank" rel="noopener noreferrer">
            {meta.arxiv_id ? 'arXiv ' + meta.arxiv_id : new URL(source).hostname.replace(/^www\./, '')} ↗
          </a>
        )}
        {notion && (
          <a href={notion} target="_blank" rel="noopener noreferrer">
            Notion ↗
          </a>
        )}
        <span>{article.pdf_size !== null ? 'PDF ' + megabytes(article.pdf_size) : note ? 'markdown' : 'no PDF'}</span>
        <button type="button" className="link" aria-expanded={details} onClick={() => setDetails(!details)}>
          {details ? 'Close details' : 'Edit details'}
        </button>
      </div>
      {details && (
        <Details
          meta={meta}
          save={async change => {
            await saveField(change)
            setDetails(false)
          }}
        />
      )}
      <div className="article-status">
        <div className="segments" role="group" aria-label="Status">
          {(['', 'work', 'dropped'] as const).map(status => (
            <button
              type="button"
              key={status}
              aria-pressed={(meta.status ?? '') === status}
              disabled={busy}
              onClick={() => {
                if ((meta.status ?? '') !== status)
                  mark({ status }, status ? 'Marked: ' + statusNames[status] : 'Status cleared')
              }}
            >
              {status && <i className={'dot ' + status} />}
              {statusNames[status]}
            </button>
          ))}
        </div>
        <button
          type="button"
          className="needs-viz"
          aria-pressed={Boolean(meta.needs_viz)}
          disabled={busy}
          title="Mark it, then hand all such papers to an agent at once"
          onClick={() =>
            mark({ needs_viz: !meta.needs_viz }, meta.needs_viz ? 'Unmarked' : 'Marked: needs a presentation')
          }
        >
          ▶ Needs presentation{meta.needs_viz ? ' ✓' : ''}
        </button>
      </div>
      {note ? (
        <>
          {markdown}
          {article.visualizations.length > 0 && visualizations}
        </>
      ) : (
        <>
          {visualizations}
          {markdown}
        </>
      )}
      <div className="actions">
        {article.pdf_size !== null && (
          <>
            <button type="button" className="primary" onClick={() => open('read')}>
              Read
            </button>
            <a href={fileUrl(path + '/pdf')} target="_blank" rel="noopener">
              Open PDF ↗
            </a>
          </>
        )}
        {!note && (
          <button type="button" disabled={busy} onClick={() => file.current?.click()}>
            {article.pdf_size !== null ? 'Replace PDF' : 'Attach PDF'}
          </button>
        )}
        {!article.has_markdown && (
          <button type="button" onClick={() => open('edit')}>
            Write notes (.md)
          </button>
        )}
        <ConfirmButton
          className=""
          label="Delete article"
          ask="Delete for everyone?"
          disabled={busy}
          run={() => {
            setBusy(true)
            write(path, {}, 'DELETE').then(
              () => {
                toast('Removed from the library')
                close()
                changed()
              },
              error => {
                setBusy(false)
                toast(errorText(error, 'Could not delete the article'))
              },
            )
          }}
        >
          Delete
        </ConfirmButton>
        <input
          ref={file}
          type="file"
          accept=".pdf,application/pdf"
          hidden
          aria-label="PDF file"
          onChange={event => {
            const pdf = event.target.files?.[0]
            event.target.value = ''
            if (pdf) upload(pdf)
          }}
        />
      </div>
      <PdfDownload article={article} />
      <div className="article-note">
        <InlineText
          value={meta.note ?? ''}
          label="Note"
          max={5000}
          multiline
          canBeEmpty
          placeholder="A short note: what it is about, why it matters to us"
          place={[path, 'note']}
          save={field('note')}
        />
      </div>
      {!note && (
        <div className={'article-abstract' + (meta.abstract && !reading ? ' short' : '')}>
          {meta.abstract && (
            <button type="button" className="more" aria-expanded={reading} onClick={() => setReading(!reading)}>
              Abstract<i aria-hidden="true">⌄</i>
            </button>
          )}
          <InlineText
            value={meta.abstract ?? ''}
            label="Abstract"
            max={6000}
            multiline
            canBeEmpty
            placeholder="Add an abstract"
            place={[path, 'abstract']}
            save={field('abstract')}
          />
        </div>
      )}
      <div className="article-section">
        Section{' '}
        <Picker
          label="Section"
          value={article.group_id === null ? '' : String(article.group_id)}
          disabled={busy}
          change={value => {
            if (value === 'new') setNaming(true)
            else move(value ? Number(value) : null)
          }}
          options={[
            { value: '', label: 'No section' },
            ...sections.map(section => ({ value: String(section.id), label: section.name })),
            null,
            { value: 'new', label: '+ New section…' },
          ]}
        />
      </div>
      {article.used_in_tasks.length > 0 && (
        <>
          <h3>Used in tasks</h3>
          <ul className="used-in">
            {article.used_in_tasks.map(task => (
              <li key={task.id}>
                <button
                  type="button"
                  onClick={() => openTask(task.id)}
                  data-done={task.done || undefined}
                  title="Open the task"
                >
                  <i role="img" aria-label={task.done ? 'Done' : 'Not done'} />
                  <span>{task.title}</span>
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
      {naming && (
        <AskName
          title="New section"
          max={60}
          close={() => setNaming(false)}
          save={name =>
            void newSection(name).then(section => {
              if (section) move(section)
            })
          }
        />
      )}
    </div>
  )

  function move(section: number | null) {
    void run(
      () =>
        write(path.slice(0, path.lastIndexOf('/')) + '/batch', {
          ids: [article.id],
          action: 'move',
          group_id: section,
        }),
      section ? 'Moved' : 'Taken out of its section',
    )
  }
}

function Details({
  meta,
  save,
}: {
  meta: PaperSummary['metadata']
  save: (change: Record<string, unknown>) => Promise<void>
}) {
  const [year, setYear] = useState(String(meta.year ?? ''))
  const [source, setSource] = useState(meta.source_url ?? '')
  const [notion, setNotion] = useState(meta.notion_url ?? '')
  const [busy, setBusy] = useState(false)
  return (
    <form
      className="library-form article-details"
      onSubmit={event => {
        event.preventDefault()
        setBusy(true)
        // The address of an arXiv article comes from its number.
        save({
          year: year.trim() ? Number(year) : null,
          notion_url: notion.trim(),
          ...(!meta.arxiv_id && { source_url: source.trim() }),
        }).catch(() => setBusy(false))
      }}
    >
      <label>
        Year{' '}
        <input
          value={year}
          inputMode="numeric"
          pattern="(19|20)\d\d|2100"
          title="Four digits"
          maxLength={4}
          onChange={event => setYear(event.target.value)}
        />
      </label>
      {!meta.arxiv_id && (
        <label>
          Link <input type="url" value={source} maxLength={2000} onChange={event => setSource(event.target.value)} />
        </label>
      )}
      <label>
        Notion <input type="url" value={notion} maxLength={2000} onChange={event => setNotion(event.target.value)} />
      </label>
      <button type="submit" disabled={busy}>
        Save
      </button>
    </form>
  )
}

function PdfDownload({ article }: { article: Article }) {
  const download = article.pdf_download
  if (article.pdf_size !== null || !download) return null
  return (
    <p role="status">
      {download.state === 'queued'
        ? 'arXiv PDF queued for download.'
        : download.state === 'running'
          ? 'Downloading PDF from arXiv…'
          : download.error === 'team_storage_full'
            ? 'There is no room for this PDF: the team has used its space for files.'
            : download.error === 'arxiv_pdf_too_large'
              ? 'The arXiv PDF exceeds the 100 MB limit.'
              : 'The PDF could not be downloaded automatically. Attach it yourself.'}
    </p>
  )
}
