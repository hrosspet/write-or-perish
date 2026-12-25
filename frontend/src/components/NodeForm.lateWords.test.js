// What the person changes in the box while a dictation is still becoming text
// stays (A.247, utils/lateWords, docs/DRAFTS.md): in the real form, with a
// stand-in for the recorder, which reports the recording's text as the server
// sends it: words that come late stand between the others.
import React from 'react';
import { render, screen, fireEvent, act, cleanup } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import NodeForm from './NodeForm';
import { WORDS_AT_THE_END } from '../utils/lateWords';
import { leftDraft, server, startServer } from '../draftServerHarness';

jest.mock('../api', () => ({
  __esModule: true, default: require('../draftServerHarness').api,
}));
const mockUser = {
  id: 1, username: 'ines', craft_mode: true,
  default_privacy_level: 'private', default_ai_usage: 'chat',
};
jest.mock('../contexts/UserContext', () => ({ useUser: () => ({ user: mockUser }) }));
jest.mock('../contexts/ToastContext', () => ({ useToast: () => ({ addToast: jest.fn() }) }));
const mockMics = {};
jest.mock('./StreamingMicButton', () => ({
  __esModule: true,
  default: (props) => { mockMics.last = props; return null; },
}));

beforeEach(() => {
  jest.useFakeTimers();
  localStorage.clear();
  startServer();
});
afterEach(() => {
  cleanup();
  jest.useRealTimers();
});

const HEADING = '# 2026-12-25 07:00:00 Voice note';
const FIRST = 'I walked to the rivr in the morning, before it rained.';
const SECOND = 'Nobody else was there.';
const THIRD = 'Then I met an old friend, and we talked for an hour.';

const settle = () => act(async () => { for (let i = 0; i < 5; i += 1) await Promise.resolve(); });
const pass = async (ms) => { await act(async () => { jest.advanceTimersByTime(ms); }); await settle(); };
const openForm = async () => {
  render(<MemoryRouter><NodeForm onSuccess={jest.fn()} /></MemoryRouter>);
  await settle();
};
const box = () => document.querySelector('form > textarea');
const write = (value) => fireEvent.change(box(), { target: { value } });
const change = (from, to) => write(box().value.replace(from, to));
const record = () => act(async () => { mockMics.last.onRecordingStart(); });
const text = (...words) => words.join('\n\n');
const comes = (...words) => act(async () => { mockMics.last.onTranscriptUpdate(text(...words)); });
const finishes = async (...words) => {
  await act(async () => {
    mockMics.last.onComplete({ sessionId: 's9', content: text(HEADING, ...words) });
  });
  await pass(1000);
};
const note = () => screen.queryByText(WORDS_AT_THE_END);
const saved = () => server.drafts.map(({ content }) => content);
const send = async () => {
  fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  await settle();
};

test('a correction stays while the rest becomes text; it is saved and sent so', async () => {
  await openForm();
  write('Typed before.');
  await record();
  await comes(FIRST, THIRD);
  change('rivr', 'river');
  await comes(FIRST, SECOND, THIRD);
  const corrected = FIRST.replace('rivr', 'river');
  expect(box()).toHaveValue(text('Typed before.', corrected, SECOND, THIRD));
  await finishes(FIRST, SECOND, THIRD, 'And home.');
  const whole = text('Typed before.', HEADING, corrected, SECOND, THIRD, 'And home.');
  expect(box()).toHaveValue(whole);
  expect(note()).toBeNull();
  expect(saved()).toEqual([whole]);
  await send();
  expect(server.entries.map(({ content }) => content)).toEqual([whole]);
});

test('what is typed on meanwhile stays before the words that come next', async () => {
  await openForm();
  await record();
  write('Typed before the first words.');
  await comes(FIRST);
  write(`${box().value} And after them.`);
  await finishes(FIRST, THIRD);
  expect(box()).toHaveValue(
    text(HEADING, 'Typed before the first words.', `${FIRST} And after them.`, THIRD));
  expect(note()).toBeNull();
});

