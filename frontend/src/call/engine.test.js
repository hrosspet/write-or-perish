import { RULES, SILENT_REPLY_TEXT, createEngine } from './engine';

// A call without a browser: a clock the test moves, a person who speaks in
// segments, and a server and player the test plays the part of.
function call({ parentId = null } = {}) {
  let time = 1000000;
  let position = null;
  const all = [];
  const said = new Map(); // the words the transcription has for each segment
  const again = new Map(); // the segments whose sound was sent again with it
  const engine = createEngine({
    clock: () => time, position: () => position, keyPrefix: 'k', parentId,
  });
  const api = {
    all,
    engine,
    send(type, data = {}) {
      const commands = engine.handle({ type, ...data });
      all.push(...commands);
      commands.forEach((c) => { if (c.type === 'again') again.set(c.segment, c.segments); });
      return commands;
    },
    // The transcription's words of a segment. *text* is what the person
    // says in it; the sound that was sent again before it is heard with it.
    words(segment, text, data = {}) {
      const before = (again.get(segment) || []).map((n) => said.get(n) || '');
      const whole = [...before, text].filter(Boolean).join(' ');
      said.set(segment, text);
      return api.send('words', { segment, text: whole, ...data });
    },
    // Time passes, ten ticks a second.
    wait(ms) {
      const from = all.length;
      const until = time + ms;
      while (time < until) {
        time = Math.min(until, time + 50);
        api.send('tick');
      }
      return all.slice(from);
    },
    pass(ms) { time += ms; },
    at(part, share = 0) { position = { part, share }; },
    nowhere() { position = null; },
    segment: 1,
    // The person says something: sound, its words while they speak, and
    // the last words after the commit, as the transcription sends them.
    say(text, { ms = 1200, final = true, pause = 0 } = {}) {
      const from = all.length;
      const number = api.segment;
      api.send('sound', { since: 80 });
      api.wait(ms / 2);
      const words = text.split(' ');
      if (words.length > 1) {
        api.words(number, words.slice(0, -1).join(' '));
      }
      api.wait(ms / 2);
      api.send('silence', { since: 0 });
      let committed = false;
      for (let i = 0; i < 20 && !committed; i += 1) {
        committed = api.wait(50).some((c) => c.type === 'commit' && c.segment === number);
      }
      expect(committed).toBe(true);
      api.segment = number + 1;
      if (final) {
        api.wait(100);
        api.words(number, text, { final: true });
      }
      if (pause) api.wait(pause);
      return all.slice(from);
    },
    // A sound without a word: a cough, a door.
    noise(ms = 300) {
      const from = all.length;
      const number = api.segment;
      api.send('sound', { since: 80 });
      api.wait(ms);
      api.send('silence', { since: 0 });
      let committed = false;
      for (let i = 0; i < 20 && !committed; i += 1) {
        committed = api.wait(50).some((c) => c.type === 'commit' && c.segment === number);
      }
      api.segment = number + 1;
      api.wait(100);
      api.words(number, '', { final: true });
      return all.slice(from);
    },
    turns: () => all.filter((c) => c.type === 'turn'),
    count: (type) => all.filter((c) => c.type === type).length,
    last: (type) => [...all].reverse().find((c) => c.type === type),
    // The server takes the last turn.
    answer(entryId, replyId) {
      return api.send('answered', { key: api.last('turn').key, entryId, replyId });
    },
    // Loore answers: its first part comes and is heard.
    speak(replyId, text, { parts = [text], done = false } = {}) {
      api.send('text', { replyId, text });
      parts.forEach((part, index) => {
        api.send('part', { replyId, index, url: `/p${index}`, seconds: 3, text: part });
      });
      if (done) api.send('done', { replyId });
      api.at(0, 0);
      return api.send('sounding', { replyId });
    },
    state: () => engine.view().state,
    view: () => engine.view(),
    now: () => time,
  };
  return api;
}

const REPLY = 'A free evening, and the kitchen got it instead of your brother. '
  + 'Kitchens are good for that. A letter never tells you when it is done.';

// One exchange up to Loore's voice.
function untilSpeaking(options) {
  const c = call(options);
  c.say('I cleaned the kitchen instead of writing');
  c.wait(1000);
  c.answer(11, 12);
  c.speak(12, REPLY);
  expect(c.state()).toBe('speaking');
  c.wait(1500);
  c.at(0, 0.3);
  return c;
}

describe('a pause is a question', () => {
  test('the last word came and the sentence is closed: that it was the last is not waited for', () => {
    const c = call();
    c.say('I had a free evening', { final: false });
    c.wait(250);
    c.words(1, 'I had a free evening.');
    c.wait(50);
    expect(c.turns()).toHaveLength(0);
    c.wait(50);
    expect(c.turns()).toMatchObject([{ text: 'I had a free evening.', missing: false }]);
    c.answer(11, 12);
    c.words(1, 'I had a free evening.', { final: true });
    c.wait(500);
    expect(c.state()).toBe('thinking');
    expect(c.count('stop')).toBe(0);
  });

  test('a last word without a full stop is waited for a little longer; more words after all '
    + 'drop the reply', () => {
    const c = call();
    c.say('I had a free evening', { final: false });
    c.wait(250);
    c.words(1, 'I had a free evening and');
    c.wait(450);
    expect(c.turns()).toHaveLength(0);
    c.wait(50);
    expect(c.turns()).toHaveLength(1);
    c.answer(11, 12);
    c.words(1, 'I had a free evening and slept.', { final: true });
    expect(c.last('stop')).toMatchObject({ replyId: 12, heard: 0 });
    c.wait(100);
    expect(c.turns()[1]).toMatchObject({
      text: 'I had a free evening and slept.', replaces: 11,
    });
  });

  test.each([['I had a free evening.', 350], ['I had a free evening', 600]])(
    'after "%s" a pause of %i ms is enough', (text, pause) => {
      const c = call();
      c.send('sound');
      c.wait(1000);
      c.send('silence');
      const quietBefore = c.now();
      c.wait(RULES.COMMIT_MS);
      c.send('words', { segment: 1, text, final: true });
      while (!c.turns().length) c.wait(10);
      expect(c.now() - quietBefore).toBe(pause);
    },
  );

  test('after 0.6 s what was said is sent, not earlier', () => {
    const c = call({ parentId: 5 });
    expect(c.say('I had a free evening')).not.toContainEqual(expect.objectContaining({ type: 'turn' }));
    const quietBefore = c.now();
    c.wait(200);
    expect(c.turns()).toHaveLength(1);
    expect(c.now() - quietBefore).toBeLessThanOrEqual(200);
    expect(c.turns()[0]).toMatchObject({
      text: 'I had a free evening', parentId: 5, replaces: null, silent: false,
      segments: [1], missing: false,
    });
    expect(c.state()).toBe('listening');
  });

  test('an unfinished sentence: "Listening" while the reply is made, until the model answers', () => {
    const c = call();
    c.say('He stopped coming in the spring, and');
    const states = new Set();
    const look = (ms) => { for (let t = 0; t < ms; t += 100) { c.wait(100); states.add(c.state()); } };
    look(1000);
    expect(c.turns()).toHaveLength(1);
    c.answer(11, 12);
    look(1500);
    c.send('listening', { replyId: 12 });
    look(2000);
    expect([...states]).toEqual(['listening']);
    // After eight seconds without a word the turn is over: it answers now.
    c.wait(4000);
    expect(c.last('turn')).toMatchObject({ silent: true });
    expect(c.state()).toBe('thinking');
  });

  test('the model answers the unfinished sentence: from its first words on the turn is over', () => {
    const c = call();
    c.say('He stopped coming in the spring, and');
    c.wait(1500);
    c.answer(11, 12);
    c.wait(500);
    expect(c.state()).toBe('listening');
    c.send('text', { replyId: 12, text: 'Then' });
    expect(c.state()).toBe('thinking');
  });

  test('the first sound of the person brings back "Listening", and so it stays while they speak', () => {
    const c = call();
    c.say('He stopped coming in the spring.');
    c.wait(500);
    expect(c.state()).toBe('listening'); // as long as between two sentences
    c.wait(500);
    expect(c.state()).toBe('thinking');
    c.answer(11, 12);
    c.send('text', { replyId: 12, text: 'Then' });
    expect(c.state()).toBe('thinking');
    c.send('sound', { since: 100 });
    expect(c.state()).toBe('listening');
    c.wait(900);
    expect(c.state()).toBe('listening');
    c.words(2, 'And I');
    c.wait(500);
    expect(c.state()).toBe('listening');
    expect(c.count('stop')).toBe(1);
  });

  test('a door that bangs while Loore thinks: "Thinking" again when no word came', () => {
    const c = call();
    c.say('He stopped coming in the spring.');
    c.wait(1000);
    c.answer(11, 12);
    c.noise();
    c.wait(RULES.TURN_OVER_MS);
    expect(c.state()).toBe('thinking');
    expect(c.turns()).toHaveLength(1);
  });

  test('a shorter pause inside a sentence sends nothing', () => {
    const c = call();
    c.send('sound');
    c.wait(800);
    c.send('silence', { since: 200 });
    c.wait(50);
    c.send('sound');
    c.wait(600);
    expect(c.turns()).toHaveLength(0);
    expect(c.count('commit')).toBe(0);
  });

  test('it waits for the last words, and sends what it has when they do not come', () => {
    const c = call();
    c.say('I had a free evening yesterday', { final: false });
    c.wait(1500);
    expect(c.turns()).toHaveLength(0);
    c.wait(1200);
    expect(c.turns()).toHaveLength(1);
    expect(c.turns()[0].text).toBe('I had a free evening');
    // They come after all, and the voice has not begun: sent again, whole.
    c.answer(11, 12);
    c.words(1, 'I had a free evening yesterday', { final: true });
    c.wait(100);
    expect(c.turns()[1]).toMatchObject({ text: 'I had a free evening yesterday', replaces: 11 });
  });

  test('going on before the voice begins drops the reply; the entry is sent again whole', () => {
    const c = call();
    c.say('I had a free evening');
    c.wait(300);
    c.answer(11, 12);
    expect(c.last('follow')).toMatchObject({ replyId: 12 });
    const said = c.say('and I meant to write to my brother');
    expect(said).toContainEqual({ type: 'stop', replyId: 12, heard: 0 });
    expect(said).toContainEqual({ type: 'unfollow', replyId: 12 });
    c.wait(300);
    expect(c.turns()).toHaveLength(2);
    expect(c.turns()[1]).toMatchObject({
      text: 'I had a free evening and I meant to write to my brother',
      replaces: 11, parentId: null, segments: [1, 2],
    });
    expect(c.turns()[1].key).not.toBe(c.turns()[0].key);
  });

  test('going on while the turn is on its way: the next one waits for its answer', () => {
    const c = call();
    c.say('I had a free evening');
    c.wait(300);
    c.say('and I meant to write to my brother');
    c.wait(1000);
    expect(c.turns()).toHaveLength(1);
    const answered = c.answer(11, 12);
    expect(answered).toContainEqual({ type: 'stop', replyId: 12, heard: 0 });
    expect(answered.some((x) => x.type === 'follow')).toBe(false);
    expect(c.turns()).toHaveLength(2);
    expect(c.turns()[1]).toMatchObject({ replaces: 11 });
  });

  test('a part of a dropped reply is never heard', () => {
    const c = call();
    c.say('I had a free evening');
    c.wait(300);
    c.answer(11, 12);
    c.say('and I meant to write', { ms: 600 });
    const from = c.all.length;
    c.send('text', { replyId: 12, text: 'What kept you?' });
    c.send('part', { replyId: 12, index: 0, url: '/p0', seconds: 1, text: 'What kept you?' });
    c.send('done', { replyId: 12 });
    c.send('listening', { replyId: 12 });
    c.send('failed', { replyId: 12, error: 'x' });
    c.wait(300);
    c.answer(11, 14);
    c.send('part', { replyId: 12, index: 1, url: '/p1', seconds: 1, text: 'Late.' });
    c.wait(500);
    expect(c.all.slice(from).filter((x) => ['load', 'begin'].includes(x.type))).toEqual([]);
    expect(c.view().note).toBeNull();
    // The new one is.
    c.speak(14, 'You meant to write.');
    expect(c.all.slice(from).filter((x) => ['load', 'begin'].includes(x.type)))
      .toEqual([{ type: 'load', replyId: 14, index: 0, url: '/p0', seconds: 3 }, { type: 'begin', replyId: 14 }]);
  });

  test('a part that comes while the person makes a sound waits; with words it is dropped unheard', () => {
    const c = call();
    c.say('I had a free evening');
    c.wait(300);
    c.answer(11, 12);
    c.send('sound', { since: 80 });
    c.wait(200);
    c.send('text', { replyId: 12, text: 'What kept you?' });
    c.send('part', { replyId: 12, index: 0, url: '/p0', seconds: 1, text: 'What kept you?' });
    c.wait(400);
    expect(c.count('load')).toBe(1);
    expect(c.count('begin')).toBe(0);
    c.words(2, 'and I');
    expect(c.last('stop')).toMatchObject({ replyId: 12, heard: 0 });
    expect(c.count('silence')).toBe(1);
    expect(c.count('begin')).toBe(0);
  });

  test('a cough while Loore thinks only delays its voice', () => {
    const c = call();
    c.say('I had a free evening');
    c.wait(300);
    c.answer(11, 12);
    c.send('sound', { since: 80 });
    c.send('text', { replyId: 12, text: 'What kept you?' });
    c.send('part', { replyId: 12, index: 0, url: '/p0', seconds: 1, text: 'What kept you?' });
    c.wait(300);
    c.send('silence', { since: 0 });
    c.wait(500);
    expect(c.count('begin')).toBe(0);
    c.words(2, '', { final: true });
    expect(c.count('begin')).toBe(1);
    expect(c.count('stop')).toBe(0);
    expect(c.turns()).toHaveLength(1);
  });

  test('"um" keeps the voice back a little longer, and is sent with what follows', () => {
    const c = call();
    c.say('I had a free evening');
    c.wait(300);
    c.answer(11, 12);
    c.say('Um', { ms: 300 });
    c.send('text', { replyId: 12, text: 'What kept you?' });
    c.send('part', { replyId: 12, index: 0, url: '/p0', seconds: 1, text: 'What kept you?' });
    c.wait(800);
    expect(c.count('begin')).toBe(0);
    c.say('and I meant to write');
    c.wait(300);
    expect(c.turns()[1].text).toBe('I had a free evening Um and I meant to write');
  });

  test('"um" alone is not sent', () => {
    const c = call();
    c.say('Hmm.', { ms: 300 });
    c.wait(20000);
    expect(c.turns()).toHaveLength(0);
  });

  test('sound that is no speech (a fan) does not keep the pause from being noticed', () => {
    const c = call();
    c.send('sound');
    c.wait(500);
    c.words(1, 'I had a free evening');
    // The fan goes on: no silence ever comes.
    c.wait(2000);
    expect(c.turns()).toHaveLength(0);
    c.wait(1500);
    expect(c.last('commit')).toMatchObject({ segment: 1 });
    c.words(1, 'I had a free evening', { final: true });
    c.wait(100);
    expect(c.turns()).toHaveLength(1);
    // ...and Loore's voice begins in spite of it.
    c.answer(11, 12);
    c.speak(12, REPLY);
    expect(c.count('begin')).toBe(1);
  });
});

