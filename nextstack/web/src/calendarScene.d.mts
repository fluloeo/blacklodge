export function startCalendarScene(
  canvas: HTMLCanvasElement,
  host: HTMLElement,
  isLight?: () => boolean,
): { size(): void; frame(time: number): void; burst(): void; destroy(): void }
