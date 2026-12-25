import api from '../api';

// A setting chosen in a writing form while it dictates, or before the text is
// in, on its way to the recording's own draft (A.245). Not kept in the form: it
// has to arrive also when the form has let go of the recording by then, or was
// closed.

// As often as the form saves its text.
const AGAIN_MS = 3000;

// By recording (its session): what was chosen last, until the server has it or
// refuses it.
const onTheWay = new Map();

export const isOnTheWay = (sessionId) => onTheWay.has(sessionId);

const STRICTEST_FIRST = {
  privacy_level: ['private', 'circles', 'public'],
  ai_usage: ['none', 'chat', 'train'],
};

// A recording's text goes after a text that is in the form (#1027): both keep
// their settings, so the stricter ones hold for the whole. *start*: the form's
// own; *text*, *recording*: what was chosen for each, which is the start where
// nothing was. Returns what is chosen for the whole.
export const chosenForBoth = (start, text, recording) => Object.fromEntries(
  Object.entries(STRICTEST_FIRST).map(([name, order]) => {
    const both = [text, recording].map((one) => one[name] || start[name]);
    return [name, order.find((value) => both.includes(value))];
  }).filter(([name, value]) => text[name] || value !== start[name]));

// Of `chosen` only what is stricter than what a recording has.
export const stricterThan = (has, chosen) => Object.fromEntries(
  Object.entries(chosen).filter(([name, value]) =>
    STRICTEST_FIRST[name].indexOf(value) < STRICTEST_FIRST[name].indexOf(has[name])));

export async function saveForRecording(sessionId, settings) {
  const going = onTheWay.has(sessionId);
  onTheWay.set(sessionId, { ...onTheWay.get(sessionId), ...settings });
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
    if (!answered) await new Promise((resolve) => { setTimeout(resolve, AGAIN_MS); });
    else if (onTheWay.get(sessionId) === sent) onTheWay.delete(sessionId);
  }
}
