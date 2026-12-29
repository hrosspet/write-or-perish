// The bounds on live talk in the first reflection, before a free period
// starts (backend/utils/reflection_live), are for programs that go around
// the page. Twenty minutes with someone who falls into most of Loore's
// answers stay far from the number of answers; and someone who falls into
// the last answer again and again, or for minutes, loses nothing when that
// ends: the recording goes on, as it would after that answer.
//
// With other numbers, or many of them:
//   FROM=100 COUNT=20 CI=true npx react-scripts test src/call/simulation.limits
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

// As in backend/utils/reflection_live.py.
const LIVE_MINUTES = 20;
const MAX_ANSWERS = 400;
const GRACE_SECONDS = 180;

const { env } = process;

const LIVELY = {
  ...USUAL, lively: LIVE_MINUTES * 60000, openaiFails: false, networkFails: false,
  listening: 0.05, untilStop: 0, failed: 0.02, lateFinal: 0,
};

test('twenty lively minutes with much interrupting stay far from the bounds', async () => {
  const first = Number(env.FROM || 1);
  for (let seed = first; seed < first + Number(env.COUNT || 1); seed += 1) {
    const call = await simulateCall(seed, LIVELY); // eslint-disable-line no-await-in-loop
    const numbers = {
      turns: call.measures.turns,
      interrupted: call.measures.interrupted,
      answers: call.answers,
      again: call.again,
      afterLimit: Math.round(call.afterLimit / 1000),
    };
    if (env.COUNT) process.stdout.write(`${seed}: ${JSON.stringify(numbers)} ${call.problems.join('; ')}\n`);
    expect(call.problems).toEqual([]);
    // It was one: many turns, many of them into Loore's words.
    expect(numbers.turns).toBeGreaterThan(50);
    expect(numbers.interrupted).toBeGreaterThan(30);
    // The live time ended as it does in the app, and nothing was cut.
    expect(call.over).toEqual([expect.objectContaining({ reason: 'recording', why: 'limit' })]);
    expect(numbers.answers).toBeLessThan(MAX_ANSWERS / 2);
    expect(numbers.afterLimit).toBeLessThan(GRACE_SECONDS);
  }
}, 3600000);

test('the last answer interrupted more often than it may be: nothing is lost', async () => {
  // The first minute instead of twenty: what comes after is the same.
  const course = [];
  for (let seed = 1; seed <= 12; seed += 1) {
    // eslint-disable-next-line no-await-in-loop
    const call = await simulateCall(seed, { ...LIVELY, lively: 30000, again: 1 });
    expect(call.problems).toEqual([]);
    expect(call.over).toEqual([expect.objectContaining({ reason: 'recording', why: 'limit' })]);
    course.push(...call.log);
  }
  expect(course.filter((line) => line.includes('LIVE OVER')).length).toBeGreaterThan(1);
}, 3600000);
