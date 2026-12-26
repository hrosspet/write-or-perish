// A small stand-in for the server in tests of the writing forms: drafts as
// docs/DRAFTS.md says, entries by key as docs/SEND-ONCE.md says. A Send is
// saved at once and its answer waits until the test lets it arrive.
//   jest.mock('./api', () => ({
//     __esModule: true, default: require('./draftServerHarness').api,
//   }));
import { forgetUnderWayForTests } from './utils/openForms';

export const server = {};

// Before each test; *more* over the defaults.
export const startServer = (more) => {
  // Not imported above: that module imports the api, which is this one here.
  require('./utils/unsavedDrafts').forgetUnsavedForTests();
  forgetUnderWayForTests();
  Object.assign(server, { ...nothing(), ...more });
};
const nothing = () => ({
  drafts: [],         // newest first: { id, place, content, form, revision, ... }
  entries: [],        // { id, key, content, privacy_level, ai_usage }
  edits: [],          // the bodies of the edits that were saved
  text: 'The entry.', // of the entry 7, which can be replied to and edited
  replies: [],        // the entries an automatic reply was asked for
  waiting: [],        // the answers to Send
  // How a question for a draft is answered: `now()` as it should be.
  onOpening: (now) => now(),
  onSaving: (now) => now(), // the same for a draft that is saved
  saved: 0,
});

const answer = (data) => Promise.resolve({ data });
export const refuse = (status, data = {}) => Promise.reject({ response: { status, data } });
const never = () => new Promise(() => {});
const later = (data) => new Promise((resolve, reject) => {
  server.waiting.push({
    arrives: () => resolve({ data }),
    fails: (status = 500) => reject({ response: { status, data: { error: 'Not saved.' } } }),
  });
});

// The texts of a place's drafts, newest first: 'new', 'reply 7', 'edit 7'.
export const drafts = (place = 'new') => server.drafts
  .filter((row) => row.place === place).map((row) => row.content);

const placeIn = (value) => (value('node_id') ? `edit ${value('node_id')}`
  : value('parent_id') ? `reply ${value('parent_id')}` : 'new');
const version = ({ id, content, privacy_level, ai_usage }) =>
  `${id}-${[content, privacy_level, ai_usage].join('/')}`;
const shownAs = (row) => ({
  id: row.id,
  content: row.content,
  privacy_level: row.privacy_level,
  ai_usage: row.ai_usage,
  updated_at: '2026-12-25T01:00:00Z',
  version: version(row),
  ...(row.place === 'edit 7' && row.base !== server.text && { older_than_entry: true }),
});

const getDraft = (query) => {
  const [draft, ...under] = server.drafts.filter((row) => row.content
    && row.place === placeIn((name) => query.get(name)) && row.form !== query.get('form_key'));
  if (!draft) return refuse(404);
  const older = under.find((row) => !draft.content.startsWith(row.content));
  return answer({ ...shownAs(draft), ...(older && { older_draft: shownAs(older) }) });
};

// A draft as another device or an earlier visit left it.
export const leftDraft = (content, more) => {
  server.saved += 1;
  const row = {
    id: server.saved, place: 'new', content, form: `left ${server.saved}`,
    revision: 1, privacy_level: null, ai_usage: null, session_id: null, base: server.text, ...more,
  };
  server.drafts = [row, ...server.drafts];
  return row;
};

const saveDraft = (body) => {
  const place = placeIn((name) => body[name]);
  const there = server.drafts.filter((row) => row.place === place);
  const own = there.find((row) => row.form === body.form_key);
  if (own && own.revision > body.revision) return answer(shownAs(own));
  const into = (body.session_id && there.find((row) => row.session_id === body.session_id))
    || own || there.find((row) => version(row) === body.continues);
  server.drafts = server.drafts.filter((row) => row !== into);
  return answer(shownAs(leftDraft(body.content, {
    ...into,
    ...(!into && { id: server.saved + 1 }),
    content: body.content,
    place,
    form: body.form_key,
    revision: body.revision,
    base: body.base_content,
    ...('privacy_level' in body && { privacy_level: body.privacy_level }),
    ...('ai_usage' in body && { ai_usage: body.ai_usage }),
  })));
};

