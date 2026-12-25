// Introductions (docs/INTRODUCTIONS.md): the words of its pages, and the
// small questions its components ask of the server's answer.
//
// All text of /introductions and /introduction/<token> is here, in the
// order it is read. OWN holds the few sentences the approved copy did not
// have: errors, and the short feedback of a button.
import { errorSentence } from './cohort';
import { formatLongDate, formatMonthDay } from './date';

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

/** Where a new private entry with an introduction attached is written. */
export function thinkPath(id) {
  return `/textmode?introduction=${id}`;
}

export const INTENTIONS_PATH = '/artifacts/intentions';
export const ARCHIVE_URL = 'https://www.community-archive.org';
// The server's refusal while the person does not take part.
export const OFF_CODE = 'matching_off';

// The server's limits (routes/introductions.py, utils/introduction_jobs.py,
// utils/introduction_requests.py).
export const MAX_MESSAGE_CHARS = 2000;
export const MAX_NOTE_CHARS = 500;
export const MAX_NAME_CHARS = 80;
export const MAX_ABOUT_CHARS = 200;
export const MAX_CONTACT_CHARS = 200;

// How much is shown (introduced 2026-12-22). Of a post, after seeing real
// ones: with the introduction, and on the page of the person who wrote it;
// the date under it leads to the whole post. Of a published intention: the
// link with it leads to all of it.
export const POST_CHARS = 280;
export const OWN_POST_CHARS = 400;
export const INTENTION_CHARS = 700;

/** Loore's *texts* with *name* where they leave the place for it. */
export const named = (texts, name) => Object.fromEntries(Object.entries(texts).map(
  ([key, text]) => [key, typeof text === 'string' ? text.split('{name}').join(name) : text],
));

