import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { Script } from 'node:vm'

test('library graph places stronger pairs closer with deterministic coordinates', async () => {
  const { layout } = await import('../nextstack/web/src/paperLayout.mjs')
  const graph = {
    nodes: [{ id: 1 }, { id: 2 }, { id: 3 }, { id: 4 }],
    edges: [
      { source: 1, target: 2, closeness: 1 },
      { source: 1, target: 3, closeness: 0 },
    ],
  }
  const points = layout(graph)
  const distance = (a, b) => Math.hypot(points.get(a).x - points.get(b).x, points.get(a).y - points.get(b).y)
  assert.ok(distance(1, 2) < distance(1, 3))
  assert.ok(Number.isFinite(points.get(4).x))
  assert.deepEqual(points, layout(graph))
})

test('road wanders, joins its parts and shows people only beside their stages', async () => {
  const { companies, road } = await import('../nextstack/web/src/roadLine.mjs')
  const points = [0, 1, 2, 3, 4, 5].map(i => ({
    x: i < 3 ? 100 + i * 200 : 500 - (i - 3) * 200,
    y: i < 3 ? 30 : 164,
    row: i < 3 ? 0 : 1,
  }))
  const options = { narrow: false, rowHeight: 134, tail: 56 }
  const map = road(points, [['Ann'], ['Ann', 'Bob'], [], [], ['Bob'], []], options)
  const ends = map.segments.map(line => {
    const all = line.match(/[-\d.]+ [-\d.]+/g).map(p => p.split(' ').map(Number))
    return [all[0], all.at(-1)]
  })
  ends
    .slice(1)
    .forEach(([start], i) =>
      assert.ok(Math.hypot(start[0] - ends[i][1][0], start[1] - ends[i][1][1]) < 1.5, 'gap at ' + i),
    )
  map.nodes.forEach((node, i) => assert.ok(Math.hypot(node.x - points[i].x, node.y - points[i].y) < 12))
  // It winds, but smoothly: no corner between two neighbouring curves, and no trembling between two stages.
  const curves = map.segments.flatMap(line =>
    line
      .split(' C ')
      .slice(1)
      .map(part => part.match(/[-\d.]+/g).map(Number)),
  )
  curves.slice(1).forEach(([x, y], i) => {
    const [, , cx, cy, ex, ey] = curves[i]
    const turn = Math.abs(Math.atan2(y - ey, x - ex) - Math.atan2(ey - cy, ex - cx))
    assert.ok(Math.min(turn, 2 * Math.PI - turn) < 0.12, 'corner at curve ' + i)
  })
  const heights = Array.from({ length: 40 }, (_, k) => map.at(0, k / 39).y)
  assert.ok(Math.max(...heights) - Math.min(...heights) > 3)
  const turns = heights.slice(2).filter((y, k) => (y - heights[k + 1]) * (heights[k + 1] - heights[k]) < 0).length
  assert.ok(turns <= 2, turns + ' bends between two stages')
  const again = road(points, [['Ann'], ['Ann', 'Bob'], [], [], ['Bob'], []], options)
  assert.equal(JSON.stringify(map), JSON.stringify(again))
  assert.deepEqual(
    map.ways.map(way => way.name),
    ['Ann', 'Bob'],
  )
  const xs = map.ways[0].layers
    .join(' ')
    .match(/[\d.]+ [\d.]+/g)
    .map(p => p.split(' ').map(Number))
  assert.ok(xs.every(([x, y]) => y < 90 && x < 405)) // Ann is gone half way to the third stage
  // A line is whole beside its stages, and every next layer of it is a little shorter.
  assert.equal(map.ways[0].layers[0].match(/M/g).length, 1)
  map.ways[0].layers.slice(1).forEach((layer, i) => assert.ok(layer && layer.length <= map.ways[0].layers[i].length))
  assert.deepEqual(road([], [], options).ways, [])
  assert.deepEqual(
    companies([
      ['a', 'b'],
      ['c', 'd'],
      ['b', 'c'],
      ['e', 'f'],
    ]).map(list => list.sort().join('')),
    ['abcd', 'ef'],
  )
  // Ann and Bob come together at the stage with shared work and stay apart at the other one.
  const people = [
      ['Ann', 'Bob'],
      ['Ann', 'Bob'],
    ],
    pair = road(points.slice(0, 2), people, { ...options, shared: [[], [['Ann', 'Bob']]] })
  const gap = stage => {
    const node = pair.nodes[stage]
    const [ann, bob] = pair.ways.map(
      way =>
        [...way.layers.join(' ').matchAll(/([\d.-]+) ([\d.-]+)/g)]
          .map(([, x, y]) => [Number(x), Number(y)])
          .sort((a, b) => Math.abs(a[0] - node.x) - Math.abs(b[0] - node.x))[0][1],
    )
    return Math.abs(ann - bob)
  }
  assert.ok(gap(0) > 15 && gap(1) < 6, `${gap(0)} ${gap(1)}`)
})

