import { type ReactNode, useRef, useState } from 'react'
import { Menu } from './menu'

type Option<T> = { value: T; label: string; icon?: ReactNode }

/** A few options side by side. The chosen one is lit. */
export function Choice<T extends string>({
  label,
  value,
  options,
  change,
  disabled,
}: {
  label: string
  value: T
  options: Option<T>[]
  change: (value: T) => void
  disabled?: boolean
}) {
  return (
    <div
      className="choice"
      role="radiogroup"
      aria-label={label}
      onKeyDown={event => {
        const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key]
        if (!step || disabled) return
        event.preventDefault()
        const index = (options.findIndex(option => option.value === value) + step + options.length) % options.length
        change(options[index].value)
        ;(event.currentTarget.children[index] as HTMLElement).focus()
      }}
    >
      {options.map(option => (
        <button
          type="button"
          role="radio"
          key={option.value}
          disabled={disabled}
          aria-checked={option.value === value}
          tabIndex={option.value === value ? 0 : -1}
          onClick={() => change(option.value)}
        >
          {option.icon}
          {option.label}
        </button>
      ))}
    </div>
  )
}

/** One option of many: a button that shows it and opens the list. */
export function Picker<T extends string | number | null>({
  label,
  value,
  options,
  change,
  disabled,
  placeholder = 'Choose…',
}: {
  label: string
  value: T
  options: (Option<T> | null)[]
  change: (value: T) => void
  disabled?: boolean
  placeholder?: string
}) {
  const button = useRef<HTMLButtonElement>(null)
  const [open, setOpen] = useState(false)
  const current = options.find(option => option?.value === value)
  return (
    <>
      <button
        type="button"
        className="picker"
        ref={button}
        disabled={disabled}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={label + ': ' + (current?.label ?? placeholder)}
        onClick={() => setOpen(!open)}
      >
        <span>{current?.label ?? placeholder}</span>
        <i aria-hidden="true">⌄</i>
      </button>
      {open && (
        <Menu
          anchor={button.current!}
          label={label}
          close={() => setOpen(false)}
          items={options.map(
            option =>
              option && {
                label: option.label,
                checked: option.value === value,
                run: () => {
                  if (option.value !== value) change(option.value)
                },
              },
          )}
        />
      )}
    </>
  )
}
