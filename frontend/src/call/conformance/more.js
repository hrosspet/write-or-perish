/* eslint-env jest */
// Rules that the web's own tests would not miss: found by changing the port
// on purpose and seeing that nothing told the difference. Recorded with them
// (conformance.rules.test.js).
import { createEngine } from '../engine';
import { FRAME, createToneMeter, createVoiceDetector } from '../voice';
import { deepVoice, inRoom, knock, stop } from './sounds';

function call() {
  let time = 1000000;
  let position = null;
  const engine = createEngine({ clock: () => time, position: () => position, keyPrefix: 'm' });
  const send = (type, data = {}) => engine.handle({ type, ...data });
  const wait = (ms) => {
    let commands = [];
    for (let i = 0; i < ms / 100; i += 1) { time += 100; commands = commands.concat(send('tick')); }
    return commands;
  };
  const say = (segment, text, ms = 1000) => {
    send('sound', { since: 100 });
    wait(ms);
    send('silence', { since: 200 });
    wait(300);
    send('words', { segment, text, final: true });
  };
  return { send, wait, say, engine, at(part, share) { position = { part, share }; } };
}

const REPLY = 'A free evening, and the kitchen got it instead of your brother. '
  + 'Kitchens are good for that. A letter never tells you when it is done.';

const untilSpeaking = (c) => {
  c.say(1, 'I cleaned the kitchen instead of writing.');
  c.wait(1000);
  c.send('answered', { key: 'm1', entryId: 11, replyId: 12 });
  c.send('text', { replyId: 12, text: REPLY });
  c.send('part', { replyId: 12, index: 0, url: '/p0', seconds: 9, text: REPLY });
  c.wait(100);
  c.at(0, 0);
  c.send('sounding', { replyId: 12 });
};

test('the microphone comes back: the pause counts from there', () => {
  const c = call();
  c.send('sound', { since: 0 });
  c.wait(400);
  c.send('words', { segment: 1, text: 'I had a free' });
  c.send('microphone', { ok: false });
  c.wait(200);
  c.send('microphone', { ok: true });
  c.wait(200);
  c.send('words', { segment: 1, text: 'I had a free', final: true });
  expect(c.wait(1500).filter(({ type }) => type === 'turn')).toHaveLength(1);
});

test('eight seconds of silence count from the microphone\'s return', () => {
  const c = call();
  c.say(1, 'I had a free evening and');
  c.wait(1000);
  c.send('answered', { key: 'm1', entryId: 11, replyId: 12 });
  c.send('listening', { replyId: 12 });
  c.wait(3000);
  c.send('microphone', { ok: false, blocked: 'Allow it.' });
  c.wait(9000);
  c.send('microphone', { ok: true });
  expect(c.wait(7000).filter(({ type }) => type === 'turn')).toHaveLength(0);
  expect(c.wait(2000).filter(({ type }) => type === 'turn')).toHaveLength(1);
});

test('Loore\'s words are listened along while its voice goes on', () => {
  const c = call();
  untilSpeaking(c);
  c.at(0, 0.1);
  c.send('sound', { since: 100 });
  // Its voice goes on for seconds before the words come.
  [0.2, 0.35, 0.5, 0.65, 0.8].forEach((share) => { c.at(0, share); c.wait(100); });
  c.send('silence', { since: 200 });
  c.at(0, 1);
  c.send('words', { segment: 2, text: 'Kitchens are good for that. A letter never', final: true });
  c.wait(500);
  expect(c.engine.view().state).toBe('speaking');
});

test('a break after the commit: its words may take as long as ever, one after another', () => {
  const c = call();
  c.send('sound', { since: 100 });
  c.wait(1500);
  c.send('words', { segment: 1, text: 'I had a' });
  c.send('silence', { since: 200 });
  c.wait(400);
  c.send('offline');
  c.wait(900);
  c.send('online');
  c.wait(800);
  c.send('words', { segment: 1, text: 'I had a free' });
  c.wait(900);
  c.send('words', { segment: 1, text: 'I had a free evening' });
  c.wait(900);
  c.send('words', { segment: 1, text: 'I had a free evening and cleaned', final: true });
  c.wait(1000);
  expect(c.engine.view().words).toBe('I had a free evening and cleaned');
});

test('the voice that is there at once after muting has risen from the room', () => {
  const detector = createVoiceDetector();
  for (let i = 0; i < 100; i += 1) detector.push(-65 + (i % 3));
  for (let i = 0; i < 40; i += 1) detector.push(-32 + 6 * Math.sin(i));
  detector.reset();
  let began = null;
  for (let i = 0; i < 40; i += 1) {
    const change = detector.push(-30 + 2 * Math.sin(i / 2));
    if (change && began === null) began = i;
  }
  expect(began).toBeLessThan(8);
});

