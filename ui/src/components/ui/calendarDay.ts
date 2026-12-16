// Calendar days carry no timezone. Only "Today" comes from the local clock.
// UTC arithmetic avoids DST jumps and the Date constructor's 1900 offset for years 1–99.
export function calendarDate(iso: string): Date | null {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(iso) || iso.startsWith('0000')) return null
  const date = new Date(iso + 'T00:00:00Z')
  return Number.isFinite(date.getTime()) && date.toISOString().startsWith(iso) ? date : null
}

export function displayDay(iso: string): string {
  return calendarDate(iso) ? `${iso.slice(5, 7)}/${iso.slice(8)}/${iso.slice(0, 4)}` : iso
}

export function parseDay(text: string): string {
  const value = text.trim()
  const parts = /^(\d{1,2})\/(\d{1,2})\/(\d{4})$/.exec(value)
  return parts ? `${parts[3]}-${parts[1].padStart(2, '0')}-${parts[2].padStart(2, '0')}` : value
}