test('checkpoint calendar uses Monday as the first weekday and handles leap years', async () => {
  const { monthDays } = await import('../nextstack/web/src/checkpoint.mjs')
  const february = monthDays(2024, 1)
  assert.deepEqual(february.slice(0, 7), [null, null, null, 1, 2, 3, 4])
  assert.deepEqual(february.slice(-7), [26, 27, 28, 29, null, null, null])
  assert.equal(monthDays(2025, 1).filter(Boolean).length, 28)
  assert.deepEqual(monthDays(2024, 0).slice(0, 7), [1, 2, 3, 4, 5, 6, 7])
})

const themeScript = new Script(readFileSync(new URL('../nextstack/web/public/theme.js', import.meta.url), 'utf8'))

function bootTheme({ storage = new Map(), dark = false, blocked = false } = {}) {
  const mediaEvents = new EventTarget()
  const windowEvents = new EventTarget()
  const window = {}
  const root = { dataset: {} }
  const meta = {}
  const media = { matches: dark, addEventListener: mediaEvents.addEventListener.bind(mediaEvents) }
  themeScript.runInNewContext({
    window,
    document: { documentElement: root, querySelector: () => meta },
    matchMedia: () => media,
    addEventListener: windowEvents.addEventListener.bind(windowEvents),
    localStorage: {
      getItem: key => {
        if (blocked) throw Error('Storage disabled')
        return storage.get(key)
      },
      setItem: (key, value) => {
        if (blocked) throw Error('Storage disabled')
        storage.set(key, value)
      },
    },
  })
  return {
    theme: window.blacklodgeTheme,
    root,
    meta,
    systemTheme(dark) {
      media.matches = dark
      mediaEvents.dispatchEvent(new Event('change'))
    },
    updateStorage(key) {
      const event = new Event('storage')
      event.key = key
      windowEvents.dispatchEvent(event)
    },
  }
}

test('system theme follows color-scheme changes until the user sets an override', () => {
  const page = bootTheme()
  assert.equal(page.theme.getPreference(), 'system')
  assert.equal(page.root.dataset.theme, 'light')
  assert.equal(page.meta.content, '#DCDDDC')
  page.systemTheme(true)
  assert.equal(page.root.dataset.theme, 'dark')
  assert.equal(page.meta.content, '#050505')
  page.theme.setPreference('light')
  page.systemTheme(false)
  page.systemTheme(true)
  assert.equal(page.root.dataset.theme, 'light')
  page.theme.setPreference('system')
  assert.equal(page.root.dataset.theme, 'dark')
})

