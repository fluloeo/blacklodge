import type { Block, DataTable, Row } from './notionBlocks'
export type Part = { id: string; title: string; page: boolean; blocks: Block[] }
export function partsOf(blocks: Block[], editing?: boolean): Part[]
export function numberColumn(table: DataTable): number
export function inOrder(table: DataTable): Row[]
export const MANY: number
export const SHORT: number
export function leadColumn(table: DataTable): number
export function bestView(table: DataTable): 'cards' | 'table'
