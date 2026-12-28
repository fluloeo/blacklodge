/* The choice of Notion pages. The server counts the same way in nextstack/notion_choices.py. */

/** For every page: shown, only for reading. Without a choice of its own a page is as the one above it. Parents come first. */
export function statesOf(pages, showNew, own) {
  const found = new Map()
  for (const page of pages)
    found.set(page.id, own.get(page.id) ?? found.get(page.parent) ?? { shown: showNew, read_only: false })
  return found
}

/** What to send: every page with a choice of its own. The server drops those that say the same as the page above. */
export const needed = (pages, own) =>
  pages.filter(page => own.has(page.id)).map(page => ({ id: page.id, ...own.get(page.id) }))