test('theme overrides persist across reloads and sync across tabs', () => {
  const storage = new Map()
  const page = bootTheme({ storage })
  page.theme.setPreference('dark')
  const reopened = bootTheme({ storage })
  assert.equal(reopened.root.dataset.theme, 'dark')
  const changes = []
  const unsubscribe = reopened.theme.subscribe(() => changes.push(reopened.theme.getPreference()))
  page.theme.setPreference('light')
  reopened.updateStorage('unrelated')
  assert.equal(reopened.root.dataset.theme, 'dark')
  reopened.updateStorage('blacklodge-theme')
  assert.equal(reopened.root.dataset.theme, 'light')
  assert.deepEqual(changes, ['light'])
  unsubscribe()
  storage.clear()
  reopened.updateStorage(null)
  assert.equal(reopened.theme.getPreference(), 'system')
  assert.deepEqual(changes, ['light'])
})

test('theme selection still works when storage is blocked or contains an unknown preference', () => {
  const blocked = bootTheme({ blocked: true })
  blocked.theme.setPreference('dark')
  assert.equal(blocked.root.dataset.theme, 'dark')
  const invalid = bootTheme({ storage: new Map([['blacklodge-theme', 'sepia']]) })
  assert.equal(invalid.theme.getPreference(), 'system')
  assert.equal(invalid.root.dataset.theme, 'light')
})

test('a Notion page with several tables is split into parts', async () => {
  const { partsOf } = await import('../nextstack/web/src/notionShape.mjs')
  const say = (id, text, type = 'paragraph') => ({ id, type, text: text ? [{ text }] : [] })
  const table = id => ({ id, type: 'child_database', title: id, text: [], tables: [] })
  const ids = parts => parts.map(part => part.id + ':' + part.blocks.map(block => block.id))
  const page = [
    table('A'),
    say('gap', ''),
    say('note', 'a link'),
    say('head', 'About B', 'heading_2'),
    say('intro', 'words'),
    table('B'),
    { id: 'P', type: 'child_page', title: 'P', text: [] },
  ]
  assert.deepEqual(ids(partsOf(page)), ['A:A', 'B:head,intro,B', 'P:P', 'text:gap,note'])
  assert.deepEqual(ids(partsOf([say('first', 'intro'), table('A'), table('B')])), ['text:first', 'A:A', 'B:B'])
  assert.deepEqual(ids(partsOf([table('A'), say('gap', ''), table('B')])), ['A:A', 'B:B']) // empty lines are not a part
  assert.deepEqual(ids(partsOf([table('A'), table('B')], true)), ['A:A', 'B:B', 'text:']) // a place to write
  assert.deepEqual(partsOf([say('first', 'intro'), table('A')]), [])
  const file = { id: 'F', type: 'file', text: [], name: 'a.pptx' }
  const named = notes => partsOf([table('A'), table('B'), ...notes]).at(-1).title
  assert.equal(named([say('l', 'https://a.b/c'), say('gap', ''), file]), 'Links and files')
  assert.equal(named([say('l', 'see https://a.b/c'), file]), 'Text')
})

