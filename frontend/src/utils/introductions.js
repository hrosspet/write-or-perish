// Introductions (docs/INTRODUCTIONS.md): the words of its pages, and the
// small questions its components ask of the server's answer.
//
// All text of /introductions and /introduction/<token> is here, in the
// order it is read. OWN holds the few sentences the approved copy did not
// have: errors, and the short feedback of a button.
import { errorSentence } from './cohort';
import { formatLongDate } from './date';

export const INTRODUCTIONS_PATH = '/introductions';
// The page of the person written to. Not a prefix of /introductions.
export const INTRODUCTION_PAGE_PREFIX = '/introduction/';

/** 1204 -> "1,204". */
export function count(n) {
  return Number(n || 0).toLocaleString('en-US');
}

// The server's limits (utils/introductions.py, utils/introduction_jobs.py).
export const MAX_LINES = 16;
export const MAX_LINE_CHARS = 400;
export const MAX_MESSAGE_CHARS = 2000;
export const MAX_NOTE_CHARS = 500;
export const MAX_NAME_CHARS = 80;

// How much of a post is shown (introduced 2026-12-22, after seeing real
// posts): beside "You", and on the page of the person who wrote it. The
// date under it leads to the whole post.
export const POST_CHARS = 280;
export const OWN_POST_CHARS = 400;

export const TEXT = {
  menu: 'Introductions',
  fromIntentions: 'Look for somebody whose life meets these',

  // Nothing yet
  title: 'Introductions',
  lead: 'Look for somebody whose life meets yours.',
  about: (people) => `Loore can read what ${count(people)} people have said in public, and look for the few with whom something particular could happen. Something neither of you would have thought to look for. At most three at a time. Sometimes nobody.`,
  aboutLines: "First, Loore writes down what you're after and what you have, from your profile and your intentions. You change it before anything is compared.",
  writeLines: 'Write my lines',
  archiveBefore: 'The people are from the ',
  archiveName: 'Community Archive',
  archiveUrl: 'https://www.community-archive.org',
  archiveAfter: ', where people share their posts openly.',
  drafting: 'Reading your profile and your intentions. This takes about a minute.',
  draftFailed: "Loore couldn't write your lines.",
  tryAgain: 'Try again',

  // Lines
  linesHeading: 'What Loore will compare',
  linesText: 'Only the lines you leave in are compared with other people. Your journal, your profile and your intentions are not.',
  sideAfter: "What you're after, and what's in the way",
  sideHas: 'What you have without offering it',
  from: (name) => `From your intention “${name}”`,
  leaveOut: 'Leave out',
  useAgain: 'Use again',
  addLine: 'Add a line',
  look: 'Look for somebody',
  again: 'Write them again',
  againQuestion: 'Write the lines again? What you changed here will be replaced.',
  againYes: 'Replace',
  againNo: 'Keep mine',
  next: (iso) => `The next search opens on ${formatLongDate(iso)}. One a week, so there's time to write to somebody.`,

  // Searching. Each phase is a sentence, and the count that goes with it.
  queued: 'Starting.',
  // The first minute, before anybody is read.
  turning: 'Working out what kind of people to look for, for each of your lines.',
  reading: (total) => `Reading what ${count(total)} people have said.`,
  writing: (total) => `Thinking through the ${count(total)} who might fit.`,
  soFar: (n) => `${count(n)} so far.`,
  choosing: 'Choosing.',
  choosingRest: 'At most three stay.',
  leave: 'You can leave this page. What Loore finds will be here when you come back.',
  searchFailed: "The search stopped before it was done. It doesn't count as your search for this week.",
  lookAgain: 'Look again',

  // Result
  found: { 1: 'One introduction', 2: 'Two introductions', 3: 'Three introductions' },
  nobody: 'Nobody this time',
  nobodyText: (total) => `Loore read ${count(total)} people and found no introduction good enough to give you. If you'd like to change something before the next search, say more about what stands in the way. That's what other lives connect to.`,

  // One introduction
  you: 'You',
  they: 'They',
  ownWords: 'In their own words',
  event: 'What could happen',
  first: 'How to begin',
  givesYou: "What you'd get",
  givesThem: "What they'd get",
  weak: 'What may be wrong with this',
  write: 'Write to them',
  notThisOne: 'Not this one',
  whatsOff: "What's off?",
  reasons: [
    ['not_me', "It isn't really me"],
    ['not_them', "It isn't really them"],
    ['know_them', 'I know them already'],
    ['too_general', 'Too general'],
  ],
  anythingElse: 'Anything else',
  setAside: 'Set aside',
  isSetAside: 'Set aside.',
  undo: 'Undo',
  setAsideList: (n) => `Set aside (${n})`,
  youWrote: 'You wrote to them.',
  notYet: "I haven't yet",
  theyLeft: 'Somebody you wrote to asked to be left out. Loore deleted this introduction and what it kept about them.',

  // Writing
  message: 'Your message',
  messagePlaceholder: 'Start with what they said that caught you.',
  draft: 'Draft it for me',
  draftingMessage: 'Drafting.',
  messageFailed: "Loore couldn't draft it. Try again, or write it yourself.",
  sendsNothing: 'Loore sends nothing. You send it yourself.',
  copy: 'Copy',
  copied: 'Copied',
  openX: 'Open their profile on X',
  haveWritten: "I've written to them",
  page: 'A page they can open',
  pageText: 'Your message, what could happen, and their posts it rests on, on one page. Only people with the link can open it. They can answer there without an account, or ask never to be suggested again.',
  yourName: "Your name, as they'll see it",
  // What stands with the typed name; null when that is nothing.
  yourNameHint: (name, { username, handle } = {}) => {
    const also = [
      username && username !== name && `your name on Loore, ${username}`,
      handle && `your X account, @${handle}`,
    ].filter(Boolean);
    return also.length ? `The page also shows ${also.join(', and ')}.` : null;
  },
  forThem: 'What could happen, told to them',
  preview: 'See it as they will',
  makePage: 'Make the page',
  copyLink: 'Copy the link',
  updatePage: 'Update the page',
  pageBehind: 'The page still shows the earlier text. Press “Update the page” to change it.',
  // When Loore can't tell which text the page shows (after a reload).
  pageChanges: 'Changes show on the page after you press “Update the page”.',
  takeDown: 'Take it down',
  takeDownQuestion: 'Take the page down? The link you sent stops working for good. A new page gets a new link.',
  notTold: "Loore doesn't tell you whether they opened it.",
  answeredYes: 'They answered yes.',
  answeredNo: "They answered no, this isn't for them.",

  // The other person's page
  wrote: (sender) => `${sender} wrote to you`,
  onLoore: (username) => `${username} on Loore`,
  restsOn: 'What this rests on',
  restsOnText: 'You said this in public. The rest is a guess.',
  yes: "Yes, I'd like that",
  no: 'Not for me',
  sayBack: 'Say something back (optional)',
  afterYes: (sender) => `Thank you. ${sender} will see your answer.`,
  afterNo: (sender) => `Thank you for saying so. ${sender} will see it.`,
  how: 'How did this come about?',
  howText: (sender) => `${sender} keeps a journal in Loore. Loore compared a few lines they approved with what people have said in public in the Community Archive, and suggested you. Loore can draft a page like this; every word was ${sender}'s to change, and writing to you was their decision. Loore contacted nobody, and doesn't tell anybody whether you opened this page.`,
  whatLooreIs: 'What Loore is',
  leaveMeOut: 'Leave me out of this for good',
  leaveQuestion: "Leave you out for good? Loore deletes what it kept about you and won't suggest you to anybody again. It keeps only your X handle and account number, to recognise you.",
  leaveYes: 'Leave me out',
  cancel: 'Cancel',
  leftOut: "Done. Loore deleted what it kept about you and won't suggest you to anybody again. It keeps only your X handle and account number, to recognise you.",
  ownPage: 'This is what they will see. Below it they can answer, or ask to be left out for good.',
  gone: "This page isn't here any more. The person who made it may have taken it down.",
};

