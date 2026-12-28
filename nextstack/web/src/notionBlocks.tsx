import { Component, createContext, type ReactNode, use, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { ApiError, write } from './api'
import { ConfirmButton, MathText, persist, useAutosave } from './autosave'
import * as drafts from './drafts.mjs'
import { Database } from './notionTables'
import type { NotionPaper, PaperSummary } from './papers'
import { navigate } from './route'

/** color: as in Notion, red or red_background. image: an own emoji of the workspace, its name is the text. */
export type Span = { text: string; url: string | null; marks: string[]; color?: string; image?: string }
/** shown: how Notion shows the value, when that is more than its text: 87.4% for 0.874, files as links. */
export type Cell = { text: Span[]; edit: string | null; shown?: Span[] }
export const look = (cell?: Cell) => cell?.shown ?? cell?.text ?? []
/** A title of several lines: the first one, and the others as small fields. */
export type Head = { title: string; fields: { name: string; text: string; url: string | null }[] }
export type Row = {
  id: string
  url: string | null
  cells: Cell[]
  paper?: Omit<NotionPaper, 'table'>
  head?: Head
  /** The title, when another column than the first one gives it. */
  name?: string
}
/** What the team has said about the columns. null: the site finds the column by itself. */
export type TableSetup = { revision: number; papers: boolean } & Record<
  'title' | 'url' | 'authors' | 'year' | 'note',
  string | null
>
export type DataTable = {
  id: string
  title: string
  columns: { name: string; type: string }[]
  rows: Row[]
  next: string | null
  /** How many rows somebody has opened. Every new copy of the page is read up to there. */
  wanted?: number
  /** Not all of them could be read again. */
  missed?: boolean
  linked?: boolean
  setup?: TableSetup
}
export type Block = {
  id: string
  type: string
  text: Span[]
  title?: string
  name?: string
  url?: string
  icon?: string
  /** An own picture instead of the emoji. */
  picture?: string
  color?: string
  /** Of a code block: its text is the code. */
  caption?: Span[]
  /** A numbered list that does not begin with 1, or counts in letters. Only its first item says so. */
  start?: number
  format?: string
  /** Of a column: its part of the width. */
  ratio?: number
  /** A video that lies on another site. */
  external?: boolean
  merged?: { row_index: number; column_index: number; row_span: number; column_span: number }[]
  toggle?: boolean
  /** The page that this block leads to. */
  target?: string
  closed?: boolean
  integration?: string
  /** The text in simple markup. Without it the block is edited in Notion. */
  edit?: string
  checked?: boolean
  language?: string
  expression?: string
  children?: Block[]
  cells?: Span[][]
  edits?: (string | null)[]
  column_header?: boolean
  row_header?: boolean
  tables?: DataTable[]
}
type Item = Block | DataTable | Row

export type LinkedTask = { block_id: string; id: string; title: string; done: boolean }
export type NotionEditor = {
  /** Where a description of a task may begin, the tasks that are described, and the place that the address leads to. */
  lines: ReadonlySet<string>
  linked: ReadonlyMap<string, LinkedTask[]>
  target: string
  openTask: (id: string) => void
  offerTasks: (line: Pick<Block, 'id' | 'text'>, anchor: HTMLElement) => void
  path: string
  editing: boolean
  focused: string
  focus: (id: string) => void
  change: (edit: (blocks: Block[]) => void) => void
  addBlock: (kind: string, text: string, after?: string) => Promise<boolean>
  removeBlock: (id: string, undo: boolean) => Promise<void>
  openRows: ReadonlySet<string>
  toggleRow: (id: string, open: boolean) => void
  addRow: (table: string) => Promise<void>
  removeRow: (id: string) => Promise<void>
  papers: PaperSummary[] | null
  needPapers: () => void
  addPaper: (row: NotionPaper) => Promise<void>
  fail: (error: unknown, fallback?: string) => void
  headings: { id: string; text: string; level: number }[]
}
export const NotionContext = createContext<NotionEditor | null>(null)
export const useNotion = () => use(NotionContext)!

/** Find a block, table or row together with the list that holds it. */
export function findBlock(blocks: Block[], test: (item: Item) => boolean): { items: Item[]; item: Item } | null {
  for (const block of blocks) {
    if (test(block)) return { items: blocks, item: block }
    for (const table of block.tables ?? []) {
      if (test(table)) return { items: block.tables!, item: table }
      const row = table.rows.find(test)
      if (row) return { items: table.rows, item: row }
    }
    const found = findBlock(block.children ?? [], test)
    if (found) return found
  }
  return null
}

/* An edit stays in this browser until Notion confirms it: a reload or a lost connection must not lose it. */
type Draft = { text: string; base: string; sent?: string }
const place = (path: string, id: string) => ['notion', path, id]

export function readDraft(path: string, id: string): Draft | null {
  const saved = drafts.readDraft<Draft>(place(path, id))
  return typeof saved?.text === 'string' && typeof saved.base === 'string' ? saved : null
}
const keepDraft = (path: string, id: string, draft: Draft) => drafts.keepDraft(place(path, id), draft)
export const dropDraft = (path: string, id: string) => drafts.dropDraft(place(path, id))
export const draftKeys = (path: string) => drafts.draftsIn(['notion', path])

/** Typed text on its way to Notion: drafts, saves one after another, and the choice after a conflict.
    whole: a text that is wrong until it is finished. It waits here until the field is left. */
export function useNotionText(
  id: string,
  value: string,
  send: (text: string, base: string | null, leaving: boolean) => Promise<string>,
  whole?: (text: string) => boolean,
) {
  const { path, fail } = useNotion()
  const [draft] = useState(() => readDraft(path, id))
  const [text, setText] = useState(draft?.text ?? value)
  /** Typed, and nothing is sending it: it is not finished yet, or it could not be saved. */
  const waits = useRef(Boolean(draft && whole?.(draft.text)))
  const [state, setState] = useState(waits.current ? 'Not saved' : '')
  const [theirs, setTheirs] = useState<string | null>(null)
  // The page may have been closed after the text was saved and before the answer came.
  const base = useRef(draft && draft.sent !== value ? draft.base : value)
  const typed = useRef(text)
  const saver = useAutosave<string>(async (next, leaving) => {
    if (next === base.current) {
      if (typed.current === next) setState('') // the old text again: there is nothing to save
      return dropDraft(path, id)
    }
    setState('Saving…')
    keepDraft(path, id, { text: typed.current, base: base.current, sent: next })
    try {
      base.current = await persist(() => send(next, base.current, leaving))
      if (typed.current === next) {
        dropDraft(path, id)
        setState('Saved')
      } else keepDraft(path, id, { text: typed.current, base: base.current }) // more has been typed: that is not saved yet
    } catch (error) {
      setState('Not saved')
      if (error instanceof ApiError && error.status === 409 && error.current !== undefined) setTheirs(error.current)
      else {
        waits.current = true
        fail(error, 'Not saved')
      }
      throw error
    }
  })
  // biome-ignore lint/correctness/useExhaustiveDependencies: once, for the edit from last time
  useEffect(() => {
    if (draft && !waits.current) {
      saver.later(draft.text)
      saver.flush().catch(() => {})
    }
  }, [])

  return {
    text,
    state,
    conflict: theirs !== null,
    flush() {
      if (waits.current) saver.later(typed.current)
      waits.current = false
      return saver.flush()
    },
    cancel() {
      waits.current = false
      saver.cancel()
    },
    type(next: string) {
      typed.current = next
      setText(next)
      keepDraft(path, id, { ...readDraft(path, id), text: next, base: base.current })
      if (theirs !== null) return // first choose one of the two texts
      setState('Editing…')
      waits.current = Boolean(whole?.(next))
      if (waits.current) saver.cancel()
      else saver.later(next)
    },
    async keepMine() {
      base.current = theirs!
      setTheirs(null)
      saver.later(typed.current)
      await saver.flush()
    },
    takeTheirs() {
      waits.current = false
      saver.cancel()
      base.current = typed.current = theirs!
      setText(theirs!)
      setTheirs(null)
      setState('')
      dropDraft(path, id)
      return base.current
    },
  }
}

export function Conflict({
  edit,
  done,
}: {
  edit: Pick<ReturnType<typeof useNotionText>, 'conflict' | 'keepMine' | 'takeTheirs'>
  done: (theirs?: string) => void
}) {
  if (!edit.conflict) return null
  const hold = (event: React.SyntheticEvent) => event.preventDefault() // the field keeps the focus
  return (
    <span className="notion-conflict" role="alert">
      Changed in Notion meanwhile.
      <button
        type="button"
        onMouseDown={hold}
        onClick={() => {
          edit.keepMine().then(
            () => done(),
            () => {},
          )
        }}
      >
        Keep mine
      </button>
      <button type="button" onMouseDown={hold} onClick={() => done(edit.takeTheirs())}>
        Take theirs
      </button>
    </span>
  )
}

const link = /(https?:\/\/[^\s<]+[^\s<.,;:!?)\]'"])/

const tint = (color?: string) => (color ? 'tint-' + color : undefined)

export function Rich({ parts }: { parts: Span[] }) {
  return parts.map((part, index) => {
    if (part.image)
      return <img key={index} className="notion-emoji" src={part.image} alt={part.text} referrerPolicy="no-referrer" />
    if (part.marks.includes('math')) return <MathText key={index} text={'$' + part.text + '$'} />
    const code = part.marks.includes('code')
    let content: ReactNode =
      part.url || code
        ? part.text
        : part.text.split(link).map((piece, number) =>
            number % 2 ? (
              <a key={number} href={piece} target="_blank" rel="noopener noreferrer">
                {piece}
              </a>
            ) : (
              piece
            ),
          )
    if (code) content = <code>{content}</code>
    if (part.marks.includes('bold')) content = <strong>{content}</strong>
    if (part.marks.includes('italic')) content = <em>{content}</em>
    if (part.marks.includes('strikethrough')) content = <s>{content}</s>
    if (part.marks.includes('underline')) content = <u>{content}</u>
    return part.url ? (
      <a key={index} className={tint(part.color)} href={part.url} target="_blank" rel="noopener noreferrer">
        {content}
      </a>
    ) : (
      <span key={index} className={tint(part.color)}>
        {content}
      </span>
    )
  })
}

const lists: Record<string, 'ul' | 'ol'> = { bulleted_list_item: 'ul', numbered_list_item: 'ol', to_do: 'ul' }
const counts: Record<string, string> = { numbers: 'decimal', letters: 'lower-alpha', roman: 'lower-roman' }
const inNotion = (id: string) => 'https://www.notion.so/' + id.replaceAll('-', '')

/** What the site cannot show stays one line with a link. Nothing on a page of Notion may take the rest of the site with it. */
class Shown extends Component<{ id: string; children: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() {
    return { failed: true }
  }
  render() {
    return this.state.failed ? <Foreign id={this.props.id} name="This part" /> : this.props.children
  }
}

function Foreign({ id, name }: { id: string; name: string }) {
  return (
    <p className="notion-foreign">
      <a href={inNotion(id)} target="_blank" rel="noopener noreferrer">
        {name}: only in Notion ↗
      </a>
    </p>
  )
}

export function Blocks({ blocks }: { blocks: Block[] }) {
  const result = []
  for (let index = 0; index < blocks.length; ) {
    const block = blocks[index]
    const Tag = lists[block.type]
    if (Tag) {
      const items = []
      while (blocks[index]?.type === block.type) items.push(blocks[index++])
      result.push(
        <Tag
          key={block.id}
          className={block.type === 'to_do' ? 'notion-todos' : undefined}
          {...(Tag === 'ol' && { start: block.start, style: { listStyleType: counts[block.format ?? ''] } })}
        >
          {items.map(item => (
            <li key={item.id} className={item.checked ? 'checked' : undefined}>
              {item.type === 'to_do' && <Tick block={item} />}
              <div>
                <Shown id={item.id}>
                  <Text block={item} />
                  {item.children && <Blocks blocks={item.children} />}
                </Shown>
              </div>
            </li>
          ))}
        </Tag>,
      )
    } else {
      index++
      result.push(
        <Shown key={block.id} id={block.id}>
          <NotionBlock block={block} />
        </Shown>,
      )
    }
  }
  return result
}

function Tick({ block }: { block: Block }) {
  const { path, editing, change, fail } = useNotion()
  const [busy, setBusy] = useState(false)
  return (
    <input
      type="checkbox"
      className="blacklodge-check"
      checked={Boolean(block.checked)}
      disabled={!editing || block.edit === undefined || busy}
      aria-label={block.text.map(part => part.text).join('') || 'To do'}
      onChange={event => {
        const checked = event.target.checked
        const show = (value: boolean) =>
          change(blocks => {
            const found = findBlock(blocks, item => item.id === block.id)
            if (found) (found.item as Block).checked = value
          })
        setBusy(true)
        show(checked)
        write(path + '/blocks/' + block.id, { checked }, 'PATCH')
          .catch(error => {
            show(!checked)
            fail(error, 'Not saved')
          })
          .finally(() => setBusy(false))
      }}
    />
  )
}

/** The first line of a description stands next to its task. */
function Line({ block, children }: { block: Block; children: ReactNode }) {
  const { lines, linked, target } = useNotion()
  // A callout is coloured as a whole.
  const words =
    block.color && block.type !== 'callout' ? <span className={tint(block.color)}>{children}</span> : children
  if (!lines.has(block.id) && !linked.has(block.id) && target !== block.id) return words
  return (
    <span className="notion-line" data-block={block.id}>
      <span className="notion-name">{words}</span>
      <TasksOf {...block} />
    </span>
  )
}

/** Links to the tasks of a line or a row, and a button that makes one. */
export function TasksOf({ id, text }: Pick<Block, 'id' | 'text'>) {
  const { editing, lines, linked, openTask, offerTasks } = useNotion()
  const tasks = linked.get(id) ?? [],
    begins = lines.has(id)
  const title = plainText(text),
    bare = (text: string) => taskTitle(text).toLowerCase()
  return (
    <>
      {tasks.map(task => (
        <button
          type="button"
          className="notion-task"
          key={task.id}
          title={'Task: ' + task.title}
          onClick={event => {
            event.preventDefault()
            openTask(task.id)
          }}
        >
          {task.done && '✓ '}
          {bare(task.title) === bare(title) ? 'Task' : task.title} →
        </button>
      ))}
      {begins && !editing && (
        <button
          type="button"
          className="notion-give"
          aria-label={'Add a task: ' + title}
          onClick={event => {
            event.preventDefault()
            offerTasks({ id, text }, event.currentTarget)
          }}
        >
          {tasks.length ? '+' : '+ task'}
        </button>
      )}
    </>
  )
}

/** The name of a description as the name of a task: without its number and the full stop. */
export const taskTitle = (text: string) =>
  text
    .replace(/^\s*\d{1,2}\s*[.)]\s+/, '')
    .replace(/[\s.:;]+$/, '')
    .trim()

