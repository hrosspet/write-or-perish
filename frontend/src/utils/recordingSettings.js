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

export const choiceOnTheWay = (sessionId) => onTheWay.get(sessionId);

const STRICTEST_FIRST = {
  privacy_level: ['private', 'circles', 'public'],
  ai_usage: ['none', 'chat', 'train'],
};

// Of each setting the strictest value that one of these has.
export const strictestOf = (...settings) => Object.fromEntries(
  Object.entries(STRICTEST_FIRST).map(([name, order]) =>
    [name, order.find((value) => settings.some((one) => one?.[name] === value))]));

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
