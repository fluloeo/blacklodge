export function saveQueue<T>(
  save: (value: T, leaving: boolean) => Promise<unknown>,
  delay: number,
): {
  later(value: T): void
  cancel(): void
  flush(leaving?: boolean): Promise<unknown>
}
