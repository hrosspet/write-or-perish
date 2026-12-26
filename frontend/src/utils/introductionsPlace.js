// Where Introductions is (docs/INTRODUCTIONS.md), and what other pages say of
// it: the menu, Home, the Intentions page and the form of a new entry. The
// words of its own pages are in utils/introductions.js and come with them.
import { formatMonthDay } from './date';

export const INTRODUCTIONS_PATH = '/introductions';
// The page of the person written to. Not a prefix of /introductions.
export const INTRODUCTION_PAGE_PREFIX = '/introduction/';

/** 1204 -> "1,204". */
export function count(n) {
  return Number(n || 0).toLocaleString('en-US');
}

/** The address of one introduction (its notice leads there). */
export function introductionPath(id) {
  return `${INTRODUCTIONS_PATH}/${id}`;
}

export const ELSEWHERE = {
  menu: 'Introductions',
  fromIntentions: 'Look for somebody whose intention meets yours',

  // The line on Home, while somebody waits for the answer.
  waits: (name, iso) => `${name || 'Somebody'} waits for your answer until ${formatMonthDay(iso)}.`,
  peopleWait: (people) => `${count(people)} people wait for your answer.`,
  openRequest: 'Open',

  // A new entry about one ("Think about it in Loore").
  thinkTitle: 'What do you think about it?',
  thinkNote: 'A private entry. The introduction below goes with it as a reference, so Loore knows what you mean. The other person never learns of it.',
  thinkNoteAiOff: 'A private entry. The introduction below goes with it as a reference. The other person never learns of it.',
  thinkPlaceholder: 'What you like about it, what you doubt, what you would ask first…',
  thinkGone: "This introduction isn't here any more. You can still save what you wrote.",
};
