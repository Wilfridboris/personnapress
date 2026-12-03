/**
 * Parse a server datetime as UTC.
 *
 * The backend stores and returns naive UTC datetimes ("2026-12-07T09:00:00",
 * sometimes with a space instead of the "T"), which `new Date()` would read as
 * local time. A value that already carries a zone (a trailing "Z" or a
 * "+02:00" / "-05:00" offset) is kept as it is. A date-only value
 * ("2026-12-07") is UTC midnight of that day. Display the result with
 * local-time formatters.
 */
const HAS_ZONE = /(?:Z|[+-]\d{2}:?\d{2})$/i;
const DATE_ONLY = /^\d{4}-\d{2}-\d{2}$/;

export function asUtcDate(iso: string): Date {
  const value = iso.trim();
  if (DATE_ONLY.test(value)) return new Date(`${value}T00:00:00Z`);
  const normalized = value.replace(/^(\d{4}-\d{2}-\d{2}) /, "$1T");
  return new Date(HAS_ZONE.test(normalized) ? normalized : `${normalized}Z`);
}

// Some ICU builds report this when they cannot tell the zone.
const UNKNOWN_ZONE = "Etc/Unknown";

/**
 * The browser's IANA time zone ("America/New_York"), or undefined when the
 * browser does not report a real one. Plan My Week schedules posts in this zone.
 */
export function browserTimeZone(): string | undefined {
  try {
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    return typeof zone === "string" && zone.length > 0 && zone !== UNKNOWN_ZONE ? zone : undefined;
  } catch {
    return undefined;
  }
}
