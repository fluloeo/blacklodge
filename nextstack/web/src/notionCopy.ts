import { api } from './api'
import { type Block, type DataTable, findBlock, type Row } from './notionBlocks'

/** A page of Notion as the site has read it. */
export type Document = {
  title: string
  icon: string | null
  blocks: Block[]
  partial: boolean
  synced_at: number | null
  stale: boolean
  updating: boolean
  /** In how many seconds it makes sense to ask again while it is updating. */
  retry_after?: number
  read_only?: boolean
  order?: string[]
} // how the team has put the parts of the page

const clock = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit' })

export function synced({ synced_at, stale }: Pick<Document, 'synced_at' | 'stale'>) {
  if (!synced_at) return ''
  const minutes = Math.round((Date.now() - synced_at) / 60000)
  return (
    (stale ? 'Notion is not answering · showing the copy from ' : 'Synced ') +
    clock.format(synced_at) +
    ' · ' +
    (minutes < 1 ? 'just now' : minutes < 60 ? minutes + ' min ago' : Math.round(minutes / 60) + ' h ago')
  )
}

export const originalOf = (id: string) => 'https://www.notion.so/' + id.replaceAll('-', '')

export const rowsAfter = (path: string, table: DataTable) =>
  api<{ rows: Row[]; next: string | null }>(
    `${path}/tables/${table.id}/rows?${new URLSearchParams({ cursor: table.next! })}`,
  )

export function addRows(table: DataTable, more: { rows: Row[]; next: string | null }) {
  const known = new Set(table.rows.map(row => row.id))
  table.rows.push(...more.rows.filter(row => !known.has(row.id)))
  table.next = more.next
  table.missed = Boolean(table.next) && table.rows.length < (table.wanted ?? 0)
}

export const tablesOf = (blocks: Block[]): DataTable[] =>
  blocks.flatMap(block => [...(block.tables ?? []), ...tablesOf(block.children ?? [])])

/** A page has only the first rows of a table. What was opened after them stays open, but it is read again: rows may have
    been added, moved or deleted, so the old ones do not fit the new beginning. */
export async function withRows(path: string, old: Document | null | undefined, next: Document, fresh = false) {
  if (!old) return next
  await Promise.all(
    tablesOf(next.blocks).map(async table => {
      const before = findBlock(old.blocks, item => item.id === table.id)?.item as DataTable | undefined
      const wanted = Math.max(before?.wanted ?? 0, before?.rows.length ?? 0)
      if (!table.next || !before || wanted <= table.rows.length) return
      table.wanted = wanted
      // The same copy of the page: Notion has not been read since.
      if (
        !fresh &&
        before.rows.length > table.rows.length &&
        old.synced_at === next.synced_at &&
        JSON.stringify(table.setup) === JSON.stringify(before.setup) &&
        table.rows.every((row, index) => row.id === before.rows[index].id)
      ) {
        table.rows.push(...before.rows.slice(table.rows.length))
        table.next = before.next
      }
      try {
        while (table.next && table.rows.length < wanted) addRows(table, await rowsAfter(path, table))
      } catch {
        table.missed = true // the rows that have come are right, More rows or the next reading brings the others
      }
    }),
  )
  return next
}
