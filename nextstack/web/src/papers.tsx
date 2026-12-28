import { type PointerEvent, type ReactNode, useEffect, useRef, useState } from 'react'
import { ApiError, errorText, write } from './api'
import { MathText } from './autosave'
import { PaperCover } from './paperCover'
import { navigate } from './route'
import { fileUrl } from './server'
import { ShowFrame } from './showFrame'
import type { Paper } from './taskMaterials'
import { toast } from './toast'

export type Status = '' | 'work' | 'dropped'
export type Metadata = {
  kind?: string
  arxiv_id?: string
  authors?: string
  year?: number
  abstract?: string
  note?: string
  source_url?: string
  notion_url?: string
  status?: Status
  needs_viz?: boolean | number
  created_at?: number
}
export type PaperSummary = Paper & {
  group_id: number | null
  metadata_revision: number
  pdf_size: number | null
  has_markdown: boolean
  task_count: number
  metadata: Metadata
  preview?: { id: number; revision: number } | null
}
export type Section = { id: number; name: string }

export const statusNames: Record<Status, string> = { '': 'Not decided', work: 'In work', dropped: 'Dropped' }
export const megabytes = (size: number) =>
  size > 0 && size < 104858 ? Math.ceil(size / 1024) + ' KB' : (size / 1048576).toFixed(size < 10485760 ? 1 : 0) + ' MB'
/** A document of its own, not notes to an article. */
export const isNote = (paper: PaperSummary) =>
  paper.has_markdown &&
  paper.pdf_size === null &&
  (paper.metadata.kind ?? 'upload') === 'upload' &&
  !paper.metadata.source_url

export type ArxivResult = { arxiv_id: string; title: string; authors: string; year: number | null }

export type NotionPaper = {
  table: string
  title: string
  url: string
  notion_url: string | null
  note: string
  authors?: string
  year?: number
}

export const isLink = (text: string) => /^https?:\/\/\S+$/i.test(text)
/** Every word is somewhere in what the library knows about the paper. */
export function paperHas(paper: PaperSummary, words: string[], section: string) {
  const { authors, note, arxiv_id, year } = paper.metadata
  const text = [paper.title, authors, note, arxiv_id, section, year].join(' ').toLowerCase()
  return words.every(word => text.includes(word))
}
export const isArxiv = (text: string) =>
  /^(arxiv:)?\d{4}\.\d{4,5}(v\d+)?$/i.test(text) || /^https?:\/\/([\w-]+\.)?(arxiv|alphaxiv)\.org\//i.test(text)
const arxivNumber = (text: string) => /(\d{4}\.\d{4,5})/.exec(text)?.[1]

