// Conversations over a narrow or stalling way up (simulation.js, *link*): a full
// home connection, a phone at the edge of its network. Loore may answer late or
// not at all then; what was said has to stand in the thread.
//
//   COUNT=20 EXCHANGES=8 CI=true npx react-scripts test src/call/simulation.slow
// prints a table for many more. RATES="100,45" and STALLS="20:15:1" (from s, for
// s, kB a second) choose the connections, FROM the first call, SHOW=1 prints the
// course of the first call that went wrong.
import { USUAL, simulateCall } from './simulation';

jest.mock('../api', () => ({ __esModule: true, default: { post: jest.fn() } }));
jest.mock('./microphone', () => ({
  ...jest.requireActual('./microphone'), listenTo: jest.fn(),
}));
jest.mock('./player', () => ({ createPlayer: jest.fn() }));
jest.mock('./server', () => ({ ...jest.requireActual('./server'), uploadRecording: jest.fn() }));
jest.mock('./timing', () => ({ createTiming: () => ({ start() {}, answered() {}, mark() {} }) }));
// A file of Opus is a tenth of a WAV (measured in Chrome). BIG=1: a browser that
// can't make one.
jest.mock('./webm', () => ({
  opusOf: async (samples) => (process.env.BIG ? null
    : { samples, size: samples.byteLength / 10, type: 'audio/webm' }),
}));
jest.mock('./pcm', () => ({
  ...jest.requireActual('./pcm'),
  halved: (samples) => samples,
  wavOf: (samples, rate) => ({ samples, size: samples.byteLength * (rate / 24000) }),
}));

const { env } = process;
const FIRST = Number(env.FROM || 1);
const COUNT = Number(env.COUNT || 2);
const OPTIONS = JSON.parse(env.OPTIONS || '{}');
const USUAL_RATE = 250;
const list = (text) => text.split(',').filter(Boolean);
const LINKS = [
  ...list(env.RATES ?? (env.COUNT ? '500,150,100,80,64,45,30,15' : '100,45')).map(Number)
    .map((rate) => [`${rate} kB/s`, [[0, rate]]]),
  ...list(env.STALLS ?? (env.COUNT ? '20:3:1,20:6:1,20:10:1,20:15:1,20:20:1,20:30:1,20:20:30,20:40:30' : '20:10:1'))
    .map((text) => text.split(':').map(Number))
    .map(([from, long, rate]) => [`${USUAL_RATE} kB/s, from ${from} s on ${long} s long ${rate}`,
      [[0, USUAL_RATE], [from * 1000, rate], [(from + long) * 1000, USUAL_RATE]]]),
];

const at = (all, share) => (all.length
  ? (all[Math.min(all.length - 1, Math.floor(all.length * share))] / 1000).toFixed(1) : '-');

test.each(LINKS)('%s: every word stands in the thread once', async (name, link) => {
  const wrong = [];
  const answered = [];
  let turns = 0;
  let alone = 0;
  for (let seed = FIRST; seed < FIRST + COUNT; seed += 1) {
    // eslint-disable-next-line no-await-in-loop
    const call = await simulateCall(seed, {
      ...USUAL, conversation: true, openaiFails: false, networkFails: false, mutes: false,
      listening: 0, failed: 0, exchanges: Number(env.EXCHANGES || 4), link, ...OPTIONS,
    });
    answered.push(...call.measures.answered);
    turns += call.measures.turns;
    alone += call.over.some((how) => how.reason === 'recording' && how.why !== 'finalize');
    const problems = call.problems.filter((text) => !/^REQUESTS/.test(text));
    if (problems.length) {
      wrong.push(`${seed}: ${problems.join('; ')}`);
      if (wrong.length <= Number(env.SHOW || 0)) {
        process.stdout.write(`\n=== ${name}, ${seed}\n${call.log.join('\n')}\n${JSON.stringify(call.entries)}\n`);
      }
    }
  }
  if (env.COUNT) {
    answered.sort((a, b) => a - b);
    process.stdout.write(`${name}: ${answered.length}/${turns} answered, voice after ${at(answered, 0.5)}/${
      at(answered, 0.9)} s; gave way ${alone}/${COUNT}; wrong ${wrong.length}${
      wrong.map((text) => `\n    ${text.slice(0, 160)}`).join('')}\n`);
  }
  expect(wrong).toEqual([]);
}, 3600000);
