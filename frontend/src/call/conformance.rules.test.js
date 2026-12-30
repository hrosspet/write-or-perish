// The web's own tests of a call's rules once more, recorded for the phone
// apps (conformance/recorder.js). Their tests replay what stands in
// conformance/rules.json, words.json and voice.json.
import { RULES, SILENT_REPLY_TEXT, SLOW_START_TEXT } from './engine';
import { keepRecording, recording } from './conformance/recorder';
import { VOICE } from './voice';

jest.mock('./engine', () => {
  const real = jest.requireActual('./engine');
  const { recordedEngine } = jest.requireActual('./conformance/recorder');
  return { ...real, createEngine: recordedEngine(real.createEngine) };
});
jest.mock('./words', () => (
  jest.requireActual('./conformance/recorder').recordedWords(jest.requireActual('./words'))));
jest.mock('./voice', () => (
  jest.requireActual('./conformance/recorder').recordedVoice(jest.requireActual('./voice'))));

describe('the rules', () => { require('./engine.test'); });
describe('the words', () => { require('./words.test'); });
describe('the voice', () => { require('./voice.test'); });
describe('and more', () => { require('./conformance/more'); });

test('the phone apps have a recording of what the rules do', () => {
  keepRecording('rules.json', {
    rules: RULES, silentReplyText: SILENT_REPLY_TEXT, slowStartText: SLOW_START_TEXT,
    calls: recording.calls,
  });
  keepRecording('words.json', recording.words);
  keepRecording('voice.json', {
    voice: VOICE,
    detectors: recording.detectors,
    gates: recording.gates,
    levels: recording.levels,
    tones: recording.tones,
  });
});
