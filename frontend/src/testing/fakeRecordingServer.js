// A stand-in for what Loore answers a page that records
// (backend/routes/drafts.py, backend/utils/recording_pieces.py), put in place
// of ../api. The page's requests stand in `asked`; `refuse` decides about
// each of them first: undefined lets it through, an answer of refusal(…)
// turns it down, and lost() is a request that nobody answered.

export const refusal = (status, data = {}) => Object.assign(
  new Error(`Request failed with status code ${status}`), { response: { status, data } });
export const lost = () => new Error('Network Error');

export function fakeRecordingServer() {
  const server = {
    asked: [],
    refuse: () => undefined,
    /** What an answer says besides: (request) => object. */
    more: () => ({}),
    recordings: new Map(),
    /** The numbers of the pieces held in a recording. */
    held: (id = 's1') => [...(server.recordings.get(id)?.pieces.keys() || [])],
    /** The requests to *what* ('audio-chunk', 'finalize', 'init', …). */
    of: (what) => server.asked.filter((request) => request.what === what),
  };
  let count = 0;

  const answers = {
    init() {
      count += 1;
      const id = `s${count}`;
      server.recordings.set(id, { pieces: new Map() });
      return { draft_id: 6 + count, session_id: id };
    },
    'audio-chunk': ({ id, body }) => {
      const number = Number(body.get('chunk_index'));
      if (!server.recordings.has(id)) server.recordings.set(id, { pieces: new Map() });
      const { pieces } = server.recordings.get(id);
      const had = pieces.has(number);
      if (!had) pieces.set(number, body);
      return {
        status: had ? 200 : 202,
        data: { chunk_index: number, sha256: body.get('sha256'), session_id: id, recording: 'open' },
      };
    },
    alive: () => ({ recording: 'open', valid_for: 180, again_in: 60 }),
    claim: () => ({ next_chunk_index: 10000 }),
    finalize({ id }) {
      server.recordings.get(id).finalized = true;
      return { task_id: 't1' };
    },
    status: ({ id }) => ({
      streaming_status: server.recordings.get(id)?.finalized ? 'completed' : 'recording',
    }),
  };

  const ask = (method) => (url, body, config) => {
    const [, , , id, end = ''] = url.split('/');
    const what = id === 'init' ? 'init' : end.split('?')[0];
    const request = { method, url, id, what, body, config, at: Date.now() };
    server.asked.push(request);
    const no = server.refuse(request);
    if (no) return no instanceof Error ? Promise.reject(no) : Promise.resolve(no);
    const answer = answers[what] ? answers[what](request) : {};
    const { status, data } = what === 'audio-chunk' ? answer : { status: 200, data: answer };
    return Promise.resolve({ status, data: { ...data, ...server.more(request) } });
  };
  server.api = {
    post: ask('post'), delete: ask('delete'), get: (url, config) => ask('get')(url, undefined, config),
  };
  return server;
}

/** Audio as the recorder gives it. (jsdom's own Blob can't be read, or only
 * with timers.) */
export function audio(text = 'audio', type = 'audio/webm;codecs=opus') {
  const bytes = new TextEncoder().encode(text);
  return Object.assign(new Blob([text], { type }), { arrayBuffer: () => Promise.resolve(bytes.buffer) });
}

/** A digest that differs with the bytes (jsdom has none). */
export const fakeCrypto = {
  subtle: {
    digest: (_, buffer) => {
      let sum = 7;
      new Uint8Array(buffer).forEach((byte) => { sum = (sum * 31 + byte) % 1000003; });
      return Promise.resolve(new Uint8Array([sum % 251, sum % 241, sum % 239, sum % 233]).buffer);
    },
  },
};
