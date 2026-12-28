import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { ApiError, errorText } from './api'
import { type DraftPath, dropDraft, keepDraft, readDraft } from './drafts.mjs'
import { saveQueue } from './saveQueue.mjs'
import { statics } from './server'
import { toast } from './toast'

type Save<T> = (value: T, leaving: boolean) => Promise<unknown>
const pause = (time: number) => new Promise(resolve => window.setTimeout(resolve, time))
const temporary = (error: unknown) => !(error instanceof ApiError) || [429, 502, 503, 504].includes(error.status)

/** Repeat a save after a short connection failure, so that typed text is not lost. */
export async function persist<T>(operation: () => Promise<T>): Promise<T> {
  for (let attempt = 1; ; attempt++) {
    try {
      return await operation()
    } catch (error) {
      if (attempt > 2 || !temporary(error)) throw error
      await pause(1500 * attempt)
    }
  }
}

/** Saves run one after another: soon after typing stops, on request, and when the page is being closed. */
export function useAutosave<T>(save: Save<T>, delay = 900) {
  const latest = useRef(save)
  useEffect(() => {
    latest.current = save
  })
  const [saver] = useState(() => saveQueue<T>((value, leaving) => latest.current(value, leaving), delay))
  useEffect(() => {
    const leave = () => {
      void saver.flush(true)
    }
    const hide = () => {
      if (document.hidden) leave()
    }
    addEventListener('pagehide', leave)
    document.addEventListener('visibilitychange', hide)
    return () => {
      removeEventListener('pagehide', leave)
      document.removeEventListener('visibilitychange', hide)
      saver.flush().catch(() => {})
    }
  }, [saver])
  return saver
}

declare global {
  interface Window {
    blacklodgeMath?: { set(element: HTMLElement, text: string): void }
  }
}
let mathScript: Promise<void> | undefined

function loadMath() {
  return (mathScript ??= new Promise((resolve, reject) => {
    const script = document.createElement('script')
    script.src = statics + 'math.js'
    script.onload = () => resolve()
    script.onerror = () => {
      mathScript = undefined
      reject(new Error('Formulas unavailable'))
    }
    document.head.append(script)
  }))
}

/** Text with $…$ and $$…$$ formulas. Plain text stays visible until the formulas are ready. */
export function MathText({ text }: { text: string }) {
  const element = useRef<HTMLSpanElement>(null)
  useLayoutEffect(() => {
    const target = element.current
    if (!target) return
    target.textContent = text
    if (!text.includes('$')) return
    let current = true
    loadMath()
      .then(() => {
        if (current) window.blacklodgeMath?.set(target, text)
      })
      .catch(() => {})
    return () => {
      current = false
    }
  }, [text])
  return <span ref={element} />
}

/** base is the text that the change started from, sent is the last one that went to the server. */
type LineDraft = { text: string; base: string; sent?: string }
/** A shared task has several rows. Only one of them brings its draft back, and only once. */
const recovered = new Set<string>()