function Text({ block }: { block: Block }) {
  return (
    <Line block={block}>
      <OwnText block={block} />
    </Line>
  )
}

/** The text of a block. While editing a click opens it, and it saves itself. */
function OwnText({ block }: { block: Block }) {
  const { path, editing, focused, focus } = useNotion()
  const plain =
    block.type === 'code' ? (
      <pre>
        <code>{block.text.map(part => part.text).join('')}</code>
      </pre>
    ) : block.type === 'equation' ? (
      <MathText text={'$$' + (block.expression ?? '') + '$$'} />
    ) : (
      <Rich parts={block.text} />
    )
  if (!editing || block.edit === undefined) return plain
  if (focused === block.id || readDraft(path, block.id)) return <BlockField block={block} />
  return (
    <span
      className={block.edit ? 'notion-text' : 'notion-text empty'}
      role="button"
      tabIndex={0}
      data-notion-text={block.id}
      aria-label={'Edit: ' + (block.edit || 'empty block')}
      onClick={event => {
        if (!(event.target as HTMLElement).closest('a') && getSelection()?.isCollapsed !== false) focus(block.id)
      }}
      onKeyDown={event => {
        if (event.target !== event.currentTarget || (event.key !== 'Enter' && event.key !== ' ')) return
        event.preventDefault()
        focus(block.id)
      }}
    >
      {block.edit ? plain : 'Empty block'}
    </span>
  )
}

