import { stricterThan } from './recordingSettings';

// The account's Default privacy and Default AI usage, which a new entry starts
// with. They can change on another device, so UserContext reads them again when
// the page comes back to the front and when a new entry's form opens (A.254).

// Openings of a new entry's form or of Voice read the account at most once in
// this time; a return to the page always does.
export const READ_EVERY_MS = 30000;

// Whether it may be read at `now`, having been read at `last`; a clock set back
// doesn't hold it up.
export const isDue = (last, now) => last == null || now < last || now - last >= READ_EVERY_MS;

// What an open form shows of the settings nobody has picked in it, now that
// `defaults` are the account's: these. A form that holds something (text, a
// recording, a file) had `shown` with it, and takes of them only what is
// stricter; it never becomes more open by itself.
export const followed = (defaults, shown, isHeld) => (
  isHeld ? { ...shown, ...stricterThan(shown, defaults) } : defaults);
