import { useState } from 'react'
import { MathText } from './autosave'
import { DocumentEditor } from './documents'
import { taskTitle } from './notionBlocks'
import { navigate } from './route'
import { fileUrl } from './server'

/** What is attached to a task. It is the same on the main page and on Roadmap. */
export type Attached = {
  papers: { id: number; title: string; note: boolean }[]
  reports: { id: string; filename: string }[]
  descriptions: { page_id: string; block_id: string; title: string }[]
  links: { id: string; url: string; title: string }[]
  /** The first line of the result. When there is more, it opens as a document. */
  result: { line: string; document: boolean } | null
}

/** The result of a task is a Markdown text with its own history. */
export function ResultEditor({
  taskPath,
  title,
  reading,
  close,
  changed,
  onExpired,
}: {
  taskPath: string
  title: string
  reading: boolean
  close: () => void
  changed: () => void
  onExpired: () => void
}) {
  return (
    <DocumentEditor
      library={taskPath + '/result'}
      at={taskPath + '/result'}
      paper={{ id: 0, title: 'Result: ' + title }}
      reading={reading}
      groupId={null}
      created={() => {}}
      changed={changed}
      close={close}
      onExpired={onExpired}
    />
  )
}

/** Seen and opened without the window of materials. brief: one of them, the others are behind a number in the same line. */
export function TaskExtras({
  path,
  id,
  title,
  task,
  brief = false,
  all,
  changed,
  onExpired,
}: {
  path: string
  id: string
  title: string
  task: Attached
  brief?: boolean
  all: () => void
  changed: () => void
  onExpired: () => void
}) {
  const [open, setOpen] = useState(false)
  const others = task.descriptions.length + task.papers.length + task.links.length + task.reports.length - 1
  const rest = brief && others > 0 && (
    <button
      type="button"
      className="link rest"
      title="Show all materials"
      aria-label={`and ${others} more`}
      onClick={all}
    >
      +{others}
    </button>
  )
  const lines = [
    ...task.descriptions.map(place => (
      <li key={place.block_id}>
        <i>Notion</i>
        <button
          type="button"
          className="link"
          title="The description in Notion"
          onClick={() => navigate({ view: 'notion', page: place.page_id, part: place.block_id })}
        >
          {taskTitle(place.title) === taskTitle(title) ? 'Description' : place.title}
        </button>
        {rest}
      </li>
    )),
    ...task.papers.map(paper => (
      <li key={paper.id}>
        <i>{paper.note ? 'MD' : 'Article'}</i>
        <button
          type="button"
          className="link"
          onClick={() => navigate({ view: 'library', paper: paper.id, mode: paper.note ? 'doc' : '' })}
        >
          {paper.title}
        </button>
        {rest}
      </li>
    )),
    ...task.links.map(link => (
      <li key={link.id}>
        <i>Link</i>
        <a href={link.url} target="_blank" rel="noreferrer" title={link.url}>
          {link.title}
        </a>
        {rest}
      </li>
    )),
    ...task.reports.map(report => (
      <li key={report.id}>
        <i>File</i>
        <a href={fileUrl(`${path}/tasks/${id}/reports/${report.id}`)} target="_blank" rel="noreferrer">
          {report.filename}
        </a>
        {rest}
      </li>
    )),
  ]
  const shown = brief ? 1 : lines.length > 4 ? 3 : 4
  return (
    <>
      {(lines.length > 0 || task.result) && (
        <ul className="task-links" aria-label="Materials">
          {task.result && (
            <li className="task-result">
              <i>Result</i>
              {task.result.document ? (
                <button type="button" className="link" title="Open the result" onClick={() => setOpen(true)}>
                  {task.result.line}
                </button>
              ) : (
                <span>
                  <MathText text={task.result.line} />
                </span>
              )}
            </li>
          )}
          {lines.slice(0, shown)}
          {!brief && lines.length > shown && (
            <li>
              <button type="button" className="link" onClick={all}>
                and {lines.length - shown} more
              </button>
            </li>
          )}
        </ul>
      )}
      {open && (
        <ResultEditor
          taskPath={path + '/tasks/' + id}
          title={title}
          reading
          close={() => setOpen(false)}
          changed={changed}
          onExpired={onExpired}
        />
      )}
    </>
  )
}
