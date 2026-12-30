// Some simulated calls (simulation.js), recorded for the phone apps: what
// goes through the rules in whole calls, with everything that can break
// (conformance/recorder.js, conformance/calls.json).
import { keepRecording, recording } from './conformance/recorder';
import { USUAL, simulateCall } from './simulation';

jest.mock('./engine', () => {
  const real = jest.requireActual('./engine');
  const { recordedEngine } = jest.requireActual('./conformance/recorder');
  return { ...real, createEngine: recordedEngine(real.createEngine) };
});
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

const CALLS = [
  ...[101, 102, 103, 104, 105, 106, 107, 108, 109, 110, 111, 112, 113, 114].map((seed) => [seed, {}]),
  ...[201, 202, 203, 204].map((seed) => [seed, { end: 'leave' }]),
  ...[401, 402, 403].map((seed) => [seed, { startsWithin: 20000 }]),
  ...[301, 302, 303].map((seed) => [seed, { conversation: true, openaiFails: false, networkFails: false }]),
];

test('the phone apps have a recording of whole calls', async () => {
  for (let i = 0; i < CALLS.length; i += 1) {
    const [seed, options] = CALLS[i];
    await simulateCall(seed, { ...USUAL, ...options }); // eslint-disable-line no-await-in-loop
    recording.calls[recording.calls.length - 1].name = `${seed} ${JSON.stringify(options)}`;
  }
  keepRecording('calls.json', { calls: recording.calls });
}, 3600000);
