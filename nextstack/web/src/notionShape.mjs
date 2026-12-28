/* How a Notion page is laid out on the site: its tables and subpages as tabs, the rows of a table as short cards. */

const text = parts =>
  (parts ?? [])
    .map(part => part.text)
    .join('')
    .trim()
const blank = block => block.type === 'paragraph' && !text(block.text) && !block.children?.length

const isLink = block =>
  ['file', 'pdf', 'image', 'video', 'audio', 'bookmark', 'embed', 'link_preview'].includes(block.type) ||
  (block.type === 'paragraph' && /^https?:\/\/\S+$/.test(text(block.text)) && !block.children?.length)

/** Tables and subpages of a page. A heading right before a table goes with it, other text makes a tab of its own. */
export function partsOf(blocks, editing = false) {
  const parts = [],
    notes = []
  let waiting = []
  for (const block of blocks) {
    if (block.type !== 'child_database' && block.type !== 'child_page') {
      waiting.push(block)
      continue
    }
    const head = waiting.findLastIndex(item => /^heading_/.test(item.type))
    if (head >= 0) notes.push(...waiting.splice(0, head))
    else notes.push(...waiting.splice(0))
    parts.push({
      id: block.id,
      title: block.title || block.tables?.[0]?.title || 'Untitled',
      page: block.type === 'child_page',
      blocks: [...waiting, block],
    })
    waiting = []
  }
  if (parts.length < 2) return []
  notes.push(...waiting)
  if (editing || notes.some(block => !blank(block))) {
    const links = notes.every(block => blank(block) || isLink(block)) && notes.some(isLink)
    const part = { id: 'text', title: links ? 'Links and files' : 'Text', page: false, blocks: notes }
    if (notes.length && blocks.find(block => !blank(block)) === notes.find(block => !blank(block))) parts.unshift(part)
    else parts.push(part)
  }
  return parts
}

/* What a column is for is seen from its type and its content, not from its name: every team names columns in its own way. */

const at = (row, column) => text(row.cells[column]?.text)
const filled = table => table.rows.filter(row => row.cells.some(cell => text(cell?.text)))

const numbering = new Set([
  'n',
  'no',
  'nr',
  'num',
  'number',
  'id',
  'idx',
  'index',
  'order',
  'номер',
  'ном',
  'пп',
  'порядок',
])
/** The name says that it is a number of the row: №, #, No., Номер, № п/п. */
const named = name => /^[\s#№.]*$/.test(name) || numbering.has(name.toLowerCase().replace(/[^\p{L}]/gu, ''))
/** Every next number is larger, or every next one is smaller. */
const steady = numbers =>
  numbers.length > 4 &&
  [1, -1].some(way => numbers.every((number, index) => !index || (number - numbers[index - 1]) * way > 0))

/** The column that numbers the rows 1, 2, 3…, or -1. Small results such as 3, 1, 2 look the same, so under another name
    the numbers must already run in order. */
export function numberColumn(table) {
  if (table.linked || table.next) return -1 // the order comes from the view, or only a part of the rows is here
  return table.columns.findIndex((column, index) => {
    if (column.type !== 'number') return false
    const numbers = filled(table)
      .map(row => at(row, index))
      .filter(Boolean)
      .map(Number)
    // Gaps are fine: rows get deleted. Repeated or distant numbers are years or results.
    return (
      (named(column.name) || steady(numbers)) &&
      numbers.length > 2 &&
      numbers.length >= filled(table).length * 0.8 &&
      new Set(numbers).size === numbers.length &&
      numbers.every(Number.isInteger) &&
      Math.min(...numbers) >= 0 &&
      Math.min(...numbers) <= 1 &&
      Math.max(...numbers) <= numbers.length * 1.5 + 2
    )
  })
}

/** Rows in the order of their numbers. A row without a number is a new one and stays on top. */
export function inOrder(table) {
  const column = numberColumn(table)
  if (column < 0) return table.rows
  const number = row => (at(row, column) === '' ? -Infinity : Number(at(row, column)))
  return table.rows
    .map((row, index) => ({ row, index, number: number(row) }))
    .sort((a, b) => (a.number === b.number ? a.index - b.index : a.number - b.number))
    .map(item => item.row)
}

export const SHORT = 60 // a longer text gets its own paragraph under the title
/** With more long texts than this a card shows one of them, the rest opens by a click. */
export const MANY = 2

const summary = /саммари|краткое|кратко|аннотац|описание|суть|summary|abstract|overview|description|tl;?dr/i

/** The column whose text stands for the whole row: a summary by its name, otherwise the text that most rows have. */
export function leadColumn(table) {
  const rows = filled(table)
  const texts = table.columns
    .map((column, index) => ({ column, index, rows: rows.filter(row => at(row, index).length > SHORT).length }))
    .filter(item => item.column.type === 'rich_text' && item.rows)
  const named = texts.filter(item => summary.test(item.column.name))
  return (
    (named.length ? named : texts).reduce((best, item) => (!best || item.rows > best.rows ? item : best), null)
      ?.index ?? -1
  )
}

/** Texts are read as cards. Many short values, such as results of runs, are compared in a table. */
export function bestView(table) {
  const rows = filled(table)
  const used = table.columns.slice(1).filter((_, index) => rows.some(row => at(row, index + 1)))
  const long = rows.filter(row =>
    table.columns.some((column, index) => index && column.type === 'rich_text' && at(row, index).length > SHORT),
  ).length
  const plain = used.filter(column => column.type !== 'url').length
  return rows.length > 1 && plain >= 3 && long <= rows.length * 0.1 && !rows.some(row => row.head || row.paper)
    ? 'table'
    : 'cards'
}
