/** The search by words of this page: BM25 for every letter typed, without the server. The numbers are those of library_search.py.
    The server also reads the documents, and compares the meaning, so its answer replaces this one when the typing pauses. */
const K1 = 1.2,
  B = 0.75,
  RRF = 60
// Words that say nothing about a paper. The server leaves them out, too.
const EMPTY = new Set(
  (
    'a an the this that these those i we our you your he she it its they their them who which what where when why how ' +
    'is am are was were be been being have has had do does did doing will can should not no nor only own same so than too very such just now ' +
    'and but if or because as until while of at by for with about against between into through during before after above below to from up down ' +
    'in out on off over under again further then once here there all any both each few more most other some ' +
    'и в во не что он на я с со как а то все она так его но да ты к у же вы за бы по только ее мне было вот от меня еще нет о из ему ' +
    'или ни быть был до вас уже для мы их чем была без будет тогда кто этот того потому этого какой где есть над эти при об это'
  ).split(' '),
)
const split = text =>
  (
    String(text ?? '')
      .toLowerCase()
      .match(/[\p{L}\p{N}]+/gu) ?? []
  ).filter(word => !EMPTY.has(word))

/** papers: [{ id, fields: [[text, weight], …] }] */
export function wordIndex(papers) {
  return papers.map(({ id, fields }) => {
    const words = new Map()
    let length = 0
    for (const [text, weight] of fields)
      for (const word of split(text)) {
        words.set(word, (words.get(word) ?? 0) + weight)
        length++
      }
    return { id, words, length }
  })
}

/** The papers with the words of the request, the best first. A word may be only begun, or have another ending. */
export function byWords(index, text) {
  const asked = [...new Set(split(text))]
  if (!asked.length || !index.length) return []
  const usual = index.reduce((sum, paper) => sum + paper.length, 0) / index.length || 1
  const weights = index.map(paper => {
    const found = asked.map(() => 0)
    for (const [word, weight] of paper.words)
      asked.forEach((part, place) => {
        if (word.startsWith(part) || (word.length >= 5 && part.startsWith(word))) found[place] += weight
      })
    return found
  })
  const rare = asked.map((_, place) => {
    const count = weights.filter(found => found[place]).length
    return count && Math.log(1 + (index.length - count + 0.5) / (count + 0.5))
  })
  const least = rare.reduce((sum, value) => sum + value, 0) / 2
  return index
    .map(({ id, length }, at) => {
      const found = weights[at],
        sum = rare.reduce((total, value, place) => total + (found[place] && value), 0)
      // A long request need not match in full, but one common word of it is not enough.
      return {
        id,
        score:
          sum && sum >= least
            ? rare.reduce(
                (total, value, place) =>
                  total + (value * found[place] * (K1 + 1)) / (found[place] + K1 * (1 - B + (B * length) / usual)),
                0,
              )
            : 0,
      }
    })
    .filter(paper => paper.score)
    .sort((a, b) => b.score - a.score || a.id - b.id)
    .map(paper => paper.id)
}

/** Reciprocal rank fusion: what stands high in any list, and higher still when it is in both. */
export function fuse(...lists) {
  const scores = new Map()
  for (const list of lists) list.forEach((id, place) => scores.set(id, (scores.get(id) ?? 0) + 1 / (RRF + place + 1)))
  return [...scores].sort((a, b) => b[1] - a[1] || a[0] - b[0]).map(([id]) => id)
}