test('a table is shown by what it holds, whatever its columns are called', async () => {
  const { inOrder, numberColumn, leadColumn, bestView } = await import('../nextstack/web/src/notionShape.mjs')
  const make = (types, rows) => ({
    next: null,
    columns: Object.entries(types).map(([name, type]) => ({ name, type })),
    rows: rows.map((cells, id) => ({
      id,
      cells: cells.map(value => ({ text: value === '' ? [] : [{ text: String(value) }] })),
    })),
  })
  const order = (numbers, extra = {}) => ({
    ...make(
      { A: 'title', No: 'number' },
      numbers.map((n, i) => ['row ' + i, n]),
    ),
    ...extra,
  })
  assert.deepEqual(
    inOrder(order([10, 3, '', 1, 2, 4, 5, 6, 7])).map(row => row.id),
    [2, 3, 4, 1, 5, 6, 7, 8, 0],
  )
  assert.equal(numberColumn(order([3, 2, 1], { next: 'more' })), -1) // only a part of the rows is here
  assert.equal(numberColumn(order([3, 2, 1], { linked: true })), -1)
  const called = (name, numbers) => {
    const table = order(numbers)
    table.columns[1].name = name
    return table
  }
  assert.equal(numberColumn(called('Accuracy gain', [3, 1, 2])), -1) // small results are not numbers of rows
  assert.equal(numberColumn(called('Accuracy gain', [1, 2, 3])), -1)
  assert.equal(numberColumn(called('Which one', [6, 5, 4, 2, 1])), 1) // they run in order already
  for (const name of ['№', '#', 'No.', 'Номер', '№ п/п', 'ID', ''])
    assert.equal(numberColumn(called(name, [3, 1, 2])), 1, name)
  for (const other of [
    [2024, 2025, 2026],
    [1, 1, 2],
    [0.5, 1, 2],
    [1, 50, 900],
    [5, 6, 7],
  ])
    assert.equal(numberColumn(order(other)), -1, String(other))

  const long = 'x'.repeat(200)
  const texts = { A: 'title', B: 'rich_text', C: 'rich_text', D: 'rich_text' }
  assert.equal(
    leadColumn(
      make(texts, [
        ['a', '', long, ''],
        ['b', long, long, ''],
      ]),
    ),
    2,
  ) // most rows have it
  assert.equal(
    leadColumn(
      make({ ...texts, Summary: 'rich_text' }, [
        ['a', long, long, long, long],
        ['b', long, long, '', ''],
      ]),
    ),
    4,
  )
  assert.equal(leadColumn(make(texts, [['a', 'short', '', '']])), -1)

  const runs = { Model: 'title', ER: 'number', Acc: 'number', Seed: 'number' }
  assert.equal(
    bestView(
      make(runs, [
        ['m', 1.5, 60, 1],
        ['n', 2, 70, 2],
      ]),
    ),
    'table',
  )
  assert.equal(
    bestView(
      make(texts, [
        ['a', long, long, 'x'],
        ['b', long, '', 'x'],
      ]),
    ),
    'cards',
  )
  assert.equal(
    bestView(
      make({ A: 'title', Link: 'url' }, [
        ['a', 'https://a.b'],
        ['b', 'https://a.c'],
      ]),
    ),
    'cards',
  )
})

test('a page of Notion follows the one above it until it has a choice of its own', async () => {
  const { statesOf, needed } = await import('../nextstack/web/src/notionTree.mjs')
  const page = (id, parent = null) => ({ id, parent })
  const pages = [page('A'), page('B', 'A'), page('C', 'B'), page('D')]
  const own = new Map([
    ['A', { shown: true, read_only: true }],
    ['C', { shown: false, read_only: false }],
  ])
  const states = showNew =>
    [...statesOf(pages, showNew, own)]
      .map(([id, state]) => id + (state.shown ? (state.read_only ? 'r' : 'w') : '-'))
      .join(' ')
  assert.equal(states(false), 'Ar Br C- D-')
  assert.equal(states(true), 'Ar Br C- Dw')
  assert.deepEqual(needed(pages, own), [
    { id: 'A', shown: true, read_only: true },
    { id: 'C', shown: false, read_only: false },
  ])
})

