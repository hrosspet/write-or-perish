// Glean's sources on the thread page (NEWS_GLEAN_V1, experimental): one
// Glean group [Glean: News ▾ | model ▾] instead of separate buttons.
// - With the experiment's fields absent it is exactly the old Glean
//   button (no caret, "Glean", the tweets' route).
// - With one enabled source there is no caret and the button reads
//   "Glean"; with two or three the name carries the source and a caret
//   opens the list of sources with what is waiting in each.
// - Choosing a source saves it (PUT glean_source) and relabels the button.
// - Each source posts to its own route.
// - Under a glean's reply the group repeats that reply's source.
// - The separate "Glean news" button is gone.
// - A World risks reply shows its window line with "via Sentinel".
const mockGet = jest.fn();
const mockPost = jest.fn();
const mockPut = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...args) => mockGet(...args),
    post: (...args) => mockPost(...args),
    put: (...args) => mockPut(...args),
    delete: jest.fn(() => Promise.resolve({ data: {} })),
  },
}));

let mockUser;
const mockSetUser = jest.fn();
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser, setUser: mockSetUser }),
}));
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: () => {}, removeToast: () => {} }),
}));
const mockTextStream = jest.fn();
jest.mock('../hooks/useSSE', () => ({
  useLlmTextStream: (...args) => mockTextStream(...args),
}));

jest.mock('./MarkdownBody', () => ({ children }) => <div>{children}</div>);
jest.mock('./NodeForm', () => () => null);
jest.mock('./NodeFormModal', () => () => null);
jest.mock('./ModelSelector', () => ({ purpose }) => (
  <button type="button" data-testid={`${purpose || 'chat'}-model-picker`} />
));
jest.mock('./SpeakerIcon', () => () => null);
jest.mock('./DownloadAudioIcon', () => () => null);
jest.mock('./SemanticNeighbors', () => () => null);
jest.mock('./FeedPicks', () => () => null);
jest.mock('./NodeFooter', () => ({ children }) => <div>{children}</div>);
jest.mock('./QuotedContent', () => ({ content }) => <div>{content}</div>);

import React from 'react';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import NodeDetailWrapper from './NodeDetailWrapper';

const PEOPLE = { key: 'people', name: 'People' };
const NEWS = { key: 'news', name: 'News' };
const WORLD = { key: 'world_risks', name: 'World risks' };

const BASE_USER = { id: 1, username: 'ana', craft_mode: false, is_admin: true, glean_enabled: true };
const withSources = (sources, chosen) => ({
  ...BASE_USER, glean_sources: sources, glean_source: chosen || sources[0].key,
});

// An entry in a Reflect thread: the top-right Glean group.
const ENTRY = {
  id: 20, username: 'ana', user: { id: 1, username: 'ana' }, user_id: 1, node_type: 'user',
  content: 'I keep going back and forth on the battery idea.',
  ai_usage: 'chat', privacy_level: 'private',
  ancestors: [], children: [], child_count: 0,
  in_read_thread: false, read_reply_above: false, glean_thread: false,
};

const VOICE_ROOT = {
  id: 10, username: 'ana', user_id: 1, node_type: 'user', content: '',
  is_system_prompt: true, prompt_key: 'voice', ai_usage: 'chat',
  privacy_level: 'private', child_count: 1,
};
const NEWS_PROMPT = {
  id: 31, username: 'ana', user_id: 1, node_type: 'user', content: '',
  is_system_prompt: true, prompt_key: 'read_news', ai_usage: 'chat',
  privacy_level: 'private', child_count: 1,
};

// A finished news glean's reply in a thread started from the Glean card:
// the action row's group.
const NEWS_REPLY = {
  id: 32, node_type: 'llm', llm_model: 'gpt-5.6-luna',
  user: { id: 3, username: 'gpt-5.6-luna' }, user_id: 3, parent_user_id: 1,
  content: 'Two worth your time.', llm_task_status: 'completed',
  tool_calls_meta: [{ name: '_live' }],
  glean_source: 'news',
  news_window: { articles: 600, steps: 2, step1: 'score', shortlisted: 120, sent: 120,
                 with_text: 80, description_only: 40, cut: 0, failed_batches: 0 },
  ai_usage: 'chat', privacy_level: 'private',
  ancestors: [VOICE_ROOT, NEWS_PROMPT],
  children: [], child_count: 0,
  in_read_thread: false, read_reply_above: false, glean_thread: true,
};

const WORLD_REPLY = {
  ...NEWS_REPLY,
  id: 33,
  glean_source: 'world_risks',
  news_window: undefined,
  world_risks_window: {
    articles: 410, shortlisted: 90, sent: 90, step1: 'score', failed_batches: 0,
    digest_date: '2026-12-02', via: 'Sentinel', site: 'https://monitor.sentinel-team.org',
  },
  ancestors: [VOICE_ROOT, { ...NEWS_PROMPT, prompt_key: 'read_world_risks' }],
};

