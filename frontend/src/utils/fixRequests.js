// What the person asked for, in words (FIX_REQUESTS_V1;
// docs/FIX-COPIES.md, "What people see").
import { formatDate, formatLongDate, parseTimestamp } from './date';

export const COMPANY = { anthropic: 'Anthropic', openai: 'OpenAI' };

const on = (iso) => {
  const day = formatDate(iso);
  if (day === 'today' || day === 'yesterday') return day;
  return `on ${formatLongDate(iso)}`;
};

// The issue ended on GitHub in a way that doesn't say what becomes of the
// request (backend: fix_request.on_github).
const ON_GITHUB = {
  duplicate: 'This was asked for before. The two requests are being put together; then you see here where it stands.',
  deleted: 'The issue about this was deleted on GitHub. Nobody is building it at the moment.',
  moved: "The issue about this was moved to another project on GitHub. What becomes of it there doesn't show here.",
};

/** One line on where a request stands. */
export function whereItStands(request) {
  const { state, reason, tried_before: triedBefore, platform } = request;
  if (['heard', 'building'].includes(state) && ON_GITHUB[request.on_github]) {
    return ON_GITHUB[request.on_github];
  }
  switch (state) {
    case 'heard': return 'Heard. Nobody is building it yet.';
    case 'building': return triedBefore
      ? 'Being built again, with what you said about the last version.'
      : 'Being built.';
    case 'ready': return triedBefore ? 'A new version is ready to try.' : 'Ready to try.';
    case 'accepted': return 'You said it works. It goes into Loore with one of the '
      + 'next updates, if Peter, who makes Loore, agrees.';
    case 'released': return platform === 'ios'
      ? 'Done. The next version of the iPhone app has it.'
      : 'Released. It is being put into Loore now.';
    case 'live': return platform === 'ios'
      ? `Done ${on(request.state_at)}. The next version of the iPhone app has it.`
      : `Live since ${formatDate(request.state_at, { relative: false })}.`;
    case 'declined': return reason ? `Not being built. ${reason}`
      : 'Not being built. No reason was given.';
    default: return '';
  }
}

/** "Thursday, December 25, 4:10 AM", when a copy ends. */
export function formatEnd(iso) {
  const d = iso ? parseTimestamp(iso) : null;
  if (!d || Number.isNaN(d.getTime())) return '';
  return d.toLocaleString('en-US', {
    weekday: 'long', month: 'long', day: 'numeric', hour: 'numeric', minute: '2-digit',
  });
}

/** Why a copy was erased, or `now`: is being erased, without the person
 * asking for it; '' when they did. */
export function erasedBecause(why, now = false) {
  const was = `Your copy ${now ? 'is being' : 'was'} erased because you`;
  return {
    ai_off: `${was} turned AI off. You can make a new one; it won't use AI.`,
    provider: `${was} changed to a model of another company. `
      + 'You can make a new one; it uses the model you have now.',
  }[why] || '';
}

/** The service of the copies doesn't answer: what is known about one that
 * lives, or is to be erased. */
export function cantReach({ until, state }) {
  const end = formatEnd(until);
  const now = "Loore can't reach your copy at the moment.";
  if (state === 'erasing') {
    return `${now} It is erased as soon as Loore can reach it again, at the latest on ${end}.`;
  }
  return parseTimestamp(until) > new Date() ? `${now} It ends on ${end} by itself.`
    : `${now} It was to end on ${end} by itself.`;
}

export const BEING_ERASED = 'That can take a minute. It goes on when you leave this page.';

/** For a browser that lets a page send out what is typed into it
 * (browserFits). */
export const NOTHING_PRIVATE = "Don't write anything private into this copy: this browser can't keep it inside.";

/** Where one's own entries can go into a copy (browserFits). */
export const OWN_NEEDS = 'To use your own entries, open this page in Chrome or Edge, version 159 or '
  + "newer. Other browsers, also Chrome on an iPhone, can't stop a version that isn't approved yet "
  + 'from sending what it shows to somebody else.';

/** While FIX_COPIES_OWN_ENTRIES is off. */
export const OWN_NOT_YET = "Your own entries can't go into a copy yet. A copy is built so that nothing "
  + "gets out of it. Before anybody's real entries go in, somebody who didn't build it has to test that.";

/** The server's sentence for a refused request, or *fallback*. */
export const errorText = (err, fallback) => (
  (err && err.response && err.response.data && err.response.data.error) || fallback);

export const errorCode = (err) => (
  (err && err.response && err.response.data && err.response.data.code) || '');

const plural = (n, one, many) => `${n.toLocaleString('en-US')} ${n === 1 ? one : many}`;

/** What goes into a copy with one's own entries, from ownSize(). */
export function whatComesAlong(size) {
  const lines = [
    `${plural(size.entries, 'entry', 'entries')}, yours and the replies in your sessions.`,
    'Every version of your profile, intentions, todo list, artifacts and prompts.',
    'Your username and your settings.',
  ];
  if (size.no_ai) {
    lines.push(`${plural(size.no_ai, 'entry is', 'entries are')} marked AI usage None `
      + 'and stay so: no model reads them in the copy either.');
  }
  lines.push(size.recordings
    ? `Your ${plural(size.recordings, 'recording', 'recordings')}, your drafts and your email address stay out.`
    : 'Your drafts and your email address stay out.');
  return lines;
}