describe('a sentence with a breath in it', () => {
  const again = (c) => c.all.filter((x) => x.type === 'again')
    .map(({ segment, segments, seconds }) => [segment, segments, seconds]);
  // The person goes on; *whole* is understood of the sound sent again and
  // of the new one.
  const goOn = (c, whole, { ms = 1200, final = true } = {}) => {
    const number = c.segment;
    c.send('sound', { since: 80 });
    c.wait(ms);
    c.send('silence');
    while (!c.all.some((x) => x.type === 'commit' && x.segment === number)) c.wait(50);
    c.segment = number + 1;
    c.send('words', { segment: number, text: whole, final });
  };

  test('its sound is sent again when the person goes on, and is understood as a whole', () => {
    const c = call();
    c.say('The water was so low.');
    c.wait(200);
    expect(c.turns()[0].text).toBe('The water was so low.');
    c.answer(11, 12);
    c.send('sound', { since: 80 });
    expect(again(c)).toEqual([[2, [1], null]]);
    c.wait(600);
    // What is shown stays until there is more of it.
    c.send('words', { segment: 2, text: 'The water' });
    expect(c.view().words).toBe('The water was so low.');
    c.send('words', { segment: 2, text: 'The water was so low that I could' });
    expect(c.view().words).toBe('The water was so low that I could');
    expect(c.last('stop')).toMatchObject({ replyId: 12, heard: 0 });
    c.send('silence');
    c.wait(400);
    c.send('words', {
      segment: 2, text: 'The water was so low that I could hear the stones.', final: true,
    });
    c.wait(200);
    expect(c.turns()[1]).toMatchObject({
      text: 'The water was so low that I could hear the stones.', replaces: 11, segments: [1, 2],
    });
  });

  test('a sentence that still ends there when both were heard is not sent a third time', () => {
    const c = call();
    c.say('I was at the river.');
    goOn(c, 'I was at the river. The water was so low.');
    goOn(c, 'The water was so low that I could hear it.');
    expect(again(c)).toEqual([[2, [1], null], [3, [2], null]]);
    expect(c.view().words).toBe('I was at the river. The water was so low that I could hear it.');
  });

  test('one that did not end there is sent from its beginning', () => {
    const c = call();
    c.say('The water');
    goOn(c, 'The water was so low.', { ms: 600 });
    goOn(c, 'The water was so low that I could hear it.', { ms: 600 });
    expect(again(c)).toEqual([[2, [1], null], [3, [1, 2], null]]);
    expect(c.view().words).toBe('The water was so low that I could hear it.');
  });

  test('only the end of a long one, also when a word alone came after it', () => {
    const c = call();
    const words = 'one two three four five six seven eight nine ten eleven twelve'.split(' ');
    c.send('sound');
    words.forEach((_, i) => {
      c.wait(600);
      c.send('words', { segment: 1, text: words.slice(0, i + 1).join(' ') });
    });
    c.send('silence');
    c.wait(400);
    c.send('words', { segment: 1, text: words.join(' '), final: true });
    c.segment = 2;
    goOn(c, 'eight nine ten eleven twelve thirteen', { ms: 400 });
    goOn(c, 'nine ten eleven twelve thirteen fourteen', { ms: 400 });
    expect(again(c)).toEqual([[2, [1], 4], [3, [1, 2], 4]]);
    expect(c.view().words).toBe('one two three four five six seven eight nine ten eleven '
      + 'twelve thirteen fourteen');
  });

  test.each([
    ['nothing', '', 'I was at the river'],
    ['only what is new', 'and swam.', 'I was at the river and swam.'],
    ['less than before', 'I was at the', 'I was at the river'],
  ])('%s comes of it: the words from before stay', (_, whole, text) => {
    const c = call();
    c.say('I was at the river');
    goOn(c, whole);
    expect(c.view().words).toBe(text);
  });

  test('its words come when Loore has begun to speak: only the new ones are the next entry\'s', () => {
    const c = call();
    c.say('The water was so low.');
    c.wait(200);
    c.answer(11, 12);
    c.send('sound');
    c.wait(400);
    c.send('silence');
    c.wait(2000); // no word: Loore begins
    c.speak(12, REPLY);
    expect(c.state()).toBe('speaking');
    c.wait(3000);
    c.send('words', { segment: 2, text: 'The water was so low. Wait a moment.', final: true });
    expect(c.view().words).toBe('Wait a moment.');
    c.wait(500);
    expect(c.last('turn')).toMatchObject({ text: 'Wait a moment.', parentId: 12, replaces: null });
  });

  test('the words of the first come from its recording meanwhile: only the new ones are added', () => {
    const c = call();
    c.say('The water was so low.');
    c.answer(11, 12);
    c.send('sound');
    c.wait(300);
    c.send('offline');
    c.wait(1200);
    c.send('silence');
    c.wait(RULES.OFFLINE_MS + 500); // no word of the second: its recording is used
    expect(c.last('turn')).toMatchObject({ missing: true, segments: [1, 2] });
    c.send('online');
    c.send('sound'); // nothing is sent again: these words are still to come
    c.wait(400);
    expect(c.last('again')).toMatchObject({ segment: 2 });
    c.send('answered', { key: c.last('turn').key, entryId: 11, replyId: 14, text: 'The water was low today' });
    c.send('words', { segment: 3, text: 'and I swam' });
    expect(c.view().words).toBe('The water was low today and I swam');
  });

  // The connection has stopped and nothing says so, while the person speaks on.
  test.each([
    ['nothing', null, 'The water was so low today.'],
    ['its beginning', 'The water was', 'The water was so low today.'],
    ['something else', 'Then I', 'The water was so low today.'],
  ])('its words come from its recording, %s was known: they are not said again', (_, known, text) => {
    const c = call();
    c.send('sound');
    c.wait(1500);
    if (known) c.send('words', { segment: 1, text: known });
    c.send('silence');
    c.wait(400);
    c.send('sound'); // the first one's sound is sent again
    expect(again(c)).toEqual([[2, [1], null]]);
    c.wait(RULES.NOISE_MS + 100); // no word: taken for a noise
    expect(c.last('turn')).toMatchObject({ missing: true, segments: [1] });
    c.send('answered', { key: c.last('turn').key, entryId: 11, replyId: 12, text });
    c.send('silence');
    c.wait(2000);
    c.speak(12, REPLY, { done: true });
    c.at(0, 1);
    c.send('heard', { replyId: 12, index: 0 });
    c.send('words', { segment: 2, text: 'The water was so low today.' });
    c.wait(1000);
    expect(c.turns()).toHaveLength(1);
    c.send('words', { segment: 2, text: 'The water was so low today. I could hear the stones.', final: true });
    c.wait(1000);
    expect(c.turns()[1]).toMatchObject({
      text: 'I could hear the stones.', parentId: 12, replaces: null,
    });
  });

  test('after [listening] too', () => {
    const c = call();
    c.say('What I would like to do is');
    c.wait(300);
    c.answer(11, 12);
    c.send('listening', { replyId: 12 });
    c.wait(3000);
    c.send('sound');
    expect(again(c)).toEqual([[2, [1], null]]);
  });

  test('not after Loore\'s answer, not over its voice, not without a connection', () => {
    const c = untilSpeaking();
    c.send('sound');
    c.wait(400);
    c.words(2, 'No wait', {});
    c.send('silence');
    c.wait(400);
    c.words(2, 'No wait', { final: true });
    expect(again(c)).toEqual([]);
    c.segment = 3;
    c.send('offline');
    c.send('sound');
    expect(again(c)).toEqual([]);
  });

  test('sounds without a word: after three nothing is sent again, until there is a word', () => {
    const c = call();
    c.say('I was at the river');
    for (let i = 0; i < 5; i += 1) c.noise();
    expect(again(c)).toHaveLength(3);
    c.say('and swam');
    c.send('sound');
    expect(again(c)).toHaveLength(4);
  });
});

describe('the model decides whether they are finished', () => {
  function listening() {
    const c = call();
    c.say('I had a free evening and');
    c.wait(300);
    c.answer(11, 12);
    c.wait(1200);
    c.send('listening', { replyId: 12 });
    return c;
  }

  test('[listening]: nothing is said, the entry stays open', () => {
    const c = listening();
    expect(c.state()).toBe('listening');
    expect(c.count('begin')).toBe(0);
    expect(c.view().words).toBe('I had a free evening and');
    c.wait(500);
    c.say('I cleaned the kitchen');
    c.wait(300);
    expect(c.turns()).toHaveLength(2);
    expect(c.turns()[1]).toMatchObject({
      text: 'I had a free evening and I cleaned the kitchen', replaces: 11, silent: false,
    });
  });

  test('after 8 s of silence it is sent once more, and only once', () => {
    const c = listening();
    c.wait(5000);
    expect(c.turns()).toHaveLength(1);
    c.wait(1800);
    expect(c.turns()).toHaveLength(2);
    expect(c.turns()[1]).toMatchObject({
      text: 'I had a free evening and', replaces: 11, silent: true,
    });
    c.answer(11, 14);
    c.send('listening', { replyId: 14 });
    c.wait(30000);
    expect(c.turns()).toHaveLength(2);
    // New words open it again.
    c.say('I cleaned the kitchen');
    c.wait(300);
    expect(c.turns()[2]).toMatchObject({ silent: false, replaces: 11 });
    c.answer(11, 16);
    c.send('listening', { replyId: 16 });
    c.wait(9000);
    expect(c.turns()[3]).toMatchObject({ silent: true });
  });

  test('muted, the eight seconds do not run', () => {
    const c = listening();
    c.send('mute');
    c.wait(20000);
    expect(c.turns()).toHaveLength(1);
    c.send('unmute');
    c.wait(7000);
    expect(c.turns()).toHaveLength(1);
    c.wait(1200);
    expect(c.turns()).toHaveLength(2);
  });
});

