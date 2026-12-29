import api from '../api';

// The voices Loore can read in, and the one this account hears
// (GET /api/voices, PUT /api/dashboard/user {speech_voice}).
//
// An offer: { current, default, text, voices: [{ id, name, sex, home, kind,
// sample, volume }] }. `current` is null for an account that never chose (it
// follows the default, also when the default changes later); it can be an id
// that is not among the voices any more. `kind` is "standard" or "hd".
// `sample` is null while there is none, which only the default and the
// account's own voice can be; `sex` is null where the maker does not say.

export const VOICE_CHOICE_PATH = '/account/voice';

const backendUrl = process.env.REACT_APP_BACKEND_URL || '';

/**
 * The offer, or null while the server has no choice of voices (it answers
 * 404, or with an empty list). Any other failure is thrown: it says nothing
 * about whether there is a choice.
 */
export async function loadVoices() {
  try {
    const { data } = await api.get('/voices');
    return data && Array.isArray(data.voices) && data.voices.length ? data : null;
  } catch (e) {
    if (e?.response?.status === 404) return null;
    throw e;
  }
}

const find = (offer, id) => (id && offer?.voices.find((v) => v.id === id)) || null;

export const defaultVoice = (offer) => find(offer, offer?.default);

/** The voice Loore reads in now: the chosen one, else the default. */
export const voiceInUse = (offer) => find(offer, offer?.current) || defaultVoice(offer);

/** The account chose a voice that is not on the list any more. */
export const choiceIsGone = (offer) => !!offer?.current && !find(offer, offer.current);

/** "woman, British English"; the home alone when the maker does not say which. */
export const aboutVoice = (voice) => [voice.sex, voice.home].filter(Boolean).join(', ');

export const sampleUrl = (voice) => `${backendUrl}${voice.sample}`;