function BlockField({ block }: { block: Block }) {
  const { path, focused, focus, change, addBlock, removeBlock } = useNotion()
  const field = useRef<HTMLTextAreaElement>(null)
  const finished = useRef(false)
  const started = useRef(block.edit ?? '')
  const raw = block.type === 'code' || block.type === 'equation'
  /** A block goes when its text is erased. Without its words it must not get into Notion first: Undo brings back what is there. */
  const erased = (text: string) => !raw && !text.trim()
  const edit = useNotionText(
    block.id,
    block.edit ?? '',
    async (text, base, leaving) => {
      const { block: saved } = await write<{ block: Block }>(
        path + '/blocks/' + block.id,
        { text, base },
        'PATCH',
        leaving,
      )
      change(blocks => {
        const found = findBlock(blocks, item => item.id === block.id)
        if (found) Object.assign(found.item, saved)
      })
      return saved.edit ?? text
    },
    erased,
  )
  useLayoutEffect(() => {
    const element = field.current!
    element.style.height = 'auto'
    element.style.height = element.scrollHeight + 'px'
  }, [edit.text])
  const here = focused === block.id
  // biome-ignore lint/correctness/useExhaustiveDependencies: the cursor goes to the end when the field is entered, not at every letter
  useEffect(() => {
    if (!here) return
    field.current!.focus()
    field.current!.setSelectionRange(edit.text.length, edit.text.length)
  }, [here])

  /** Save and show the ordinary text again. An emptied block is removed. */
  async function finish(next = '') {
    if (finished.current || edit.conflict) return false
    finished.current = true
    try {
      // What folds may hold a lot. It goes only by its cross, which asks first.
      if (erased(edit.text) && !(folds(block) && block.children?.length)) {
        edit.cancel()
        dropDraft(path, block.id)
        focus(next)
        if (started.current || next) await removeBlock(block.id, Boolean(started.current))
        return false
      }
      await edit.flush()
      focus(next)
      return true
    } catch {
      return false // the field stays open with the text
    } finally {
      finished.current = false
    }
  }
  const left = () => {
    if (focused === block.id) void finish()
  }

  return (
    <span className="notion-edit">
      <textarea
        ref={field}
        className="inline-field"
        rows={1}
        value={edit.text}
        spellCheck={!raw}
        maxLength={20000}
        aria-label="Text of the block"
        onChange={event => {
          edit.type(event.target.value)
          if (erased(event.target.value)) dropDraft(path, block.id)
        }}
        onFocus={() => focus(block.id)}
        onBlur={left}
        onKeyDown={event => {
          if (event.key === 'Escape') {
            event.preventDefault()
            void finish()
          } else if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing && !raw) {
            event.preventDefault()
            if (edit.text.trim())
              void finish().then(saved => {
                if (saved) void addBlock(lists[block.type] ? block.type : 'paragraph', '', block.id)
              })
          } else if (event.key === 'Backspace' && !edit.text) {
            event.preventDefault()
            const others = [...document.querySelectorAll<HTMLElement>('[data-notion-text], .notion-edit')]
            const previous = others[others.indexOf(event.currentTarget.parentElement!) - 1]?.dataset.notionText ?? ''
            started.current ||= ' ' // also remove a block that was empty from the start
            void finish(previous)
          }
        }}
      />
      <Conflict
        edit={edit}
        done={theirs => {
          if (theirs !== undefined)
            change(blocks => {
              const found = findBlock(blocks, item => item.id === block.id)
              if (found) Object.assign(found.item, { edit: theirs, text: [{ text: theirs, url: null, marks: [] }] })
            })
          focus('')
        }}
      />
    </span>
  )
}

