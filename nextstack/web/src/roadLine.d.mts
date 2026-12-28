type Spot = { x: number; y: number }
export function road(
  points: (Spot & { row: number })[],
  stages: string[][],
  options: { narrow: boolean; rowHeight: number; tail: number; shared?: string[][][] },
): {
  nodes: Spot[]
  segments: string[]
  at: (stage: number, share?: number) => Spot
  ways: { name: string; layers: string[] }[]
}
export function companies(works: string[][]): string[][]
export const swing: (distance: number, size: number, seed: number) => number