beforeAll(() => {
  Element.prototype.scrollIntoView = () => {};
});

let routes;
beforeEach(() => {
  routes = { '/nodes/20': ENTRY, '/nodes/32': NEWS_REPLY, '/nodes/33': WORLD_REPLY };
  mockGet.mockReset();
  mockPost.mockReset();
  mockPut.mockReset();
  mockSetUser.mockReset();
  mockTextStream.mockReset();
  mockTextStream.mockReturnValue({ text: '', done: false });
  localStorage.clear();
  mockGet.mockImplementation((url) => {
    if (url.endsWith('/llm-status')) return new Promise(() => {});
    if (url.endsWith('/resolve-quotes')) {
      return Promise.resolve({ data: { quotes: {}, external_quotes: {}, has_quotes: false } });
    }
    if (url === '/read/sources') {
      return Promise.resolve({ data: { sources: [
        { key: 'people', name: 'People', waiting: 'tweets, last day' },
        { key: 'news', name: 'News', waiting: '635 articles, last day' },
        { key: 'world_risks', name: 'World risks', waiting: '410 items from Sentinel' },
      ] } });
    }
    if (url in routes) return Promise.resolve({ data: routes[url] });
    return Promise.reject(new Error(`unexpected GET ${url}`));
  });
  mockPost.mockResolvedValue({ data: { prompt_node_id: 40, llm_node_id: 41 } });
  mockPut.mockResolvedValue({ data: {} });
  jest.spyOn(console, 'error').mockImplementation(() => {});
});

afterEach(() => {
  console.error.mockRestore();
});

const renderAt = (path) => render(
  <MemoryRouter initialEntries={[path]}>
    <Routes>
      <Route path="/node/:id" element={<NodeDetailWrapper />} />
    </Routes>
  </MemoryRouter>,
);

const caret = () => screen.queryByRole('button', { name: /^Glean source:/ });

describe('the experiment off (no source fields)', () => {
  test('the old single Glean button, no caret, the tweets route', async () => {
    mockUser = { ...BASE_USER, is_admin: false };
    renderAt('/node/20');
    await screen.findByText(/battery idea/);
    expect(screen.queryByRole('button', { name: 'Glean news' })).toBeNull();
    expect(caret()).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Glean' }));
    expect(mockPost).toHaveBeenCalledWith('/read/from-node/20', { model: undefined });
  });

  test('an old news entry offers no Glean button', async () => {
    // A read_news prompt made while the experiment was on: with it off it
    // is an ordinary prompt, as on main.
    mockUser = { ...BASE_USER, is_admin: false };
    routes['/nodes/31'] = {
      ...NEWS_PROMPT, user: { id: 1, username: 'ana' }, content: 'News prompt.',
      ancestors: [], children: [], child_count: 0,
      in_read_thread: false, read_reply_above: false, glean_thread: false,
    };
    renderAt('/node/31');
    await screen.findByText(/News prompt/);
    expect(screen.queryByRole('button', { name: /^Glean/ })).toBeNull();
    expect(mockPost).not.toHaveBeenCalled();
  });

  test('no Glean at all with Glean off', async () => {
    mockUser = { ...BASE_USER, glean_enabled: false };
    renderAt('/node/20');
    await screen.findByText(/battery idea/);
    expect(screen.queryByRole('button', { name: /^Glean/ })).toBeNull();
  });
});

