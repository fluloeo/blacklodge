import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Dialog } from './dialog'

export type MenuItem = { label: string; checked?: boolean; stay?: boolean; run: () => void } | null

/** A small list under a button. null draws a line between items. An item with stay is a check box: the list stays open. */
export function Menu({
  anchor,
  label,
  items,
  close,
}: {
  anchor: HTMLElement
  label: string
  items: MenuItem[]
  close: () => void
}) {
  const list = useRef<HTMLDivElement>(null)
  const latest = useRef(close)
  latest.current = close
  useLayoutEffect(() => {
    const element = list.current
    if (!element) return
    const button = anchor.getBoundingClientRect()
    const below = button.bottom + 6
    element.style.top =
      (below + element.offsetHeight > innerHeight - 8 ? Math.max(8, button.top - element.offsetHeight - 6) : below) +
      'px'
    element.style.left = Math.max(8, Math.min(innerWidth - element.offsetWidth - 8, button.left)) + 'px'
    ;(element.querySelector<HTMLElement>('[aria-checked=true]') ?? element.querySelector('button'))?.focus({
      preventScroll: true,
    })
  }, [anchor])
  useEffect(() => {
    const outside = (event: Event) => {
      if (!list.current?.contains(event.target as Node)) latest.current()
    }
    const key = (event: KeyboardEvent) => {
      if (event.key === 'Escape' || event.key === 'Tab') {
        event.preventDefault()
        event.stopPropagation()
        latest.current()
      } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault()
        const buttons = [...list.current!.querySelectorAll('button')]
        const index = buttons.indexOf(document.activeElement as HTMLButtonElement)
        buttons[(index + (event.key === 'ArrowDown' ? 1 : -1) + buttons.length) % buttons.length].focus()
      }
    }
    addEventListener('pointerdown', outside, true)
    addEventListener('keydown', key, true)
    addEventListener('scroll', outside, true)
    return () => {
      removeEventListener('pointerdown', outside, true)
      removeEventListener('keydown', key, true)
      removeEventListener('scroll', outside, true)
      if (anchor.isConnected && document.activeElement === document.body) anchor.focus({ preventScroll: true })
    }
  }, [anchor])
  return createPortal(
    <div className="menu" role="menu" aria-label={label} ref={list}>
      {items.map((item, index) =>
        item === null ? (
          <hr key={index} />
        ) : (
          // biome-ignore lint/a11y/useAriaPropsSupportedByRole: both roles have aria-checked
          <button
            type="button"
            role={item.stay ? 'menuitemcheckbox' : 'menuitemradio'}
            aria-checked={Boolean(item.checked)}
            key={index}
            onClick={() => {
              if (!item.stay) close()
              item.run()
            }}
          >
            {item.label}
          </button>
        ),
      )}
    </div>,
    anchor.closest('dialog') ?? anchor.closest('.workspace-content') ?? document.body,
  )
}

/** Ask for one short text, such as the name of a section. */
export function AskName({
  title,
  value = '',
  max,
  save,
  close,
  label = 'Name',
  action = 'Save',
}: {
  title: string
  value?: string
  label?: string
  action?: string
  max: number
  save: (name: string) => void
  close: () => void
}) {
  const [name, setName] = useState(value)
  return (
    <Dialog className="small-dialog ask-name" label={title} close={close}>
      <h2>{title}</h2>
      <form
        className="library-form"
        onSubmit={event => {
          event.preventDefault()
          if (!name.trim()) return
          close()
          if (name.trim() !== value) save(name.trim())
        }}
      >
        <input
          aria-label={label}
          placeholder={label === 'Name' ? undefined : label}
          value={name}
          maxLength={max}
          data-focus
          onFocus={event => event.target.select()}
          onChange={event => setName(event.target.value)}
        />
        <div className="actions">
          <button type="submit" disabled={!name.trim()}>
            {action}
          </button>
          <button type="button" onClick={close}>
            Cancel
          </button>
        </div>
      </form>
    </Dialog>
  )
}