describe('speaking over Loore', () => {
  test('quieter at a sound, stopped at a word; the words are a new entry under the reply', () => {
    const c = untilSpeaking();
    expect(c.send('sound', { since: 80 })).toEqual([{ type: 'quieter' }]);
    c.wait(400);
    expect(c.count('silence')).toBe(0);
    const at = c.words(2, 'Wait');
    expect(at.map((x) => x.type)).toEqual(['silence', 'unfollow', 'stop', 'recording', 'passed']);
    const { heard, ended } = c.last('stop');
    expect(ended).toBeUndefined(); // the person's voice did it
    expect(REPLY.slice(0, heard)).toMatch(/^A free evening/);
    expect(heard).toBeLessThan(REPLY.length * 0.35);
    expect(c.last('recording')).toEqual({ type: 'recording', entryId: 11, segments: [1] });
    c.wait(600);
    c.send('silence');
    c.wait(600);
    c.words(2, 'Wait, that is not it.', { final: true });
    c.wait(100);
    expect(c.turns()[1]).toMatchObject({
      text: 'Wait, that is not it.', parentId: 12, replaces: null,
    });
  });

  test('parts of the interrupted reply that come later are not heard', () => {
    const c = untilSpeaking();
    c.say('Wait, that is not it');
    const from = c.all.length;
    c.send('part', { replyId: 12, index: 1, url: '/p1', seconds: 3, text: 'More.' });
    c.send('heard', { replyId: 12, index: 0 });
    c.send('done', { replyId: 12 });
    expect(c.all.slice(from).filter((x) => x.type !== 'turn')).toEqual([]);
    c.wait(300);
    expect(c.last('turn')).toMatchObject({ text: 'Wait, that is not it', parentId: 12 });
  });

  test('sounds without a word again and again: Loore hears itself, and becomes less sensitive', () => {
    const c = untilSpeaking();
    c.noise();
    expect(c.count('lessSensitive')).toBe(0);
    c.wait(500);
    c.noise();
    expect(c.count('lessSensitive')).toBe(1);
    expect(c.state()).toBe('speaking');
  });

  test('a cough does not stop it: loud again', () => {
    const c = untilSpeaking();
    const noise = c.noise();
    expect(noise.filter((x) => ['quieter', 'louder', 'silence', 'stop'].includes(x.type)).map((x) => x.type))
      .toEqual(['quieter', 'louder']);
    expect(c.state()).toBe('speaking');
    c.wait(10000);
    expect(c.turns()).toHaveLength(1);
  });

  test.each(['Mhm.', 'Yeah.', 'right', 'ok', 'Okay, okay.', 'Yeah, right.', 'Uh-huh.', 'I see.'])(
    '%s on its own does not stop it', (text) => {
      const c = untilSpeaking();
      const said = c.say(text, { ms: 400 });
      expect(said[0].type).toBe('quieter');
      expect(said.map((x) => x.type).sort()).toEqual(['commit', 'louder', 'quieter']);
      c.wait(5000);
      expect(c.turns()).toHaveLength(1);
      expect(c.state()).toBe('speaking');
    },
  );

  test('"yeah, but" stops it, with both words in the entry', () => {
    const c = untilSpeaking();
    c.send('sound', { since: 80 });
    c.wait(300);
    c.words(2, 'Yeah');
    expect(c.count('silence')).toBe(0);
    c.words(2, 'Yeah, but');
    expect(c.count('silence')).toBe(1);
    expect(c.view().words).toBe('Yeah, but');
  });

  test('"yeah" and, a moment later, the rest: one entry', () => {
    const c = untilSpeaking();
    c.say('Yeah.', { ms: 400 });
    c.say('But I did want to write.');
    c.wait(300);
    expect(c.turns()[1].text).toBe('Yeah. But I did want to write.');
  });

  // Voice for so long, and what became of it.
  const over = (c, ms, text) => {
    const number = c.segment;
    c.send('sound');
    c.wait(ms);
    c.send('silence');
    c.wait(RULES.COMMIT_MS + 50);
    c.segment = number + 1;
    c.words(number, text, { final: true });
  };

  test('"yes" over its last words is an answer', () => {
    const c = untilSpeaking();
    c.send('done', { replyId: 12 });
    c.at(0, 0.7);
    c.say('Yes.', { ms: 400 });
    c.wait(300);
    c.send('heard', { replyId: 12, index: 0 });
    c.wait(300);
    expect(c.turns()[1]).toMatchObject({ text: 'Yes.', parentId: 12 });
  });

  test('also when Loore waited for the word and then said the rest again', () => {
    const c = untilSpeaking();
    c.wait(1000);
    c.send('done', { replyId: 12 });
    c.at(0, 0.6);
    c.segment = 2;
    over(c, 900, 'Yes, sure.');
    expect(c.count('hold')).toBe(1);
    expect(c.count('louder')).toBe(1);
    c.at(0, 0.3);
    c.wait(2100);
    c.send('heard', { replyId: 12, index: 0 });
    c.wait(300);
    expect(c.turns()[1]).toMatchObject({ text: 'Yes, sure.', parentId: 12 });
  });

  test('what was left counts over all parts, not only the one that is heard', () => {
    const c = call();
    c.say('I cleaned the kitchen instead of writing');
    c.wait(1000);
    c.answer(11, 12);
    c.speak(12, REPLY, { parts: [REPLY.slice(0, 63), REPLY.slice(63)], done: true });
    c.wait(1500);
    c.at(0, 0.9);
    c.say('Yes.', { ms: 400 });
    c.send('heard', { replyId: 12, index: 0 });
    c.send('heard', { replyId: 12, index: 1 });
    c.wait(1000);
    expect(c.turns()).toHaveLength(1);
  });

  test('"yes" said well before the end is not', () => {
    const c = untilSpeaking();
    c.send('done', { replyId: 12 });
    c.say('Yes.', { ms: 400 });
    c.wait(4000);
    c.send('heard', { replyId: 12, index: 0 });
    c.wait(3000);
    expect(c.turns()).toHaveLength(1);
    expect(c.state()).toBe('listening');
  });

  test('its own voice from the loudspeaker does not stop it, and the microphone is told', () => {
    const c = untilSpeaking();
    c.send('sound', { since: 80 });
    c.wait(400);
    c.words(2, 'the kitchen got it');
    expect(c.count('silence')).toBe(0);
    c.send('silence');
    c.wait(300);
    c.words(2, 'the kitchen got it instead', { final: true });
    expect(c.count('silence')).toBe(0);
    expect(c.count('lessSensitive')).toBe(1);
    c.wait(100);
    expect(c.last('louder')).toBeTruthy();
  });

  test('its own voice that did not make it quieter: there is nothing to tell the microphone', () => {
    const c = untilSpeaking();
    c.send('sound', { since: 80, sure: false });
    c.wait(400);
    c.send('silence');
    c.wait(300);
    c.words(2, 'the kitchen got it instead', { final: true });
    expect(['quieter', 'silence', 'lessSensitive'].map(c.count)).toEqual([0, 0, 0]);
  });

  test('the person after its own voice: only their words are sent', () => {
    const c = untilSpeaking();
    c.send('sound', { since: 80 });
    c.wait(300);
    c.words(2, 'the kitchen got it');
    c.words(2, 'the kitchen got it no wait listen');
    expect(c.count('silence')).toBe(1);
    expect(c.view().words).toBe('no wait listen');
  });

  test('both start at the same moment: the person goes on, Loore has not interrupted', () => {
    const c = call();
    c.say('I cleaned the kitchen');
    c.wait(1000);
    c.answer(11, 12);
    c.speak(12, REPLY);
    c.wait(200);
    c.say('and then I slept');
    expect(c.last('stop')).toEqual({ type: 'stop', replyId: 12, heard: 0 });
    c.wait(300);
    expect(c.turns()[1]).toMatchObject({
      text: 'I cleaned the kitchen and then I slept', replaces: 11,
    });
  });

  test('0.7 s of voice hold it, and what is said decides: "mhm, sure" lets it go on', () => {
    const c = untilSpeaking();
    c.wait(1000);
    c.send('sound');
    c.wait(600);
    expect(c.count('hold')).toBe(0);
    c.wait(100);
    expect(c.count('hold')).toBe(1);
    c.wait(400);
    c.words(2, 'M');
    c.wait(500);
    expect(c.count('louder')).toBe(0);
    c.send('silence');
    c.wait(RULES.COMMIT_MS + 50);
    c.words(2, 'M H M, sure.', { final: true });
    c.wait(50);
    expect(c.count('louder')).toBe(1);
    expect(c.count('stop')).toBe(0);
    expect(c.count('hold')).toBe(1);
    expect(c.state()).toBe('speaking');
  });

  test('held, a word that is no agreement stops it, a long cough does not', () => {
    const c = untilSpeaking();
    c.wait(1000);
    c.send('sound');
    c.wait(1000);
    c.words(2, 'No');
    expect(c.count('stop')).toBe(1);
    const d = untilSpeaking();
    d.wait(1000);
    d.segment = 2;
    over(d, 900, '');
    d.wait(50);
    expect(d.count('hold')).toBe(1);
    expect(d.count('stop')).toBe(0);
    expect(d.count('louder')).toBe(1);
  });

  test('while it is held only a word ends the answer', () => {
    const c = untilSpeaking();
    c.wait(1000);
    c.send('sound');
    c.wait(2500);
    expect(c.count('hold')).toBe(1);
    expect(c.count('stop')).toBe(0);
    expect(c.state()).toBe('speaking');
    c.words(2, 'No wait');
    expect(c.last('stop')).toMatchObject({ replyId: 12 });
    expect(c.last('stop').heard).toBeGreaterThan(0);
    expect(c.view().words).toBe('No wait');
    expect(c.count('stop')).toBe(1);
  });

  test('music over Loore: it waits for a word, and goes on when none comes', () => {
    const c = untilSpeaking();
    c.wait(1000);
    c.send('sound');
    c.wait(RULES.NOISE_MS);
    expect(c.count('louder')).toBe(0);
    c.wait(100);
    expect(c.count('louder')).toBe(1);
    c.wait(10000);
    expect(c.count('hold')).toBe(1);
    expect(c.count('stop')).toBe(0);
    expect(c.state()).toBe('speaking');
  });

  describe('a sound that may be a key or a whisper', () => {
    const notSure = (c, ms, text) => {
      c.wait(1000);
      c.send('sound', { since: 100, sure: false });
      c.wait(ms);
      c.send('silence', { since: 200 });
      c.wait(RULES.COMMIT_MS);
      c.words(2, text, { final: true });
      c.wait(1000);
    };
    test('changes nothing while there is no word, however long it goes on', () => {
      const c = untilSpeaking();
      notSure(c, 5000, '');
      expect(['quieter', 'hold', 'louder', 'stop', 'lessSensitive'].map(c.count))
        .toEqual([0, 0, 0, 0, 0]);
      expect(c.state()).toBe('speaking');
    });
    test('"Stop." stops it, an "Okay" that a knock is heard as does not', () => {
      const c = untilSpeaking();
      notSure(c, 300, 'Stop.');
      expect(c.last('stop')).toMatchObject({ replyId: 12 });
      expect(c.last('turn')).toMatchObject({ text: 'Stop.', parentId: 12 });
      const d = untilSpeaking();
      notSure(d, 300, 'Okay');
      expect(d.count('stop')).toBe(0);
      expect(d.state()).toBe('speaking');
    });
    test('when it becomes sure, it counts from there', () => {
      const c = untilSpeaking();
      c.wait(1000);
      c.send('sound', { since: 100, sure: false });
      c.wait(4000);
      expect(c.count('quieter')).toBe(0);
      c.send('sound', { since: 100, sure: true });
      expect(c.count('quieter')).toBe(1);
      c.wait(500);
      expect(c.count('hold')).toBe(0);
      c.wait(100);
      expect(c.count('hold')).toBe(1);
      c.words(2, 'No');
      expect(c.count('stop')).toBe(1);
    });
    test('typing after "mhm" does not keep Loore waiting', () => {
      const c = untilSpeaking();
      c.wait(1000);
      c.send('sound');
      c.wait(900);
      c.send('silence');
      c.wait(RULES.COMMIT_MS + 50);
      expect(c.count('hold')).toBe(1);
      c.send('sound', { since: 100, sure: false });
      c.wait(100);
      c.words(2, 'Mhm, sure.', { final: true });
      c.wait(50);
      expect(c.count('louder')).toBe(1);
      expect(c.count('stop')).toBe(0);
    });
    test('without a connection it does not stop Loore, a voice does', () => {
      const c = untilSpeaking();
      c.send('offline');
      c.send('sound', { since: 100, sure: false });
      c.wait(3000);
      expect(c.count('stop')).toBe(0);
      c.send('sound', { since: 100, sure: true });
      c.wait(RULES.UNHEARD_SPEECH_MS);
      expect(c.count('stop')).toBe(1);
    });
  });

  test('not when the sound is just fading: a cough counts as voice until it was quiet for 0.2 s', () => {
    const c = untilSpeaking();
    c.wait(1000);
    c.send('sound');
    c.wait(550);
    [50, 100, 150].forEach((dip) => { c.pass(50); c.send('tick', { dip }); });
    expect(c.count('hold')).toBe(0);
    c.send('silence', { since: 200 });
    c.wait(500);
    expect(c.count('stop')).toBe(0);
  });

  test('not while the words so far are its own, nor before the microphone proved not to hear it', () => {
    const c = untilSpeaking();
    c.send('sound'); // 1.5 s after it began to speak
    c.wait(1800);
    expect(c.count('hold')).toBe(0);
    expect(c.count('stop')).toBe(0);
    const d = untilSpeaking();
    d.wait(1000);
    d.send('sound');
    d.wait(400);
    d.words(2, 'the kitchen got it');
    d.wait(1300);
    expect(d.count('hold')).toBe(0);
    expect(d.count('stop')).toBe(0);
  });

  test('not any more after three times when it was no speech', () => {
    const c = untilSpeaking();
    c.wait(1000);
    c.segment = 2;
    [1, 2, 3, 3].forEach((count) => {
      over(c, 1700, '');
      c.wait(500);
      expect(c.count('hold')).toBe(count);
    });
    expect(c.count('stop')).toBe(0);
    expect(c.state()).toBe('speaking');
  });

  test('nor after it was its own voice once', () => {
    const c = untilSpeaking();
    c.wait(1000);
    c.segment = 2;
    over(c, 1700, 'the kitchen got it instead');
    expect(c.count('hold')).toBe(1);
    expect(c.view().words).toBe(null);
    c.wait(500);
    over(c, 1700, '');
    expect(c.count('hold')).toBe(1);
    expect(c.count('stop')).toBe(0);
  });

  test('"M H M" is written down as the word it was', () => {
    const c = untilSpeaking();
    c.say('M H M, sure, but I never asked him.');
    c.wait(500);
    expect(c.last('turn').text).toBe('Mhm, sure, but I never asked him.');
  });

  test('60 s after the last false alarm the microphone is as sensitive as before', () => {
    const c = untilSpeaking();
    c.send('sound');
    c.wait(400);
    c.words(2, 'the kitchen got it');
    c.send('silence');
    c.wait(400);
    c.words(2, 'the kitchen got it', { final: true });
    expect(c.count('lessSensitive')).toBe(1);
    c.wait(RULES.SENSITIVE_AGAIN_MS - 1000);
    expect(c.count('asSensitive')).toBe(0);
    c.wait(1100);
    c.wait(5000);
    expect(c.count('asSensitive')).toBe(1);
  });

  test('a noise that goes on: loud again after a while', () => {
    const c = untilSpeaking();
    c.send('sound');
    c.wait(2500);
    expect(c.count('louder')).toBe(0);
    c.wait(1000);
    expect(c.count('louder')).toBe(1);
    expect(c.count('stop')).toBe(0);
  });

  test('a gap between two parts is still Loore speaking', () => {
    const c = untilSpeaking();
    c.send('heard', { replyId: 12, index: 0 });
    expect(c.state()).toBe('speaking');
    c.send('part', { replyId: 12, index: 1, url: '/p1', seconds: 3, text: 'More.' });
    expect(c.last('load')).toMatchObject({ replyId: 12, index: 1 });
    c.send('done', { replyId: 12 });
    expect(c.state()).toBe('speaking');
    c.send('heard', { replyId: 12, index: 1 });
    expect(c.state()).toBe('listening');
  });
});

