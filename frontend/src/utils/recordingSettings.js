import api from '../api';

// A setting chosen in a writing form while it dictates, or before the text is
// in, on its way to the recording's own draft (A.245). Not kept in the form: it
// has to arrive also when the form has let go of the recording by then, or was
// closed.

// As often as the form saves its text.
const AGAIN_MS = 3000;

const STRICTEST_FIRST = {
  privacy_level: ['private', 'circles', 'public'],
  ai_usage: ['none', 'chat', 'train'],
};

// By recording (its session): what was chosen last, until the server has it or
// refuses it. `only_stricter`: the names of those that weren't chosen for the
// recording itself. They count only where they are stricter than what it has.
const onTheWay = new Map();

// What of that counts for a recording that *has* these settings; undefined
// when nothing is on its way.
export const choiceOnTheWay = (sessionId, has = {}) => {
  if (!onTheWay.has(sessionId)) return undefined;
  const { only_stricter: onlyStricter = [], ...settings } = onTheWay.get(sessionId);
  return Object.fromEntries(Object.entries(settings).filter(([name, value]) =>
    !has[name] || !onlyStricter.includes(name)
    || STRICTEST_FIRST[name].indexOf(value) < STRICTEST_FIRST[name].indexOf(has[name])));
};

// Of each setting the strictest value that one of these has.
export const strictestOf = (...settings) => Object.fromEntries(
  Object.entries(STRICTEST_FIRST).map(([name, order]) =>
    [name, order.find((value) => settings.some((one) => one?.[name] === value))]));

// Of `chosen` only what is stricter than what a recording has.
export const stricterThan = (has, chosen) => Object.fromEntries(
  Object.entries(chosen).filter(([name, value]) =>
    STRICTEST_FIRST[name].indexOf(value) < STRICTEST_FIRST[name].indexOf(has[name])));

// What of `waiting` wasn't in the request `sent`, which has its answer. Sent
// twice, a choice could replace what was chosen on another device in between.
const notInIt = (waiting, sent) => {
  const { only_stricter: names = [], ...settings } = waiting;
  const rest = Object.entries(settings).filter(([name, value]) => value !== sent[name]
    || (sent.only_stricter?.includes(name) && !names.includes(name)));
  const left = names.filter((name) => rest.some(([one]) => one === name));
  return rest.length > 0
    && { ...Object.fromEntries(rest), ...(left.length > 0 && { only_stricter: left }) };
};

export async function saveForRecording(sessionId, settings, { onlyStricter = false } = {}) {
  const going = onTheWay.has(sessionId);
  const { only_stricter: before = [], ...earlier } = onTheWay.get(sessionId) || {};
  const names = [
    ...before.filter((name) => !(name in settings)), ...(onlyStricter ? Object.keys(settings) : [])];
  onTheWay.set(sessionId, {
    ...earlier, ...settings, ...(names.length > 0 && { only_stricter: names }),
  });
  // One request at a time: this choice follows the one that is on its way.
  if (going) return;
  while (onTheWay.has(sessionId)) {
    const sent = onTheWay.get(sessionId);
    let answered = true;
    try {
      await api.post(`/drafts/streaming/${sessionId}/settings`, sent);
    } catch (err) {
      // Refused (404: the recording is an entry already, or was discarded):
      // the choice stays in the form and goes with the text.
      answered = err.response?.status < 500;
    }
    if (!answered) {
      await new Promise((resolve) => { setTimeout(resolve, AGAIN_MS); });
    } else {
      const rest = notInIt(onTheWay.get(sessionId), sent);
      if (rest) onTheWay.set(sessionId, rest);
      else onTheWay.delete(sessionId);
    }
  }
}
