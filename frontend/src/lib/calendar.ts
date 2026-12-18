/** Calendar maths on plain "yyyy-MM-dd" days, so time zones never shift a day by accident. */

const pad = (n: number) => String(n).padStart(2, "0");

function toDate(day: string): Date {
  const [y = 1970, m = 1, d = 1] = day.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d));
}

function toDay(date: Date): string {
  return `${date.getUTCFullYear()}-${pad(date.getUTCMonth() + 1)}-${pad(date.getUTCDate())}`;
}

export function addDays(day: string, n: number): string {
  const d = toDate(day);
  d.setUTCDate(d.getUTCDate() + n);
  return toDay(d);
}

export function addMonths(day: string, n: number): string {
  const d = toDate(day);
  d.setUTCDate(1);
  d.setUTCMonth(d.getUTCMonth() + n);
  return toDay(d);
}

/** Monday of the week containing `day`. */
export function startOfWeek(day: string): string {
  const d = toDate(day);
  const offset = (d.getUTCDay() + 6) % 7;
  return addDays(day, -offset);
}

export function weekDays(day: string): string[] {
  const start = startOfWeek(day);
  return Array.from({ length: 7 }, (_, i) => addDays(start, i));
}

/** Six full weeks that cover the month of `day`. */
export function monthGrid(day: string): string[] {
  const first = `${day.slice(0, 8)}01`;
  const start = startOfWeek(first);
  return Array.from({ length: 42 }, (_, i) => addDays(start, i));
}

export function sameMonth(a: string, b: string): boolean {
  return a.slice(0, 7) === b.slice(0, 7);
}

export function dayLabel(day: string, opts: Intl.DateTimeFormatOptions): string {
  return new Intl.DateTimeFormat(undefined, { timeZone: "UTC", ...opts }).format(toDate(day));
}

export const WEEKDAYS = weekDays("2024-01-01").map((d) => dayLabel(d, { weekday: "short" }));
