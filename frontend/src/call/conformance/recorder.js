/* eslint-env jest */
// The rules of a live call are written three times: here (engine.js, words.js,
// voice.js), in Swift (ios/Loore/Audio/Call) and in Kotlin (Android). What
// keeps them the same is a recording: the web's own tests and some simulated
// calls run with the modules wrapped in what is below, and everything that
// goes in and comes out is written to the JSON files beside this one. The
// phones' tests replay it and have to give the same answers.
//
// After a change to the rules, make the recording again and port the change:
//   RECORD_CALL=1 CI=true npx react-scripts test src/call/conformance
import fs from 'fs';
import path from 'path';

const rounded = (value, digits) => Math.round(value * 10 ** digits) / 10 ** digits;
const nameNow = () => {
  try { return expect.getState().currentTestName || ''; } catch (e) { return ''; }
};

export const recording = { calls: [], words: {}, detectors: [], gates: [], levels: [], tones: [] };

// One call: {name, at, keyPrefix, parentId, steps}. A step is
//   40                             a tick without a dip, 40 ms later, no answer
//   [ms, event, position, commands]     *position*: what the player said (0:
//                                  it wasn't asked); commands: left out
//                                  when there are none
//   ['view', position, view]       the view, when it is not the one before
export function recordedEngine(createEngine) {
  return (options) => {
    const call = {
      name: nameNow(), at: options.clock(), keyPrefix: options.keyPrefix || '',
      parentId: options.parentId ?? null, steps: [],
    };
    recording.calls.push(call);
    let asked = 0;
    let time = call.at;
    let shown = '';
    const position = () => {
      if (asked === 0) {
        const at = options.position ? options.position() : null;
        asked = at ? { part: at.part, share: rounded(at.share, 4) } : null;
      }
      return asked;
    };
    const engine = createEngine({ ...options, position });
    const view = () => {
      asked = 0;
      const now = engine.view();
      const text = JSON.stringify(now);
      if (text !== shown) call.steps.push(['view', asked, JSON.parse(text)]);
      shown = text;
      return now;
    };
    return {
      handle(event) {
        const ms = options.clock() - time;
        time += ms;
        asked = 0;
        const commands = engine.handle(event);
        const isQuiet = event.type === 'tick' && !event.dip && !event.behind && !commands.length && asked === 0;
        if (isQuiet) call.steps.push(ms);
        else {
          call.steps.push(JSON.parse(JSON.stringify(
            commands.length ? [ms, event, asked, commands] : [ms, event, asked])));
        }
        view();
        return commands;
      },
      view,
    };
  };
}

// The functions about words: {name: [[arguments, answer], ...]}, each once.
const MOST = 250; // of each function: the engine asks thousands of times
export function recordedWords(words) {
  const out = {};
  Object.entries(words).forEach(([name, value]) => {
    if (typeof value !== 'function') { out[name] = value; return; }
    recording.words[name] = [];
    const seen = new Set();
    out[name] = (...args) => {
      const answer = value(...args);
      const key = JSON.stringify(args);
      if (!seen.has(key) && seen.size < MOST) {
        seen.add(key);
        recording.words[name].push([JSON.parse(key), JSON.parse(JSON.stringify(answer))]);
      }
      return answer;
    };
  });
  return out;
}