test('drafts belong to one account and one place', async () => {
  const drafts = await import('../nextstack/web/src/drafts.mjs')
  const store = {},
    tab = {}
  globalThis.localStorage = new Proxy(store, {
    get: (_, key) =>
      ({
        getItem: name => store[name] ?? null,
        setItem: (name, value) => {
          store[name] = value
        },
        removeItem: name => {
          delete store[name]
        },
      })[key] ?? store[key],
  })
  try {
    drafts.keepDraft(['md', 'a', 1], { text: 'nobody is signed in' })
    assert.deepEqual(store, {})
    drafts.setDraftOwner('anna')
    drafts.keepDraft(['notion', 'team/page', 'block'], { text: 'mine' })
    drafts.keepDraft(['notion', 'team/page', 'row|Name/of'], { text: 'cell' })
    drafts.keepDraft(['notion', 'team', 'page/block'], { text: 'another place' })
    assert.deepEqual(drafts.draftsIn(['notion', 'team/page']).sort(), ['block', 'row|Name/of'])
    drafts.setDraftOwner('boris')
    assert.equal(drafts.readDraft(['notion', 'team/page', 'block']), null)
    assert.deepEqual(drafts.draftsIn(['notion', 'team/page']), [])
    drafts.setDraftOwner('anna')
    assert.deepEqual(drafts.readDraft(['notion', 'team/page', 'block']), { text: 'mine' })
    drafts.dropDraft(['notion', 'team/page', 'block'])
    assert.equal(drafts.readDraft(['notion', 'team/page', 'block']), null)
    globalThis.sessionStorage = {
      getItem: name => tab[name] ?? null,
      setItem: (name, value) => {
        tab[name] = value
      },
    }
    drafts.setDraftOwner('guest', true)
    drafts.keepDraft(['md', 'a', 1], { text: 'in a demo' })
    assert.equal(Object.keys(tab).length, 1)
    assert.ok(!Object.keys(store).some(name => name.includes('guest')), 'nothing stays in the browser')
    drafts.setDraftOwner('anna')
    globalThis.localStorage = {
      getItem() {
        throw new Error('blocked')
      },
      setItem() {
        throw new Error('full')
      },
      removeItem() {
        throw new Error('blocked')
      },
    }
    drafts.keepDraft(['md', 'a', 1], { text: 'x' })
    assert.equal(drafts.readDraft(['md', 'a', 1]), null)
    drafts.dropDraft(['md', 'a', 1])
  } finally {
    delete globalThis.localStorage
    delete globalThis.sessionStorage
    drafts.setDraftOwner('')
  }
})

test('text typed during a save goes after its answer, also when the page is being left', async () => {
  const { saveQueue } = await import('../nextstack/web/src/saveQueue.mjs')
  const sent = [],
    answers = []
  const queue = saveQueue((value, leaving) => {
    sent.push([value, leaving])
    return new Promise((resolve, reject) => answers.push({ resolve, reject }))
  }, 5)
  const turn = () => new Promise(resolve => setTimeout(resolve, 1))
  queue.later('A')
  void queue.flush()
  await turn()
  queue.later('B')
  void queue.flush(true)
  void queue.flush(true) // the page is hidden and then closed
  await turn()
  assert.deepEqual(sent, [['A', false]])
  answers[0].resolve()
  await turn()
  assert.deepEqual(sent, [
    ['A', false],
    ['B', true],
  ])
  answers[1].reject(new Error('offline'))
  await queue.flush(true)
  // With nothing on the way the last text is sent at once, before the page is gone.
  queue.later('C')
  void queue.flush(true)
  await Promise.resolve()
  assert.deepEqual(sent.at(-1), ['C', true])
  answers[2].resolve()
  await turn()
  queue.later('D')
  const failing = queue.flush()
  await turn()
  answers[3].reject(new Error('refused'))
  await assert.rejects(failing, /refused/)
  queue.later('E')
  queue.cancel()
  await queue.flush().catch(() => {})
  await new Promise(resolve => setTimeout(resolve, 10))
  assert.equal(sent.length, 4)
})