describe('three dropped replies in one entry', () => {
  test('after the third a pause of 2.5 s is needed; the next entry starts anew', () => {
    const c = call();
    c.say('One thing');
    c.wait(300);
    for (let i = 0; i < 3; i += 1) {
      c.answer(11, 20 + i);
      c.wait(300);
      c.say('and another');
      c.wait(300);
    }
    // Two were sent again after 0.6 s, the third drop waits.
    expect(c.turns()).toHaveLength(3);
    c.wait(1400);
    expect(c.turns()).toHaveLength(3);
    c.wait(500);
    expect(c.turns()).toHaveLength(4);
    c.answer(11, 30);
    c.speak(30, REPLY, { done: true });
    c.wait(4000);
    c.send('heard', { replyId: 30, index: 0 });
    c.say('Something new');
    c.wait(200);
    expect(c.turns()).toHaveLength(5);
    expect(c.last('turn')).toMatchObject({ text: 'Something new', parentId: 30, replaces: null });
  });
});

// Stop, and nothing is unanswered: one turn without words asks for Loore's
// closing turn, and with its answer the conversation is over.
const closes = (c, why = 'stopped') => {
  const { key, ...turn } = c.last('turn');
  expect(turn).toMatchObject({
    text: '', final: true, segments: [], replaces: null, after: null, missing: false,
  });
  expect([c.count('finish'), c.count('over')]).toEqual([0, 0]);
  expect(c.state()).toBe('ending');
  expect(c.send('answered', {
    key, entryId: null, replyId: 99, then: null, closing: true, aloud: true,
  })).toEqual([{
    type: 'over', reason: 'answered', replyId: 99, entryId: null, closing: true, aloud: true, why,
  }]);
  expect(c.state()).toBe('ended');
};
const spoken = (c) => c.turns().filter((turn) => turn.text);

describe('silence', () => {
  test('after 3 minutes without a word the call ends by itself', () => {
    const c = untilSpeaking();
    c.send('done', { replyId: 12 });
    c.send('heard', { replyId: 12, index: 0 });
    c.wait(179000);
    expect(c.count('finish')).toBe(0);
    c.wait(1100);
    closes(c, 'quiet');
    expect(c.view().over).toMatchObject({ closing: true, why: 'quiet' });
  });

  test('not one word was heard in them: that is Stop, and the recording is written down', () => {
    const c = call({ parentId: 5 });
    c.wait(179000);
    expect(c.count('over')).toBe(0);
    c.wait(1100);
    expect(c.count('finish')).toBe(0);
    expect(c.last('over')).toMatchObject({ reason: 'recording', why: 'finalize', parentId: 5 });
  });

  test('sounds without words do not keep it going, words and replies do', () => {
    const c = untilSpeaking();
    c.wait(200000); // a long reply
    expect(c.count('finish')).toBe(0);
    c.send('done', { replyId: 12 });
    c.send('heard', { replyId: 12, index: 0 });
    c.wait(170000);
    c.noise();
    for (let ms = 0; ms < 11000 && !c.last('turn').final; ms += 100) c.wait(100);
    closes(c, 'quiet');
  });
});

describe('Stop', () => {
  const REST = { text: 'I had a free evening', parentId: 5, replaces: null };

  test('in the middle of a sentence: the last words are waited for, then all of it is answered', () => {
    const c = call({ parentId: 5 });
    c.send('sound');
    c.wait(900);
    c.words(1, 'I had a free');
    expect(c.send('stop')).toEqual([{ type: 'commit', segment: 1 }]);
    c.wait(400);
    expect(c.state()).toBe('ending');
    expect(c.turns()).toHaveLength(0);
    c.words(1, 'I had a free evening', { final: true });
    expect(c.turns()).toMatchObject([{
      ...REST, final: true, promised: false, after: null, missing: false, segments: [1],
    }]);
    expect(c.answer(11, 12)).toEqual([
      { type: 'recording', entryId: 11, segments: [1] },
      { type: 'over', reason: 'answered', replyId: 12, entryId: 11 },
    ]);
    expect(c.view()).toMatchObject({ state: 'ended', over: { reason: 'answered', replyId: 12 } });
    expect(c.wait(1000)).toEqual([]);
  });

  test('the last words do not come: the recording is used, by the usual Stop', () => {
    const c = call();
    c.send('sound');
    c.wait(900);
    c.words(1, 'I had a free');
    c.send('stop');
    c.wait(RULES.ENDING_MS + 100);
    expect(c.turns()).toHaveLength(0);
    expect(c.last('over')).toMatchObject({ reason: 'recording', why: 'finalize' });
  });

  test('while Loore speaks: it is silent, the server learns what was heard, and closes', () => {
    const c = untilSpeaking();
    const commands = c.send('stop');
    expect(commands.map((x) => x.type)).toEqual([
      'silence', 'unfollow', 'stop', 'recording', 'passed', 'turn',
    ]);
    expect(c.last('stop').ended).toBe(true); // not a voice: the button
    expect(c.last('stop').heard).toBeGreaterThan(0);
    expect(c.last('passed')).toMatchObject({ entryId: 11, parentId: 12, clean: false });
    expect(c.last('turn')).toMatchObject({ parentId: 12 });
    closes(c);
    expect(c.view().node).toBe(12);
  });

  describe('as Loore begins to speak: the person was still waiting for it', () => {
    // *ms* after Loore's voice began.
    const untilStop = (ms, options) => {
      const c = call(options);
      c.say('I cleaned the kitchen instead of writing');
      c.wait(1000);
      c.answer(11, 12);
      c.speak(12, REPLY);
      c.wait(ms);
      c.at(0, ms / 9000);
      return c;
    };
    const heard = (c) => {
      c.send('done', { replyId: 12 });
      return c.send('heard', { replyId: 12, index: 0 });
    };

    test.each([[0], [500], [900]])('%s ms: the microphone goes off, the answer is said to its end, and no other is made', (ms) => {
      const c = untilStop(ms);
      expect(c.send('stop')).toEqual([{ type: 'deaf' }]);
      expect(c.view()).toMatchObject({ state: 'speaking', last: true });
      expect(c.wait(8000).map((x) => x.type)).toEqual(['recording']);
      // More of it comes, and is said too.
      expect(c.send('part', {
        replyId: 12, index: 1, url: '/p1', seconds: 3, text: 'And then?',
      }).map((x) => x.type)).toEqual(['load']);
      c.send('heard', { replyId: 12, index: 0 });
      expect(c.count('finish')).toBe(0);
      c.send('done', { replyId: 12 });
      c.send('heard', { replyId: 12, index: 1 });
      expect(spoken(c)).toHaveLength(1);
      expect(['silence', 'stop', 'over'].map(c.count)).toEqual([0, 0, 0]);
      expect(c.last('passed')).toMatchObject({ entryId: 11, parentId: 12 });
      closes(c);
      expect(c.view()).toMatchObject({ state: 'ended', node: 12 });
      expect(c.view().last).toBeUndefined();
    });

    test('its first sound is still on the way: the same', () => {
      const c = call();
      c.say('Good night');
      c.wait(1000);
      c.answer(11, 12);
      c.send('text', { replyId: 12, text: 'Sleep well.' });
      c.send('part', {
        replyId: 12, index: 0, url: '/p0', seconds: 1, text: 'Sleep well.',
      });
      expect(c.count('begin')).toBe(1);
      expect(c.send('stop')).toEqual([{ type: 'deaf' }]);
      c.send('sounding', { replyId: 12 });
      heard(c);
      closes(c);
      expect(spoken(c)).toHaveLength(1);
    });

    test('from one second on it means silence, as ever', () => {
      const c = untilStop(RULES.STOP_HEARD_MS);
      expect(c.send('stop').map((x) => x.type)).toEqual([
        'silence', 'unfollow', 'stop', 'recording', 'passed', 'turn',
      ]);
    });

    test('pressed twice at once it is one press; later the second one means silence', () => {
      const c = untilStop(800);
      c.send('stop');
      c.wait(300);
      expect(c.send('stop')).toEqual([]);
      c.wait(700);
      expect(c.send('stop').map((x) => x.type)).toEqual([
        'silence', 'unfollow', 'stop', 'recording', 'passed', 'turn',
      ]);
      expect(c.last('stop').ended).toBe(true);
      // Also when no sound ever came.
      const d = call();
      d.say('Good night');
      d.wait(1000);
      d.answer(11, 12);
      d.send('part', { replyId: 12, index: 0, url: '/p0', seconds: 1, text: 'Sleep well.' });
      d.send('stop');
      d.wait(1100);
      d.send('stop');
      closes(d);
    });

    test('a change that Loore promised is prepared after it', () => {
      const c = untilStop(300);
      c.send('text', { replyId: 12, text: REPLY, atStop: true });
      c.send('stop');
      c.wait(3000);
      expect(c.turns()).toHaveLength(1);
      heard(c);
      expect(c.last('turn')).toMatchObject({ final: true, promised: true, parentId: 12 });
      expect(c.count('finish')).toBe(0);
    });

    test('words said before Stop end it all the same, and get the usual reply; "mhm" does not', () => {
      const said = (text) => {
        const c = untilStop(500);
        c.send('sound', { since: 80 });
        c.wait(400);
        c.send('stop');
        expect(c.count('silence')).toBe(0);
        c.wait(700);
        c.words(2, text, { final: true });
        return c;
      };
      const c = said('And I called Thomas.');
      expect(c.last('stop')).toMatchObject({ replyId: 12 });
      c.wait(100);
      expect(c.last('turn')).toMatchObject({ text: 'And I called Thomas.', parentId: 12, final: true });
      // Begun at the same moment as Loore, they belong to what was said before.
      const e = untilStop(200);
      e.send('sound', { since: 80 });
      e.wait(300);
      e.send('stop');
      e.wait(700);
      e.words(2, 'And I called Thomas.', { final: true });
      e.wait(100);
      expect(e.last('turn')).toMatchObject({
        text: 'I cleaned the kitchen instead of writing And I called Thomas.', replaces: 11, final: true,
      });
      const d = said('Mhm');
      expect(['silence', 'stop'].map(d.count)).toEqual([0, 0]);
      heard(d);
      d.wait(100);
      expect(spoken(d)).toHaveLength(1);
      closes(d);
    });

    test('a cough had made it quieter: it is loud again', () => {
      const c = untilStop(200);
      c.send('sound', { since: 80 });
      expect(c.count('quieter')).toBe(1);
      c.wait(300);
      c.send('stop');
      c.wait(900);
      c.words(2, '', { final: true });
      c.wait(100);
      expect(c.count('louder')).toBe(1);
      expect(c.state()).toBe('speaking');
    });

    test('the page is left, or can\'t speak any more: that ends it', () => {
      const c = untilStop(200);
      c.send('stop');
      c.wait(2000);
      c.send('leave');
      expect(c.last('stop').ended).toBe(true);
      expect(c.last('finish')).toMatchObject({ reason: 'leave' });
      const d = untilStop(200);
      d.send('stop');
      d.wait(2000);
      d.send('plain', { why: 'hidden', atOnce: true });
      closes(d);
    });

    test('it breaks off: what there is of it was heard, and the call ends', () => {
      const c = untilStop(200);
      c.send('stop');
      c.send('failed', { replyId: 12, error: 'x' });
      c.send('heard', { replyId: 12, index: 0 });
      closes(c);
    });
  });

  // Stop never deletes a recording silently.
  test('no word was heard, or only "um": the recording is used, as any without live is', () => {
    const c = call({ parentId: 5 });
    c.wait(2000);
    expect(c.send('stop')).toEqual([
      { type: 'over', reason: 'recording', why: 'finalize', parentId: 5 },
    ]);
    const d = call();
    d.say('Um', { pause: 500 });
    d.send('stop');
    expect(d.turns()).toHaveLength(0);
    expect(d.last('over')).toMatchObject({ reason: 'recording', why: 'finalize' });
    // A voice live did not know as one, and words it did not know.
    const e = call();
    e.noise(2500);
    e.send('stop');
    expect(e.last('over')).toMatchObject({ reason: 'recording', why: 'finalize' });
  });

  const heardAll = () => {
    const c = untilSpeaking();
    c.send('done', { replyId: 12 });
    c.send('heard', { replyId: 12, index: 0 });
    c.segment = 2;
    c.wait(1000);
    return c;
  };

  test('after an answer, with nothing or only "um" said since, or a cough: it is closed', () => {
    [() => {}, (c) => c.say('Um', { pause: 500 }), (c) => c.noise(400)].forEach((then) => {
      const c = heardAll();
      then(c);
      c.send('stop');
      expect(spoken(c)).toHaveLength(1);
      closes(c);
    });
  });

  test('closed, and the server has nothing to say or leaves it out: it is over', () => {
    [{ entryId: null, replyId: null }, { entryId: null, replyId: null, closing: true, code: 'x' }]
      .forEach((answer) => {
        const c = heardAll();
        c.send('stop');
        expect(c.send('answered', { key: c.last('turn').key, ...answer })).toEqual([{
          type: 'over', reason: 'stopped', entryId: null, ...(answer.code ? { code: 'x' } : {}),
        }]);
      });
  });

  test('closed on a slow line, or refused: nothing of theirs is on its way, so they do not wait', () => {
    const c = heardAll();
    c.send('stop');
    const { key } = c.last('turn');
    c.send('trouble', { key });
    c.wait(RULES.ENDING_MS - 100);
    expect(c.count('finish')).toBe(0);
    c.wait(200);
    expect(c.last('finish')).toMatchObject({
      reason: 'stopped', text: null, missing: false, unheard: false, parentId: 12,
    });
    expect(c.send('answered', { key, entryId: null, replyId: 99, closing: true })).toEqual([]);
    const d = heardAll();
    d.send('stop');
    d.send('refused', { key: d.last('turn').key, message: 'x', ends: true });
    expect(d.last('finish')).toMatchObject({ reason: 'stopped', text: null });
    expect(d.count('over')).toBe(0);
  });

  test('pressed twice it is one Stop', () => {
    const c = heardAll();
    c.send('stop');
    expect(c.send('stop')).toEqual([]);
    closes(c);
    expect(c.send('stop')).toEqual([]);
  });

  test('words after an answer: saved, and the conversation is closed', () => {
    const c = heardAll();
    c.say('Good night');
    c.send('stop');
    expect(c.last('turn')).toMatchObject({ text: 'Good night', final: true, parentId: 12 });
    c.send('answered', {
      key: c.last('turn').key, entryId: 21, replyId: 22, closing: true, aloud: false,
    });
    expect(c.last('over')).toEqual({
      type: 'over', reason: 'answered', replyId: 22, entryId: 21, closing: true, aloud: false, why: 'stopped',
    });
  });

  test('after an answer, with a voice since that live has no word of: the recording is used', () => {
    const c = heardAll();
    c.noise(1000);
    c.noise(1000);
    c.send('stop');
    expect(c.count('finish')).toBe(0);
    expect(c.last('over')).toMatchObject({ reason: 'recording', why: 'finalize', parentId: 12 });
  });

  test('or one short sound that the transcription never told of: it may have been "yes"', () => {
    const c = heardAll();
    c.send('sound', { since: 80 });
    c.wait(200);
    c.send('silence', { since: 0 });
    c.wait(400);
    c.send('stop');
    c.wait(RULES.ENDING_MS + 100);
    expect(c.count('finish')).toBe(0);
    expect(c.last('over')).toMatchObject({ reason: 'recording', why: 'finalize' });
  });

  // A sound of 0.3 s that the transcription has not told of when Stop comes.
  const shortSound = (c) => {
    c.send('sound', { since: 80 });
    c.wait(200);
    c.send('silence', { since: 0 });
    c.wait(400);
  };

  test('and so it is when it was over Loore\'s voice, which Stop then ends', () => {
    const c = untilSpeaking();
    shortSound(c);
    c.send('stop');
    expect(c.last('stop').ended).toBe(true);
    c.wait(RULES.ENDING_MS + 100);
    expect(c.count('finish')).toBe(0);
    expect(c.last('over')).toMatchObject({ reason: 'recording', why: 'finalize', parentId: 12 });
    // Loore was heard to its end in the meantime.
    const d = untilSpeaking();
    d.send('done', { replyId: 12 });
    shortSound(d);
    d.send('heard', { replyId: 12, index: 0 });
    d.wait(300);
    d.send('stop');
    d.wait(RULES.ENDING_MS + 100);
    expect(d.count('finish')).toBe(0);
    expect(d.last('over')).toMatchObject({ reason: 'recording', why: 'finalize', parentId: 12 });
  });

  test('over Loore\'s voice, and told of in time: no word, closed; a word, answered', () => {
    const c = untilSpeaking();
    shortSound(c);
    c.send('stop');
    c.wait(300);
    c.words(2, '', { final: true });
    c.wait(100);
    closes(c);
    const d = untilSpeaking();
    shortSound(d);
    d.send('stop');
    d.wait(300);
    d.words(2, 'No.', { final: true });
    d.wait(100);
    expect(d.last('turn')).toMatchObject({ text: 'No.', parentId: 12, final: true });
  });

  test('a sound of long ago is not in the recording any more: silent', () => {
    const c = untilSpeaking();
    shortSound(c);
    c.send('done', { replyId: 12 });
    c.send('heard', { replyId: 12, index: 0 });
    c.segment = 3;
    c.wait(3000);
    c.say('And then I slept');
    c.wait(300);
    c.answer(21, 22);
    c.speak(22, 'Good.', { done: true });
    c.wait(1000);
    c.send('heard', { replyId: 22, index: 0 });
    c.wait(500);
    c.send('stop');
    c.wait(RULES.ENDING_MS + 100);
    closes(c);
  });

  test('and so it is when only a part of what was said has words', () => {
    const c = heardAll();
    c.noise(2000);
    c.say('Good night', { pause: 0 });
    c.send('stop');
    expect(c.turns().filter((x) => x.final)).toHaveLength(0);
    expect(c.last('over')).toMatchObject({ reason: 'recording', why: 'finalize' });
  });

  test('the page is left: the same is told, so that the recording is offered and not deleted', () => {
    const c = call();
    c.wait(1000);
    c.send('leave');
    expect(c.last('finish')).toMatchObject({ reason: 'leave', text: null, unheard: true });
    const d = heardAll();
    d.send('leave');
    expect(d.last('finish')).toMatchObject({ reason: 'leave', text: null, unheard: false });
    const e = heardAll();
    e.noise(2000);
    e.send('leave');
    expect(e.last('finish')).toMatchObject({ reason: 'leave', text: null, unheard: true });
  });

  test('while Loore thinks: its answer is not used, the entry gets the usual reply', () => {
    const c = call();
    c.say('Good night');
    c.wait(300);
    c.answer(11, 12);
    expect(c.send('stop').map((x) => x.type)).toEqual(['unfollow', 'stop', 'turn']);
    expect(c.last('stop')).toMatchObject({ replyId: 12, heard: 0 });
    expect(c.last('turn')).toMatchObject({
      text: 'Good night', replaces: 11, final: true, after: null,
    });
  });

  test('while a turn is on its way: not waited for, the final one names it', () => {
    const c = call();
    c.say('Good night');
    c.wait(300);
    const { key } = c.last('turn');
    c.send('stop');
    expect(c.last('turn')).toMatchObject({
      text: 'Good night', replaces: null, final: true, after: key,
    });
    // Its answer comes late and changes nothing.
    expect(c.send('answered', { key, entryId: 11, replyId: 12 })).toEqual([]);
    c.answer(11, 13);
    expect(c.last('over')).toEqual({
      type: 'over', reason: 'answered', replyId: 13, entryId: 11,
    });
  });

  test('an unfinished sentence Loore waits for is answered at once', () => {
    const c = call();
    c.say('I had a free evening and');
    c.wait(700);
    c.answer(11, 12);
    c.send('listening', { replyId: 12 });
    c.wait(2000);
    c.send('stop');
    expect(c.last('turn')).toMatchObject({
      text: 'I had a free evening and', replaces: 11, final: true,
    });
  });

  test('after a reply that failed the entry is answered', () => {
    const c = call();
    c.say('Good night');
    c.wait(300);
    c.answer(11, 12);
    c.send('failed', { replyId: 12, error: 'x' });
    c.send('stop');
    expect(c.last('turn')).toMatchObject({ text: 'Good night', replaces: 11, final: true });
  });

  test('its turn does not get through for 8 s: the usual Stop, and a late answer is not used', () => {
    const c = call();
    c.say('Good night', { pause: 0 });
    c.send('stop');
    const { key } = c.last('turn');
    c.send('trouble', { key });
    c.wait(RULES.STOP_TROUBLE_MS - 200);
    expect(c.count('over')).toBe(0);
    c.wait(400);
    expect(c.last('over')).toMatchObject({ reason: 'recording', why: 'finalize' });
  });

  test('it is refused: why, and that what was said is saved; or, when it is not, the usual Stop', () => {
    const c = call();
    c.say('Good night');
    c.send('stop');
    c.send('refused', {
      key: c.last('turn').key, message: 'Limit reached.', code: 'spend_cap', ends: true, entryId: 11,
    });
    expect(c.last('over')).toEqual({
      type: 'over', reason: 'refused', message: 'Limit reached.', code: 'spend_cap', entryId: 11,
    });
    const d = call();
    d.say('Good night');
    d.send('stop');
    d.send('refused', { key: d.last('turn').key, message: 'x', ends: false });
    expect(d.last('over')).toMatchObject({ reason: 'recording', why: 'finalize' });
  });

  test('pressed twice, or as the call ends for another reason, it changes nothing', () => {
    const c = call();
    c.send('sound');
    c.wait(900);
    c.words(1, 'I had a free');
    c.send('stop');
    expect(c.send('stop')).toEqual([]);
    c.words(1, 'I had a free evening', { final: true });
    expect(c.send('stop')).toEqual([]);
    expect(c.turns()).toHaveLength(1);
  });
});

