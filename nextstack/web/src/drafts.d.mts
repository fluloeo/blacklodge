export type DraftPath = readonly (string | number)[]
export function setDraftOwner(id: string, short?: boolean): void
export function readDraft<T>(path: DraftPath): T | null
export function keepDraft(path: DraftPath, draft: object): void
export function dropDraft(path: DraftPath): void
export function draftsIn(path: DraftPath): string[]
