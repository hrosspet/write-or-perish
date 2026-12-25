// More is written after Send was pressed and before its answer arrives
// (#1014): in the same form, or in the form closed and opened again. The
// answer belongs to the text that was sent; the changed one stays, as the
// form's text and as its draft, and is an entry (or an edit) of its own.
// The real pages with a stand-in for the server (draftServerHarness).
import React from 'react';
import { render, screen, fireEvent, act, cleanup, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import App from './App';
import { drafts, leftDraft, server, startServer } from './draftServerHarness';

let mockUser;
const mockOwnEntries = jest.fn();
jest.mock('./api', () => ({
  __esModule: true, default: require('./draftServerHarness').api,
}));
jest.mock('./components/ProtectedRoute', () => ({ children }) => children);
jest.mock('./contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser, loading: false, setUser: jest.fn(), markHasOwnEntries: mockOwnEntries }),
}));
jest.mock('./contexts/ToastContext', () => ({
  useToast: () => ({ addToast: jest.fn(), removeToast: jest.fn() }),
}));
jest.mock('./contexts/AudioContext', () => ({
  AudioProvider: ({ children }) => children,
  useAudio: () => ({}),
  useOptionalAudio: () => null,
}));
jest.mock('./hooks/useSessionUpdates', () => ({
  ...jest.requireActual('./hooks/useSessionUpdates'),
  useSessionUpdates: () => [null, () => {}],
}));
jest.mock('./hooks/useSSE', () => ({ useLlmTextStream: () => ({ text: '', done: false }) }));
jest.mock('./components/SpendCapBanner', () => () => null);
jest.mock('./components/DataDeletionBanner', () => () => null);
jest.mock('./components/TermsModal', () => () => null);
jest.mock('./components/UpdatesModal', () => () => null);
jest.mock('./components/SearchModal', () => () => null);
jest.mock('./components/ProfileGenerationWatcher', () => () => null);
jest.mock('./components/MarkdownBody', () => ({ children }) => <div>{children}</div>);
jest.mock('./components/QuotedContent', () => ({ content }) => <div>{content}</div>);
jest.mock('./components/StreamingMicButton', () => ({ __esModule: true, default: () => null }));
jest.mock('./components/ModelSelector', () => () => null);
jest.mock('./components/SpeakerIcon', () => () => null);
jest.mock('./components/DownloadAudioIcon', () => () => null);
jest.mock('./components/NavBar', () => {
  const { Link: To } = require('react-router-dom');
  return () => ['/log', '/textmode', '/node/7'].map((to) => <To key={to} to={to}>{to}</To>);
});
jest.mock('./components/Log', () => ({ onNewEntryClick }) => (
  <button type="button" onClick={onNewEntryClick}>Write new entry</button>
));

beforeAll(() => { Element.prototype.scrollIntoView = () => {}; });
beforeEach(() => {
  jest.useFakeTimers();
  jest.clearAllMocks();
  localStorage.clear();
  startServer();
  mockUser = {
    id: 1, approved: true, username: 'ines', terms_up_to_date: true,
    craft_mode: false, default_ai_usage: 'chat', default_privacy_level: 'private',
    has_own_entries: true,
  };
  jest.spyOn(console, 'error').mockImplementation(() => {});
});
afterEach(() => {
  cleanup();
  console.error.mockRestore();
  jest.useRealTimers();
});

const settle = () => act(async () => { for (let i = 0; i < 5; i += 1) await Promise.resolve(); });
const click = async (element) => { fireEvent.click(element); await settle(); };
const pass = async (ms) => { await act(async () => { jest.advanceTimersByTime(ms); }); await settle(); };
const go = (to) => click(screen.getByRole('link', { name: to }));
const button = (name) => screen.getByRole('button', { name });