describe('a change they ask for is prepared at Stop', () => {
  const promise = (done = {}) => {
    const c = call();
    c.say('Add milk to my list');
    c.wait(700);
    c.answer(11, 12);
    c.send('text', { replyId: 12, text: 'I will prepare it at Stop.', atStop: true });
    c.send('part', { replyId: 12, index: 0, url: '/p0', seconds: 2, text: 'I will prepare it at Stop.' });
    c.at(0, 0);
    c.send('sounding', { replyId: 12 });
    c.send('done', { replyId: 12, atStop: true, ...done });
    return c;
  };

  test('also when nothing was said since: a final turn without words, under the answer', () => {
    const c = promise();
    c.wait(2000);
    c.send('heard', { replyId: 12, index: 0 });
    c.wait(500);
    c.send('stop');
    expect(c.last('turn')).toMatchObject({
      text: '', parentId: 12, replaces: null, final: true, promised: true, segments: [],
    });
    c.answer(null, 13);
    expect(c.last('over')).toMatchObject({ reason: 'answered', replyId: 13, entryId: null });
  });

  test('also when Stop is pressed while Loore says so, and turns later', () => {
    const c = promise();
    c.wait(1500);
    c.send('stop');
    expect(c.last('turn')).toMatchObject({ text: '', final: true, promised: true });
    const d = promise();
    d.wait(1000);
    d.send('heard', { replyId: 12, index: 0 });
    d.say('How is the weather', { pause: 700 });
    d.answer(21, 22);
    d.speak(22, 'It is cold.', { done: true });
    d.send('heard', { replyId: 22, index: 0 });
    d.wait(500);
    d.send('stop');
    expect(d.last('turn')).toMatchObject({ text: '', parentId: 22, final: true, promised: true });
  });

  test('after three minutes of silence it is prepared all the same', () => {
    const c = promise();
    c.send('heard', { replyId: 12, index: 0 });
    c.wait(RULES.NOBODY_SPOKE_MS + 100);
    expect(c.last('turn')).toMatchObject({ final: true, promised: true });
  });

  test('there is none to prepare: said so', () => {
    const c = promise();
    c.send('heard', { replyId: 12, index: 0 });
    c.send('stop');
    c.send('refused', { key: c.last('turn').key, message: 'Limit reached.', ends: true });
    expect(c.last('over')).toMatchObject({ reason: 'refused', message: 'Limit reached.' });
  });

  test('the server does not answer: the recording\'s way to it is used, as for words', () => {
    const c = promise();
    c.send('heard', { replyId: 12, index: 0 });
    c.send('stop');
    c.send('trouble', { key: c.last('turn').key });
    c.wait(RULES.STOP_TROUBLE_MS - 200);
    expect(['over', 'finish'].map(c.count)).toEqual([0, 0]);
    c.wait(300);
    expect(c.last('over')).toEqual({
      type: 'over', reason: 'recording', why: 'finalize', parentId: 12,
    });
  });
});

describe('the recording goes on alone', () => {
  test('they asked Loore to only listen: at once, also with words that were said since', () => {
    const c = call();
    c.say('Just listen for a while');
    c.wait(700);
    c.answer(11, 12);
    const commands = c.send('listening', { replyId: 12, untilStop: true });
    expect(commands).toEqual([
      { type: 'unfollow', replyId: 12 },
      {
        type: 'over', reason: 'recording', why: 'until-stop', gaveWay: true, parentId: null,
      },
    ]);
    expect(c.wait(RULES.NOBODY_SPOKE_MS * 2)).toEqual([]);
  });

  test('the transcription does not come back for 20 s', () => {
    const c = call();
    c.send('offline');
    c.wait(RULES.PLAIN_AFTER_MS - 200);
    expect(c.count('over')).toBe(0);
    c.wait(400);
    expect(c.last('over')).toMatchObject({ reason: 'recording', why: 'lost' });
  });

  test('Loore first says to its end what it is saying', () => {
    const c = untilSpeaking();
    c.send('done', { replyId: 12 });
    c.send('plain', { why: 'lost' });
    c.wait(2000);
    expect(c.state()).toBe('speaking');
    c.send('heard', { replyId: 12, index: 0 });
    expect(c.last('passed')).toMatchObject({ clean: true });
    c.wait(100);
    expect(c.last('over')).toMatchObject({ why: 'lost' });
  });

  test('not when it has to be at once (the page is hidden and nothing is heard)', () => {
    const c = untilSpeaking();
    c.send('plain', { why: 'hidden', atOnce: true });
    expect(c.last('stop')).toMatchObject({ replyId: 12 });
    expect(c.last('over')).toMatchObject({ why: 'hidden' });
  });

  test('the answer to a turn that was on its way is not used: its words get theirs at Stop', () => {
    const c = call();
    c.say('I had a free evening');
    c.wait(300);
    const { key } = c.last('turn');
    c.send('plain', { why: 'hidden', atOnce: true });
    expect(c.send('answered', { key, entryId: 11, replyId: 12 }))
      .toEqual([{ type: 'stop', replyId: 12, heard: 0 }]);
    expect(c.send('answered', { key, entryId: 11, replyId: 12 })).toEqual([]);
  });

  test('a call the server does not know any more, or that has used up its time', () => {
    ['call_over', 'live_over'].forEach((code) => {
      const c = call();
      c.say('I had a free evening');
      c.wait(300);
      c.send('refused', { key: c.last('turn').key, message: 'x', code, ends: true });
      expect(c.last('over')).toMatchObject({
        reason: 'recording', why: code === 'live_over' ? 'limit' : 'lost',
      });
    });
  });

  test('the live time is used up: after the answer that says so was heard', () => {
    const c = call();
    c.say('Good evening');
    c.wait(300);
    c.send('answered', { key: c.last('turn').key, entryId: 11, replyId: 12, then: 'record' });
    c.speak(12, 'I only record from here on.', { done: true });
    c.wait(500);
    expect(c.count('over')).toBe(0);
    c.send('heard', { replyId: 12, index: 0 });
    expect(c.last('passed')).toMatchObject({ entryId: 11, parentId: 12, clean: true });
    expect(c.last('over')).toMatchObject({ reason: 'recording', why: 'limit' });
  });

  test('or when they speak over it; and at the last answer of all the call closes', () => {
    ['record', 'close'].forEach((then) => {
      const c = call();
      c.say('Good evening');
      c.wait(300);
      c.send('answered', { key: c.last('turn').key, entryId: 11, replyId: 12, then });
      c.speak(12, 'I only record from here on.', { done: true });
      c.wait(1000);
      c.send('sound', { since: 80 });
      c.wait(400);
      c.words(2, 'But wait');
      c.wait(RULES.ENDING_MS + 100);
      if (then === 'record') expect(c.last('over')).toMatchObject({ why: 'limit' });
      else expect(c.last('finish')).toMatchObject({ reason: 'close', text: 'But wait' });
    });
  });

  test('not when they went on before it began', () => {
    const c = call();
    c.say('Good evening');
    c.wait(300);
    c.send('answered', { key: c.last('turn').key, entryId: 11, replyId: 12, then: 'record' });
    c.say('and good night', { pause: 400 });
    expect(c.count('over')).toBe(0);
    expect(c.last('turn')).toMatchObject({ replaces: 11 });
  });
});

