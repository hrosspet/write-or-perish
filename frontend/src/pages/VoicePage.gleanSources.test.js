// Glean's sources on the Voice screen (NEWS_GLEAN_V1, experimental): the
// Glean button under the record button gleans the user's chosen source,
// by its own route, and names it when the user has more than one; then an
// arrow beside the name opens the list of them (Peter, 2026-12-22). A news
// or World risks glean with nothing to read is refused with a toast and
// the screen stays.
let mockUserCtx;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => mockUserCtx,
}));
const mockAddToast = jest.fn();
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: mockAddToast, removeToast: jest.fn() }),
}));
const mockSayRefusal = jest.fn();
jest.mock('../utils/spokenRefusal', () => ({
  ...jest.requireActual('../utils/spokenRefusal'),
  sayRefusal: (...args) => mockSayRefusal(...args),
}));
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
let mockSessionOptions;
let mockPhase;
const mockStop = jest.fn();
jest.mock('../hooks/useVoiceSession', () => ({
  useVoiceSession: (options) => {
    mockSessionOptions = options;
    return {
      phase: mockPhase, isStopping: false, hasError: false, isOnline: true,
      streaming: { isPaused: false, isInterrupted: false, duration: 0 },
      audio: {
        isPlaying: true, pause: jest.fn(), stop: mockStop, play: jest.fn(),
        skipBackward: jest.fn(), skipForward: jest.fn(),
        cumulativeTime: 0, totalDuration: 0, chapterStartTime: () => 0,
        currentAudio: null,
      },
      handleStart: jest.fn(), handleStop: jest.fn(),
      handleContinue: jest.fn(), handleResumeSession: jest.fn(),
      handleCancelProcessing: jest.fn(), setThreadParentId: jest.fn(),
      handleResumeRecording: jest.fn(),
      getThreadParentId: () => mockThreadParent,
    };
  },
}));
let mockThreadParent = null;
// The glean's own poll: what the provider has done so far.
let mockGleanStatus = null;
let mockGleanError = null;
let mockGleanData = null;
const mockPoll = jest.fn();
jest.mock('../hooks/useAsyncTaskPolling', () => ({
  useAsyncTaskPolling: (endpoint, options) => {
    mockPoll(endpoint, options);
    return {
      status: endpoint ? mockGleanStatus : null,
      data: endpoint ? mockGleanData : null,
      error: endpoint ? mockGleanError : null,
    };
  },
}));
jest.mock('../components/OfflineBanner', () => () => null);
jest.mock('../components/ProposalInline', () => () => null);

import React from 'react';
import { render, screen, act, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter, Routes, Route, useParams } from 'react-router-dom';
import VoicePage from './VoicePage';

function NodeStub() {
  const { id } = useParams();
  return <div>{`Thread page ${id}`}</div>;
}

const renderAt = (path, user = {}) => {
  mockUserCtx = {
    user: { username: 'ana', default_ai_usage: 'chat', glean_enabled: true, ...user },
    markHasOwnEntries: jest.fn(),
    setUser: jest.fn((next) => {
      mockUserCtx = { ...mockUserCtx, user: next(mockUserCtx.user) };
      view.rerender(page());
    }),
  };
  const page = () => (
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/voice" element={<VoicePage />} />
        <Route path="/node/:id" element={<NodeStub />} />
      </Routes>
    </MemoryRouter>
  );
  const view = render(page());
  return view;
};

beforeEach(() => {
  mockGet.mockReset();
  mockPost.mockReset();
  mockPut.mockReset();
  mockPut.mockReturnValue(new Promise(() => {}));
  mockStop.mockReset();
  mockPoll.mockReset();
  mockSessionOptions = null;
  mockThreadParent = null;
  mockGleanStatus = null;
  mockGleanError = null;
  mockGleanData = null;
  mockAddToast.mockReset();
  mockSayRefusal.mockReset();
  mockPhase = 'ready';
  mockGet.mockImplementation((url) => {
    if (url === '/drafts/interrupted') return Promise.resolve({ data: [] });
    if (url === '/voice/availability') return Promise.resolve({ data: { allowed: true } });
    return Promise.reject(new Error(`unexpected GET ${url}`));
  });
});