describe('the group with its sources', () => {
  test('one source: plain "Glean", no caret, its own route', async () => {
    mockUser = withSources([NEWS]);
    renderAt('/node/20');
    await screen.findByText(/battery idea/);
    expect(caret()).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Glean' }));
    expect(mockPost).toHaveBeenCalledWith('/read/news/from-node/20', { model: undefined });
  });

  test('none enabled: no Glean group', async () => {
    mockUser = { ...BASE_USER, glean_sources: [], glean_source: null };
    renderAt('/node/20');
    await screen.findByText(/battery idea/);
    expect(screen.queryByRole('button', { name: /^Glean/ })).toBeNull();
  });

  test('two sources: the name carries the source and a caret lists both', async () => {
    mockUser = withSources([PEOPLE, NEWS], 'news');
    renderAt('/node/20');
    await screen.findByText(/battery idea/);
    expect(screen.getByRole('button', { name: 'Glean: News' })).toBeInTheDocument();
    fireEvent.click(caret());
    const list = await screen.findByRole('listbox', { name: 'Glean source' });
    const rows = within(list).getAllByRole('option');
    expect(rows.map((r) => r.textContent.replace(/\s+/g, ' ').trim())).toEqual(
      expect.arrayContaining([expect.stringMatching(/^People/), expect.stringMatching(/^News/)]),
    );
    expect(rows).toHaveLength(2);
    expect(within(list).getByRole('option', { selected: true })).toHaveTextContent('News');
    // What is waiting comes from the light endpoint.
    expect(await within(list).findByText('635 articles, last day')).toBeInTheDocument();
    expect(mockGet).toHaveBeenCalledWith('/read/sources');
  });

  test('three sources: all three rows', async () => {
    mockUser = withSources([PEOPLE, NEWS, WORLD], 'people');
    renderAt('/node/20');
    await screen.findByText(/battery idea/);
    expect(screen.getByRole('button', { name: 'Glean: People' })).toBeInTheDocument();
    fireEvent.click(caret());
    const list = await screen.findByRole('listbox', { name: 'Glean source' });
    expect(within(list).getAllByRole('option')).toHaveLength(3);
    expect(await within(list).findByText('410 items from Sentinel')).toBeInTheDocument();
  });

  test('choosing a row saves it and relabels the button, which then gleans it', async () => {
    mockUser = withSources([PEOPLE, NEWS, WORLD], 'people');
    renderAt('/node/20');
    await screen.findByText(/battery idea/);
    fireEvent.click(caret());
    const list = await screen.findByRole('listbox', { name: 'Glean source' });
    fireEvent.click(within(list).getByRole('option', { name: /World risks/ }));
    expect(mockPut).toHaveBeenCalledWith('/dashboard/user', { glean_source: 'world_risks' });
    expect(screen.queryByRole('listbox')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Glean: World risks' }));
    expect(mockPost).toHaveBeenCalledWith('/read/world-risks/from-node/20', { model: undefined });
  });

  test('the keyboard opens the list and chooses', async () => {
    mockUser = withSources([PEOPLE, NEWS], 'people');
    renderAt('/node/20');
    await screen.findByText(/battery idea/);
    fireEvent.keyDown(caret(), { key: 'ArrowDown' });
    const list = await screen.findByRole('listbox', { name: 'Glean source' });
    fireEvent.keyDown(list, { key: 'ArrowDown' });
    fireEvent.keyDown(list, { key: 'Enter' });
    expect(mockPut).toHaveBeenCalledWith('/dashboard/user', { glean_source: 'news' });
    expect(screen.getByRole('button', { name: 'Glean: News' })).toBeInTheDocument();
  });

  test.each([
    ['people', '/read/from-node/20'],
    ['news', '/read/news/from-node/20'],
    ['world_risks', '/read/world-risks/from-node/20'],
  ])('the chosen source %s posts to its route', async (key, path) => {
    mockUser = withSources([PEOPLE, NEWS, WORLD], key);
    renderAt('/node/20');
    await screen.findByText(/battery idea/);
    fireEvent.click(screen.getByRole('button', { name: /^Glean: / }));
    expect(mockPost).toHaveBeenCalledWith(path, { model: undefined });
  });

  test('"Glean for this reflection" gleans the chosen source', async () => {
    mockUser = withSources([PEOPLE, NEWS], 'news');
    renderAt('/node/20');
    await screen.findByText(/battery idea/);
    fireEvent.click(screen.getAllByRole('button', { name: 'More actions' }).at(-1));
    fireEvent.click(screen.getByRole('button', { name: 'Glean for this reflection' }));
    expect(mockPost).toHaveBeenCalledWith('/read/news/from-node/20', { model: undefined });
  });
});

describe('under a glean reply', () => {
  test('"Glean again" repeats the reply\'s source, not the remembered one', async () => {
    mockUser = withSources([PEOPLE, NEWS], 'people');
    renderAt('/node/32');
    await screen.findByText(/Two worth your time/);
    const button = screen.getByRole('button', { name: 'Glean: News' });
    fireEvent.click(button);
    expect(mockPost).toHaveBeenCalledWith('/read/news/from-node/32', { model: undefined });
  });

  test('a World risks reply: its window line, via Sentinel, linked', async () => {
    mockUser = withSources([PEOPLE, NEWS, WORLD], 'people');
    renderAt('/node/33');
    await screen.findByText(/Two worth your time/);
    expect(screen.getByText(/410 items of the digest of 2026-12-02/)).toBeInTheDocument();
    const link = screen.getByRole('link', { name: 'via Sentinel' });
    expect(link).toHaveAttribute('href', 'https://monitor.sentinel-team.org');
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    expect(screen.getByRole('button', { name: 'Glean: World risks' })).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText(/articles of the last day/)).toBeNull());
  });
});