describe('the page closes', () => {
  test('after a dropped reply only the new words are saved, under the entry', () => {
    const c = call();
    c.say('I had a free evening');
    c.wait(300);
    c.answer(11, 12);
    c.send('sound');
    c.wait(500);
    c.words(2, 'and I');
    c.send('leave');
    expect(c.last('finish')).toMatchObject({ reason: 'leave', text: 'and I', parentId: 11 });
  });

  test('at once, with the words so far', () => {
    const c = call();
    c.send('sound');
    c.wait(900);
    c.words(1, 'I had a free');
    const left = c.send('leave');
    expect(left.map((x) => x.type)).toEqual(['finish']);
    expect(left[0]).toMatchObject({ reason: 'leave', text: 'I had a free' });
    expect(c.send('leave')).toEqual([]);
    expect(c.wait(1000)).toEqual([]);
  });

  test('a turn whose sending has failed so far is saved with the page', () => {
    const c = call();
    c.say('I had a free evening');
    c.wait(300);
    c.send('trouble', { key: c.last('turn').key });
    expect(c.state()).toBe('reconnecting');
    c.send('leave');
    expect(c.last('finish')).toMatchObject({ text: 'I had a free evening' });
  });

  test('while Loore thinks: the reply is written all the same', () => {
    const c = call();
    c.say('Good night');
    c.wait(300);
    c.answer(11, 12);
    const end = c.send('leave');
    expect(end.map((x) => x.type)).toEqual(['silence', 'unfollow', 'recording', 'finish']);
    expect(c.last('finish')).toMatchObject({ text: null });
    expect(c.view().node).toBe(12);
  });

  test('a turn answered after that: its recording still goes', () => {
    const c = call();
    c.say('I had a free evening');
    c.wait(300);
    c.send('leave');
    expect(c.last('finish')).toMatchObject({ text: null });
    expect(c.answer(11, 12)).toEqual([{ type: 'recording', entryId: 11, segments: [1] }]);
    expect(c.view().node).toBe(12);
  });

  test('after Stop: its request outlives the page, and nothing else is sent', () => {
    const c = call();
    c.say('Good night');
    c.send('stop');
    expect(c.count('turn')).toBe(1);
    expect(c.send('leave')).toEqual([{ type: 'over', reason: 'leave' }]);
  });

  test('as Stop waits for the last words: they are in the recording', () => {
    const c = call();
    c.send('sound');
    c.wait(900);
    c.words(1, 'I had a free');
    c.send('stop');
    c.send('leave');
    expect(c.turns()).toHaveLength(0);
    expect(c.last('finish')).toMatchObject({
      reason: 'leave', text: 'I had a free', missing: true,
    });
  });
});

describe('muting', () => {
  test('in the middle of a sentence: what was said is sent, nothing is heard until unmuted', () => {
    const c = call();
    c.send('sound');
    c.wait(900);
    c.words(1, 'I had a free');
    c.send('mute');
    expect(c.state()).toBe('muted');
    c.wait(500);
    expect(c.last('commit')).toMatchObject({ segment: 1 });
    c.words(1, 'I had a free evening', { final: true });
    c.wait(200);
    expect(c.turns()[0].text).toBe('I had a free evening');
    c.answer(11, 12);
    c.send('sound');
    c.speak(12, REPLY);
    expect(c.count('begin')).toBe(1);
    expect(c.count('quieter')).toBe(0);
    c.send('unmute');
    c.wait(100);
    c.send('sound');
    expect(c.count('quieter')).toBe(1);
  });

  test('while the person speaks over Loore: loud again', () => {
    const c = untilSpeaking();
    c.send('sound');
    expect(c.count('quieter')).toBe(1);
    c.send('mute');
    expect(c.count('louder')).toBe(1);
  });
});

describe('the connection', () => {
  test('it breaks in the middle of a sentence and comes back: nothing is lost', () => {
    const c = call();
    c.send('sound');
    c.wait(900);
    c.words(1, 'I had a');
    c.send('offline');
    expect(c.state()).toBe('listening');
    c.wait(2000);
    expect(c.state()).toBe('reconnecting');
    c.send('silence');
    c.wait(3000);
    expect(c.turns()).toHaveLength(0);
    c.send('online');
    expect(c.state()).toBe('listening');
    c.wait(1000);
    expect(c.turns()).toHaveLength(0);
    c.words(1, 'I had a free evening', { final: true });
    c.wait(100);
    expect(c.turns()[0]).toMatchObject({ text: 'I had a free evening', missing: false });
  });

  test('it stays broken: the recording is used', () => {
    const c = call();
    c.send('offline');
    c.wait(1000);
    c.send('sound');
    c.wait(1500);
    c.send('silence');
    c.wait(5000);
    expect(c.turns()).toHaveLength(0);
    c.wait(1000);
    expect(c.turns()[0]).toMatchObject({ text: '', missing: true, segments: [1] });
    // The next entry doesn't wait that long again.
    c.answer(11, 12);
    c.speak(12, REPLY, { done: true });
    c.send('heard', { replyId: 12, index: 0 });
    c.send('sound');
    c.wait(1500);
    c.send('silence');
    c.wait(1200);
    expect(c.turns()[1]).toMatchObject({ missing: true, segments: [2], parentId: 12 });
  });

  test('back, but it stops again in the middle of the words: the recording is used', () => {
    const c = call();
    c.send('sound');
    c.wait(1500);
    c.send('offline');
    c.wait(1500);
    c.send('silence');
    c.wait(1000);
    c.send('online'); // the kept sound is sent, and its words come once more
    c.wait(300);
    c.words(1, 'I had a');
    c.wait(300);
    c.words(1, 'I had a free evening');
    c.wait(RULES.LAST_WORDS_MS - 100); // there may be more
    expect(c.turns()).toHaveLength(0);
    c.wait(300);
    expect(c.turns()).toMatchObject([{
      text: 'I had a free evening', missing: true, segments: [1],
    }]);
  });

  test('back for a moment again and again: the patience is not begun anew', () => {
    const c = call();
    c.send('offline');
    c.send('sound');
    c.wait(1500);
    c.send('silence');
    for (let i = 0; i < 3; i += 1) {
      c.wait(1500);
      c.send('online');
      c.wait(500);
      c.send('offline');
    }
    expect(c.turns()).toHaveLength(0);
    c.wait(700);
    expect(c.turns()).toMatchObject([{ missing: true, segments: [1] }]);
  });

  test('the transcription gives up on a sentence: the recording is used', () => {
    const c = call();
    c.say('I had a free evening', { final: false });
    c.words(1, 'I had', { final: true, lost: true });
    c.wait(300);
    expect(c.turns()[0]).toMatchObject({ text: 'I had', missing: true, segments: [1] });
    c.answer(11, 12);
    c.wait(5000);
    expect(c.turns()).toHaveLength(1);
  });

  test('the words from the recording are the entry\'s from then on', () => {
    const c = call();
    c.say('I had a free evening', { final: false });
    c.words(1, 'I had', { final: true, lost: true });
    c.wait(300);
    c.send('answered', {
      key: c.last('turn').key, entryId: 11, replyId: 12, text: 'I had a free evening',
    });
    expect(c.view().words).toBe('I had a free evening');
    c.wait(3000);
    expect(c.turns()).toHaveLength(1);
    c.say('and cleaned the kitchen');
    c.wait(300);
    expect(c.turns()[1]).toMatchObject({
      text: 'I had a free evening and cleaned the kitchen', replaces: 11, missing: false,
    });
  });

  test('nothing was understood in the recording: said so, and the entry is gone on with', () => {
    const c = call();
    c.say('I had a free evening', { final: false });
    c.words(1, '', { final: true, lost: true });
    c.wait(300);
    c.send('refused', { key: c.last('turn').key, entryId: 11, message: 'Once more?', ends: false });
    expect(c.view()).toMatchObject({ state: 'listening', note: 'Once more?', node: 11 });
    c.wait(3000);
    expect(c.turns()).toHaveLength(1);
    c.say('I had a free evening');
    c.wait(300);
    expect(c.turns()[1]).toMatchObject({ text: 'I had a free evening', replaces: 11 });
  });

  test('a door slams without a connection: no turn', () => {
    const c = call();
    c.send('offline');
    c.wait(9000);
    c.send('sound');
    c.wait(150);
    c.send('silence');
    c.wait(5000);
    expect(c.turns()).toHaveLength(0);
  });

  test('without a connection speech over Loore stops it by its length', () => {
    const c = untilSpeaking();
    c.send('offline');
    c.send('sound');
    c.wait(1000);
    expect(c.count('silence')).toBe(0);
    c.wait(400);
    expect(c.count('silence')).toBe(1);
    expect(c.last('stop')).toMatchObject({ replyId: 12 });
  });

  test('ending without a connection: the words so far, and the recording', () => {
    const c = call();
    c.send('sound');
    c.wait(900);
    c.words(1, 'I had a');
    c.send('offline');
    c.wait(500);
    c.send('leave');
    expect(c.last('finish')).toMatchObject({ text: 'I had a', missing: true });
  });

  test('the microphone is blocked: what to do is shown until it is back', () => {
    const c = call();
    c.send('microphone', { ok: false });
    expect(c.view()).toMatchObject({ state: 'no-microphone', blocked: null });
    c.send('microphone', { ok: false, blocked: 'Allow it.' });
    expect(c.view()).toMatchObject({ state: 'no-microphone', blocked: 'Allow it.' });
    c.send('microphone', { ok: true });
    expect(c.view()).toMatchObject({ state: 'listening', blocked: null });
  });

  test('the microphone is lost and comes back', () => {
    const c = call();
    c.send('sound');
    c.wait(900);
    c.words(1, 'I had a free evening');
    c.send('microphone', { ok: false });
    expect(c.state()).toBe('no-microphone');
    c.wait(500);
    c.words(1, 'I had a free evening', { final: true });
    c.wait(200);
    expect(c.turns()).toHaveLength(1);
    c.send('microphone', { ok: true });
    expect(c.state()).toBe('listening');
  });
});

