// What a person's Home page may ask of Loore (docs/OWN-HOME.md).
import api from '../api';
import { createBridge, intentionsFrom, MAX_READS_PER_MINUTE, PLACES, todoFrom } from './bridge';

jest.mock('../api', () => ({ __esModule: true, default: { get: jest.fn() } }));

const ENTRY = 'The weir hums at night when the gate is down, and nobody but me has written that anywhere.';
const card = (id, day, more = {}) => ({
  id, thread_root_id: id, created_at: `2027-01-0${day}T10:00:00Z`, preview: `Entry ${id}`, node_type: 'user',
  username: 'ines', ...more,
});
const deeds = () => Object.fromEntries(
  ['record', 'write', 'open', 'play', 'go'].map((name) => [name, jest.fn(async () => {})]));

const bridge = (more = {}) => {
  const does = deeds();
  const saveMemory = jest.fn(async () => {});
  const answer = createBridge({
    me: 'ines', reads: ['intentions', 'entries', 'texts', 'todo'], memory: null, saveMemory, deeds: does, ...more,
  });
  return { answer, does, saveMemory };
};

beforeEach(() => {
  api.get.mockReset();
  api.get.mockImplementation(async (url) => {
    if (url === '/log') {
      return { data: { nodes: [
        card(1, 1), card(3, 3, { has_original_audio: true }), card(2, 2),
        card(8, 4, { node_type: 'llm' }), card(9, 4, { prompt_key: 'voice' }),
      ], next_cursor: null } };
    }
    if (url === '/nodes/3') return { data: { created_at: '2027-01-03T10:00:00Z', content: ENTRY } };
    if (url === '/artifacts/intentions') {
      return { status: 200, data: { artifact: { content: '# Now\n\n## Open without me\nOne Saturday.\n' } } };
    }
    throw new Error('not expected');
  });
});

test('the newest entries come first, without what Loore said', async () => {
  const { answer } = bridge();
  const said = await answer('entries', { count: 2 });
  expect(said.ok).toBe(true);
  expect(said.value.map((e) => [e.id, e.voice])).toEqual([[3, true], [2, false]]);
});

test('what was said in Voice or Text mode is among the last entries, an empty session is not', async () => {
  // The Log's card of a session carries the prompt's key also when it shows the entry under it.
  api.get.mockResolvedValue({ data: { nodes: [
    card(12, 5, { prompt_key: 'voice', thread_root_id: 11 }),
    card(13, 6, { prompt_key: 'textmode', thread_root_id: 13 }),
  ], next_cursor: null } });
  const { answer } = bridge();
  expect((await answer('entries', {})).value.map((e) => e.id)).toEqual([12]);
});

test("somebody else's reply under a deleted entry is not among the person's own", async () => {
  api.get.mockResolvedValue({ data: { nodes: [
    card(21, 6, { username: 'emil', thread_root_id: 20 }), card(22, 5),
  ], next_cursor: null } });
  const { answer } = bridge();
  expect((await answer('entries', {})).value.map((e) => e.id)).toEqual([22]);
});

test.each([
  ['intentions', [], {}],
  ['entries', ['intentions'], { count: 1 }],
  ['todo', ['entries', 'texts'], {}],
])('%s is not read when the page and the person did not agree on it', async (name, reads, args) => {
  const { answer } = bridge({ reads });
  expect((await answer(name, args)).ok).toBe(false);
  expect(api.get).not.toHaveBeenCalled();
});

test('a whole entry needs its own agreement, and only one the page was given is read', async () => {
  const without = bridge({ reads: ['entries'] });
  await without.answer('entries', {});
  expect((await without.answer('entry', { id: 3 })).ok).toBe(false);

  const { answer, does } = bridge();
  expect((await answer('entry', { id: 3 })).ok).toBe(false);
  expect((await answer('open', { id: 3 })).ok).toBe(false);
  expect((await answer('play', { id: '3/../4' })).ok).toBe(false);
  expect(does.open).not.toHaveBeenCalled();
  await answer('entries', {});
  expect((await answer('entry', { id: 3 })).value.text).toBe(ENTRY);
  expect((await answer('entry', { id: 77 })).ok).toBe(false);
  expect((await answer('open', { id: 3 })).ok).toBe(true);
  expect(does.open).toHaveBeenCalledWith(3);
});

test('a place of Loore opens; an address or a trick does not', async () => {
  const { answer, does } = bridge();
  await answer('go', { place: 'log' });
  expect(does.go).toHaveBeenCalledWith('log', PLACES.log);
  for (const place of ['https://a.example', '//a.example', '/admin', 'constructor', '__proto__', '']) {
    expect((await answer('go', { place })).ok).toBe(false);
  }
  expect(does.go).toHaveBeenCalledTimes(1);
});

