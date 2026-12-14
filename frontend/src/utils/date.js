// Shared date/time formatting helpers (#128, frontend).
//
// Backend timestamps are UTC but were historically serialized without a
// timezone marker (e.g. "2026-05-29T10:00:00" instead of "...Z"). The native
// `new Date("2026-05-29T10:00:00")` parses a marker-less string as LOCAL time,
// which silently shifts displayed dates by the viewer's UTC offset. These
// helpers DEFENSIVELY append "Z" when no timezone marker is present, so the
// value is always interpreted as UTC and then rendered in the browser's local
// timezone.

// Date-only surfaces (version lists, search results, Commons) read as
// "Sep 12, 2026"; date+time surfaces (node footers, Log cards) use the
// compact, sortable "yyyy/mm/dd HH:MM" instead of locale-dependent
// "9/12/2026, 2:05:30 PM".
const DATE_OPTS = { month: 'short', day: 'numeric', year: 'numeric' };
const pad2 = (n) => String(n).padStart(2, '0');

/** Local-time yyyy/mm/dd for an already-parsed Date. */
export function formatYmd(d) {
  return `${d.getFullYear()}/${pad2(d.getMonth() + 1)}/${pad2(d.getDate())}`;
}

/**
 * Parse an ISO timestamp into a Date, defensively treating marker-less strings
 * as UTC. Returns an invalid Date for unparseable input (callers guard on the
 * empty/null case before calling).
 */
export function parseTimestamp(iso) {
  if (iso instanceof Date) return iso;
  let s = String(iso);
  // A timezone marker is a trailing "Z", or a "+HH:MM" / "-HH:MM" offset in
  // the time portion. If the string has a time component ("T...") but no such
  // marker, assume UTC and append "Z".
  const hasTime = s.includes('T') || /\d{2}:\d{2}/.test(s);
  const hasTzMarker = /[zZ]$/.test(s) || /[+-]\d{2}:?\d{2}$/.test(s);
  if (hasTime && !hasTzMarker) {
    s = s + 'Z';
  }
  return new Date(s);
}

/**
 * Date-only formatter with relative "today"/"yesterday" wording for recent
 * dates, falling back to "Mon D, YYYY".
 *
 * @param {string|Date} iso
 * @param {object} [opts]
 * @param {string} [opts.fallback=''] returned when iso is null/empty.
 * @param {boolean} [opts.relative=true] use "today"/"yesterday" wording.
 */
export function formatDate(iso, opts = {}) {
  const { fallback = '', relative = true } = opts;
  if (!iso) return fallback;
  const d = parseTimestamp(iso);
  if (isNaN(d.getTime())) return fallback;

  if (relative) {
    const now = new Date();
    if (d.toDateString() === now.toDateString()) return 'today';
    const yesterday = new Date(now);
    yesterday.setDate(yesterday.getDate() - 1);
    if (d.toDateString() === yesterday.toDateString()) return 'yesterday';
  }
  return d.toLocaleDateString('en-US', DATE_OPTS);
}

/**
 * Date + time formatter, "yyyy/mm/dd HH:MM" in local time (24-hour, no
 * seconds), e.g. used for node footers and Log cards.
 *
 * @param {string|Date} iso
 * @param {object} [opts]
 * @param {string} [opts.fallback=''] returned when iso is null/empty.
 */
export function formatDateTime(iso, opts = {}) {
  const { fallback = '' } = opts;
  if (!iso) return fallback;
  const d = parseTimestamp(iso);
  if (isNaN(d.getTime())) return fallback;
  return `${formatYmd(d)} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
}

/**
 * Date-only "Dec 14, 2026" without relative wording, for a value shown as
 * a plain day (the X card's last sync, a clipper token's creation and last
 * use on the References page); `fallback` for nothing or an unreadable
 * value.
 */
export function formatDay(iso, fallback = '') {
  return formatDate(iso, { relative: false, fallback });
}

// Dates inside a sentence ("Your content will be deleted forever on
// November 5, 2026.") spell the month out, month first like every date
// here, with English month names whatever the browser's language (Peter,
// 2026-12-14: dates in words are month first everywhere). `timeZone`
// ('UTC') reads a day the server counts in UTC (a subscription's period,
// the monthly limit, the next invite) as that day; without it, the
// viewer's local day.
function longDate(iso, fallback, timeZone, withYear) {
  if (!iso) return fallback;
  const d = parseTimestamp(iso);
  if (isNaN(d.getTime())) return fallback;
  return d.toLocaleDateString('en-US', {
    month: 'long', day: 'numeric',
    ...(withYear && { year: 'numeric' }),
    ...(timeZone && { timeZone }),
  });
}

/** "November 5, 2026", for a date inside a sentence. */
export function formatLongDate(iso, { fallback = '', timeZone } = {}) {
  return longDate(iso, fallback, timeZone, true);
}

/** "November 5", where the sentence leaves the year out. */
export function formatMonthDay(iso, { fallback = '', timeZone } = {}) {
  return longDate(iso, fallback, timeZone, false);
}