type Merged = { rowSpan: number; colSpan: number } | null
/** The first of merged cells is as large as all of them, and the others (null) are not there. A header is a table part of its own, so
    a cell does not go down from it. */
function mergedCells(merged: Block['merged'], header: boolean) {
  const found = new Map<string, Merged>()
  for (const { row_index: top, column_index: left, row_span, column_span } of merged ?? []) {
    const tall = header && !top ? 1 : row_span
    for (let row = top; row < top + tall; row++)
      for (let column = left; column < left + column_span; column++)
        found.set(row + '|' + column, row === top && column === left ? { rowSpan: tall, colSpan: column_span } : null)
  }
  return (row: number, column: number) => found.get(row + '|' + column)
}

function Grid({ block, rows }: { block: Block; rows: Block[] }) {
  const header = Boolean(block.column_header),
    [headers, body] = header ? [rows[0], rows.slice(1)] : [undefined, rows],
    size = mergedCells(block.merged, header)
  return (
    <div className="notion-grid">
      <table>
        {headers && (
          <thead>
            <tr>
              {headers.cells?.map(
                (_, index) =>
                  size(0, index) !== null && (
                    <th scope="col" key={index} {...size(0, index)}>
                      <GridCell row={headers} column={index} />
                    </th>
                  ),
              )}
            </tr>
          </thead>
        )}
        <tbody>
          {body.map((row, index) => (
            <tr key={row.id} data-block={row.id}>
              {row.cells?.map((cell, column) => {
                const spans = size(index + Number(header), column)
                if (spans === null) return null
                const inside = (
                  <>
                    <GridCell row={row} column={column} />
                    {column === named(row) && <TasksOf id={row.id} text={cell} />}
                  </>
                )
                return block.row_header && column === 0 ? (
                  <th scope="row" key={column} {...spans}>
                    {inside}
                  </th>
                ) : (
                  <td key={column} {...spans} className={plainText(cell).length > 40 ? 'long' : undefined}>
                    {inside}
                  </td>
                )
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** The cell by which the row is known: the first one with words. The server names the task by it too. */
const named = (row: Block) => row.cells?.findIndex(cell => /\p{L}/u.test(plainText(cell))) ?? -1

/** A cell of a simple table: while editing a click opens it, Tab goes to the next one. */
function GridCell({ row, column }: { row: Block; column: number }) {
  const { path, editing, focused, focus } = useNotion()
  const key = row.id + '|' + column,
    value = row.edits?.[column],
    shown = <Rich parts={row.cells![column]} />
  if (!editing || value == null) return shown
  if (focused === key || readDraft(path, key)) return <GridField row={row} column={column} value={value} />
  return (
    <span
      className={value ? 'notion-text' : 'notion-text empty'}
      role="button"
      tabIndex={0}
      aria-label={'Edit the cell: ' + (value || 'empty')}
      onClick={event => {
        if (!(event.target as HTMLElement).closest('a') && getSelection()?.isCollapsed !== false) focus(key)
      }}
      onKeyDown={event => {
        if (event.target !== event.currentTarget || (event.key !== 'Enter' && event.key !== ' ')) return
        event.preventDefault()
        focus(key)
      }}
    >
      {value ? shown : '—'}
    </span>
  )
}

function GridField({ row, column, value }: { row: Block; column: number; value: string }) {
  const { path, focused, focus, change } = useNotion()
  const field = useRef<HTMLTextAreaElement>(null),
    key = row.id + '|' + column
  const edit = useNotionText(key, value, async (text, base, leaving) => {
    const { block: saved } = await write<{ block: Block }>(
      `${path}/blocks/${row.id}/cells/${column}`,
      { text, base },
      'PATCH',
      leaving,
    )
    change(blocks => {
      const found = findBlock(blocks, item => item.id === row.id)
      if (found) Object.assign(found.item, saved)
    })
    return saved.edits?.[column] ?? text
  })
  useLayoutEffect(() => {
    const text = field.current!
    text.style.height = 'auto'
    text.style.height = text.scrollHeight + 'px'
    text.parentElement!.style.minHeight = text.scrollHeight - 4 + 'px' // the field lies over the text and takes no part in the width
  }, [edit.text])
  const here = focused === key
  // biome-ignore lint/correctness/useExhaustiveDependencies: the cursor goes to the end when the field is entered, not at every letter
  useEffect(() => {
    if (!here) return
    field.current!.focus({ preventScroll: true })
    field.current!.setSelectionRange(edit.text.length, edit.text.length)
    field.current!.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  }, [here])
  const finish = (next = '') => {
    if (edit.conflict) return
    edit.flush().then(
      () => focus(next),
      () => {},
    ) // when it is not saved, the field stays open with the text
  }
  return (
    <span className="notion-edit">
      <span className="grid-field">
        <span aria-hidden="true">
          <Rich parts={row.cells![column]} />
        </span>
        {/* the column is as wide as with this text */}
        <textarea
          ref={field}
          className="inline-field"
          rows={1}
          value={edit.text}
          maxLength={20000}
          aria-label="Text of the cell"
          onChange={event => edit.type(event.target.value)}
          onFocus={() => focus(key)}
          onBlur={() => {
            if (focused === key) finish()
          }}
          onKeyDown={event => {
            if (
              event.key === 'Escape' ||
              (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing)
            ) {
              event.preventDefault()
              finish()
            } else if (event.key === 'Tab') {
              const next = column + (event.shiftKey ? -1 : 1)
              if (row.edits?.[next] == null) return
              event.preventDefault()
              finish(row.id + '|' + next)
            }
          }}
        />
      </span>
      <Conflict edit={edit} done={() => focus('')} />
    </span>
  )
}

const host = (url: string) => {
  try {
    return new URL(url).hostname.replace(/^www\./, '')
  } catch {
    return url
  }
}
const fileName = (url: string) => {
  try {
    return decodeURIComponent(new URL(url).pathname.split('/').pop() ?? '')
  } catch {
    return ''
  }
}
const plainText = (parts: Span[]) => parts.map(part => part.text).join('')
/** The address of a file that Notion keeps: long and only for an hour. */
const signed = (url: string) => /[?&]X-Amz-/i.test(url)

const folds = (block: Block) => block.type === 'toggle' || Boolean(block.toggle)
const bare = ['divider', 'image', 'video', 'audio', 'file', 'pdf', 'bookmark', 'embed', 'link_preview', 'table']

/** A block of text goes when its text is emptied. What folds or has no text of its own has a cross. */
function RemoveBlock({ block }: { block: Block }) {
  const { removeBlock } = useNotion()
  return (
    // biome-ignore lint/a11y/noStaticElementInteractions: only keeps the block around it from folding; the button is inside
    // biome-ignore lint/a11y/useKeyWithClickEvents: the same
    <span className="notion-remove" onClick={event => event.preventDefault()}>
      <ConfirmButton
        label={'Delete the block: ' + (plainText(block.text) || block.name || block.type.replaceAll('_', ' '))}
        ask={block.children?.length && block.type !== 'table' ? 'Delete with everything inside?' : 'Delete?'}
        run={() => void removeBlock(block.id, true)}
      />
    </span>
  )
}

function NotionBlock({ block }: { block: Block }) {
  const { editing } = useNotion()
  const shown = <ShownBlock block={block} />
  return editing && bare.includes(block.type) ? (
    <div className="notion-bare">
      {shown}
      <RemoveBlock block={block} />
    </div>
  ) : (
    shown
  )
}

function ShownBlock({ block }: { block: Block }) {
  const { editing } = useNotion()
  const text = <Text block={block} />
  // A press on the title edits it. The arrow and the free place beside it fold the block.
  const title = editing ? (
    // biome-ignore lint/a11y/noStaticElementInteractions: only keeps the block around it from folding; the text inside has its own keys
    // biome-ignore lint/a11y/useKeyWithClickEvents: the same
    <span
      className="notion-title"
      onClick={event => {
        if (!(event.target as HTMLElement).closest('a')) event.preventDefault()
      }}
    >
      {text}
    </span>
  ) : (
    <Line block={block}>
      <Rich parts={block.text} />
    </Line>
  )
  const cross = editing && <RemoveBlock block={block} />
  const children = block.children?.length ? <Blocks blocks={block.children} /> : null
  const inner = children && <div className="notion-children">{children}</div>
  switch (block.type) {
    case 'heading_1':
    case 'heading_2':
    case 'heading_3':
    case 'heading_4': {
      const Tag = ({ heading_1: 'h3', heading_2: 'h4' } as const)[block.type as 'heading_1'] ?? 'h5'
      return children || block.toggle ? (
        <details open id={'nx-' + block.id}>
          <summary>
            <Tag>{title}</Tag>
            {cross}
          </summary>
          {inner}
        </details>
      ) : (
        <Tag id={'nx-' + block.id}>{text}</Tag>
      )
    }
    case 'paragraph':
      return block.text.length || editing || children ? (
        <>
          <p>{text}</p>
          {inner}
        </>
      ) : null
    case 'quote':
      return (
        <blockquote>
          {text}
          {children}
        </blockquote>
      )
    case 'callout':
      return (
        <aside className={tint(block.color)}>
          {block.icon && <span aria-hidden="true">{block.icon}</span>}
          {block.picture && (
            <span aria-hidden="true">
              <img className="notion-emoji" src={block.picture} alt="" referrerPolicy="no-referrer" />
            </span>
          )}
          <div>
            {text}
            {children}
          </div>
        </aside>
      )
    case 'toggle':
      return (
        <details open={block.toggle}>
          <summary>
            {block.icon && <span aria-hidden="true">{block.icon} </span>}
            {title}
            {cross}
          </summary>
          {inner}
        </details>
      )
    // Every tab of Notion is a paragraph with its text inside. Here they stand one below the other.
    case 'tab':
      return <Blocks blocks={(block.children ?? []).map(tab => ({ ...tab, type: 'toggle', toggle: true }))} />
    case 'code':
      return block.caption ? (
        <figure>
          {text}
          <figcaption>
            <Rich parts={block.caption} />
          </figcaption>
        </figure>
      ) : (
        text
      )
    case 'equation':
      return <div className="notion-equation">{text}</div>
    case 'divider':
      return <hr />
    case 'column_list':
      return <div className="notion-columns">{children}</div>
    case 'column':
      return <div style={{ flexGrow: (block.ratio ?? 1) * 10 }}>{children}</div>
    case 'image':
      return block.url?.startsWith('https://') ? (
        <figure>
          <img src={block.url} alt={plainText(block.text)} loading="lazy" referrerPolicy="no-referrer" />
          {block.text.length > 0 && (
            <figcaption>
              <Rich parts={block.text} />
            </figcaption>
          )}
        </figure>
      ) : null
    case 'bookmark':
    case 'embed':
    case 'link_preview':
      if (block.url && signed(block.url)) return <FileLink url={block.url} name={plainText(block.text)} />
      return block.url ? (
        <a className="notion-bookmark" href={block.url} target="_blank" rel="noopener noreferrer">
          {plainText(block.text) || host(block.url)}
          <small>{block.url}</small>
        </a>
      ) : null
    case 'video':
    case 'audio':
    case 'file':
    case 'pdf':
      return block.url ? (
        <FileLink url={block.url} name={block.name || plainText(block.text)} elsewhere={block.external} />
      ) : null
    case 'table': {
      const rows = (block.children ?? []).filter(row => row.type === 'table_row')
      return <Grid block={block} rows={rows} />
    }
    case 'child_database':
      return (
        <>
          {block.tables?.map(table =>
            table.linked ? (
              <LinkedTable key={table.id} table={table} title={block.title || table.title} />
            ) : (
              <Database key={table.id} table={table} title={table.title || block.title || 'Table'} />
            ),
          )}
          {block.closed ? (
            <div className="notion-closed">
              <strong>{block.title || 'A table'}</strong>
              <p>
                Notion does not show this table to{' '}
                {block.integration ? '“' + block.integration + '”' : 'the integration of the site'}. The original table
                may be private or lie outside of the teamspace that the integration was given.
              </p>
              <a href={inNotion(block.id)} target="_blank" rel="noopener noreferrer">
                Open in Notion ↗
              </a>
            </div>
          ) : (
            !block.tables?.length && (
              <p>
                <a href={inNotion(block.id)} target="_blank" rel="noopener noreferrer">
                  {block.title || 'Table'} ↗
                </a>
              </p>
            )
          )}
        </>
      )
    case 'child_page':
      return <PageLink page={block.id}>{block.title || 'Untitled'}</PageLink>
    case 'link_to_page':
      return block.target ? <PageLink page={block.target}>{block.title || 'Linked page'}</PageLink> : null
    case 'synced_block':
      return children
    case 'table_of_contents':
      return <Contents />
    case 'breadcrumb':
      return null
    default:
      return inner ? (
        block.title || block.text.length ? (
          <details open>
            <summary>{block.title || title}</summary>
            {inner}
          </details>
        ) : (
          children
        )
      ) : (
        <Foreign id={block.id} name={block.title || plainText(block.text) || block.type.replaceAll('_', ' ')} />
      )
  }
}

function FileLink({ url, name, elsewhere }: { url: string; name: string; elsewhere?: boolean }) {
  return (
    <p>
      <a href={url} target="_blank" rel="noopener noreferrer">
        {elsewhere ? (name || host(url)) + ' ↗' : '↓ ' + (name || fileName(url) || 'File')}
      </a>
    </p>
  )
}

/** A view of a table that lies elsewhere. Its rows are edited in the original table. */
function LinkedTable({ table, title }: { table: DataTable; title: string }) {
  const editor = useNotion()
  return (
    <NotionContext value={{ ...editor, editing: false }}>
      <Database table={table} title={title || 'Table'} />
    </NotionContext>
  )
}

function PageLink({ page, children }: { page: string; children: ReactNode }) {
  return (
    <p>
      <button type="button" className="link" onClick={() => navigate({ view: 'notion', page })}>
        {children} →
      </button>
    </p>
  )
}

/** A line of a heading. A heading that folds is as tall as everything inside, so its title is meant. */
export function headingPlace(id: string) {
  const heading = document.getElementById('nx-' + id)
  return heading?.querySelector<HTMLElement>(':scope > summary') ?? heading
}

/** Open everything that hides a line. */
export function unfold(line: HTMLElement) {
  for (let fold = line.closest('details'); fold; fold = fold.parentElement?.closest('details') ?? null) fold.open = true
}

/** The headings of the page. A click scrolls to one, also when it is in another part of the page. */
function Contents() {
  const { headings, path } = useNotion()
  function go(id: string) {
    const line = headingPlace(id)
    if (!line) return navigate({ view: 'notion', page: path.split('/').pop()!, part: id })
    unfold(line)
    line.scrollIntoView({ behavior: 'smooth', block: 'center' })
  }
  return headings.length ? (
    <nav className="notion-contents" aria-label="Contents">
      <ul>
        {headings.map(({ id, text, level }) => (
          <li key={id} style={{ paddingLeft: (level - 1) * 14 }}>
            <button type="button" className="link" onClick={() => go(id)}>
              {text}
            </button>
          </li>
        ))}
      </ul>
    </nav>
  ) : null
}

export function headingsOf(blocks: Block[]): NotionEditor['headings'] {
  return blocks.flatMap(block => [
    ...(/^heading_[1-4]$/.test(block.type) && block.text.length
      ? [{ id: block.id, text: plainText(block.text), level: Number(block.type.slice(-1)) }]
      : []),
    ...headingsOf(block.children ?? []),
  ])
}
