// afisarea datelor si a orelor; interfata este in engleza, deci si numele lunilor

const LOCALE = "en-GB";
const DAY: Intl.DateTimeFormatOptions = { day: "numeric", month: "short", year: "numeric" };
const MOMENT: Intl.DateTimeFormatOptions = {
  ...DAY,
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
  timeZoneName: "short",
};

const dayFormat = new Intl.DateTimeFormat(LOCALE, { ...DAY, timeZone: "UTC" });
const localFormat = new Intl.DateTimeFormat(LOCALE, MOMENT);
const utcFormat = new Intl.DateTimeFormat(LOCALE, { ...MOMENT, timeZone: "UTC" });

/** A calendar date is never converted: in another time zone it could become a different day. */
export function formatDay(day: string): string {
  return dayFormat.format(new Date(`${day}T00:00:00Z`));
}

/** The API sends UTC moments without a zone; the browser would read them as local time. */
function utcMoment(value: string): Date {
  return new Date(`${value}Z`);
}

export function formatLocal(value: string): string {
  return localFormat.format(utcMoment(value));
}

export function formatUtc(value: string): string {
  return utcFormat.format(utcMoment(value));
}

export function utcYear(): number {
  return new Date().getUTCFullYear();
}