describe('where the text was changed at the place of late words', () => {
  const joined = `${FIRST} ${THIRD}`;
  const late = async () => {
    await openForm();
    await record();
    await comes(FIRST, THIRD);
    change('\n\n', ' ');
    await comes(FIRST, SECOND, THIRD);
  };

  test('they are at the end, and the form says so', async () => {
    await late();
    expect(box()).toHaveValue(text(joined, SECOND));
    expect(screen.getByRole('status')).toHaveTextContent(WORDS_AT_THE_END);
    // Nothing of it changes with the finished text.
    await finishes(FIRST, SECOND, THIRD);
    expect(box()).toHaveValue(text(HEADING, joined, SECOND));
    expect(note()).toBeInTheDocument();
    expect(saved()).toEqual([box().value]);
  });

  test.each([
    ['the next dictation begins', record],
    ['the draft is discarded', () => act(async () => {
      fireEvent.click(screen.getByText('Discard draft'));
    })],
    ['the text is sent', async () => {
      await send();
      server.waiting.shift().arrives();
      await settle();
    }],
  ])('the sentence goes when %s', async (_when, next) => {
    await late();
    await finishes(FIRST, SECOND, THIRD);
    await next();
    expect(note()).toBeNull();
  });
});

test('words that were deleted do not come back', async () => {
  await openForm();
  await record();
  await comes(FIRST);
  write('');
  await comes(FIRST);
  expect(box()).toHaveValue('');
  await comes(FIRST, THIRD);
  expect(box()).toHaveValue(THIRD);
  await finishes(FIRST, THIRD);
  expect(box()).toHaveValue(text(HEADING, THIRD));
  expect(note()).toBeNull();
});

test('somebody who types keeps the cursor at its letter; nobody else gets it', async () => {
  await openForm();
  await record();
  await comes(FIRST, THIRD);
  expect(document.body).toHaveFocus();
  box().focus();
  const at = box().value.indexOf('old friend');
  box().setSelectionRange(at, at + 3);
  await comes(FIRST, SECOND, THIRD);
  expect(box().value.slice(box().selectionStart, box().selectionEnd)).toBe('old');
  box().blur();
  await comes(FIRST, SECOND, THIRD, 'And home.');
  expect(document.body).toHaveFocus();
});

test('a letter typed right after words came does not take them away', async () => {
  await openForm();
  await record();
  // Outside of act, as the server's event arrives: what the box has then is
  // what the next key goes into.
  mockMics.last.onTranscriptUpdate(FIRST);
  expect(box().value).toBe(FIRST);
  write(`${box().value} So`);
  await comes(FIRST, THIRD);
  expect(box()).toHaveValue(text(`${FIRST} So`, THIRD));
});

describe('the draft of the place comes in after the dictation was begun', () => {
  const opens = async () => {
    leftDraft('Yesterday.');
    let answers;
    server.onOpening = (now) => new Promise((resolve) => { answers = () => resolve(now()); });
    await openForm();
    await record();
    return async () => { await act(async () => { answers(); }); await settle(); };
  };
  const older = () => screen.queryByLabelText('Older draft');

  test('before the first words: they go after it', async () => {
    const arrives = await opens();
    await arrives();
    expect(box()).toHaveValue('Yesterday.');
    await comes(FIRST);
    await finishes(FIRST, THIRD);
    expect(box()).toHaveValue(text('Yesterday.', HEADING, FIRST, THIRD));
    expect(saved()).toEqual([box().value]);
  });

  test('after the first words: it is offered below', async () => {
    const arrives = await opens();
    await comes(FIRST);
    await arrives();
    expect(box()).toHaveValue(FIRST);
    expect(older()).toHaveValue('Yesterday.');
    await finishes(FIRST, THIRD);
    expect(box()).toHaveValue(text(HEADING, FIRST, THIRD));
    expect(saved()).toEqual([box().value, 'Yesterday.']);
  });
});