export const OWN = {
  unavailable: "Introductions isn't available for your account.",
  loadFailed: 'This page could not be loaded. Reload it to try again.',
  lost: "Loore isn't answering right now. This page keeps trying.",
  saving: 'Saving',
  saved: 'Saved',
  updated: 'Updated',
  close: 'Close',
  saveFailed: "Your last change isn't saved. It is still here on the page.",
  noLineOn: 'There is no line to search with. Use one again, or add one.',
  linesNotStarted: "Loore didn't start on your lines. Try again in a moment.",
  searchNotStarted: "The search didn't start. Try again in a moment.",
  stateFailed: "That wasn't saved. Try again.",
  pageFailed: "The page wasn't saved. Try again.",
  takeDownFailed: 'The page may still be up. Try again.',
  copyFailed: "Copying didn't work. Select the text and copy it yourself.",
  answerFailed: "Your answer wasn't sent. Try again.",
  leaveFailed: 'That may not have worked. Try again.',
  somebody: 'Somebody',
};

const SEARCH_RUNS = ['queued', 'reading', 'writing', 'choosing'];

export function searchRuns(search) {
  return !!search && SEARCH_RUNS.includes(search.state);
}

/** Whether anything is under way that the page has to keep asking about. */
export function somethingRuns(data) {
  if (!data) return false;
  return data.lines.state === 'drafting'
    || searchRuns(data.search)
    || data.introductions.some((i) => i.message && i.message.state === 'drafting');
}

/** The name to call a person by: their name, else @handle. */
export function nameOf(person) {
  if (person && person.name) return person.name;
  if (person && person.handle) return `@${person.handle}`;
  return OWN.somebody;
}

export function xUrl(handle) {
  return `https://x.com/${encodeURIComponent(handle)}`;
}

/** A post's day. The server sends the day alone, so no time zone may move it. */
export function postDay(date) {
  return formatLongDate(date, { timeZone: 'UTC', fallback: String(date || '') });
}

/**
 * A post's paragraphs, at most *most* characters of it: cut after a whole
 * word, with " …". Nothing else about the words changes.
 */
export function shortPost(text, most) {
  const shown = [];
  let left = most;
  for (const paragraph of String(text || '').split(/\n\s*\n/)) {
    const words = paragraph.trim();
    // Characters as people count them: an emoji is one, and is never halved.
    const chars = Array.from(words);
    if (chars.length > left) {
      const head = chars.slice(0, left + 1).join('').replace(/(^|\s+)\S*$/, '');
      if (head) shown.push(`${head} …`);
      else if (shown.length) shown.push(`${shown.pop()} …`);
      else shown.push(`${chars.slice(0, left).join('')} …`); // one endless word
      return shown;
    }
    if (words) shown.push(words);
    left -= chars.length;
  }
  return shown;
}

/**
 * What to say when a request failed: the server's own sentence when it
 * refused (4xx), else *fallback*. A bare code is not a sentence.
 */
export function failText(err, fallback) {
  const status = err && err.response && err.response.status;
  if (!status || status >= 500) return fallback;
  const text = errorSentence(err, fallback);
  return /\s/.test(text) ? text : fallback;
}
