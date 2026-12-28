// biome-ignore lint/suspicious/noRedundantUseStrict: this is an ordinary script, not a module
'use strict'
{
  const notion = document.getElementById('notion')
  const passkey = document.getElementById('passkey')
  const message = document.getElementById('message')
  const enabled = document.getElementById('gate').dataset.enabled === 'true'
  // Russian for a browser that is set to Russian, English for everybody else.
  const russian = /^ru\b/i.test(navigator.language)
  const say = (english, inRussian) => (russian ? inRussian : english)
  const errors = {
    not_member: say(
      'Only members of the team can sign in. If you would like to try it, write to ',
      'Войти могут только участники команды. Чтобы попробовать сервис, напишите ',
    ),
    blocked: say('This account is blocked. Questions: ', 'Этот аккаунт заблокирован. По вопросам пишите '),
    cancelled: say('Sign-in was cancelled.', 'Вход отменён.'),
    expired: say('Sign-in took too long. Try again.', 'Вход занял слишком много времени. Попробуйте ещё раз.'),
    notion: say('Notion did not answer. Try again later.', 'Notion не ответил. Попробуйте позже.'),
    off: say('Sign-in is not set up on this site.', 'Вход на сайте не настроен.'),
  }
  // what the server says about a passkey; anything else is told in one common line
  const passkeyErrors = {
    'The request expired. Try again.': 'Запрос устарел. Попробуйте ещё раз.',
    'The device did not confirm it was you (Face ID, Touch ID or PIN)': 'Устройство не подтвердило, что это вы.',
    'This passkey is not known here. Sign in with Notion and add it again.':
      'Сайт не знает этот passkey. Войдите через Notion и добавьте его заново.',
    'Cannot check the team list right now. Sign in with Notion.':
      'Не удалось проверить список команды. Войдите через Notion.',
    "You are no longer in the team's Notion workspace": 'Вас больше нет в пространстве команды в Notion.',
    'This account is blocked by the site administrator': 'Этот аккаунт заблокирован администратором сайта.',
  }
  if (russian) {
    const [first, page] = document.querySelectorAll('#hint span')
    first.textContent = 'Первый вход через Notion, потом можно добавить passkey.'
    page.textContent =
      'Notion попросит страницу: подойдёт любая. Нужные владелец команды подключит потом, во вкладке Notion.'
    for (const words of [message, document.getElementById('hint')]) words.lang = 'ru'
  }
  const reason = new URLSearchParams(location.search).get('auth_error')
  if (!enabled) {
    notion.disabled = passkey.disabled = true
    message.textContent = errors.off
  } else if (reason) {
    message.textContent = Object.hasOwn(errors, reason)
      ? errors[reason]
      : say('Could not sign in.', 'Не удалось войти.')
    if (reason === 'not_member' || reason === 'blocked') {
      const whom = document.getElementById('gate').dataset.contact
      if (!whom) message.append(say('the administrator.', 'администратору.'))
      else {
        const telegram = whom.startsWith('@')
        const contact = document.createElement('a')
        contact.href = telegram ? 'https://t.me/' + whom.slice(1) : /^https?:/.test(whom) ? whom : 'mailto:' + whom
        contact.textContent = whom.replace(/^https?:\/\//, '')
        message.append(contact, telegram ? say(' on Telegram.', ' в Telegram.') : '.')
      }
    }
    history.replaceState(null, '', location.pathname + location.hash)
  }

  // The first way to Notion can take seconds or end with nothing. The tap is answered at once; more taps in the first
  // seconds would only start the way over, later ones are the cure.
  let slow
  const settle = () => {
    clearTimeout(slow)
    notion.removeAttribute('aria-busy')
  }
  const advise = () => {
    settle()
    message.textContent = say(
      'Notion did not open? Press again, or try another browser or network.',
      'Notion не открылся? Нажмите ещё раз либо попробуйте другой браузер или сеть.',
    )
  }
  notion.onclick = () => {
    if (notion.hasAttribute('aria-busy')) return
    notion.setAttribute('aria-busy', 'true')
    message.textContent = say('Opening Notion…', 'Открываю Notion…')
    slow = setTimeout(advise, 5000)
    try {
      sessionStorage.setItem('blacklodge-opening', Date.now())
    } catch {
      /* no storage: only no advice after a reload */
    }
    const link = new URL('/auth/notion/login', location.origin)
    if (location.hash) link.searchParams.set('next', location.hash)
    location.assign(link)
  }
  // back without Notion: from its app, with the browser's button, or the browser loaded this page anew
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && notion.hasAttribute('aria-busy')) advise()
  })
  addEventListener('pageshow', event => {
    if (event.persisted && notion.hasAttribute('aria-busy')) advise()
  })
  try {
    const opened = Number(sessionStorage.getItem('blacklodge-opening'))
    sessionStorage.removeItem('blacklodge-opening')
    if (enabled && !reason && Date.now() - opened < 60000) advise()
  } catch {
    /* the same */
  }
  const decode = value => Uint8Array.from(atob(value.replace(/-/g, '+').replace(/_/g, '/')), c => c.charCodeAt(0))
  const encode = buf =>
    btoa(String.fromCharCode(...new Uint8Array(buf)))
      .replace(/\+/g, '-')
      .replace(/\//g, '_')
      .replace(/=+$/, '')
  async function login(path, data) {
    const res = await fetch('/auth/passkey/login' + path, {
      method: 'POST',
      cache: 'no-store',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    })
    const result = await res.json()
    if (!res.ok) throw new Error(result.error)
    return result
  }
  passkey.onclick = async () => {
    if (!window.isSecureContext || !window.PublicKeyCredential || !navigator.credentials) {
      message.textContent = say(
        'Passkeys do not work here. Sign in with Notion.',
        'Здесь passkey не работает. Войдите через Notion.',
      )
      return
    }
    settle()
    passkey.disabled = true
    message.textContent = ''
    try {
      const opts = await login('/options', {})
      const credential = await navigator.credentials.get({ publicKey: { ...opts, challenge: decode(opts.challenge) } })
      const { clientDataJSON, authenticatorData, signature, userHandle } = credential.response
      await login('', {
        id: credential.id,
        response: {
          clientDataJSON: encode(clientDataJSON),
          authenticatorData: encode(authenticatorData),
          signature: encode(signature),
          userHandle: userHandle ? encode(userHandle) : null,
        },
      })
      location.replace('/workspace/' + (location.hash === '#workspace' ? '' : location.hash))
    } catch (error) {
      if (!['NotAllowedError', 'AbortError'].includes(error.name)) {
        message.textContent = Object.hasOwn(passkeyErrors, error.message)
          ? say(error.message.replace(/[^.]$/, '$&.'), passkeyErrors[error.message])
          : say(
              'Could not sign in with the passkey. Sign in with Notion.',
              'Не удалось войти с passkey. Войдите через Notion.',
            )
      }
      passkey.disabled = false
    }
  }

  const scene = startScene(document.getElementById('fog'), document.querySelector('.mascot .bi'))
  if (!matchMedia('(prefers-reduced-motion: reduce)').matches) {
    requestAnimationFrame(function frame(t) {
      if (!document.hidden) scene.draw(t)
      requestAnimationFrame(frame)
    })
  }
}