test.each(['publish', 'delete', 'share', 'constructor', '__proto__', 'toString', undefined])(
  'Loore does not know "%s"', async (name) => {
    const { answer } = bridge();
    expect(await answer(name, {})).toEqual({ ok: false, why: 'Loore does not know this.' });
  });

test('what the page was given to read is not kept; what the person typed is', async () => {
  const onNotKept = jest.fn();
  const { answer, saveMemory } = bridge({ onNotKept });
  await answer('entries', {});
  await answer('entry', { id: 3 });
  const not = await answer('remember', { value: JSON.stringify({ a: { b: `x ${ENTRY.toUpperCase()}` } }) });
  // Loore says it in its own words: no error of the page's (frame.js).
  expect(not).toMatchObject({ ok: false, told: true });
  expect(onNotKept).toHaveBeenCalledTimes(1);
  expect(saveMemory).not.toHaveBeenCalled();
  expect((await answer('remember', { value: JSON.stringify({ line: ENTRY }) }, [ENTRY])).ok).toBe(true);
  expect((await answer('remember', { value: '{"river":"2027-01-30"}' })).ok).toBe(true);
  expect((await answer('recall')).value).toEqual({ river: '2027-01-30' });
});

test('only an object of up to 8,000 characters is kept', async () => {
  const { answer, saveMemory } = bridge();
  for (const value of ['"text"', '[1]', 'null', '{', JSON.stringify({ a: 'x'.repeat(8000) })]) {
    expect((await answer('remember', { value })).ok).toBe(false);
  }
  expect(saveMemory).not.toHaveBeenCalled();
});

test('a page that reads without end is answered 60 times a minute', async () => {
  let now = 0;
  const { answer } = bridge({ clock: () => now });
  for (let i = 0; i < MAX_READS_PER_MINUTE; i += 1) expect((await answer('intentions')).ok).toBe(true);
  expect((await answer('intentions')).ok).toBe(false);
  now = 61000;
  expect((await answer('intentions')).ok).toBe(true);
});

test("a request that fails is told by Loore, and the server's own error never reaches the page", async () => {
  const onFailed = jest.fn();
  const no = jest.fn(async () => { throw new Error('at https://loore.example/api: secret'); });
  const { answer } = bridge({ onFailed, saveMemory: no, deeds: { ...deeds(), play: no } });
  await answer('entries', {});
  api.get.mockImplementation(no);
  expect(await answer('todo', {})).toEqual({ ok: false, why: 'Loore could not do this just now.', told: true });
  expect(await answer('play', { id: 3 })).toEqual({ ok: false, why: 'Loore could not do this just now.', told: true });
  expect(await answer('remember', { value: '{"a":1}' })).toEqual({ ok: false, why: 'Loore could not do this just now.', told: true });
  expect(onFailed.mock.calls).toEqual([['todo'], ['play'], ['remember']]);
  // A wrong request is the page's own mistake, and Loore says nothing.
  expect((await answer('open', { id: 99 })).told).toBeUndefined();
  expect(onFailed).toHaveBeenCalledTimes(3);
});

test('values set one after the other are saved in that order, and the last one stays', async () => {
  const saved = [];
  const waiting = [];
  const { answer } = bridge({ saveMemory: (value) => new Promise((yes) => { waiting.push(() => { saved.push(value.r); yes(); }); }) });
  const all = [50, 51, 52].map((r) => answer('remember', { value: JSON.stringify({ r }) }));
  await Promise.resolve();
  expect(waiting).toHaveLength(1); // one at a time
  // What the page set is there for it at once.
  expect((await answer('recall')).value).toEqual({ r: 52 });
  while (saved.length < 2) { waiting.splice(0).forEach((yes) => yes()); await new Promise((yes) => { setTimeout(yes, 0); }); } // eslint-disable-line no-await-in-loop
  expect(saved).toEqual([50, 52]);
  expect((await Promise.all(all)).every((said) => said.ok)).toBe(true);
});

test('intentions and the to-do list in the words of a page', () => {
  expect(intentionsFrom('# Now\n\n## Open without me\nOne Saturday.\n')[0])
    .toMatchObject({ title: 'Open without me', text: 'One Saturday.' });
  // The text begins with its title: the title isn't said twice.
  expect(intentionsFrom('## Open without me\n*held since 2027-01-02 — active*\nOpen without me. I need somebody.\n')[0])
    .toMatchObject({ title: 'Open without me', text: 'I need somebody.' });
  expect(intentionsFrom('## Open\nOpening is hard.\n')[0]).toMatchObject({ text: 'Opening is hard.' });
  expect(todoFrom('## Café\n- [ ] Call Ida\n- [x] Solder\n')).toEqual([
    { text: 'Call Ida', done: false, section: 'Café' },
    { text: 'Solder', done: true, section: 'Café' },
  ]);
});
