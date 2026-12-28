import { type ComponentProps, type Ref, useEffect, useImperativeHandle, useRef, useState } from 'react'
import { isLightTheme } from './workspaceChrome'

const stillKey = 'blacklodge-show-static'
const wantsStill = () => {
  try {
    return localStorage.getItem(stillKey) === '1'
  } catch {
    return false
  }
}

/** A presentation in its sandbox. The player repaints itself for the light theme, so the show goes on when the theme changes.
    Static (slides as finished pictures) is chosen in the player, which cannot keep anything itself, and holds for all presentations. */
export function ShowFrame({
  src,
  hash = '',
  ref,
  ...rest
}: ComponentProps<'iframe'> & {
  src: string
  hash?: string
  ref: Ref<HTMLIFrameElement>
}) {
  const frame = useRef<HTMLIFrameElement>(null)
  useImperativeHandle(ref, () => frame.current!)
  const [address] = useState(
    () => src + (isLightTheme() ? '?show=light' : '?show=dark') + (!hash && wantsStill() ? '&static=1' : '') + hash,
  ) // it must not change, or the show would start again
  useEffect(() => {
    const tell = () =>
      frame.current?.contentWindow?.postMessage({ blacklodgeTheme: isLightTheme() ? 'light' : 'dark' }, '*')
    const element = frame.current!
    element.addEventListener('load', tell)
    const stop = window.blacklodgeTheme.subscribe(tell)
    const listen = (event: MessageEvent) => {
      if (event.source !== element.contentWindow || typeof event.data?.blacklodgeStatic !== 'boolean') return
      try {
        localStorage.setItem(stillKey, event.data.blacklodgeStatic ? '1' : '0')
      } catch {
        /* storage unavailable */
      }
    }
    addEventListener('message', listen)
    return () => {
      element.removeEventListener('load', tell)
      removeEventListener('message', listen)
      stop()
    }
  }, [])
  return <iframe {...rest} ref={frame} src={address} referrerPolicy="no-referrer" />
}
