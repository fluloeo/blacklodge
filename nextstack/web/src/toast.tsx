import { useSyncExternalStore } from 'react'
import { createPortal } from 'react-dom'

type Action = { label: string; run: () => void }
type Toast = { id: number; text: string; action?: Action }

let current: Toast | null = null
let timer = 0
let count = 0
const listeners = new Set<() => void>()

function show(next: Toast | null) {
  current = next
  for (const listener of listeners) listener()
}

/** A short message at the bottom of the page. A message with an action stays longer. */
export function toast(text: string, action?: Action) {
  window.clearTimeout(timer)
  show({ id: ++count, text, action })
  timer = window.setTimeout(hide, action ? 12000 : 3600)
}

function hide() {
  window.clearTimeout(timer)
  show(null)
}

/** Everything outside an open window is covered and does not react, so the message moves with the top window. */
export function placeToasts() {
  if (current) show({ ...current })
}

export function Toasts() {
  const message = useSyncExternalStore(
    listener => {
      listeners.add(listener)
      return () => {
        listeners.delete(listener)
      }
    },
    () => current,
  )
  const windows = document.querySelectorAll<HTMLElement>('dialog[open]')
  return createPortal(
    <div className="toasts" role="status" aria-live="polite">
      {message && (
        <div className={message.action ? 'toast has-action' : 'toast'} key={message.id}>
          {message.text}
          {message.action && (
            <button
              type="button"
              onClick={() => {
                const run = message.action?.run
                hide()
                run?.()
              }}
            >
              {message.action.label}
            </button>
          )}
        </div>
      )}
    </div>,
    windows[windows.length - 1] ?? document.body,
  )
}
