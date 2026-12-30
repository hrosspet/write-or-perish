// Whole calls with a simulated person, OpenAI, server and loudspeaker, and
// with everything that can break: nothing that was said may be lost, stand
// twice or in the wrong order, and after the end nothing goes on.
//
// The numbers of the calls are fixed here, so that this test is quick and
// always the same. After a change to the rules of a call run many more:
//   FROM=1000 COUNT=500 TALKS=100 CI=true npx react-scripts test src/call/simulation
// About one in a hundred then still ends with a last word missing or doubled:
// a connection that breaks within that word, or a word that comes seconds
// late, as the call ends. Its recording has it.
// OPTIONS='{"end":"leave"}' changes what happens (USUAL in simulation.js),
// RULES='{"PAUSE_MS":800}' the engine's rules, and SHOW=1 prints the course
// of the first call that went wrong.
import { RULES } from './engine';
import { USUAL, simulateCall } from './simulation';

jest.mock('../api', () => ({ __esModule: true, default: { post: jest.fn() } }));
jest.mock('./microphone', () => ({
  ...jest.requireActual('./microphone'), listenTo: jest.fn(),
}));
jest.mock('./player', () => ({ createPlayer: jest.fn() }));
jest.mock('./server', () => ({ ...jest.requireActual('./server'), uploadRecording: jest.fn() }));
jest.mock('./timing', () => ({ createTiming: () => ({ start() {}, answered() {}, mark() {} }) }));
jest.mock('./pcm', () => ({
  ...jest.requireActual('./pcm'),
  halved: (samples) => samples,
  wavOf: (samples) => ({ samples, size: samples.byteLength }),
}));

const { env } = process;
const FIRST = Number(env.FROM || 1);
const OPTIONS = JSON.parse(env.OPTIONS || '{}');
Object.assign(RULES, JSON.parse(env.RULES || '{}'));

const print = (text) => process.stdout.write(`${text}\n`);

async function calls(count, options) {
  const wrong = [];
  const all = [];
  for (let seed = FIRST; seed < FIRST + count; seed += 1) {
    const call = await simulateCall(seed, options); // eslint-disable-line no-await-in-loop
    all.push(call);
    if (call.problems.length) {
      wrong.push(`${seed}: ${call.problems.join('; ')}`);
      if (wrong.length <= Number(env.SHOW || 0)) {
        print(`\n=== ${seed}\n${call.log.join('\n')}\n${JSON.stringify(call.entries)}`);
      }
    }
  }
  if (env.COUNT) print(`${wrong.length} of ${count} wrong\n${wrong.map((w) => w.slice(0, 150)).join('\n')}`);
  return { wrong, all };
}

const sum = (list) => list.reduce((a, b) => a + b, 0);
const middle = (list) => [...list].sort((a, b) => a - b)[Math.floor(list.length / 2)];

test('whatever breaks, every word stands in the thread once', async () => {
  const { wrong } = await calls(Number(env.COUNT || 12), { ...USUAL, ...OPTIONS });
  expect(wrong).toEqual([]);
}, 3600000);

test('also when the server answers the start only after many seconds', async () => {
  const { wrong } = await calls(Number(env.LATE || 6), {
    ...USUAL, startsWithin: 20000, openaiFails: false, networkFails: false, ...OPTIONS,
  });
  expect(wrong).toEqual([]);
}, 3600000);

test('a conversation: whole sentences, and an answer soon', async () => {
  const { wrong, all } = await calls(Number(env.TALKS || env.COUNT || 3), {
    ...USUAL, conversation: true, openaiFails: false, networkFails: false, listening: 0, failed: 0,
    ...OPTIONS,
  });
  if (!all.length) return;
  const of = (name) => sum(all.map((call) => call.measures[name]));
  const waits = all.flatMap((call) => call.measures.waits);
  const numbers = {
    turns: of('turns'),
    wait: middle(waits),
    slow: waits.filter((wait) => wait > 1500).length / waits.length,
    droppedPerTurn: of('dropped') / of('turns'),
    brokenIn: of('brokenIn') / of('turns'),
    inPieces: of('pieces') / of('sentences'),
    misheardWords: of('misheard') / of('words'),
    soundSent: of('sent') / of('talked'),
  };
  if (env.COUNT) print(JSON.stringify(numbers));
  expect(wrong).toEqual([]);
  expect(numbers.inPieces).toBeLessThan(0.15);
  expect(numbers.wait).toBeLessThan(1000);
}, 3600000);
