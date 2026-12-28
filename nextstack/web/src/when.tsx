const day = (value: string) =>
  new Date(value).toLocaleDateString('en-GB', {
    day: 'numeric',
    month: 'short',
    year: new Date(value).getFullYear() === new Date().getFullYear() ? undefined : 'numeric',
  })
const full = (value: string) =>
  new Date(value).toLocaleString('en-GB', {
    day: 'numeric',
    month: 'long',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
/** How many calendar days ago: 0 is today. */
const daysAgo = (value: string) =>
  Math.round((new Date().setHours(0, 0, 0, 0) - new Date(value).setHours(0, 0, 0, 0)) / 86400000)

export { day }
export function ago(value: string) {
  const minutes = Math.floor((Date.now() - new Date(value).getTime()) / 60000),
    days = daysAgo(value)
  return minutes < 2
    ? 'just now'
    : minutes < 60
      ? `${minutes} min ago`
      : days < 1 || minutes < 360
        ? `${Math.floor(minutes / 60)} h ago`
        : days === 1
          ? 'yesterday'
          : days < 7
            ? `${days} days ago`
            : day(value)
}
/** Short words on the page, the exact time under the pointer. */
export const Ago = ({ value }: { value: string }) => (
  <time dateTime={value} title={full(value)}>
    {ago(value)}
  </time>
)
export const Clock = ({ value }: { value: string }) => (
  <time dateTime={value} title={full(value)}>
    {new Date(value).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })}
  </time>
)
export function dayName(value: string) {
  const days = daysAgo(value)
  return days < 1
    ? 'Today'
    : days === 1
      ? 'Yesterday'
      : new Date(value).toLocaleDateString('en-GB', {
          weekday: 'long',
          day: 'numeric',
          month: 'long',
          year: new Date(value).getFullYear() === new Date().getFullYear() ? undefined : 'numeric',
        })
}
