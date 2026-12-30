declare const __CONTACT__: string

const contact = (document.querySelector<HTMLMetaElement>('meta[name=contact]')?.content ?? __CONTACT__).trim()

/** Nobody is named: most likely the reader is the one who has just installed the site. */
export const nobodyNamed = !contact

/** Whom to write to about a key, a closed team or a blocked account. BLACKLODGE_CONTACT sets it: for the API, or when the site is built. */
export function Contact({ where = false }: { where?: boolean }) {
  if (!contact) return <>the site administrator</>
  if (contact.startsWith('@'))
    return (
      <>
        <a href={'https://t.me/' + contact.slice(1)} target="_blank" rel="noreferrer">
          {contact}
        </a>
        {where && ' on Telegram'}
      </>
    )
  return (
    <a href={/^https?:/.test(contact) ? contact : 'mailto:' + contact} target="_blank" rel="noreferrer">
      {contact.replace(/^https?:\/\//, '')}
    </a>
  )
}
