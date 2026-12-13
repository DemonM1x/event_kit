// Use the city's IANA zone, not the browser's local zone. Reject DST gaps and
// overlaps rather than silently selecting a different instant.
function formatter(zone: string) {
  return new Intl.DateTimeFormat('en-GB', {
    timeZone: zone,
    calendar: 'gregory',
    numberingSystem: 'latn',
    hourCycle: 'h23',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });
}
function wallTime(value: number, format: Intl.DateTimeFormat): string {
  const parts = Object.fromEntries(
    format.formatToParts(value).map((part) => [part.type, part.value]),
  );
  return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}`;
}
export function localDateTime(instant: string, zone: string): string {
  return wallTime(Date.parse(instant), formatter(zone));
}
export function cityInstant(local: string, zone: string): string | null {
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(local)) return null;
  const naive = Date.parse(`${local}:00Z`);
  if (!Number.isFinite(naive) || new Date(naive).toISOString().slice(0, 16) !== local) return null;
  try {
    const format = formatter(zone);
    const candidates = new Set<number>();
    // Sample offsets on both sides of any nearby timezone transition.
    for (let hours = -36; hours <= 36; hours += 6) {
      const sample = naive + hours * 3600000;
      const offset = Date.parse(`${wallTime(sample, format)}:00Z`) - sample;
      const candidate = naive - offset;
      if (wallTime(candidate, format) === local) candidates.add(candidate);
    }
    if (candidates.size !== 1) return null;
    const value = [...candidates][0];
    return value === undefined ? null : new Date(value).toISOString();
  } catch {
    return null;
  }
}
export function displayDate(instant: string, zone?: string): string {
  return (
    new Intl.DateTimeFormat('ru-RU', {
      timeZone: zone ?? 'UTC',
      dateStyle: 'medium',
      timeStyle: 'short',
    }).format(new Date(instant)) + (zone ? '' : ' UTC')
  );
}
