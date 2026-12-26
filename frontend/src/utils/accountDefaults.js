// The account's Default privacy and Default AI usage, which a new entry starts
// with, can change on another device. So UserContext reads them again when the
// page comes back to the front and when a new entry's form opens (A.254).

// Openings of a new entry's form or of Voice read the account at most once in
// this time; a return to the page always does.
export const READ_EVERY_MS = 30000;

// Whether it may be read at `now`, having been read at `last`; a clock set back
// doesn't hold it up.
export const isDue = (last, now) => last == null || now < last || now - last >= READ_EVERY_MS;