const PEOPLE = { key: 'people', name: 'People' };
const NEWS = { key: 'news', name: 'News' };
const WORLD = { key: 'world_risks', name: 'World risks' };

test('one source: the button reads "Glean" and gleans it', async () => {
  renderAt('/voice?parent=42&glean=1', { glean_sources: [NEWS], glean_source: 'news' });
  await screen.findByText("What's on your mind?");
  mockPost.mockResolvedValue({ data: { prompt_node_id: 56, llm_node_id: 57 } });
  // One source: nothing to choose.
  expect(screen.queryByRole('button', { name: /^Glean source/ })).toBeNull();
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Glean' })); });
  expect(mockPost).toHaveBeenCalledWith('/read/news/from-node/42', {});
});

test('the arrow lists the sources; the chosen one is named, remembered and gleaned', async () => {
  renderAt('/voice?parent=42&glean=1', { glean_sources: [PEOPLE, NEWS, WORLD], glean_source: null });
  await screen.findByText("What's on your mind?");
  const arrow = screen.getByRole('button', { name: 'Glean source: People' });
  // No tooltips on the Voice screen.
  expect(arrow).not.toHaveAttribute('title');
  fireEvent.click(arrow);
  expect(screen.getAllByRole('option').map((o) => o.textContent)).toEqual(
    ['People', 'News', 'World risks']);
  await act(async () => { fireEvent.click(screen.getByRole('option', { name: 'News' })); });
  expect(screen.queryByRole('listbox')).toBeNull();
  expect(mockPut).toHaveBeenCalledWith('/dashboard/user', { glean_source: 'news' });
  // Choosing gleans nothing by itself.
  expect(mockPost).not.toHaveBeenCalled();
  mockPost.mockResolvedValue({ data: { prompt_node_id: 56, llm_node_id: 57 } });
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Glean: News' })); });
  expect(mockPost).toHaveBeenCalledWith('/read/news/from-node/42', {});
  // While it gleans neither half can be pressed.
  expect(screen.getByRole('button', { name: 'Gleaning' })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Glean source: News' })).toBeDisabled();
});

test.each([
  ['people', 'Glean: People', '/read/from-node/42'],
  ['news', 'Glean: News', '/read/news/from-node/42'],
  ['world_risks', 'Glean: World risks', '/read/world-risks/from-node/42'],
])('several sources: the chosen %s is named and gleaned by its route', async (key, label, path) => {
  renderAt('/voice?parent=42&glean=1', { glean_sources: [PEOPLE, NEWS, WORLD], glean_source: key });
  await screen.findByText("What's on your mind?");
  mockPost.mockResolvedValue({ data: { prompt_node_id: 56, llm_node_id: 57 } });
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: label })); });
  expect(mockPost).toHaveBeenCalledWith(path, {});
});

test('no enabled source: no Glean button', async () => {
  renderAt('/voice?parent=42&glean=1', { glean_sources: [], glean_source: null });
  await screen.findByText("What's on your mind?");
  expect(screen.queryByRole('button', { name: /^Glean/ })).toBeNull();
});

test('a news glean with nothing new: a toast, and the screen stays', async () => {
  renderAt('/voice?parent=42&glean=1', { glean_sources: [PEOPLE, NEWS], glean_source: 'news' });
  await screen.findByText("What's on your mind?");
  mockPost.mockResolvedValue({ data: { prompt_node_id: 56, llm_node_id: 57 } });
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Glean: News' })); });
  mockGleanStatus = 'failed';
  mockGleanData = { error_code: 'news_glean_done', error: "You've gleaned through all of today's news." };
  act(() => { mockSessionOptions.onLLMComplete(42, ''); });
  await waitFor(() => expect(mockAddToast).toHaveBeenCalledWith(
    "You've gleaned through all of today's news.", 8000));
  expect(screen.queryByText('Thread page 57')).toBeNull();
  expect(screen.getByRole('button', { name: 'Glean: News' })).toBeInTheDocument();
});