export const TEXT = {
  menu: 'Introductions',
  fromIntentions: 'Look for somebody whose intention meets yours',

  // Before the first search
  title: 'Introductions',
  lead: 'Look for somebody whose intention meets yours.',
  about: (people) => `Loore compares the intentions you published with those of ${count(people)} ${people === 1 ? 'person' : 'people'}, and looks for somebody whose intention moves yours forward while yours moves theirs. At most three at a time. Sometimes nobody.`,
  nobodyYet: 'Loore compares the intentions you published with those of other people. There is nobody new to compare with right now.',
  archiveBefore: 'Most of these people are not on Loore. Their public posts are in the ',
  archiveName: 'Community Archive',
  archiveAfter: ", and what they're trying to do is Loore's guess from those posts.",

  // What is compared
  compared: 'What Loore compares',
  comparedText: 'The intentions you published, and nothing else: not your entries, your profile or your other intentions.',
  nothingPublished: 'You have no published intention yet. On your Intentions page you choose one, and the exact text others can read.',
  toIntentions: 'Open your intentions',
  publishMore: 'Publish or change them on your Intentions page',
  look: 'Look for somebody',
  next: (iso) => `The next search opens on ${formatLongDate(iso)}. One a week, so there's time to meet somebody.`,

  // Searching. Each phase is a sentence, and the count that goes with it.
  queued: 'Starting.',
  // The first minute, before anybody is read.
  turning: 'Working out whose intentions could meet yours.',
  reading: (total) => `Reading what ${count(total)} people are trying to do.`,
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
  nobodyText: (total) => `Loore compared your intentions with those of ${count(total)} people and found nobody where each would move the other's forward. If you'd like to change something before the next search, say in a published intention what you tried and what is missing.`,

  // One introduction
  youGet: 'What you would have',
  theyGet: (name) => `What ${name} would have`,
  weak: 'What may not fit',
  onLoore: (username) => `@${username} on Loore`,
  onX: (handle) => `@${handle} on X`,
  notOnLoore: 'Not on Loore',
  theirIntention: (name) => `${name}'s intention, as published`,
  guess: "Loore's guess at what they are trying to do, from their public posts",
  theirPosts: 'The posts it rests on',
  wholeText: 'Read all of it',

  // What the person who searched can do
  introduce: 'Introduce us',
  think: 'Think about it in Loore',
  notForMe: 'Not for me',
  oneAtATime: (name) => `Everybody gets one request at a time, so yours may wait until ${name} has answered another.`,
  unaware: (name) => `${name} doesn't know about this, and won't unless you ask to be introduced.`,
  writeYourself: (name) => `Loore writes to nobody outside Loore. You can write to ${name} yourself.`,
  theyRead: (name) => `What ${name} will read`,
  theyReadContact: (contact) => `If they say yes, they also read how to reach you: ${contact}`,
  write: 'Write to them',
  // Where the two meet: what the sentence beside "Introduce us" says.
  threadIfYes: (name) => `If ${name} says yes too, a thread opens in Loore for the two of you. No other user can read it. It starts with this text and the one ${name} reads.`,

  // Waiting for the other person
  asked: (iso) => `You asked to be introduced on ${formatLongDate(iso)}.`,
  waiting: (name, inThread) => `Everybody gets one request at a time, so yours may wait until ${name} has answered another. Then they have two weeks. ${inThread ? 'If they say yes, a thread opens for the two of you, which no other user can read. ' : ''}If they say no, or don't answer, you read only that it did not come about.`,
  waitingUnknown: "An intention of theirs changed or is no longer public, so the introduction isn't shown. When their time to answer is over, you read here how it ended.",
  endedByYou: "They can't read it any more: you changed or took back an intention it rests on, or Loore isn't looking for people for you now.",
  takeBack: 'Take it back',
  // Taken back: the time of the first request runs on.
  takenBack: (name) => `You asked to be introduced, and that is taken back. ${name} can't read it now. You can ask again while their two weeks aren't over.`,

  // Both said yes
  saidYes: (name) => `${name} said yes.`,
  bothYes: 'Both of you said yes.',
  reach: (name) => `How to reach ${name}`,
  haveYours: (contact) => `They read how to reach you: ${contact}`,
  thread: 'There is a thread now for the two of you. No other user can read it.',
  openThread: 'Open the thread',
  threadGone: "The thread of the two of you isn't open to you any more.",
  // No, or no answer: the same words, always.
  over: 'It did not come about.',
  overFor: (iso) => `You asked to be introduced to somebody on ${formatLongDate(iso)}.`,

  // The person who is asked
  requests: 'Somebody would like to meet you',
  requestsMet: 'You said yes',
  answerBy: (iso) => `You can answer until ${formatLongDate(iso)}.`,
  // The line on Home, while somebody waits for the answer.
  waits: (name, iso) => `${name || 'Somebody'} waits for your answer until ${formatMonthDay(iso)}.`,
  peopleWait: (people) => `${count(people)} people wait for your answer.`,
  openRequest: 'Open',
  requestLead: 'Somebody asked Loore to introduce the two of you.',
  yes: 'Yes, introduce us',
  no: 'No',
  ifNo: (iso) => `If you say no, or don't answer by ${formatLongDate(iso)}, they read only that it did not come about.`,
  ifYes: (contact) => `If you say yes, you read how to reach them, and they read how to reach you: ${contact}`,
  ifYesThread: (name) => `If you say yes, a thread opens in Loore for you and ${name}. No other user can read it. It starts with this text and the one ${name} read.`,
  theyHaveRead: (name) => `What ${name} read`,
  ifYesNoContact: 'If you say yes, you read how to reach them, and they read how to reach you.',
  saidNo: (name, iso) => `You said no. ${name} isn't told. After ${formatLongDate(iso)} they read that it did not come about, as if you hadn't answered.`,
  changeMind: (iso) => `You can still change this until ${formatLongDate(iso)}.`,
  all: 'All introductions',

  // What others read of the person
  card: 'What others read about you',
  cardText: 'In an introduction the other person reads this with your published intention. They read how to reach you only after both of you said yes.',
  // Where two people meet in a thread, no contact is asked for.
  cardTextThread: 'In an introduction the other person reads this with your published intention.',
  cardName: "Your name, as they'll read it",
  cardAbout: 'A sentence about you (optional)',
  cardAboutHint: 'For example your age, where you live, what you do',
  cardContact: 'How they can reach you',
  cardContactHint: 'X account, email or phone number',
  cardContactEarlier: 'The contact you gave earlier',
  cardContactEarlierText: 'Loore gives it to nobody new: two people who both say yes meet in a thread.',
  cardContactEmptied: 'If you save this empty, Loore takes back your requests that wait for an answer, and nobody gets the contact you gave. You can ask again, until the day a request would have ended.',
  cardAsk: 'Before Loore asks, say what the other person reads about you.',
  cardYes: 'Before Loore introduces you, say what the other person reads about you.',
  cardSave: 'Save',
  cardChange: 'Change',
  noAbout: 'No sentence about you yet.',
  noAboutOf: (name) => `${name} hasn't written anything about themselves.`,
  noContact: "You haven't said yet how somebody can reach you.",
  contactIs: (contact) => `How to reach you, after both said yes: ${contact}`,
  contactWas: (contact) => `The contact you gave earlier: ${contact}. Loore gives it to nobody new.`,

  tryAgain: 'Try again',

  // Not for me
  isSetAside: "Not for you. They don't know about it.",
  isSetAsideArchive: 'Not for you.',
  undo: 'Undo',
  whatsOff: 'Say what was off',
  reasons: [
    ['not_me', "It isn't really me"],
    ['not_them', "It isn't really them"],
    ['know_them', 'I know them already'],
    ['too_general', 'Too general'],
  ],
  anythingElse: 'Anything else',
  keepReason: 'Keep this',
  reasonKept: 'Kept with this introduction.',
  setAsideList: (n) => `Not for you (${n})`,
  youWrote: 'You wrote to them.',
  notYet: "I haven't yet",
  theyLeft: 'Somebody you wrote to asked to be left out. Loore deleted this introduction and what it kept about them.',

  // Thinking about it: a new private entry
  thinkTitle: 'What do you think about it?',
  thinkNote: 'A private entry. The introduction below goes with it as a reference, so Loore knows what you mean. The other person never learns of it.',
  thinkNoteAiOff: 'A private entry. The introduction below goes with it as a reference. The other person never learns of it.',
  thinkAttached: 'The introduction',
  thinkBack: 'Back to the introduction',
  thinkPlaceholder: 'What you like about it, what you doubt, what you would ask first…',
  thinkGone: "This introduction isn't here any more. You can still save what you wrote.",
  thinkLoadFailed: "The introduction couldn't be loaded. Reload the page to try again.",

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

  // The page of somebody who is not on Loore
  event: 'What could happen',
  wrote: (sender) => `${sender} wrote to you`,
  restsOn: 'What this rests on',
  restsOnText: 'You said this in public. The rest is a guess.',
  letterYes: "Yes, I'd like that",
  letterNo: 'Not for me',
  sayBack: 'Say something back (optional)',
  afterYes: (sender) => `Thank you. ${sender} will see your answer.`,
  afterNo: (sender) => `Thank you for saying so. ${sender} will see it.`,
  how: 'How did this come about?',
  howText: (sender) => `${sender} keeps a journal in Loore. Loore compared an intention they published with what people have said in public in the Community Archive, and suggested you. Loore can draft a page like this; every word was ${sender}'s to change, and writing to you was their decision. Loore contacted nobody, and doesn't tell anybody whether you opened this page.`,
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
  gone: "This introduction isn't here any more.",
  notAsked: "That wasn't sent. Try again.",
  cardFailed: "That wasn't saved. Try again.",
  contactNeeded: 'Say how they can reach you.',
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
  return searchRuns(data.search)
    || data.introductions.some((i) => i.message && i.message.state === 'drafting');
}

/** Whether the person has to fill the card before "Introduce us" or a yes. */
export function cardFirst(card, inThread) {
  return inThread ? !card.saved : !card.contact;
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

/**
 * Where a contact leads, for the two forms Loore can tell for certain: the
 * X account it suggests ("@name on X"), and an email address. Else null:
 * the contact is somebody's own text, shown as it is.
 */
export function contactUrl(contact) {
  const text = String(contact || '').trim();
  const handle = /^@(\w{1,15}) on X$/.exec(text);
  if (handle) return xUrl(handle[1]);
  return /^[^\s@:/?&]+@[^\s@:/?&]+\.[^\s@:/?&.]+$/.test(text) ? `mailto:${text}` : null;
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
