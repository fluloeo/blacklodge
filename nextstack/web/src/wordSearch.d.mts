export type WordIndex = { id: number; words: Map<string, number>; length: number }[]
export function wordIndex(papers: { id: number; fields: [text: unknown, weight: number][] }[]): WordIndex
export function byWords(index: WordIndex, text: string): number[]
export function fuse(...lists: number[][]): number[]