test('the tone of a deep voice, a short word and a knock', () => {
  [[deepVoice, 85], [deepVoice, 180], [stop, 82], [knock, 77]].forEach(([made, at]) => {
    const tone = createToneMeter();
    const sound = inRoom(made());
    const frames = [0, 1, 2, 3].map((i) => tone(sound.slice((at + i) * FRAME, (at + i + 1) * FRAME)));
    expect(frames[3]).toBeGreaterThan(0.7);
  });
});

// ── How a conversation ends (docs/LIVE-CALL.md, "Stop") ──────────────────

const untilHeard = (c) => {
  untilSpeaking(c);
  c.send('done', { replyId: 12 });
  c.wait(9000);
  c.send('heard', { replyId: 12, index: 0 });
  c.wait(1000);
};

test('Stop when Loore has answered everything: it is asked for its closing turn', () => {
  const c = call();
  untilHeard(c);
  expect(c.send('stop').map(({ type }) => type)).toEqual(['turn']);
  expect(c.send('answered', {
    key: 'm2', entryId: null, replyId: 13, then: null, closing: true, aloud: true,
  })).toMatchObject([{ type: 'over', reason: 'answered', closing: true, aloud: true, why: 'stopped' }]);
});

test('three minutes without a word: the same', () => {
  const c = call();
  untilHeard(c);
  c.wait(180000);
  expect(c.send('answered', {
    key: 'm2', entryId: null, replyId: 13, then: null, closing: true, aloud: false,
  })).toMatchObject([{ closing: true, aloud: false, why: 'quiet' }]);
});

test('words after an answer: they are saved, and the conversation is closed', () => {
  const c = call();
  untilHeard(c);
  c.say(2, 'Then I will write it.');
  const { key, text } = c.send('stop').concat(c.wait(100)).find(({ type }) => type === 'turn');
  expect(text).toBe('Then I will write it.');
  expect(c.send('answered', {
    key, entryId: 21, replyId: 22, then: null, closing: true, aloud: true,
  }).pop()).toMatchObject({ type: 'over', entryId: 21, replyId: 22, closing: true });
});

test('nothing to close, or it is left out: the conversation is over', () => {
  [{}, { closing: true, code: 'monthly_spend_limit_reached' }].forEach((more) => {
    const c = call();
    untilHeard(c);
    c.send('stop');
    expect(c.send('answered', {
      key: 'm2', entryId: null, replyId: null, then: null, ...more,
    })).toMatchObject([{ type: 'over', reason: 'stopped' }]);
  });
});

test('no answer to that Stop, or a refusal: nobody waits for it', () => {
  const c = call();
  untilHeard(c);
  c.send('stop');
  c.send('trouble', { key: 'm2' });
  expect(c.wait(2100)).toMatchObject([{ type: 'finish', reason: 'stopped' }]);
  const d = call();
  untilHeard(d);
  d.send('stop');
  expect(d.send('refused', { key: 'm2', message: 'x', ends: true }))
    .toMatchObject([{ type: 'finish', reason: 'stopped' }]);
});

test('the same, but Loore has promised a change: the recording has to ask for it', () => {
  const c = call();
  untilHeard(c);
  c.say(2, 'Put the letter on my list.');
  c.wait(1000);
  c.send('answered', { key: 'm2', entryId: 21, replyId: 22 });
  c.send('text', { replyId: 22, text: 'I will prepare it at Stop.', atStop: true });
  c.send('part', {
    replyId: 22, index: 0, url: '/p0', seconds: 2, text: 'I will prepare it at Stop.',
  });
  c.send('sounding', { replyId: 22 });
  c.send('done', { replyId: 22, atStop: true });
  c.wait(2000);
  c.send('heard', { replyId: 22, index: 0 });
  c.wait(1000);
  expect(c.send('stop')).toMatchObject([{ type: 'turn', text: '', promised: true }]);
  c.send('trouble', { key: 'm3' });
  expect(c.wait(7000)).toEqual([]);
  expect(c.wait(1200)).toEqual([{
    type: 'over', reason: 'recording', why: 'finalize', parentId: 22,
  }]);
});

// The two ways in which Stop is the recording's. Only the first one is closed
// by Loore: in the second the page has said that Loore answers after Stop, and
// the finalize carries gave_way.
test('words are missing at Stop: the recording supplies them, live ran until then', () => {
  const c = call();
  untilHeard(c);
  c.send('sound', { since: 100 });
  c.wait(1500);
  c.send('stop');
  expect(c.wait(2100).pop()).toEqual({
    type: 'over', reason: 'recording', why: 'finalize', parentId: 12,
  });
});

test('live gave way before Stop: also when Loore had answered', () => {
  const c = call();
  untilHeard(c);
  expect(c.send('plain', { why: 'hidden', atOnce: true })).toEqual([{
    type: 'over', reason: 'recording', why: 'hidden', parentId: 12, gaveWay: true,
  }]);
});