// A full connection: the server answers the start after many seconds.
describe('the start is not answered yet', () => {
  // *talks*: [voice, pause] in ms, one after another, without a word.
  const untilStarted = (talks) => {
    const c = call({ parentId: 5 });
    c.send('offline', { starting: true });
    c.wait(500);
    talks.forEach(([voice, pause]) => {
      c.send('sound', { since: 80 });
      c.wait(voice);
      c.send('silence', { since: 0 });
      c.wait(pause);
    });
    return c;
  };
  const starts = (c) => {
    c.send('offline');
    c.wait(200);
    c.send('online');
  };
  const many = (n) => Array(n).fill('and then').join(' ');

  test('what is said meanwhile is kept in one piece, and answered as one', () => {
    const c = untilStarted([[4000, 900], [5000, 1500], [3000, 4000]]);
    expect(c.all).toEqual([]);
    expect(c.state()).toBe('listening'); // no "Reconnecting": the page says "Starting"
    starts(c);
    expect(c.all).toEqual([{ type: 'commit', segment: 1 }]);
    // 12 s are understood for 3 s, one word after another.
    ['I had', 'I had a free evening', 'I had a free evening. I cleaned the kitchen.',
      'I had a free evening. I cleaned the kitchen. And the letter',
    ].forEach((text) => { c.wait(900); c.words(1, text); });
    c.wait(900);
    expect(c.turns()).toHaveLength(0);
    const text = 'I had a free evening. I cleaned the kitchen. And the letter is still not written.';
    c.words(1, text, { final: true });
    expect(c.turns()).toMatchObject([{
      text, parentId: 5, missing: false, segments: [1],
    }]);
    c.answer(11, 12);
    c.speak(12, REPLY);
    expect(c.state()).toBe('speaking');
  });

  test('19 s without a pause, and they still speak when it comes: no noise, and nothing is lost', () => {
    const c = call();
    c.send('offline', { starting: true });
    c.send('sound', { since: 80 });
    c.wait(19000);
    starts(c);
    c.wait(2500); // its first word may take this long
    expect(c.all).toEqual([]);
    for (let i = 1; i < 7; i += 1) {
      c.words(1, many(i * 8));
      c.wait(800);
    }
    c.send('silence', { since: 0 });
    c.wait(400);
    expect(c.all).toEqual([{ type: 'commit', segment: 1 }]);
    // They go on. Those words wait until the ones before them are understood.
    c.send('sound', { since: 80 });
    c.words(1, many(56));
    c.wait(1500);
    c.words(1, many(64));
    c.wait(1500);
    c.words(1, `${many(64)} I went.`, { final: true });
    c.wait(700);
    expect(c.turns()).toHaveLength(0); // somebody speaks
    c.send('silence', { since: 0 });
    c.wait(700);
    expect(c.turns()).toHaveLength(0);
    c.words(2, 'It was late.', { final: true });
    c.wait(400);
    expect(c.turns()).toMatchObject([{ missing: false, segments: [1, 2] }]);
    expect(c.last('turn').text).toMatch(/I went\. It was late\.$/);
  });

  test('a second sentence waits as long as the first one is still being understood', () => {
    const c = untilStarted([[15000, 500]]);
    starts(c);
    c.wait(300);
    c.send('sound', { since: 80 });
    c.wait(600);
    c.send('silence', { since: 0 });
    for (let i = 1; i < 6; i += 1) {
      c.wait(900);
      c.words(1, many(i * 8));
    }
    // 4 s after its own end: neither lost nor asked for from the recording.
    expect(c.turns()).toHaveLength(0);
    // But when nothing more comes at all, it is.
    c.wait(RULES.LAST_WORDS_MS + 100);
    expect(c.turns()).toMatchObject([{ missing: true }]);
  });

  test('once that is over, everything is noticed as fast as ever', () => {
    const c = untilStarted([[8000, 500]]);
    starts(c);
    c.wait(900);
    c.words(1, 'I had a free evening.', { final: true });
    c.wait(400);
    expect(c.turns()).toHaveLength(1);
    // A sound without a word is a noise after 3 s: the reply may begin.
    c.answer(11, 12);
    c.send('sound', { since: 0 });
    c.send('text', { replyId: 12, text: REPLY });
    c.send('part', {
      replyId: 12, index: 0, url: '/p0', seconds: 3, text: REPLY,
    });
    c.wait(RULES.NOISE_MS - 100);
    expect(c.count('begin')).toBe(0);
    c.wait(300);
    expect(c.count('begin')).toBe(1);
    // And words that don't come are missed after 2.5 s.
    const d = untilStarted([[8000, 500]]);
    starts(d);
    d.wait(600);
    d.send('sound', { since: 80 });
    d.wait(300);
    d.words(1, 'I had a free evening and', { final: true });
    d.wait(700);
    d.send('silence', { since: 0 });
    d.wait(RULES.COMMIT_MS + RULES.LAST_WORDS_MS - 100);
    expect(d.turns()).toHaveLength(0);
    d.wait(200);
    expect(d.turns()).toMatchObject([{ segments: [1, 2], missing: true }]);
  });

  test('nobody has spoken: the conversation begins as ever', () => {
    const c = untilStarted([]);
    c.wait(12000);
    starts(c);
    expect(c.all).toEqual([]);
    c.say('Good evening');
    c.wait(700);
    expect(c.turns()).toMatchObject([{ text: 'Good evening' }]);
  });

  test('Stop meanwhile is the recording\'s, as ever; the answer after it changes nothing', () => {
    const c = untilStarted([[3000, 1500]]);
    expect(c.send('stop')).toEqual([{ type: 'commit', segment: 1 }]);
    expect(c.wait(RULES.ENDING_MS - 100)).toEqual([]);
    expect(c.state()).toBe('ending');
    expect(c.wait(200)).toEqual([
      { type: 'over', reason: 'recording', why: 'finalize', parentId: 5 }]);
    starts(c);
    c.words(1, 'Good evening.', { final: true });
    expect(c.wait(5000)).toEqual([]);
    expect(c.state()).toBe('ended');
    // Nothing was said: at once.
    expect(untilStarted([]).send('stop')).toEqual([
      { type: 'over', reason: 'recording', why: 'finalize', parentId: 5 }]);
  });

  test('no answer in time: the recording goes on alone, and says why', () => {
    const c = untilStarted([[8000, 11000]]);
    expect(c.send('plain', { why: 'slow', atOnce: true })).toEqual([
      { type: 'over', reason: 'recording', why: 'slow', parentId: 5, gaveWay: true }]);
    starts(c);
    expect(c.wait(5000)).toEqual([]);
  });

  test('answered, but the transcription does not come: from then on it is like any break', () => {
    const c = untilStarted([[8000, 4000]]);
    c.send('offline');
    c.wait(1600);
    expect(c.state()).toBe('reconnecting');
    expect(c.turns()).toHaveLength(0);
    c.wait(RULES.OFFLINE_MS);
    expect(c.turns()).toMatchObject([{ text: '', missing: true }]);
  });
});

// A slow line: the sound comes late to the transcription, and so do the words.
describe('the sound is behind', () => {
  const slowly = (c, ms, behind = 2000) => {
    const from = c.all.length;
    for (let t = 0; t < ms; t += 50) {
      c.pass(50);
      c.send('tick', { behind });
    }
    return c.all.slice(from);
  };
  const types = (commands) => commands.map((x) => x.type);

  test('speech is no noise because no word comes; once the sound is there, a fan is', () => {
    const c = call();
    c.say('Good evening');
    c.send('sound', { since: 80 });
    expect(types(slowly(c, 15000))).toEqual([]); // no turn: somebody speaks
    c.wait(RULES.NOISE_MS - 100);
    expect(c.turns()).toHaveLength(0);
    c.wait(300);
    expect(c.turns()).toMatchObject([{ text: 'Good evening' }]);
  });

  test('the last word is waited for: only the service can say which one it was', () => {
    const c = call();
    c.send('sound', { since: 80 });
    c.wait(2000);
    c.send('silence', { since: 0 });
    expect(types(slowly(c, 400))).toEqual(['commit']);
    c.words(1, 'I had a free');
    expect(slowly(c, 900)).toEqual([]);
    c.words(1, 'I had a free evening');
    // It has arrived, and the last word is still missing.
    expect(c.wait(RULES.LAST_WORDS_MS - 100)).toEqual([]);
    c.words(1, 'I had a free evening yesterday', { final: true });
    c.wait(400);
    expect(c.turns()).toMatchObject([{ text: 'I had a free evening yesterday', missing: false }]);
  });

  test('Loore does not begin while something that was said is on its way', () => {
    const c = call();
    c.say('Good evening.');
    c.wait(400);
    c.answer(11, 12);
    c.send('sound', { since: 80 });
    c.wait(400);
    c.send('silence', { since: 0 });
    slowly(c, 400);
    c.send('text', { replyId: 12, text: REPLY });
    c.send('part', {
      replyId: 12, index: 0, url: '/p0', seconds: 3, text: REPLY,
    });
    slowly(c, 5000);
    expect(c.count('begin')).toBe(0);
    // It was a cough.
    c.words(2, '', { final: true });
    c.wait(50);
    expect(c.count('begin')).toBe(1);
    // Or it was not.
    const d = call();
    d.say('Good evening.');
    d.wait(400);
    d.answer(11, 12);
    d.send('sound', { since: 80 });
    d.wait(400);
    d.send('silence', { since: 0 });
    slowly(d, 5000);
    d.words(2, 'I am late.', { final: true });
    d.wait(500);
    expect(d.count('begin')).toBe(0);
    expect(d.turns()[1]).toMatchObject({ text: 'Good evening. I am late.', replaces: 11 });
  });

  test('nothing is sent a second time', () => {
    const goesOn = (isSlow) => {
      const c = call();
      c.say('I cleaned the kitchen and');
      if (isSlow) slowly(c, 100);
      c.send('sound', { since: 80 });
      return c.count('again');
    };
    expect([goesOn(false), goesOn(true)]).toEqual([1, 0]);
  });

  test('after some seconds the recording is asked, as without a connection', () => {
    const c = call();
    c.send('sound', { since: 80 });
    c.wait(2000);
    c.send('silence', { since: 0 });
    slowly(c, RULES.COMMIT_MS + RULES.OFFLINE_MS + RULES.LAST_WORDS_MS - 100);
    expect(c.turns()).toHaveLength(0);
    slowly(c, 200);
    expect(c.turns()).toMatchObject([{ text: '', missing: true, segments: [1] }]);
  });

  test('five seconds behind is said, also while they speak', () => {
    const c = call();
    c.send('sound', { since: 80 });
    slowly(c, 500, RULES.BEHIND_SAID_MS - 100);
    expect(c.state()).toBe('listening');
    slowly(c, 100, RULES.BEHIND_SAID_MS);
    expect(c.state()).toBe('reconnecting');
    slowly(c, 100, 300);
    expect(c.state()).toBe('listening');
  });

  test('a silence without an answer is said when the line is why, not the model', () => {
    const c = call();
    c.say('Good evening.');
    c.wait(400);
    expect(c.turns()).toHaveLength(1);
    c.wait(RULES.WAIT_SAID_MS - 1000);
    expect(c.state()).toBe('thinking');
    c.wait(1000);
    expect(c.state()).toBe('reconnecting'); // the server has not taken the turn
    c.answer(11, 12);
    c.wait(100);
    expect(c.state()).toBe('thinking'); // now the model takes its time
    c.wait(60000);
    expect(c.state()).toBe('thinking');
    // Nobody has said anything: there is nothing to wait for.
    const silent = call();
    silent.wait(20000);
    expect(silent.state()).toBe('listening');
  });

  test('half a minute behind: the recording goes on alone, whatever is on its way', () => {
    const c = call({ parentId: 5 });
    c.say('Good evening.');
    c.wait(400);
    expect(c.turns()).toHaveLength(1);
    c.send('sound', { since: 80 });
    slowly(c, 1000, RULES.BEHIND_TOO_FAR_MS - 100);
    expect(c.count('over')).toBe(0);
    slowly(c, 50, RULES.BEHIND_TOO_FAR_MS);
    expect(c.last('over')).toEqual({
      type: 'over', reason: 'recording', why: 'slow', parentId: 5, gaveWay: true,
    });
    // The turn that was on its way is answered after all: nobody hears it.
    expect(c.answer(11, 12)).toEqual([{ type: 'stop', replyId: 12, heard: 0 }]);
  });

  test('nothing gets through at all: a turn that hangs does not hold it up', () => {
    const c = call({ parentId: 5 });
    c.say('Good evening.');
    c.wait(400);
    expect(c.turns()).toHaveLength(1); // no answer, and no error either
    c.send('offline');
    for (let i = 0; i < 9; i += 1) {
      c.send('sound', { since: 80 });
      c.wait(2500);
      c.send('silence', { since: 0 });
      c.wait(750);
    }
    expect(c.count('over')).toBe(0);
    c.wait(800);
    expect(c.last('over')).toMatchObject({ reason: 'recording', why: 'slow', parentId: 5 });
  });

  test('who speaks for minutes is not taken for silent, though no word comes', () => {
    const c = call();
    for (let i = 0; i < 8; i += 1) {
      c.send('sound', { since: 80 });
      slowly(c, 28000);
      c.send('silence', { since: 0 });
      slowly(c, 250);
    }
    expect(c.count('over')).toBe(0);
  });

  test('nor who is understood from the recording every time', () => {
    const c = call();
    for (let i = 1; i <= 30; i += 1) {
      c.send('sound', { since: 80 });
      c.wait(6000);
      c.send('silence', { since: 0 });
      c.wait(400);
      c.send('words', { segment: i, text: '', final: true, lost: true });
      c.wait(RULES.LONG_PAUSE_MS);
      expect(c.last('turn')).toMatchObject({ missing: true });
      c.send('answered', {
        key: c.last('turn').key, entryId: 11, replyId: 11 + i, text: `This is sentence ${i}.`,
      });
      c.send('listening', { replyId: 11 + i }); // the model waits for the rest
      c.wait(100);
    }
    expect(c.turns()).toHaveLength(30);
    expect(c.now()).toBeGreaterThan(1000000 + RULES.NOBODY_SPOKE_MS + 20000);
    expect([c.count('over'), c.count('finish')]).toEqual([0, 0]);
  });

  test('only the transcription is gone: an answer that is being made is heard first', () => {
    const isHeardFirst = (c) => {
      expect([c.count('over'), c.count('stop')]).toEqual([0, 0]);
      c.speak(12, REPLY, { done: true });
      c.wait(3000);
      expect([c.count('begin'), c.count('over')]).toEqual([1, 0]);
      c.send('heard', { replyId: 12, index: 0 });
      expect(c.last('over')).toMatchObject({ reason: 'recording', parentId: 12 });
    };
    // The model looks something up.
    const c = call({ parentId: 5 });
    c.say('Good evening.');
    c.wait(400);
    c.answer(11, 12);
    c.wait(1000);
    c.send('offline');
    c.wait(40000);
    isHeardFirst(c);
    // They speak for long, and the words come from the recording.
    const d = call({ parentId: 5 });
    d.send('offline');
    d.send('sound', { since: 80 });
    d.wait(16000);
    d.send('silence', { since: 0 });
    d.wait(3000);
    expect(d.last('turn')).toMatchObject({ missing: true });
    d.send('answered', {
      key: d.last('turn').key, entryId: 11, replyId: 12, text: 'I had a free evening.',
    });
    d.wait(RULES.BEHIND_TOO_FAR_MS - 16000);
    isHeardFirst(d);
  });

  test('so does it when somebody has waited half a minute for the line in all', () => {
    // *exchanges*: how long each answer takes to be on its way, in ms.
    const waits = (each, { isHeard = false } = {}) => {
      const c = call();
      let id = 10;
      each.forEach((ms) => {
        c.say('Good evening.');
        c.wait(400);
        c.wait(ms);
        c.answer(id + 1, id + 2);
        id += 2;
        if (isHeard) {
          c.speak(id, REPLY, { done: true });
          c.wait(3000);
          c.send('heard', { replyId: id, index: 0 });
        }
        c.wait(1000);
      });
      return c.count('over');
    };
    expect(waits([15000])).toBe(0);
    expect(waits([30000])).toBe(0);
    expect(waits([15000, 15000, 15000])).toBe(1); // of each only what is over 4 s
    // An answer that is heard makes good for it.
    expect(waits([15000, 15000, 15000, 15000], { isHeard: true })).toBe(0);
    // The model's time doesn't count.
    const c = call();
    c.say('Good evening.');
    c.wait(400);
    c.answer(11, 12);
    c.wait(120000);
    expect(c.count('over')).toBe(0);
  });

  test('Loore\'s answer is heard to its end first', () => {
    const c = untilSpeaking();
    c.send('sound', { since: 80, sure: false });
    slowly(c, 1000, RULES.BEHIND_TOO_FAR_MS);
    expect(c.count('over')).toBe(0);
    c.send('done', { replyId: 12 });
    c.send('heard', { replyId: 12, index: 0 });
    slowly(c, 50, RULES.BEHIND_TOO_FAR_MS);
    expect(c.last('over')).toMatchObject({ why: 'slow' });
  });

  test('Loore does not answer half of it: what never came in time the recording says first', () => {
    const c = call();
    c.say('Good evening.');
    c.wait(400);
    c.answer(11, 12);
    // They went on. The reply is there, those words are not.
    c.send('sound', { since: 80 });
    c.wait(2000);
    c.send('silence', { since: 0 });
    slowly(c, 400);
    c.send('text', { replyId: 12, text: REPLY });
    c.send('part', {
      replyId: 12, index: 0, url: '/p0', seconds: 3, text: REPLY,
    });
    slowly(c, RULES.OFFLINE_MS + RULES.LAST_WORDS_MS - 500);
    expect([c.count('begin'), c.count('stop')]).toEqual([0, 0]);
    slowly(c, 600);
    expect(c.last('stop')).toMatchObject({ replyId: 12, heard: 0 });
    expect(c.turns()[1]).toMatchObject({ missing: true, segments: [1, 2], replaces: 11 });
    expect(c.count('begin')).toBe(0);
  });

  test('back after a break, somebody who speaks is no noise only because the words are not there yet', () => {
    const c = call();
    c.say('Good evening');
    c.send('offline');
    c.wait(50);
    c.send('sound', { since: 80 });
    c.wait(5000);
    c.send('online');
    c.wait(2000);
    expect(c.turns()).toHaveLength(0);
    c.words(2, 'I am late');
    c.wait(2000);
    expect(c.turns()).toHaveLength(0);
  });

  test('a noise that goes on is no slow line, neither in the silence nor while the model works', () => {
    const states = (c, ms) => {
      const all = new Set();
      for (let t = 0; t < ms; t += 500) { c.wait(500); all.add(c.state()); }
      return [...all];
    };
    const c = call();
    c.say('Good evening.');
    c.wait(400);
    c.answer(11, 12);
    c.speak(12, REPLY, { done: true });
    c.wait(3000);
    c.send('heard', { replyId: 12, index: 0 });
    c.send('sound', { since: 80 });
    expect(states(c, 60000)).toEqual(['listening']);
    const d = call();
    d.say('Good evening.');
    d.wait(400);
    d.answer(11, 12);
    d.send('sound', { since: 80 });
    d.wait(RULES.NOISE_MS + 1500);
    expect(states(d, 60000)).toEqual(['thinking']);
    expect([c.count('over'), d.count('over')]).toEqual([0, 0]);
  });

  test('Stop waits for nothing longer than ever', () => {
    const c = call();
    c.send('sound', { since: 80 });
    c.wait(2000);
    c.send('stop');
    slowly(c, RULES.ENDING_MS + 50);
    expect(c.last('over')).toMatchObject({ reason: 'recording', why: 'finalize' });
  });
});

