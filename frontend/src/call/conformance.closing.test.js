// The page after Stop (closing.js), recorded for the phone apps: each case is
// {name, start, steps: [[event, view], ...]}, with the view before the first
// event as *begins*.
import { createClosing } from './closing';
import { keepRecording } from './conformance/recorder';

const CARD = [{ name: 'update_artifact', status: 'success' }];
const WORDS = 'Then sleep on it tonight.';
const START = { replyId: 13, placeId: 12, aloud: true };
const processing = (data = {}) => ({ type: 'status', status: 'processing', aloud: true, ...data });
const completed = (data = {}) => ({
  type: 'status', status: 'completed', aloud: true, meta: CARD, ...data,
});

const CASES = [
  ['its words come first, then its tools go on', START,
    [processing(), processing({ content: WORDS }), completed({ content: WORDS })]],
  ['not aloud', { ...START, aloud: false },
    [processing({ aloud: false }), completed({ content: WORDS, aloud: false })]],
  ['no words, but something was done: nothing is played', START,
    [completed({ content: '(updating your memory…)', aloud: false })]],
  ['nothing to say: the next conversation goes under what it stood under', START,
    [processing(), { type: 'gone' }, completed({ content: 'late' })]],
  ['it failed: nothing is said about it', START,
    [processing(), { type: 'status', status: 'failed' }]],
  ['Record before its voice: never spoken, and the conversation goes under it', START,
    [processing(), { type: 'record' }, completed({ content: WORDS })]],
  ['Record while it speaks: silent, and its cards wait in the thread', START,
    [processing({ content: WORDS }), { type: 'record' }, completed({ content: WORDS })]],
  ['Record when all is done', START,
    [completed({ content: WORDS }), { type: 'record' }]],
  ['no answer any more', START, [processing(), { type: 'lost' }]],
  ['after a Stop with words the entry is above it', { ...START, placeId: 21 },
    [{ type: 'gone' }]],
];

test('the phone apps have the same rules after Stop', () => {
  const closings = CASES.map(([name, start, events]) => {
    const closing = createClosing(start);
    const begins = closing.view();
    return {
      name,
      start,
      begins,
      steps: events.map((event) => {
        closing.handle(event);
        return [event, closing.view()];
      }),
    };
  });
  const of = (name) => closings.find((one) => one.name.startsWith(name)).steps;
  const last = (name) => of(name)[of(name).length - 1][1];
  expect(closings[0].begins).toEqual({
    line: true, text: null, meta: null, plays: true, parent: 13, isOver: false,
  });
  expect(of('its words')[1][1]).toMatchObject({ line: true, text: WORDS, plays: true });
  expect(last('its words')).toMatchObject({ line: false, text: WORDS, meta: CARD, parent: 13 });
  expect(last('no words, but')).toMatchObject({ plays: false, meta: CARD });
  expect(last('nothing to say')).toMatchObject({ line: false, text: null, parent: 12, plays: false });
  expect(last('it failed')).toMatchObject({ line: false, text: null, parent: 12 });
  expect(last('Record before')).toMatchObject({ plays: false, text: null, meta: null, parent: 13 });
  expect(last('Record while')).toMatchObject({ plays: false, meta: null, parent: 13 });
  expect(last('after a Stop')).toMatchObject({ parent: 21 });
  keepRecording('closing.json', { closings });
});
