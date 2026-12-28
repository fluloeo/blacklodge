export function layout(
  data: {
    nodes: { id: number; group_id?: number | null; label?: number }[]
    edges: { source: number; target: number; closeness: number }[]
  },
  size?: { width?: number; height?: number },
): Map<number, { x: number; y: number }>