const deleteDrafts = (query) => {
  const place = placeIn((name) => query.get(name));
  const there = server.drafts.filter((row) => row.place === place);
  const upTo = query.has('revision') ? Number(query.get('revision')) : -1;
  const gone = there.filter((row) => (row.form === query.get('form_key') && upTo >= 0
    ? row.revision <= upTo : query.getAll('shown').includes(version(row))));
  // An earlier state of what was sent.
  const sent = server.entries.find(({ id }) => String(id) === query.get('entry_id'));
  const earlier = (row) => gone.length && sent && !row.session_id
    && sent.content.startsWith(row.content);
  server.drafts = server.drafts.filter((row) => !there.includes(row)
    || !(gone.includes(row) || earlier(row)));
  return gone.length ? answer({}) : refuse(404);
};

// A recording saved as an entry: its draft goes, unless its text was changed
// since; that one is a typed draft then.
const endRecording = (session, body) => {
  server.drafts = server.drafts.filter((row) => row.session_id !== session
    || (row.form && !(row.form === body.form_key && row.revision <= body.revision)))
    .map((row) => (row.session_id === session ? { ...row, session_id: null } : row));
};

const saveEntry = (url, body) => {
  const same = (entry) => ['send_key', 'content', 'privacy_level', 'ai_usage']
    .every((name) => entry[name] === body[name]);
  if (!server.entries.some(same)) {
    server.entries.push({ ...body, id: 30 + server.entries.length });
  }
  const { id, privacy_level } = server.entries.find(same);
  return later(url === '/nodes/' ? { id, tip_id: id, privacy_level } : { user_node_id: id });
};

const entry = (id, more) => ({
  id, node_type: 'user', llm_model: null, user: { id: 1, username: 'ines' },
  user_id: 1, username: 'ines', ai_usage: 'chat', privacy_level: 'private',
  ancestors: [], children: [], child_count: 0, ...more,
});

export const api = {
  get: (url) => {
    if (url.startsWith('/drafts/?')) {
      return server.onOpening(() => getDraft(new URLSearchParams(url.split('?')[1])));
    }
    if (url === '/nodes/7') {
      return answer(entry(7, {
        content: server.text, child_count: 1,
        children: [entry(8, { content: 'An answer to it.', preview: 'An answer to it.' })],
      }));
    }
    if (url === '/nodes/8') return answer(entry(8, { content: 'An answer to it.' }));
    const upload = /^\/nodes\/(\d+)\/transcription-status$/.exec(url);
    if (upload) return answer({ status: 'completed', node_id: Number(upload[1]) });
    return never(); // the new entry's page: slow
  },
  post: (url, body) => {
    if (url === '/drafts/') return server.onSaving(() => saveDraft(body));
    if (body instanceof FormData) return saveEntry(url, Object.fromEntries(body));
    if (url === '/nodes/' || url === '/textmode/start') return saveEntry(url, body);
    const recording = /^\/drafts\/streaming\/(\w+)\/save-as-node$/.exec(url);
    if (recording) {
      endRecording(recording[1], body);
      return saveEntry('/nodes/', body);
    }
    const reply = /^\/nodes\/(\d+)\/llm$/.exec(url);
    if (reply) server.replies.push(Number(reply[1]));
    return never();
  },
  put: (url, body) => {
    if (body.base_content !== server.text) return refuse(409, { code: 'content_changed' });
    server.edits.push(body);
    // Only a space around it: not stored.
    if (body.content.trim() !== server.text.trim()) server.text = body.content;
    const { privacy_level, ai_usage } = body;
    return later({ node: { content: server.text, privacy_level, ai_usage } });
  },
  delete: (url) => (url.startsWith('/drafts/?')
    ? deleteDrafts(new URLSearchParams(url.split('?')[1])) : answer({})),
};
