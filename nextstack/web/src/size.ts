/** 196 MB, 1.5 GB */
export function megabytes(bytes: number) {
  if (!bytes) return 'no files'
  if (bytes < 1e6) return 'under 1 MB'
  return bytes < 1e9 ? Math.round(bytes / 1e6) + ' MB' : Math.round(bytes / 1e8) / 10 + ' GB'
}
