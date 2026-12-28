import { useEffect, useMemo, useRef, useState } from 'react'
import { api } from './api'
import { type PaperSummary, paperHas, type Section } from './papers'
import { byWords, fuse, wordIndex } from './wordSearch.mjs'

type Found = { id: number; words: boolean; meaning: boolean }
export type SearchResult = { papers: PaperSummary[]; meaning: ReadonlySet<number> }

/** Papers for a request, the best first. Every letter is answered here, by words. When the typing pauses, the server compares
    words and meaning, and its order replaces the first one. What it found by meaning stays while the typing goes on.
    Papers where the typed letters are inside a word come last. Returns null when nothing is asked.
    calm: only whole answers, for the map, where every change moves the stars. */
export function useLibrarySearch(
  library: string,
  text: string,
  papers: PaperSummary[],
  sections: Section[],
  calm = false,
): SearchResult | null {
  const [answer, setAnswer] = useState<{ text: string; found: Found[] } | null>(null)
  const shown = useRef<SearchResult | null>(null)
  const asked = text.trim().slice(0, 300)
  useEffect(() => {
    if (!asked) {
      setAnswer(null)
      return
    }
    const controller = new AbortController()
    const ask = window.setTimeout(() => {
      api<{ papers: Found[] }>(library + '/search?' + new URLSearchParams({ q: asked }), {
        signal: controller.signal,
      }).then(
        ({ papers }) => setAnswer({ text: asked, found: papers }),
        () => {
          if (!controller.signal.aborted) setAnswer({ text: asked, found: [] })
        },
      )
    }, 250)
    return () => {
      window.clearTimeout(ask)
      controller.abort()
    }
  }, [library, asked])

  const names = JSON.stringify(sections.map(section => [section.id, section.name])),
    searching = asked !== ''
  const index = useMemo(() => {
    if (!searching) return null
    const sectionOf = new Map(JSON.parse(names) as [number, string][])
    return {
      sectionOf,
      words: wordIndex(
        papers.map(({ id, title, group_id, metadata: { authors, abstract, note, arxiv_id, year } }) => ({
          id,
          fields: [
            [title, 3],
            [authors, 2],
            [sectionOf.get(group_id ?? 0), 2],
            [[abstract, note, arxiv_id, year].filter(Boolean).join(' '), 1],
          ],
        })),
      ),
    }
  }, [searching, papers, names])

  const result = useMemo(() => {
    if (!index) return null
    const settled = answer?.text === asked,
      here = byWords(index.words, asked)
    // Of the former answer stays what this page cannot find itself: papers close in meaning and words inside documents.
    const before = new Set(answer && !settled ? byWords(index.words, answer.text) : [])
    const kept = settled ? answer.found : (answer?.found.filter(item => item.meaning || !before.has(item.id)) ?? [])
    const known = new Map(papers.map(paper => [paper.id, paper])),
      letters = asked.toLowerCase().split(/\s+/)
    const order = settled
      ? [...kept.map(item => item.id), ...here]
      : fuse(
          here,
          kept.map(item => item.id),
        )
    const ranked = [
      ...new Set([
        ...order,
        ...papers
          .filter(paper => paperHas(paper, letters, index.sectionOf.get(paper.group_id ?? 0) ?? ''))
          .map(paper => paper.id),
      ]),
    ]
    return {
      settled,
      papers: ranked.flatMap(id => known.get(id) ?? []),
      meaning: new Set(kept.filter(item => !item.words && !here.includes(item.id)).map(item => item.id)),
    }
  }, [index, answer, asked, papers])

  // The list does not vanish between two letters: "nothing" is said only when the server has looked, too.
  const visible = result && !result.settled && (calm || !result.papers.length) ? shown.current : result
  useEffect(() => {
    shown.current = visible
  })
  return visible
}
