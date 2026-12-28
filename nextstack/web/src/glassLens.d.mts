type Picture = { width: number; height: number; data: Uint8ClampedArray }
export const BAND: number
export type Bends = {
  columns: number
  rows: number
  rim: {
    depth: number
    nx: number
    ny: number
    at: number
    x: number
    y: number
    edge: number
    dx: number
    dy: number
  }[]
}
export function bends(
  width: number,
  height: number,
  scale: number,
  depthIn: (x: number, y: number, width: number, height: number) => number,
  deepest?: number,
): Bends
export function bend(
  source: Picture,
  target: Picture,
  bends: Bends,
  options: {
    width: number
    height: number
    scale: number
    margin: number
    stretch?: [number, number]
    ground: [number, number, number]
    split?: boolean
  },
): void
export function bendWhole(
  source: Picture,
  target: Picture,
  bends: Bends,
  options: { scale: number; margin: number; power: number; clear?: boolean; day?: boolean },
): void
export function capsule(x: number, y: number, width: number, height: number): number
export function filmColour(slope: number, uneven: number): [number, number, number]
export function film(
  picture: Picture,
  bends: Bends,
  options: { width: number; height: number; from: number; day: boolean; strength?: number },
): void
export function spring(at: number, to: number, speed: number, passed: number): [number, number]
export function rubber(past: number, limit: number): number
export function within(at: number, from: number, to: number, limit?: number): number
export function pane(radius: number): (x: number, y: number, width: number, height: number) => number
