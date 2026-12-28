export function monthDays(year, month) {
  const leading = (new Date(year, month, 1).getDay() + 6) % 7
  const total = new Date(year, month + 1, 0).getDate()
  return Array.from({ length: Math.ceil((leading + total) / 7) * 7 }, (_, index) => {
    const day = index - leading + 1
    return day >= 1 && day <= total ? day : null
  })
}
