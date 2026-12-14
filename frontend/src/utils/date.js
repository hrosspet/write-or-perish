// Shared date/time formatting helpers (#128, frontend).
//
// Backend timestamps are UTC but were historically serialized without a
// timezone marker (e.g. "2026-05-29T10:00:00" instead of "...Z"). The native
// `new Date("2026-05-29T10:00:00")` parses a marker-less string as LOCAL time,
// which silently shifts displayed dates by the viewer's UTC offset. These
// helpers DEFENSIVELY append "Z" when no timezone marker is present, so the
// value is always interpreted as UTC and then rendered in the browser's local
// timezone.

// Dates read day first (the first-visit stories, 2026-12-14): date-only
// surfaces (version lists, search results, Commons) as "14 Dec 2026",
// date+time surfaces (node footers, Log cards) as "14 Dec 2026, 09:05",
// in the viewer's local time, 24-hour. The month names are fixed English,
// whatever the browser's language, as the iPhone app's are. These are
// for display only: nothing parsed, sorted, sent to the server or written
// into an entry or a file name uses them.
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
  'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const pad2 = (n) => String(n).padStart(2, '0');

/** Local-time yyyy/mm/dd for an already-parsed Date. */
export function formatYmd(d) {
  return `${d.getFullYear()}/${pad2(d.getMonth() + 1)}/${pad2(d.getDate())}`;
}

/** Local-time "14 Dec 2026" for an already-parsed Date. */
export function formatDayMonthYear(d) {
  return `${d.getDate()} ${MONTHS[d.getMonth()]} ${d.getFullYear()}`;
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
 * dates, falling back to "D Mon YYYY" ("14 Dec 2026").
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
  return formatDayMonthYear(d);
}

/**
 * Date + time formatter, "D Mon YYYY, HH:MM" ("14 Dec 2026, 09:05") in
 * local time (24-hour, no seconds), e.g. used for node footers and Log
 * cards.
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
  return `${formatDayMonthYear(d)}, ${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
}

/**
 * Date-only "14 Dec 2026" without relative wording, for a value shown as
 * a plain day (a sync, a token's creation); `fallback` for nothing or an
 * unreadable value.
 */
export function formatDay(iso, fallback = '') {
  return formatDate(iso, { relative: false, fallback });
}
