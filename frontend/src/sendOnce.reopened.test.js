// Send on a slow connection, the form closed and opened again while the
// first press is under way (#1008, docs/SEND-ONCE.md): the new form shows
// the draft, the first answer then takes the draft and the stored key away,
// and Send in the new form still is the same press. The real pages with a
// small stand-in for the server, which saves by key as the real one does.
// The same with the text changed meanwhile: changedAfterSend.test.js.
import React from 'react';
import { render, screen, fireEvent, act, cleanup } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import App from './App';

const mockUser = {
  id: 1, approved: true, username: 'ines', terms_up_to_date: true,
  craft_mode: false, default_ai_usage: 'chat', default_privacy_level: 'private',
  has_own_entries: true,
};
jest.mock('./components/ProtectedRoute', () => ({ children }) => children);
jest.mock('./contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser, loading: false, setUser: jest.fn(), markHasOwnEntries: jest.fn() }),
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

// The stand-in: drafts by place, entries by key and text, automatic replies.
let mockServer;
const mockAnswer = (data) => Promise.resolve({ data });
const mockPlace = (url) => new URLSearchParams(url.split('?')[1]).get('parent_id') || 'new';
jest.mock('./api', () => ({
  __esModule: true,
  default: {
    get: (url) => {
      if (url.startsWith('/drafts/?')) {
        const content = mockServer.drafts[mockPlace(url)];
        return content === undefined
          ? Promise.reject({ response: { status: 404, data: {} } })
          : mockAnswer({ id: 3, content, updated_at: '2026-12-24T06:00:00' });
      }
      const node = /^\/nodes\/(\d+)$/.exec(url);
      if (node && node[1] === '7') {
        return mockAnswer({
          id: 7, node_type: 'user', llm_model: null, content: 'above',
          user: { id: 1, username: 'ines' }, user_id: 1, ai_usage: 'chat',
          privacy_level: 'private', ancestors: [], children: [], child_count: 0,
        });
      }
      return new Promise(() => {}); // the new entry's page: slow
    },
    post: (url, body) => {
      if (url === '/drafts/') {
        mockServer.drafts[body.parent_id || 'new'] = body.content;
        return mockAnswer({ id: 3, updated_at: '2026-12-24T06:00:00' });
      }
      const llm = /^\/nodes\/(\d+)\/llm$/.exec(url);
      if (llm) {
        mockServer.replies.push(llm[1]);
        return mockServer.reply();
      }
      if (url !== '/nodes/' && url !== '/textmode/start') return new Promise(() => {});
      const same = (e) => e.key === body.send_key && e.content === body.content;
      if (!mockServer.entries.some(same)) {
        mockServer.entries.push({ id: 30 + mockServer.entries.length, key: body.send_key, content: body.content });
      }
      const { id } = mockServer.entries.find(same);
      const data = url === '/nodes/' ? { id, tip_id: id, privacy_level: 'private' } : { user_node_id: id };
      return new Promise((resolve) => { mockServer.waiting.push(() => resolve({ data })); });
    },
    put: () => new Promise(() => {}),
    delete: (url) => {
      delete mockServer.drafts[mockPlace(url)];
      return mockAnswer({});
    },
  },
}));

beforeAll(() => { Element.prototype.scrollIntoView = () => {}; });
beforeEach(() => {
  localStorage.clear();
  mockServer = {
    drafts: {}, entries: [], replies: [], waiting: [], reply: () => new Promise(() => {}),
  };
  jest.spyOn(console, 'error').mockImplementation(() => {});
});
afterEach(() => {
  cleanup();
  console.error.mockRestore();
});

const click = (name) => act(async () => { fireEvent.click(name); });
const go = (to) => click(screen.getByRole('link', { name: to }));
const box = () => screen.queryByRole('textbox');
const write = (value) => fireEvent.change(box(), { target: { value } });
const send = () => act(async () => { fireEvent.submit(box().closest('form')); });
const arrives = () => act(async () => { mockServer.waiting.shift()(); });

const plus = () => click(screen.getByRole('button', { name: 'Write new entry' }));
// `after`: what the first answer makes of the form opened again.
const newEntry = {
  start: '/log', place: 'new', open: plus, after: 'closed',
  reopen: async () => { await click(screen.getByRole('button', { name: 'Close' })); await plus(); },
};
const PLACES = {
  'Write New Entry': newEntry,
  // Open until the reply it asks for is answered.
  'Write New Entry without Agentic Reply': {
    ...newEntry, after: 'open', agentic: false, asksItself: true,
  },
  'the reply form of a thread': {
    start: '/node/7', place: '7', open: () => {}, after: 'emptied', asksItself: true,
    reopen: async () => { await go('/log'); await go('/node/7'); },
  },
  'Text mode': {
    start: '/textmode', place: 'new', open: () => {}, after: 'emptied',
    reopen: async () => { await go('/log'); await go('/textmode'); },
  },
};

describe.each(Object.keys(PLACES))('%s', (name) => {
  const { start, place, open, reopen, after, asksItself, agentic } = PLACES[name];
  const sentAndReopened = async () => {
    if (agentic === false) localStorage.setItem('loore_agentic_reply', 'false');
    await act(async () => {
      render(<MemoryRouter initialEntries={[start]}><App /></MemoryRouter>);
    });
    await open();
    write('Good morning.');
    mockServer.drafts[place] = 'Good morning.'; // autosaved
    await send();
    expect(mockServer.entries).toHaveLength(1);
    await reopen();
    expect(box()).toHaveValue('Good morning.');
  };

  test('the first answer comes, then Send: one entry, one reply asked for', async () => {
    await sentAndReopened();
    await arrives();
    expect(mockServer.drafts).toEqual({});
    expect(localStorage.getItem(`loore_send_key:${place}`)).toBeNull();
    if (after === 'closed') {
      // The page is the same one: the answer closes its dialog.
      expect(box()).toBeNull();
    } else if (after === 'emptied') {
      // The entry is there: the form lets go of the same text.
      expect(box()).toHaveValue('');
    } else {
      expect(box()).toHaveValue('Good morning.');
      await send();
      await arrives();
    }
    expect(mockServer.entries).toHaveLength(1);
    expect(mockServer.replies).toHaveLength(asksItself ? 1 : 0);
  });

  test('Send, then both answers: one entry, one reply asked for', async () => {
    await sentAndReopened();
    await send();
    await arrives();
    await arrives();
    expect(mockServer.entries).toHaveLength(1);
    expect(mockServer.replies).toHaveLength(asksItself ? 1 : 0);
  });

  test.each([
    ['changed', () => write('Good morning, again.')],
    ['emptied and written again', () => { write(''); write('Good morning.'); }],
    ['discarded and written again', async () => {
      await click(screen.getByText('Discard draft'));
      write('Good morning.');
    }],
  ])('text %s is a new entry', async (_how, change) => {
    await sentAndReopened();
    await change();
    await send();
    expect(mockServer.entries).toHaveLength(2);
  });
});