// The voice detector: what it was given, in order, and what it said.
//   -52.31          the level of a frame that has a tone, and nothing happened
//   [-52.31, 0.2]   another tone
//   [-31.2, 0.94, true, 100, 160, false]   a voice began: *since*, *from*, and
//                   whether it is *sure*; once more when it becomes sure
//   [-70.3, 0.1, false, 200]   it ended, so many ms ago
//   'loore', 'alone', 'less', 'reset'    the other calls; 'leaks', 'no leak':
//                   leaks(true) and leaks(false)
//   {dip, room, leak}    asked in between
// The gate: 'close', 'reset', or [voice, how many frames came out], with the
// detector's *from* as a third when it was given one.
export function recordedVoice(voice) {
  return {
    ...voice,
    createLevelMeter() {
      const meter = voice.createLevelMeter();
      const frames = [];
      recording.levels.push(frames);
      return (samples) => {
        const level = meter(samples);
        if (frames.length < 3 && recording.levels.length < 20) {
          frames.push([Array.from(samples), rounded(level, 6)]);
        }
        return level;
      };
    },
    createToneMeter() {
      const meter = voice.createToneMeter();
      const frames = [];
      // Not those of whole sounds (voice.test.js), which begin with silence.
      const isKept = recording.tones.length < 12 || nameNow().startsWith('and more');
      if (isKept) recording.tones.push(frames);
      return (samples) => {
        const tone = meter(samples);
        if (isKept && frames.length < 4) {
          frames.push([Array.from(samples), rounded(tone, 6)]);
        }
        return tone;
      };
    },
    createVoiceDetector() {
      const detector = voice.createVoiceDetector();
      const steps = [];
      recording.detectors.push({ name: nameNow(), steps });
      const last = {};
      const plain = (name, step) => (...args) => {
        const said = step(...args);
        if (said) steps.push(said);
        return detector[name](...args);
      };
      let isLoore = false;
      return {
        push(level, tone = 1) {
          const taken = [rounded(level, 2), rounded(tone, 3)];
          const change = detector.push(...taken);
          if (change && change.voice) {
            steps.push([...taken, true, change.since, change.from, change.sure]);
          } else if (change) steps.push([...taken, false, change.since]);
          else steps.push(taken[1] === 1 ? taken[0] : taken);
          return change;
        },
        loore: plain('loore', (on) => {
          if (!!on === isLoore) return null;
          isLoore = !!on;
          return on ? 'loore' : 'alone';
        }),
        leaks: plain('leaks', (on) => (on ? 'leaks' : 'no leak')),
        lessSensitive: plain('lessSensitive', () => 'less'),
        reset: plain('reset', () => 'reset'),
        get voice() { return detector.voice; },
        get sure() { return detector.sure; },
        get dip() {
          if (detector.dip !== last.dip) steps.push({ dip: detector.dip });
          last.dip = detector.dip;
          return detector.dip;
        },
        get room() {
          steps.push({ room: rounded(detector.room, 6) });
          return detector.room;
        },
        get leak() {
          steps.push({ leak: rounded(detector.leak, 6) });
          return detector.leak;
        },
      };
    },
    createGate(options) {
      const gate = voice.createGate(options);
      const steps = [];
      recording.gates.push({ options: options || {}, steps });
      return {
        push(frame, on, from = 0) {
          const out = gate.push(frame, on, from);
          steps.push(from ? [!!on, out.length, from] : [!!on, out.length]);
          return out;
        },
        close() { steps.push('close'); gate.close(); },
        reset() { steps.push('reset'); gate.reset(); },
      };
    },
  };
}

// Writes the recording, or says that the one there is no longer true.
export function keepRecording(file, content) {
  const at = path.join(__dirname, file);
  const lines = Object.entries(content).map(([name, value]) => (
    Array.isArray(value)
      ? `${JSON.stringify(name)}: [\n${value.map((v) => JSON.stringify(v)).join(',\n')}\n]`
      : `${JSON.stringify(name)}: ${JSON.stringify(value)}`));
  const text = `{\n${lines.join(',\n')}\n}\n`;
  if (process.env.RECORD_CALL) {
    fs.writeFileSync(at, text);
    return;
  }
  const kept = fs.existsSync(at) ? fs.readFileSync(at, 'utf8') : '';
  if (kept !== text) {
    throw new Error(`The rules of a live call have changed: ${file} is no longer what they do. `
      + 'Make it again (RECORD_CALL=1, see recorder.js), and port the change to the phone apps: '
      + 'their tests replay it.');
  }
}
