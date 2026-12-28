/* Typed text stays in this browser until the server has it: a reload or a lost connection must not lose it.
   A draft belongs to one account. Another person in the same browser neither sees it nor sends it. */
let owner = '',
  store = () => localStorage
/** short: the drafts live only as long as this tab (a demo, where every visitor is the same person). */
export function setDraftOwner(id, short = false) {
  owner = id
  store = short ? () => sessionStorage : () => localStorage
}

const PREFIX = 'blacklodge-draft:1:'
/** path is made of the team, the place and the object. Every part is encoded, so different places never share a name. */
const name = path => PREFIX + [owner, ...path].map(part => encodeURIComponent(String(part))).join('/')

export function readDraft(path) {
  if (!owner) return null
  try {
    return JSON.parse(store().getItem(name(path)) ?? 'null')
  } catch {
    return null
  }
}

export function keepDraft(path, draft) {
  if (!owner) return
  try {
    store().setItem(name(path), JSON.stringify(draft))
  } catch {
    /* storage unavailable: the text is still in the field */
  }
}

export function dropDraft(path) {
  try {
    store().removeItem(name(path))
  } catch {
    /* storage unavailable */
  }
}

/** Last parts of the paths of the drafts that lie directly inside this place. */
export function draftsIn(path) {
  if (!owner) return []
  const start = name(path) + '/'
  try {
    return Object.keys(store())
      .filter(key => key.startsWith(start) && !key.slice(start.length).includes('/'))
      .map(key => decodeURIComponent(key.slice(start.length)))
  } catch {
    return []
  }
}
