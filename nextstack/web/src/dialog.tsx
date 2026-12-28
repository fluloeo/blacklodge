import { type ReactNode, useEffect, useRef } from 'react'
import { placeToasts } from './toast'

/** A modal window. It closes by Esc, the cross and a click outside, and returns focus to where it was opened from. */
export function Dialog({
  label,
  className = '',
  close,
  children,
}: {
  label: string
  className?: string
  close: () => void
  children: ReactNode
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  // A drag that starts inside the window, such as selecting text, must not close it.
  const pressedOutside = useRef(false)
  useEffect(() => {
    const element = dialog.current
    const opener = document.activeElement
    element?.showModal()
    // autoFocus acts while the window is still hidden, so the cross would get the focus and Enter would close the window.
    // Without such a field the window itself gets it: no ring around the cross, and Tab still starts from the top.
    ;(element?.querySelector<HTMLElement>('[data-focus]') ?? element)?.focus()
    placeToasts()
    return () => {
      element?.close()
      requestAnimationFrame(() => {
        placeToasts()
        if (opener instanceof HTMLElement && opener.isConnected && document.activeElement === document.body) {
          opener.focus({ preventScroll: true })
        }
      })
    }
  }, [])

  function outside(event: { target: EventTarget; clientX: number; clientY: number }) {
    if (event.target !== dialog.current || !dialog.current) return false
    const box = dialog.current.getBoundingClientRect()
    return (
      event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom
    )
  }

  return (
    // biome-ignore lint/a11y/useKeyWithClickEvents: a click beside the window closes it; Esc comes as onCancel
    <dialog
      ref={dialog}
      tabIndex={-1}
      className={'article-reader ' + className}
      aria-label={label}
      onCancel={event => {
        if (event.target === event.currentTarget) {
          event.preventDefault()
          close()
        }
      }}
      onPointerDown={event => {
        pressedOutside.current = outside(event)
      }}
      onClick={event => {
        if (pressedOutside.current && outside(event)) close()
      }}
    >
      <button type="button" className="article-close" aria-label="Close" onClick={close}>
        ×
      </button>
      {children}
    </dialog>
  )
}
