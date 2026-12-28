declare const __CONTACT__: string

/** Nobody is named: most likely the reader is the one who has just installed the site. */
export const nobodyNamed = !__CONTACT__.trim()

/** Whom to write to about a key, a closed team or a blocked account. It is set when the site is built (BLACKLODGE_CONTACT). */
export function Contact({ where = false }: { where?: boolean }) {
  const contact = __CONTACT__.trim()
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
