import { useEffect, useRef, useState } from 'react'
import { write } from './api'
import { type Block, type DataTable, findBlock, type NotionEditor, type Row } from './notionBlocks'
import { toast } from './toast'

/** What changes the blocks and rows of one page. The page of the tab and a page shown inside it each have their own. */
export function pageActions({
  path,
  change,
  focus,
  toggleRow,
  fail,
}: Pick<NotionEditor, 'path' | 'change' | 'focus' | 'toggleRow' | 'fail'>): Pick<
  NotionEditor,
  'addBlock' | 'removeBlock' | 'addRow' | 'removeRow'
> {
  async function remove(kind: 'blocks' | 'rows', id: string, undo: boolean) {
    try {
      await write(`${path}/${kind}/${id}`, {}, 'DELETE')
      let removed: { list: string; index: number; item: Block | Row } | undefined
      change(blocks => {
        const found = findBlock(blocks, item => item.id === id)
        if (!found) return
        const index = found.items.indexOf(found.item)
        const holder = findBlock(
          blocks,
          item => found.items === ('rows' in item ? item.rows : 'type' in item ? item.children : null),
        )
        removed = { list: holder?.item.id ?? '', index, item: found.item as Block | Row }
        found.items.splice(index, 1)
      })
      if (!undo) return
      toast(kind === 'rows' ? 'Row removed' : 'Block removed', {
        label: 'Undo',
        run: () => {
          write(`${path}/${kind}/${id}/restore`).then(
            () =>
              change(blocks => {
                if (!removed) return
                const { list, index, item } = removed
                const holder = list ? findBlock(blocks, other => other.id === list)?.item : null
                const items = !list
                  ? blocks
                  : holder && ('rows' in holder ? holder.rows : 'type' in holder ? holder.children : null)
                items?.splice(index, 0, item as Block & Row)
              }),
            failure => fail(failure, 'Could not bring it back'),
          )
        },
      })
    } catch (failure) {
      fail(failure, 'Not removed')
    }
  }

  async function addBlock(kind: string, text: string, after?: string) {
    try {
      const { block } = await write<{ block: Block }>(path + '/blocks', { kind, text, ...(after && { after }) })
      change(blocks => {
        const found = after ? findBlock(blocks, item => item.id === after) : null
        if (found) (found.items as Block[]).splice(found.items.indexOf(found.item) + 1, 0, block)
        else blocks.push(block)
      })
      if (after) focus(block.id)
      return true
    } catch (failure) {
      fail(failure, 'Could not add')
      return false
    }
  }

  return {
    addBlock,
    removeBlock: (id, undo) => remove('blocks', id, undo),
    removeRow: id => remove('rows', id, true),
    addRow: async table => {
      try {
        const { row } = await write<{ row: Row }>(`${path}/tables/${table}/rows`)
        change(blocks => {
          const found = findBlock(blocks, item => item.id === table)
          ;(found?.item as DataTable | undefined)?.rows.unshift(row)
        })
        toggleRow(row.id, true)
      } catch (failure) {
        fail(failure, 'Could not add a row')
      }
    },
  }
}

const kinds: [RegExp, string][] = [
  [/^#### /, 'heading_4'],
  [/^### /, 'heading_3'],
  [/^## /, 'heading_2'],
  [/^# /, 'heading_1'],
  [/^[-*] /, 'bulleted_list_item'],
  [/^\d+[.)] /, 'numbered_list_item'],
  [/^\[ ?\] /, 'to_do'],
  [/^> /, 'quote'],
]

export function AddLine({ add, title }: { add: (kind: string, text: string) => Promise<boolean>; title: string }) {
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const field = useRef<HTMLInputElement>(null)
  useEffect(() => {
    if (!busy && !text && field.current?.dataset.used) field.current.focus({ preventScroll: true })
  }, [busy, text])
  return (
    <form
      className="notion-add"
      onSubmit={async event => {
        event.preventDefault()
        if (!text.trim() || busy) return
        const [mark, kind] = kinds.find(([pattern]) => pattern.test(text)) ?? [/^/, 'paragraph']
        setBusy(true)
        field.current!.dataset.used = 'true'
        if (await add(kind, text.replace(mark, ''))) setText('')
        setBusy(false)
      }}
    >
      <input
        ref={field}
        value={text}
        maxLength={2000}
        disabled={busy}
        autoComplete="off"
        aria-label={'Add a block to ' + title}
        placeholder="Add to this page: text, or begin with #  -  1.  [] or >"
        onChange={event => setText(event.target.value)}
      />
    </form>
  )
}
