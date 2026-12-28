;(() => {
  const storageKey = 'blacklodge-theme'
  const system = matchMedia('(prefers-color-scheme: dark)')
  const listeners = new Set()
  const themeColor = document.querySelector('meta[name="theme-color"]')
  const normalize = value => (value === 'dark' || value === 'light' ? value : 'system')
  const readPreference = () => {
    try {
      return normalize(localStorage.getItem(storageKey))
    } catch {
      return 'system'
    }
  }
  let preference = readPreference()

  function applyTheme() {
    const theme = preference === 'system' ? (system.matches ? 'dark' : 'light') : preference
    document.documentElement.dataset.theme = theme
    if (themeColor) themeColor.content = theme === 'dark' ? '#050505' : '#DCDDDC'
    for (const listener of listeners) listener()
  }

  system.addEventListener('change', () => {
    if (preference === 'system') applyTheme()
  })
  addEventListener('storage', event => {
    if (event.key !== storageKey && event.key !== null) return
    const next = readPreference()
    if (next === preference) return
    preference = next
    applyTheme()
  })

  window.blacklodgeTheme = {
    getPreference: () => preference,
    setPreference(value) {
      preference = normalize(value)
      try {
        localStorage.setItem(storageKey, preference)
      } catch {
        // Switching still works for the current page.
      }
      applyTheme()
    },
    subscribe(listener) {
      listeners.add(listener)
      return () => {
        listeners.delete(listener)
      }
    },
  }
  applyTheme()
})()