test('the search of the page ranks by words for every letter', async () => {
  const { byWords, fuse, wordIndex } = await import('../nextstack/web/src/wordSearch.mjs')
  const index = wordIndex([
    {
      id: 1,
      fields: [
        ['Reducing hallucinations in vision models', 3],
        ['Ann Lee', 2],
        ['We study models that see', 1],
      ],
    },
    {
      id: 2,
      fields: [
        ['Sparse autoencoders', 3],
        ['Bo Ann', 2],
        ['One hallucination is mentioned among many other words of a long abstract', 1],
      ],
    },
    {
      id: 3,
      fields: [
        ['Обзор галлюцинаций', 3],
        [null, 2],
        ['', 1],
      ],
    },
  ])
  // A title counts more than an abstract, the word may be only begun or have another ending.
  for (const text of ['hal', 'halluc', 'Hallucination']) assert.deepEqual(byWords(index, text), [1, 2])
  assert.deepEqual(byWords(index, 'autoencoders sparse'), [2])
  assert.deepEqual(byWords(index, 'галлюц'), [3])
  for (const text of ['zzz', 'chemistry of football', 'that such']) assert.deepEqual(byWords(index, text), [])
  assert.deepEqual(byWords(index, ' - '), [])
  assert.deepEqual(byWords(wordIndex([]), 'hal'), [])
  assert.deepEqual(fuse([1, 2], [2, 3]), [2, 1, 3])
})

test('the drawn glass bends its rim, leaves the middle alone and shows nothing twice', async () => {
  const { BAND, bend, bends } = await import('../nextstack/web/src/glassLens.mjs')
  const width = 48,
    height = 34,
    scale = 2,
    margin = 16
  const round = (x, y, w, h) => (Math.min(w, h) / 2) * (1 - Math.hypot((x - w / 2) / (w / 2), (y - h / 2) / (h / 2)))
  const shape = bends(width, height, scale, round)
  const picture = (w, h) => ({ width: w, height: h, data: new Uint8ClampedArray(w * h * 4) })
  const source = picture((width + margin * 2) * scale, (height + margin * 2) * scale),
    target = picture(shape.columns, shape.rows)
  const options = { width, height, scale, margin, ground: [7, 7, 7] }
  const middle = ((shape.rows / 2) * shape.columns + shape.columns / 2) * 4
  assert.ok(
    shape.rim.length > 0 && shape.rim.every(item => item.at !== middle && Math.hypot(item.dx, item.dy) <= 0.5 + 1e-9),
  )
  bend(source, target, shape, options)
  assert.ok(
    target.data.every(value => value === 0),
    'nothing under the glass, nothing on it',
  )
  // A white line runs under the left half.
  const line = Math.round((margin + 7) * scale)
  for (let row = 0; row < source.height; row++)
    source.data.fill(255, (row * source.width + line) * 4, (row * source.width + line) * 4 + 4)
  bend(source, target, shape, options)
  const at = (column, row) => [
    ...target.data.slice((row * shape.columns + column) * 4, (row * shape.columns + column) * 4 + 4),
  ]
  assert.equal(target.data[middle + 3], 0, 'the middle is clear')
  const row = shape.rows / 2,
    own = at(14, row)
  assert.deepEqual([own[3], own[0] < 60], [255, true], 'the line is covered where it was')
  const moved = Array.from({ length: shape.columns }, (_, column) => at(column, row)).findIndex(
    (colour, column) => column !== 14 && Math.max(...colour.slice(0, 3)) > 200,
  )
  assert.ok(moved >= 0 && moved !== 14, 'and is seen in another place')
  assert.ok(BAND > 0)
})

