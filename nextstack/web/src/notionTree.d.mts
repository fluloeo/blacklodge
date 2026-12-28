export type Choice = { shown: boolean; read_only: boolean }
export type TreePage = Choice & {
  id: string
  title: string
  table: boolean
  icon: string | null
  parent: string | null
  own: boolean
  gone?: boolean
}
export type Listed = { revision: number; show_new: boolean; partial: boolean; pages: TreePage[] }
export function statesOf(pages: TreePage[], showNew: boolean, own: ReadonlyMap<string, Choice>): Map<string, Choice>
export function needed(pages: TreePage[], own: ReadonlyMap<string, Choice>): (Choice & { id: string })[]