// Where a person writes. `form`: what holds its box; `close`, `open`: how the
// form is left and opened again.
const windowed = {
  form: () => screen.queryByRole('dialog'),
  close: () => click(button('Close')),
};
const PLACES = {
  'Write New Entry': {
    ...windowed, start: '/log', place: 'new', open: () => click(button('Write new entry')),
  },
  'Text mode': {
    start: '/textmode', place: 'new', open: () => go('/textmode'), close: () => go('/log'),
  },
  'the reply form of a thread': {
    start: '/node/7', place: 'reply 7', asksItself: true,
    open: () => go('/node/7'), close: () => go('/log'),
  },
  'the Reply window': {
    ...windowed, start: '/node/7', place: 'reply 8', open: () => click(screen.getByTitle('Reply')),
  },
  'an edit': {
    ...windowed,
    start: '/node/7',
    place: 'edit 7',
    edit: true,
    open: async () => {
      await click(screen.getAllByLabelText('More actions')[0]);
      await click(screen.getByText('Edit'));
    },
  },
};
let at; // the place of the test
const form = () => (at.form ? at.form() : document.body);
const box = () => form() && within(form()).queryByRole('textbox');
const write = (value) => fireEvent.change(box(), { target: { value } });
const send = () => click(within(form()).getByRole('button', { name: 'Send' }));
const arrives = async () => { server.waiting.shift().arrives(); await settle(); };
const start = async (name) => {
  at = PLACES[name];
  render(<MemoryRouter initialEntries={[at.start]}><App /></MemoryRouter>);
  await settle();
  await settle();
  if (at.form) await at.open();
};
const saved = () => (at.edit ? server.edits : server.entries).map((one) => one.content);
const notice = () => screen.queryByText(/^What you sent is saved/);

const SENT = 'Good morning.';
const MORE = 'Good morning. It snows.';

describe.each(Object.keys(PLACES))('%s', (name) => {
  beforeEach(async () => {
    await start(name);
    write(SENT);
    await pass(1000);
    expect(drafts(at.place)).toEqual([SENT]);
    await send();
    expect(saved()).toEqual([SENT]);
  });

  // The form still has the changed text, which is a draft and can be sent.
  const staysToBeSent = async () => {
    expect(box()).toHaveValue(MORE);
    expect(notice()).toHaveTextContent(at.edit
      ? 'What you sent is saved. Send saves this change too.'
      : 'What you sent is saved as an entry. Send saves this text as a new one.');
    if (!at.edit) {
      expect(within(notice()).getByRole('link', { name: 'an entry' }))
        .toHaveAttribute('href', `/node/${server.entries[0].id}`);
    }
    expect(drafts(at.place)).toEqual([MORE]);
    await send();
    await arrives();
    expect(saved()).toEqual([SENT, MORE]);
    if (!at.edit) expect(server.entries[1].send_key).not.toBe(server.entries[0].send_key);
    expect(drafts(at.place)).toEqual([]);
    expect(notice()).toBeNull();
  };

  test('more is typed in the same form: it stays, to be sent on its own', async () => {
    write(MORE);
    await arrives();
    // What the page does for a saved text, it does for the first one too.
    expect(server.replies).toEqual(at.asksItself ? [server.entries[0].id] : []);
    if (at.edit) expect(screen.getByText(SENT)).toBeInTheDocument();
    else if (name !== 'the Reply window') expect(mockOwnEntries).toHaveBeenCalled();
    await staysToBeSent();
  });

  test('closed, opened again and changed: it stays, to be sent on its own', async () => {
    await at.close();
    await at.open();
    expect(box()).toHaveValue(SENT);
    write(MORE);
    await arrives();
    await staysToBeSent();
  });

  test('changed, saved and closed before the answer: offered at the next opening', async () => {
    await at.close();
    await at.open();
    write(MORE);
    await pass(1000);
    await at.close();
    await arrives();
    expect(drafts(at.place)).toEqual([MORE]);
  });

  test('the last letters, typed right before the form is closed, are saved', async () => {
    write(MORE);
    await at.close();
    await settle();
    expect(drafts(at.place)).toEqual([MORE]);
    await arrives();
    expect(drafts(at.place)).toEqual([MORE]);
  });

  test('closed and opened again unchanged: the page goes on, no draft is left', async () => {
    await at.close();
    await at.open();
    await arrives();
    expect(drafts(at.place)).toEqual([]);
    expect(notice()).toBeNull();
    if (at.form) expect(box()).toBeNull();
    else expect(box()).toHaveValue('');
  });

  test('opened again and emptied: the page goes on, no draft is left', async () => {
    await at.close();
    await at.open();
    write('');
    await arrives();
    expect(drafts(at.place)).toEqual([]);
    expect(notice()).toBeNull();
    if (at.form) expect(box()).toBeNull();
  });

  test('refused: the changed text stays, and nothing is said to be saved', async () => {
    write(MORE);
    server.waiting.shift().fails();
    await pass(1000);
    expect(box()).toHaveValue(MORE);
    expect(notice()).toBeNull();
    expect(drafts(at.place)).toEqual([MORE]);
  });

  test('"Discard draft" then takes only the changed text', async () => {
    write(MORE);
    await arrives();
    await click(within(form()).getByRole('button', { name: 'Discard draft' }));
    expect(drafts(at.place)).toEqual([]);
    expect(notice()).toBeNull();
    expect(box()).toHaveValue(at.edit ? SENT : '');
  });
});