/** Click a text to change it. Enter or leaving the field keeps the change, Esc brings the old text back. */
export function InlineText({
  value,
  save,
  label,
  place,
  max,
  multiline = false,
  placeholder = '',
  canBeEmpty = false,
}: {
  value: string
  label: string
  max: number
  /** Where the unsaved text is kept: team, kind, object, field. */
  place: DraftPath
  /** previous is the text that was saved before, to notice that someone else changed it. */
  save: (text: string, leaving: boolean, previous: string) => Promise<unknown>
  multiline?: boolean
  placeholder?: string
  canBeEmpty?: boolean
}) {
  const [draft, setDraft] = useState<string | null>(null)
  const original = useRef(value)
  const saved = useRef(value)
  const field = useRef<HTMLTextAreaElement>(null)
  const clean = (text: string) => (multiline ? text.trim() : text.replace(/\s+/g, ' ').trim()).slice(0, max)
  const saver = useAutosave<string>(async (text, leaving) => {
    const next = clean(text)
    if (next === saved.current || (!next && !canBeEmpty)) return dropDraft(place)
    const kept = readDraft<LineDraft>(place)
    if (kept) keepDraft(place, { ...kept, sent: next })
    await save(next, leaving, saved.current)
    saved.current = next
    const typed = readDraft<LineDraft>(place)
    if (typed && clean(typed.text) === next) dropDraft(place)
    else if (typed) keepDraft(place, { ...typed, base: next })
  })
  function type(text: string) {
    setDraft(text)
    keepDraft(place, { text, base: saved.current })
    saver.later(text)
  }

  // The page was closed before the text reached the server.
  // biome-ignore lint/correctness/useExhaustiveDependencies: once, when the text appears
  useEffect(() => {
    const key = place.join('/'),
      lost = readDraft<LineDraft>(place)
    if (!lost || typeof lost.text !== 'string' || recovered.has(key)) return
    if (clean(lost.text) === value) return dropDraft(place)
    recovered.add(key)
    original.current = saved.current = value
    if (value === lost.base || value === lost.sent) {
      saver.later(lost.text)
      saver
        .flush()
        .then(
          () => toast('The text that was not saved last time is back'),
          () => {},
        )
        .finally(() => recovered.delete(key))
    } else
      toast(`${label}: your text from last time was not saved, and someone changed it meanwhile.`, {
        label: 'Show mine',
        run: () => setDraft(lost.text),
      })
  }, [])

  useLayoutEffect(() => {
    const element = field.current
    if (!element) return
    // While it is measured the page is shorter, and a page that was scrolled to its end would jump.
    const around = element.parentElement!
    around.style.minHeight = around.offsetHeight + 'px'
    element.style.height = 'auto'
    element.style.height = element.scrollHeight + 'px'
    around.style.minHeight = ''
  }, [draft])

  async function finish(text: string) {
    saver.later(text)
    try {
      await saver.flush()
      setDraft(null)
    } catch (error) {
      toast(errorText(error, 'Not saved')) // the field stays open with the text
    }
  }

  function open(text: HTMLElement) {
    original.current = saved.current = value
    text.parentElement!.style.minHeight = text.parentElement!.offsetHeight + 'px' // the field gets the focus before it gets its height
    setDraft(value)
  }

  if (draft === null)
    return (
      <span
        className={value ? 'inline-text' : 'inline-text empty'}
        role="button"
        tabIndex={0}
        title="Click to edit"
        aria-label={label + ': ' + (value || placeholder)}
        onClick={event => {
          if ((event.target as HTMLElement).closest('a')) return
          open(event.currentTarget)
        }}
        onKeyDown={event => {
          if (event.key !== 'Enter' && event.key !== ' ') return
          event.preventDefault()
          open(event.currentTarget)
        }}
      >
        {value ? <MathText text={value} /> : placeholder}
      </span>
    )
  return (
    <textarea
      ref={field}
      className="inline-field"
      aria-label={label}
      value={draft}
      rows={1}
      maxLength={max}
      placeholder={placeholder}
      autoFocus
      onFocus={event => {
        event.target.setSelectionRange(event.target.value.length, event.target.value.length)
      }}
      onChange={event => type(event.target.value)}
      onBlur={() => void finish(draft)}
      onKeyDown={event => {
        if (event.key === 'Escape') {
          event.preventDefault()
          event.stopPropagation()
          dropDraft(place)
          setDraft(original.current)
          void finish(original.current)
        } else if (
          event.key === 'Enter' &&
          !event.nativeEvent.isComposing &&
          (!multiline || event.metaKey || event.ctrlKey)
        ) {
          event.preventDefault()
          void finish(draft)
        }
      }}
    />
  )
}

/** The first press asks, the second one within three seconds acts. */
export function ConfirmButton({
  label,
  ask = 'Delete?',
  children = '×',
  className = 'remove',
  disabled,
  run,
}: {
  label: string
  ask?: string
  children?: string
  className?: string
  disabled?: boolean
  run: () => void
}) {
  // What was asked is what is done: the page may be refreshed between the two presses.
  const [asking, setAsking] = useState<{ ask: string; run: () => void } | null>(null)
  useEffect(() => {
    if (!asking) return
    const timer = window.setTimeout(() => setAsking(null), 3000)
    return () => window.clearTimeout(timer)
  }, [asking])
  return (
    <button
      type="button"
      className={className + (asking ? ' ask' : '')}
      aria-label={asking ? asking.ask + ' ' + label : label}
      disabled={disabled}
      onClick={() => {
        asking?.run()
        setAsking(asking ? null : { ask, run })
      }}
    >
      {asking ? asking.ask : children}
    </button>
  )
}