describe('what goes wrong with a reply', () => {
  test('it fails: said so, the entry stays open and goes with the next words', () => {
    const c = call();
    c.say('I had a free evening');
    c.wait(300);
    c.answer(11, 12);
    c.send('failed', { replyId: 12, error: 'Loore could not answer.' });
    expect(c.view()).toMatchObject({ state: 'listening', note: 'Loore could not answer.' });
    c.wait(20000);
    expect(c.turns()).toHaveLength(1);
    c.say('Are you there');
    expect(c.view().note).toBeNull();
    c.wait(300);
    expect(c.turns()[1]).toMatchObject({ text: 'I had a free evening Are you there', replaces: 11 });
  });

  test('it fails after its voice began: what came is heard to its end', () => {
    const c = untilSpeaking();
    c.send('failed', { replyId: 12, error: 'The rest did not come.' });
    expect(c.state()).toBe('speaking');
    c.send('heard', { replyId: 12, index: 0 });
    expect(c.view()).toMatchObject({ state: 'listening', note: 'The rest did not come.' });
    c.say('Go on');
    c.wait(300);
    expect(c.turns()[1]).toMatchObject({ parentId: 12, replaces: null });
  });

  test('it has no speech: its text is there to read', () => {
    const c = call();
    c.say('I had a free evening');
    c.wait(300);
    c.answer(11, 12);
    c.send('text', { replyId: 12, text: 'And then?' });
    c.send('done', { replyId: 12 });
    expect(c.view()).toMatchObject({ state: 'listening', loore: 'And then?' });
  });

  test('the server refuses it for good and has kept the entry: the call ends, its recording goes', () => {
    const c = call();
    c.say('I had a free evening');
    c.wait(300);
    c.send('refused', {
      key: c.last('turn').key, message: 'Limit reached.', code: 'cap', ends: true, entryId: 11,
    });
    expect(c.last('finish')).toMatchObject({
      reason: 'refused', message: 'Limit reached.', code: 'cap', text: null, missing: false,
    });
    expect(c.last('recording')).toEqual({ type: 'recording', entryId: 11, segments: [1] });
    expect(c.view().node).toBe(11);
  });

  test('the server cannot take it now: said so, and the next words bring all of it', () => {
    const c = call();
    c.say('I had a free evening');
    c.wait(300);
    c.send('refused', { key: c.last('turn').key, message: 'Loore can not be reached.', ends: false });
    expect(c.view()).toMatchObject({ state: 'listening', note: 'Loore can not be reached.' });
    c.say('Hello again');
    c.wait(300);
    expect(c.turns()[1]).toMatchObject({
      text: 'I had a free evening Hello again', replaces: null,
    });
    c.send('leave');
  });
});

test('a reply that could not be read aloud is shown, and said so', () => {
  const c = call();
  c.say('I had a free evening');
  c.wait(300);
  c.answer(11, 12);
  c.send('text', { replyId: 12, text: REPLY });
  c.send('done', { replyId: 12, speech: false });
  expect(c.view()).toMatchObject({ state: 'listening', loore: REPLY, note: SILENT_REPLY_TEXT });
  c.say('Go on');
  expect(c.view().note).toBe(null);
  c.wait(300);
  expect(c.turns()[1]).toMatchObject({ text: 'Go on', parentId: 12, replaces: null });
});

describe('nothing spoken is lost, nothing is taken twice', () => {
  // One exchange, heard to its end.
  function heardAll(reply) {
    const c = call();
    c.say('I cleaned the kitchen');
    c.wait(300);
    c.answer(11, 12);
    c.speak(12, reply, { done: true });
    c.wait(3000);
    c.at(0, 1);
    c.send('heard', { replyId: 12, index: 0 });
    return c;
  }
  // Speech without a connection, and the turn that asks for its recording.
  function unheard() {
    const c = call();
    c.send('offline');
    c.send('sound');
    c.wait(3000);
    c.send('silence');
    c.wait(6000);
    expect(c.last('turn')).toMatchObject({ text: '', missing: true, segments: [1] });
    c.segment = 2;
    return c;
  }

  test.each([
    ['Was it relief or guilt?', 'Guilt.', 200],
    ['Do you want to write to him?', 'I want to write to him.', 300],
    ['Do you want to call him, or to write to him?', 'To write to him, I think.', 300],
  ])('%s - %s: an answer in its own words is an answer', (asked, said, after) => {
    const c = heardAll(asked);
    c.wait(after);
    c.say(said);
    c.wait(300);
    expect(c.turns()[1]).toMatchObject({ text: said, parentId: 12 });
  });

  test('the end of its own voice from the loudspeaker is still none', () => {
    const c = call();
    c.say('I cleaned the kitchen');
    c.wait(300);
    c.answer(11, 12);
    c.speak(12, 'Was it relief or guilt?', { done: true });
    c.wait(2500);
    c.at(0, 0.8);
    c.send('sound', { since: 80 });
    c.wait(450);
    c.send('heard', { replyId: 12, index: 0 });
    c.wait(200);
    c.send('silence', { since: 100 });
    c.wait(500);
    c.words(2, 'or guilt?', { final: true });
    c.wait(5000);
    expect(c.turns()).toHaveLength(1);
  });

  test('the last words are confirmed when its voice has begun: it goes on', () => {
    const c = call();
    c.say('I had a free evening', { final: false });
    c.wait(200);
    c.words(1, 'I had a free evening.');
    c.wait(300);
    c.answer(11, 12);
    c.speak(12, REPLY);
    c.wait(800);
    c.words(1, 'I had a free evening.', { final: true });
    expect(c.state()).toBe('speaking');
    expect(c.count('stop')).toBe(0);
    expect(c.turns()).toHaveLength(1);
  });

  test('the turn with the recording did not arrive, then the page closes: the server learns of it', () => {
    const c = unheard();
    c.send('trouble', { key: c.last('turn').key });
    c.send('leave');
    expect(c.last('finish')).toMatchObject({ missing: true });
  });

  test.each(['trouble', 'taken'])('the turn with the recording is on its way (%s) at Stop: the usual Stop', (how) => {
    const c = unheard();
    c.send(how, { key: c.last('turn').key });
    c.send('stop');
    expect(c.last('over')).toMatchObject({ reason: 'recording', why: 'finalize' });
    expect(c.turns()).toHaveLength(1);
  });

  test('the turn with the recording was not taken: the next one asks for it again, not at once', () => {
    const c = unheard();
    c.send('refused', { key: c.last('turn').key, message: 'x', ends: false });
    c.wait(5000);
    expect(c.turns()).toHaveLength(1);
    c.send('online');
    c.say('Hello again');
    c.wait(300);
    expect(c.turns()[1]).toMatchObject({ missing: true, segments: [1, 2] });
  });

  test('the transcription is back after the recording was used: its words are not doubled', () => {
    const c = call();
    c.say('I had a free evening', { pause: 0 });
    c.send('offline');
    c.send('sound');
    c.wait(2000);
    c.send('silence');
    c.wait(9000);
    expect(c.last('turn')).toMatchObject({ missing: true, segments: [1, 2] });
    const text = 'I had a free evening and cleaned the kitchen.';
    c.send('answered', { key: c.last('turn').key, entryId: 11, replyId: 12, text });
    c.send('online');
    c.wait(300);
    c.words(2, 'and cleaned the kitchen.', { final: true });
    c.wait(500);
    expect(c.view().words).toBe(text);
    expect(c.count('stop')).toBe(0);
    expect(c.turns()).toHaveLength(1);
  });

  test('no word comes and nothing says that the connection has stopped: the recording is used', () => {
    const c = call();
    c.send('sound');
    c.wait(2000);
    c.send('silence');
    c.wait(RULES.LAST_WORDS_MS + 600);
    expect(c.turns()).toMatchObject([{ text: '', missing: true, segments: [1] }]);
  });

  test('speaking on without a connection for more than three minutes: the recording goes on', () => {
    const c = call();
    c.send('offline');
    c.send('sound');
    c.wait(RULES.NOBODY_SPOKE_MS + 5000);
    expect(c.count('finish')).toBe(0);
    expect(c.last('over')).toMatchObject({ reason: 'recording', why: 'lost' });
  });
});

test('events in the wrong order or for nothing do no harm', () => {
  const c = call();
  c.send('silence');
  c.words(7, 'nobody said this', { final: true });
  c.send('answered', { key: 'other', entryId: 1, replyId: 2 });
  c.send('part', { replyId: undefined, index: 0, url: '/x' });
  c.send('heard', { replyId: 2, index: 0 });
  c.send('listening', { replyId: 2 });
  c.send('unmute');
  c.send('online');
  c.send('no such event');
  c.wait(1000);
  expect(c.all).toEqual([]);
  // Parts out of order are played in order, one that comes twice once.
  c.say('I had a free evening');
  c.wait(300);
  c.answer(11, 12);
  c.send('part', { replyId: 12, index: 1, url: '/p1', seconds: 1, text: 'Two.' });
  expect(c.count('load')).toBe(0);
  c.send('part', { replyId: 12, index: 0, url: '/p0', seconds: 1, text: 'One.' });
  c.send('part', { replyId: 12, index: 0, url: '/p0', seconds: 1, text: 'One.' });
  expect(c.all.filter((x) => x.type === 'load').map((x) => x.index)).toEqual([0, 1]);
  expect(c.count('begin')).toBe(1);
});

test('what the page shows: the words, then the sentence being said, then the last one', () => {
  const c = call();
  c.say('I cleaned the kitchen.');
  expect(c.view()).toMatchObject({ words: 'I cleaned the kitchen.', loore: null });
  c.wait(1000);
  c.answer(11, 12);
  expect(c.view()).toMatchObject({ state: 'thinking', words: 'I cleaned the kitchen.' });
  c.speak(12, REPLY, { done: true });
  expect(c.view()).toMatchObject({
    words: null, loore: 'A free evening, and the kitchen got it instead of your brother.',
  });
  c.at(0, 0.5);
  expect(c.view().loore).toBe('Kitchens are good for that.');
  c.wait(3000);
  c.send('heard', { replyId: 12, index: 0 });
  expect(c.view()).toMatchObject({
    state: 'listening', words: null, loore: 'A letter never tells you when it is done.',
  });
  c.wait(1000);
  c.send('sound');
  c.wait(500);
  c.words(2, 'That');
  expect(c.view()).toMatchObject({ words: 'That', loore: null });
});