/** An address as the server compares it: without www, the slash at the end and the marks of advertising. */
function sameAddress(url = '') {
  const found = /^https?:\/\/(?:www\.)?([^/?#]+)([^?#]*)(?:\?([^#]*))?/i.exec(url.trim())
  if (!found) return url.trim().toLowerCase()
  const query = (found[3] ?? '')
    .split('&')
    .filter(part => part && !/^(utm_|ref=|fbclid=)/i.test(part))
    .join('&')
  return found[1].toLowerCase() + found[2].replace(/\/+$/, '') + (query && '?' + query)
}

/** The article made from this row of a Notion table. */
export const findPaper = (papers: PaperSummary[], row: Omit<NotionPaper, 'table'>) =>
  papers.find(
    ({ metadata: meta }) =>
      (meta.source_url && sameAddress(meta.source_url) === sameAddress(row.url)) ||
      (row.notion_url && meta.notion_url === row.notion_url) ||
      (isArxiv(row.url) && meta.arxiv_id && meta.arxiv_id === arxivNumber(row.url)),
  )

/** Add a row of a Notion table to the library, in the section named after the table. */
export const addNotionPaper = (library: string, row: NotionPaper) =>
  write<{ id: number }>(library + '/link', {
    request_id: crypto.randomUUID(),
    url: row.url,
    title: row.title.slice(0, 300),
    notion_url: row.notion_url,
    note: row.note,
    authors: row.authors,
    year: row.year,
    section: row.table.trim().slice(0, 60),
    keep_without_pdf: true,
  })

/** Say what went wrong. For an article the team already has, offer to open it. */
export function duplicateToast(error: unknown) {
  const duplicate = error instanceof ApiError ? error.duplicate : undefined
  toast(
    errorText(error),
    duplicate && { label: 'Open it', run: () => navigate({ view: 'library', paper: duplicate.id }) },
  )
}

export function shortAuthors(authors = '') {
  const names = authors.split(', ').filter(Boolean)
  return names.length > 2 ? names[0].split(' ').pop() + ' et al.' : names.join(', ')
}

function origin({ kind, source_url }: Metadata) {
  if (kind === 'arxiv') return 'arXiv'
  try {
    return source_url ? new URL(source_url).hostname.replace(/^www\./, '') : ''
  } catch {
    return ''
  }
}

export function PaperCard({
  paper,
  base,
  byMeaning,
  selected,
  dragging,
  pointer,
  open,
  changeStatus,
}: {
  paper: PaperSummary
  base: string
  byMeaning?: boolean
  selected: boolean | null
  dragging: boolean
  pointer: { [event: string]: (event: PointerEvent<HTMLButtonElement>) => void }
  open: (event: { shiftKey: boolean; metaKey: boolean; ctrlKey: boolean; detail: number }) => void
  changeStatus: (button: HTMLElement) => void
}) {
  const card = useRef<HTMLLIElement>(null),
    cover = useRef<HTMLSpanElement>(null)
  const { metadata: meta, preview } = paper
  const status = meta.status ?? ''
  // The presentation is the cover. It is there only while the card is near the screen. Other covers are drawn once.
  const [near, setNear] = useState(false)
  useEffect(() => {
    if (!card.current) return
    const observer = new IntersectionObserver(entries => setNear(entries[0].isIntersecting), { rootMargin: '500px' })
    // A cover is always drawn in one size and made smaller as a whole, so nothing in it moves apart.
    const fit = new ResizeObserver(([entry]) =>
      cover.current?.style.setProperty('--fit', String(entry.contentRect.width / 960)),
    )
    if (cover.current) fit.observe(cover.current)
    observer.observe(card.current)
    return () => {
      observer.disconnect()
      fit.disconnect()
    }
  }, [])
  const frame = useRef<HTMLIFrameElement>(null)
  const play = (on: boolean) =>
    frame.current?.contentWindow?.postMessage({ blacklodgeCover: on ? 'play' : 'still' }, '*')
  const about = [shortAuthors(meta.authors), meta.year, isNote(paper) ? 'note' : origin(meta)]
    .filter(Boolean)
    .join(' · ')

  return (
    <li
      ref={card}
      className="paper-card"
      data-status={status || undefined}
      data-dragging={dragging || undefined}
      data-selected={selected || undefined}
      onPointerEnter={event => {
        if (event.pointerType === 'mouse') play(true)
      }}
      onPointerLeave={() => play(false)}
    >
      <button
        className="paper-open"
        aria-label={paper.title}
        aria-pressed={selected ?? undefined}
        data-paper={paper.id}
        {...pointer}
        onClick={open}
      />
      {selected !== null && (
        <span className="paper-check" aria-hidden="true">
          {selected ? '✓' : ''}
        </span>
      )}
      <span className="paper-cover" ref={cover}>
        <PaperCover title={paper.title} draw={near && !preview} />
        {near && preview && (
          <ShowFrame
            ref={frame}
            title={'Preview: ' + paper.title}
            tabIndex={-1}
            aria-hidden="true"
            sandbox="allow-scripts"
            src={fileUrl(`${base}/${paper.id}/viz/${preview.id}/versions/${preview.revision}`)}
            hash="#cover"
            onLoad={event => event.currentTarget.classList.add('on')}
          />
        )}
        <span className="paper-badges">
          {preview ? (
            <span className="method">▶ method</span>
          ) : (
            Boolean(meta.needs_viz) && (
              <span className="needed" title="Needs an interactive presentation">
                ▶ needed
              </span>
            )
          )}
          {paper.pdf_size !== null && <span>PDF</span>}
          {paper.has_markdown && <span>MD</span>}
          {meta.notion_url && <span>Notion</span>}
          {byMeaning && <span title="These words are not in it, but its abstract is close in meaning">by meaning</span>}
        </span>
      </span>
      {selected === null && (
        <button
          type="button"
          className="paper-status"
          title="Status and flags"
          aria-haspopup="menu"
          aria-label={`Status: ${statusNames[status]}${meta.needs_viz ? ', needs a presentation' : ''}. Change`}
          onClick={event => changeStatus(event.currentTarget)}
        >
          <i className={'dot ' + status} />
          {status ? statusNames[status] : 'Status'}
        </button>
      )}
      <span className="paper-card-copy">
        <span className="paper-card-title">
          <MathText text={paper.title} />
        </span>
        {about && <small>{about}</small>}
        {meta.note && (
          <span className="paper-card-note">
            <MathText text={meta.note} />
          </span>
        )}
      </span>
    </li>
  )
}

/** Results of a search in arXiv or in Notion, above the list. */
export function Results({
  title,
  close,
  children,
  more,
}: {
  title: string
  close: () => void
  children: ReactNode
  more?: ReactNode
}) {
  return (
    <section className="library-results" aria-label={title}>
      <div className="bar">
        <b>{title}</b>
        <span className="space" />
        {more}
        <button type="button" aria-label="Close" onClick={close}>
          ×
        </button>
      </div>
      {children}
    </section>
  )
}
