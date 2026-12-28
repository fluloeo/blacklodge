import { GlassDrop } from './glassTabs'
import { fitting, useSlide } from './slide'
import { arrange, useTabs } from './tabOrder'

type Part = { id: string; title: string }

/** Parts of a long Notion page: names in a row on a wide screen, dots on a line on the phone. */
export function NotionParts({
  parts: known,
  shown,
  unsaved,
  open,
  reorder,
}: {
  reorder: (ids: string[]) => void
  parts: Part[]
  shown: string | undefined
  unsaved: (id: string) => boolean
  open: (id: string) => void
}) {
  const { row, order, tab, wasDragged } = useTabs<HTMLElement>(
    known.map(part => part.id),
    reorder,
  )
  const { seen: parts, rest } = fitting(arrange(known, order), part => part.id === shown)
  const slide = useSlide<HTMLElement>(
    row,
    parts.map(part => part.title),
    index => open(parts[index].id),
    rest.map(part => ({ label: part.title, run: () => open(part.id) })),
  )
  return (
    <nav className="notion-parts slide" ref={row} aria-label="Parts of the page" {...slide.row}>
      {parts.map((item, index) => (
        <button
          key={item.id}
          {...tab(item.id)}
          title={item.title}
          aria-pressed={item.id === shown}
          {...slide.tab(index)}
          onClick={event => {
            if (!wasDragged(event) && !slide.answered(event)) open(item.id)
          }}
        >
          <span>{item.title}</span>
          {item.id !== shown && unsaved(item.id) && (
            <span className="notion-unsaved" title="There is an edit that Notion has not confirmed">
              {' '}
              •
            </span>
          )}
        </button>
      ))}
      {slide.more}
      <GlassDrop />
      {slide.name}
    </nav>
  )
}
