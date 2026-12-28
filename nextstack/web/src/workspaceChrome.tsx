import { type CSSProperties, type ReactNode, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import sceneUrl from '../../../app/static/scene.js?url'
import { hrefFor, navigate, type View } from './route'

type Scene = { draw(time: number): void; destroy(): void }
type SceneFunction = (canvas: HTMLCanvasElement, mascot: HTMLElement, isLight: () => boolean) => Scene
type ThemePreference = 'system' | 'dark' | 'light'

declare global {
  interface Window {
    blacklodgeTheme: {
      getPreference(): ThemePreference
      setPreference(preference: ThemePreference): void
      subscribe(listener: () => void): () => void
    }
  }
}

export const isLightTheme = () => document.documentElement.dataset.theme === 'light'

/** One press changes the theme. When the choice equals the theme of the device, the site goes on following the device. */
function ThemeButton() {
  const light = useSyncExternalStore(window.blacklodgeTheme.subscribe, isLightTheme)
  const next = light ? 'dark' : 'light'
  return (
    <button
      type="button"
      className="theme-button"
      aria-label={`Switch to the ${next} theme`}
      title={light ? 'Dark theme' : 'Light theme'}
      onClick={() =>
        window.blacklodgeTheme.setPreference(
          matchMedia('(prefers-color-scheme: light)').matches === !light ? 'system' : next,
        )
      }
    >
      <svg viewBox="0 0 24 24" aria-hidden="true">
        {/* What the background of the other theme is made of: cherry blossom by day, eyes at night. */}
        <g className="blossom">
          <path d="M10.64 5.12C7.16 0.34 16.84 0.34 13.36 5.12C16.84 0.34 19.83 9.55 14.21 7.72C19.83 9.55 12.00 15.24 12.00 9.32C12.00 15.24 4.17 9.55 9.79 7.72C4.17 9.55 7.16 0.34 10.64 5.12zM12 12.4C9.6 15.6 15 18.4 11.8 22.8M11.81 16.18C10.01 16.78 8 16.4 7 14.6M12.83 19.44C14.23 19.64 15.6 18.6 16.6 16.8" />
          <circle className="pupil" cx="12" cy="7" r="0.95" />
        </g>
        <g className="eye">
          <path d="M2.6 12.4C5.4 8.2 8.6 6.3 12 6.3s6.6 1.9 9.4 6.1c-2.8 3.6-6 5.3-9.4 5.3s-6.6-1.7-9.4-5.3z" />
          <circle cx="12" cy="12" r="3.1" />
          <circle className="pupil" cx="12" cy="12" r="1" />
        </g>
      </svg>
    </button>
  )
}
let sceneScript: Promise<SceneFunction> | undefined

function loadScene() {
  if (!sceneScript) {
    sceneScript = new Promise<SceneFunction>((resolve, reject) => {
      const script = document.createElement('script')
      script.src = sceneUrl
      script.onload = () => {
        const start = (window as Window & { startScene?: SceneFunction }).startScene
        if (start) resolve(start)
        else reject(new Error('Scene unavailable'))
      }
      script.onerror = reject
      document.head.append(script)
    })
  }
  return sceneScript
}

export function WorkspaceChrome({ children }: { children: ReactNode }) {
  const fog = useRef<HTMLCanvasElement>(null)
  const brand = useRef<HTMLButtonElement>(null)
  const clicks = useRef<number[]>([])
  const [show, setShow] = useState<DOMRect | null>(null)

  useEffect(() => {
    let cancelled = false
    let scene: Scene | undefined
    let frame = 0
    const calm = window.matchMedia('(prefers-reduced-motion: reduce)')
    const coarse = window.matchMedia('(pointer: coarse)')
    loadScene()
      .then(start => {
        if (cancelled || !fog.current || !brand.current || !fog.current.getContext('2d')) return
        scene = start(fog.current, brand.current, isLightTheme)
        let tick = 0
        const draw = (time: number) => {
          if (!document.hidden && !calm.matches && (!coarse.matches || tick++ % 2 === 0)) scene?.draw(time)
          frame = requestAnimationFrame(draw)
        }
        frame = requestAnimationFrame(draw)
      })
      .catch(() => {
        /* The page remains usable without the background canvas. */
      })
    return () => {
      cancelled = true
      cancelAnimationFrame(frame)
      scene?.destroy()
    }
  }, [])

  return (
    <>
      <canvas className="fog" aria-hidden="true" ref={fog} />
      <div className="veil" aria-hidden="true" />
      <div className="flares" aria-hidden="true">
        <i className="fl" />
        <i className="fl s" />
      </div>
      <header className="workspace-header">
        <button
          type="button"
          className={show ? 'brand away' : 'brand'}
          ref={brand}
          aria-label={document.title.split(' · ')[0]}
          onClick={() => {
            const now = performance.now()
            clicks.current = [...clicks.current.filter(time => now - time < 900), now]
            if (clicks.current.length < 3 || show || matchMedia('(prefers-reduced-motion: reduce)').matches) return
            clicks.current = []
            setShow(brand.current!.querySelector('.bi')!.getBoundingClientRect())
          }}
        >
          <span className="bi" aria-hidden="true">
            <Mascot />
            <i />
          </span>
        </button>
        {children}
        <ThemeButton />
      </header>
      {show && <BrandShow from={show} done={() => setShow(null)} />}
    </>
  )
}

/** Three clicks on the sign: the mascot grows out of its place as on the sign-in screen, looks around and goes back. */
function BrandShow({ from, done }: { from: DOMRect; done: () => void }) {
  const latest = useRef(done)
  latest.current = done
  const size = Math.min(innerWidth * 0.56, innerHeight * 0.44, 340)
  const style = {
    '--size': size + 'px',
    '--from': from.width / size,
    '--x': from.left + from.width / 2 - innerWidth / 2 + 'px',
    '--y': from.top + from.height / 2 - innerHeight / 2 + 'px',
  } as CSSProperties
  useEffect(() => {
    const timer = window.setTimeout(() => latest.current(), 2200)
    return () => window.clearTimeout(timer)
  }, [])
  return (
    <div className="brand-show" aria-hidden="true" style={style}>
      <span className="bi">
        <Mascot />
      </span>
    </div>
  )
}

const tabs: { id: View; label: string; icon: ReactNode }[] = [
  {
    id: 'tasks',
    label: 'Countdown',
    icon: (
      <>
        <circle cx="12" cy="12" r="8.5" />
        <path d="M12 7.5V12l3 2" />
      </>
    ),
  },
  {
    id: 'library',
    label: 'Library',
    icon: (
      <>
        <path d="M5 4.5h4v15H5zM10 4.5h4v15h-4z" />
        <path d="M15.2 5.6l3.8-1 3 14.5-3.8 1z" />
      </>
    ),
  },
  {
    id: 'graph',
    label: 'Graph',
    icon: (
      <>
        <path d="M8.1 8.2l7.4-1.6M7.4 9.9l5.3 6.4M16.9 8.4l-1.9 7.4" />
        <g className="lights">
          <circle cx="6" cy="8.5" r="2.2" />
          <circle cx="17.6" cy="6.2" r="2.2" />
          <circle cx="14.2" cy="18" r="2.2" />
        </g>
      </>
    ),
  },
  {
    id: 'notion',
    label: 'Notion',
    icon: (
      <>
        <path d="M5 4.5h10.5L19 8v11.5H5z" />
        <path d="M9 9v7m0-7 6 7m0-7v7" />
      </>
    ),
  },
  { id: 'roadmap', label: 'Roadmap', icon: <path d="M6 20.5V4m0 1h11l-2.5 3.75L17 12.5H6" /> },
  {
    id: 'members',
    label: 'Members',
    icon: (
      <>
        <circle cx="9" cy="8" r="3" />
        <path d="M3 19v-2a6 6 0 0 1 12 0v2m1-14a3 3 0 0 1 0 6m2 2a4 4 0 0 1 3 4v2" />
      </>
    ),
  },
]

export function WorkspaceRail({ view, isAdmin }: { view: View; isAdmin: boolean }) {
  // The lights of the map glow softly in the menu until it has been opened once.
  const [seen, setSeen] = useState(() => {
    try {
      return Boolean(localStorage.getItem('blacklodge-graph-seen'))
    } catch {
      return true
    }
  })
  useEffect(() => {
    if (view !== 'graph' || seen) return
    setSeen(true)
    try {
      localStorage.setItem('blacklodge-graph-seen', '1')
    } catch {
      /* storage unavailable */
    }
  }, [view, seen])
  return (
    <nav className="rail" aria-label="Sections">
      {tabs
        .filter(tab => tab.id !== 'members' || isAdmin)
        .map(tab => (
          <a
            key={tab.id}
            href={hrefFor({ view: tab.id })}
            className={view === tab.id ? 'on' : tab.id === 'graph' && !seen ? 'fresh' : ''}
            aria-label={tab.label}
            aria-current={view === tab.id ? 'page' : undefined}
            onClick={event => {
              if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
              event.preventDefault()
              navigate({ view: tab.id })
            }}
          >
            <svg viewBox="0 0 24 24" aria-hidden="true">
              {tab.icon}
            </svg>
            <span>{tab.label}</span>
          </a>
        ))}
    </nav>
  )
}

export function HeaderMenu({ label, children }: { label: ReactNode; children: (close: () => void) => ReactNode }) {
  const details = useRef<HTMLDetailsElement>(null)

  function close(restore = false) {
    if (!details.current) return
    details.current.open = false
    if (restore) details.current.querySelector('summary')?.focus()
  }

  // biome-ignore lint/correctness/useExhaustiveDependencies: close reads only a ref
  useEffect(() => {
    function outside(event: PointerEvent) {
      if (event.target instanceof Node && !details.current?.contains(event.target)) close()
    }
    document.addEventListener('pointerdown', outside)
    return () => document.removeEventListener('pointerdown', outside)
  }, [])

  return (
    <details
      className="header-menu"
      ref={details}
      onKeyDown={event => {
        if (event.key === 'Escape' && details.current?.open) {
          event.stopPropagation()
          close(true)
        }
      }}
    >
      <summary>{label}</summary>
      <div className="header-menu-panel">{children(() => close(true))}</div>
    </details>
  )
}

function Mascot() {
  return (
    <svg viewBox="0 0 64 64" aria-hidden="true">
      <rect width="64" height="64" rx="14" fill="#0a0a0a" />
      <g fill="#ececec">
        <path className="ear el" d="M18.6 33.5 C12.5 23.5 8 13 5.2 3.4 C14.8 7.6 26.4 13.4 34.6 21.8 Z" />
        <path className="ear er" d="M38.6 22.2 C45.6 17.4 53 14.4 60.8 12.8 C58.6 20.4 55.2 28.6 50.8 35.6 Z" />
        <circle cx="34" cy="39.5" r="18" />
        <path d="M24.5 64 C25 59.5 27 56.5 30 55.8 L38.6 55.8 C41.6 56.5 43.6 59.5 44.1 64 Z" />
      </g>
      <g className="eye">
        <g transform="rotate(-24 25.6 42.4)">
          <ellipse cx="25.6" cy="42.4" rx="5.4" ry="7.4" fill="#9a9a9a" />
          <ellipse cx="26.4" cy="42.2" rx="4.4" ry="6.4" fill="#0a0a0a" />
        </g>
      </g>
      <g className="eye">
        <g transform="rotate(22 43.2 44.2)">
          <ellipse cx="43.2" cy="44.2" rx="4.6" ry="6.6" fill="#9a9a9a" />
          <ellipse cx="43.9" cy="44" rx="3.7" ry="5.6" fill="#0a0a0a" />
        </g>
      </g>
      <g stroke="#0a0a0a" strokeWidth="1.6" strokeLinecap="round">
        <path d="M23.4 33.4 L22.6 30.6 M26.4 32.7 L26.1 29.9" />
        <path d="M44.6 35.9 L45.4 33.2 M47.4 37 L48.6 34.5" />
      </g>
      <path
        d="M34.4 57.2 L35.3 60.1 L38.2 60.1 L35.8 61.8 L36.7 64 L34.4 62.6 L32.1 64 L33 61.8 L30.6 60.1 L33.5 60.1 Z"
        fill="#0a0a0a"
      />
    </svg>
  )
}
