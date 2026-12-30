import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { defineConfig, searchForWorkspaceRoot } from 'vite'

// The version of the site: 2 is this new version, then the number of the commit counted from the very first one.
// A release is built from a copy without git, so there the number is given.
const commits = () => {
  try {
    return execFileSync('git', ['rev-list', '--count', 'HEAD'], { stdio: ['ignore', 'pipe', 'ignore'] })
      .toString()
      .trim()
  } catch {
    return ''
  }
}
const number = process.env.BLACKLODGE_COMMITS || commits()
// The ready image carries the number of its release instead.
const version = process.env.BLACKLODGE_VERSION || (number ? `2.${number}` : '2')

export default defineConfig({
  define: {
    __VERSION__: JSON.stringify(version),
    // Whom people of this site write to: @name in Telegram, an address of a page, an e-mail, or nothing.
    __CONTACT__: JSON.stringify(process.env.BLACKLODGE_CONTACT ?? ''),
  },
  base: '/workspace/',
  // The admin panel is a page of its own: nobody else loads its code.
  build: { rollupOptions: { input: ['index.html', 'admin.html'] } },
  server: {
    host: '127.0.0.1',
    fs: {
      allow: [
        searchForWorkspaceRoot(process.cwd()),
        fileURLToPath(new URL('../../app/static/', import.meta.url)),
        fileURLToPath(new URL('../../app/fonts/', import.meta.url)),
      ],
    },
    proxy: { '/api/v2': 'http://127.0.0.1:8090', '/static': 'http://127.0.0.1:8090' },
  },
})