test('the glass of a tab keeps its middle, bends its rim and carries the light from side to side', async () => {
  const { bends, bendWhole, capsule, film } = await import('../nextstack/web/src/glassLens.mjs')
  const width = 80,
    height = 34,
    scale = 1,
    margin = 18,
    picture = (w, h) => ({ width: w, height: h, data: new Uint8ClampedArray(w * h * 4) })
  const shape = bends(width, height, scale, capsule),
    source = picture(width + margin * 2, height + margin * 2)
  for (let row = 0; row < source.height; row++)
    for (let column = 0; column < source.width; column++)
      source.data.set([column, row, 0, 255], (row * source.width + column) * 4)
  const glass = from => {
    const target = picture(shape.columns, shape.rows)
    bendWhole(source, target, shape, { scale, margin, power: 1.3 })
    if (from !== undefined) film(target, shape, { width, height, from, day: false })
    return (column, row) => [...target.data.slice((row * width + column) * 4, (row * width + column) * 4 + 4)]
  }
  const plain = glass()
  assert.deepEqual(plain(40, 17), [40 + margin, 17 + margin, 0, 255], 'the middle is not moved')
  assert.ok(plain(40, 1)[1] > 1 + margin + 4, 'the rim shows what lies deeper')
  const left = glass(0.1),
    right = glass(0.9)
  assert.deepEqual(left(40, 17), plain(40, 17), 'no light on the middle')
  assert.ok(left(18, 0)[2] > right(18, 0)[2] && right(62, 0)[2] > left(62, 0)[2], 'the light has moved')
})

test('the spring of a drop never jerks and comes to its place on any screen', async () => {
  const { spring } = await import('../nextstack/web/src/glassLens.mjs')
  for (const passed of [1, 0.5])
    for (const way of [40, 120, 700]) {
      let at = 0,
        speed = 0,
        jerk = 0,
        far = 0,
        frames = 0
      while (Math.abs(way - at) > 0.5 || Math.abs(speed) > 0.1) {
        const before = speed
        ;[at, speed] = spring(at, way, speed, passed)
        jerk = Math.max(jerk, Math.abs(speed - before))
        far = Math.max(far, at - way)
        assert.ok(++frames * passed < 60, 'within a second')
      }
      assert.ok(jerk < 13 && far > 0.5 && far < 14, `${way}: ${jerk}, ${far}`)
    }
})

test('a drop goes the same way when frames are lost, and an end gives only a little', async () => {
  const { rubber, spring, within } = await import('../nextstack/web/src/glassLens.mjs')
  for (const way of [40, 700]) {
    const place = step => {
      let at = 0,
        speed = 0
      for (let time = 0; time < 12; time += step) [at, speed] = spring(at, way, speed, step)
      return at
    }
    for (const step of [0.5, 2, 4, 6]) assert.ok(Math.abs(place(step) - place(1)) < 0.01, `${way} by ${step}`)
  }
  assert.equal(rubber(0, 20), 0)
  assert.ok(rubber(4, 20) > 1.8 && rubber(4, 20) < 4)
  assert.ok(rubber(5000, 20) < 20 && rubber(-5000, 20) > -20)
  assert.equal(within(50, 0, 100), 50)
  assert.ok(within(-60, 0, 100) < 0 && within(-60, 0, 100) > -26 && within(400, 0, 100) < 126)
})

test('a clear pane is empty over an even page and shows only what it bends', async () => {
  const { bends, bendWhole, pane } = await import('../nextstack/web/src/glassLens.mjs')
  const width = 120,
    height = 60,
    margin = 18,
    picture = (w, h) => ({ width: w, height: h, data: new Uint8ClampedArray(w * h * 4) })
  const shape = bends(width, height, 1, pane(20), 16),
    source = picture(width + margin * 2, height + margin * 2)
  source.data.fill(40)
  const seen = () => {
    const target = picture(shape.columns, shape.rows)
    bendWhole(source, target, shape, { scale: 1, margin, power: 3.4, clear: true })
    return target.data.filter((value, index) => index % 4 === 3 && value > 0).length
  }
  assert.equal(seen(), 0, 'no second ground under the text')
  for (let row = 0; row < source.height; row++)
    if (row > margin + 8 && row < margin + 13)
      source.data.fill(200, row * source.width * 4, (row + 1) * source.width * 4)
  assert.ok(seen() > 20, 'a branch is bent at the edge')
  assert.ok(
    pane(20)(60, 30, width, height) > 25 &&
      pane(20)(0, 0, width, height) < 0 &&
      Math.abs(pane(20)(60, 3, width, height) - 3) < 1e-9,
  )
})
