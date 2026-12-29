// What a live conversation changes, as its screen shows it.
import { DONE_MS, NOTHING, createChanges } from './changes';

const flush = async () => { for (let i = 0; i < 10; i += 1) await Promise.resolve(); }; // eslint-disable-line no-await-in-loop
const pass = async (ms) => { jest.advanceTimersByTime(ms); await flush(); };

const proposal = (node = 12, status = 'pending_approval', kinds = ['propose_todo']) => ({
  node_id: node,
  content: '### New Tasks\n- Milk',
  kinds,
  tool_calls_meta: kinds.map((name) => ({ name, apply_status: status })),
});
const found = (more = {}) => ({
  proposals: [], changes: [], busy: false, ...more,
});

let shown;
let ask;
let changes;

beforeEach(() => {
  jest.useFakeTimers('modern');
  shown = null;
  ask = jest.fn().mockResolvedValue(found());
  changes = createChanges({ ask, onShow: (now) => { shown = now; } });
});
afterEach(() => { changes.clear(); jest.useRealTimers(); });

test('asked again while something is under way, and not after it', async () => {
  const line = { kind: 'memory', state: 'writing', text: 'Updating memory…' };
  ask.mockResolvedValue(found({ changes: [line], busy: true }));
  changes.look(12, 'c');
  await flush();
  expect(shown).toEqual({ proposals: [], changes: [line], isWaiting: false });
  await pass(300); // soon, and then every second
  expect(ask.mock.calls).toEqual([[12, 'c'], [12, 'c']]);
  await pass(900);
  expect(ask).toHaveBeenCalledTimes(2);
  ask.mockResolvedValue(found());
  await pass(1000);
  expect(shown).toEqual(NOTHING);
  await pass(60000);
  expect(ask).toHaveBeenCalledTimes(3);
});

test('a proposal stays over the next answers, with what the person ticked in it', async () => {
  ask.mockResolvedValue(found({ proposals: [proposal()] }));
  changes.look(12, 'c');
  await flush();
  changes.edit(12, '### New Tasks\n- Milk\n- Eggs');
  expect(shown.proposals[0].content).toContain('Eggs');
  // An answer without one: the server still has it, and maybe the older text.
  changes.look(14, 'c');
  await flush();
  expect(ask).toHaveBeenLastCalledWith(14, 'c');
  expect(shown.proposals[0]).toMatchObject({ node_id: 12 });
  expect(shown.proposals[0].content).toContain('Eggs');
  // Another one took its place.
  ask.mockResolvedValue(found({ proposals: [proposal(16)] }));
  changes.look(16, 'c');
  await flush();
  expect(shown.proposals.map((p) => p.node_id)).toEqual([16]);
  expect(shown.proposals[0].content).not.toContain('Eggs');
});

test('one that was applied says so for a moment, and then goes', async () => {
  ask.mockResolvedValue(found({ proposals: [proposal(12, 'started')], busy: true }));
  changes.look(12, 'c');
  await flush();
  expect(shown.proposals).toHaveLength(1);
  ask.mockResolvedValue(found({
    proposals: [proposal(12, 'completed'), proposal(10, 'pending_approval', ['propose_feedback'])],
  }));
  await pass(1000);
  expect(shown.proposals.map((p) => p.node_id)).toEqual([12, 10]);
  await pass(DONE_MS);
  expect(shown.proposals.map((p) => p.node_id)).toEqual([10]);
  // Also after the next answer.
  changes.look(14, 'c');
  await flush();
  expect(shown.proposals.map((p) => p.node_id)).toEqual([10]);
});

test('of an answer with two proposals the applied one goes alone', async () => {
  const both = proposal(12, 'pending_approval', ['propose_todo', 'propose_feedback']);
  both.tool_calls_meta[0].apply_status = 'completed';
  ask.mockResolvedValue(found({ proposals: [both] }));
  changes.look(12, 'c');
  await flush();
  expect(shown.proposals[0].kinds).toEqual(['propose_todo', 'propose_feedback']);
  await pass(DONE_MS);
  expect(shown.proposals[0].kinds).toEqual(['propose_feedback']);
});

test('a change that waits for the person is no line: it has buttons', async () => {
  ask.mockResolvedValue(found({
    changes: [{ kind: 'intentions', state: 'waiting', text: 'waits' },
      { kind: 'memory', state: 'failed', text: "Memory couldn't be updated" }],
  }));
  changes.look(12, 'c');
  await flush();
  expect(shown.isWaiting).toBe(true);
  expect(shown.changes.map((c) => c.kind)).toEqual(['memory']);
});

test('no network: asked again; a refusal is not', async () => {
  ask.mockRejectedValueOnce(new Error('Network Error'));
  changes.look(12, 'c');
  await flush();
  expect(shown).toBe(null);
  ask.mockResolvedValue(found({ proposals: [proposal()] }));
  await pass(3000);
  expect(shown.proposals).toHaveLength(1);
  ask.mockRejectedValue(Object.assign(new Error('no'), { response: { status: 404 } }));
  changes.look(14);
  await flush();
  await pass(60000);
  expect(ask).toHaveBeenCalledTimes(3);
  // The conversation is over; what it still does belongs to it.
  expect(ask).toHaveBeenLastCalledWith(14, 'c');
});

test('only the newest answer counts, and none after the page went on', async () => {
  const answers = [];
  ask.mockImplementation(() => new Promise((resolve) => { answers.push(resolve); }));
  changes.look(12, 'c');
  changes.look(14, 'c');
  answers[1](found({ proposals: [proposal(14)] }));
  await flush();
  answers[0](found({ proposals: [proposal(12)] }));
  await flush();
  expect(shown.proposals.map((p) => p.node_id)).toEqual([14]);
  changes.look(16, 'c');
  changes.clear();
  answers[2](found({ proposals: [proposal(16)] }));
  await flush();
  expect(shown).toEqual(NOTHING);
});
