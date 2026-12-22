// A meeting of Alchemical Mode by voice (A.230): the Voice page opened with
// ?alchemy=<path id> names the book, asks the meeting's question once, and
// hands the walk to the session. On a stopped walk no meeting starts.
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
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...args) => mockGet(...args),
    post: (...args) => mockPost(...args),
    delete: jest.fn(() => Promise.resolve({ data: {} })),
  },
}));
let mockSessionOptions;
let mockPhase;
const mockStop = jest.fn();
const mockResumeSession = jest.fn();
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
      handleContinue: jest.fn(), handleResumeSession: mockResumeSession,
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
import { render, screen, act, fireEvent } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import VoicePage from './VoicePage';
import garden from '../alchemy/__fixtures__/alchemy.json';


let path;
let interrupted;
const renderAt = (address, user = {}) => {
  mockUserCtx = {
    user: { username: 'ana', default_ai_usage: 'chat', alchemy_available: true, ...user },
    markHasOwnEntries: jest.fn(),
  };
  return render(
    <MemoryRouter initialEntries={[address]}>
      <Routes>
        <Route path="/voice" element={<VoicePage />} />
        <Route path="/alchemy" element={<div>Alchemy page</div>} />
        <Route path="/textmode" element={<div>Text mode</div>} />
      </Routes>
    </MemoryRouter>,
  );
};

beforeEach(() => {
  mockGet.mockReset();
  mockPost.mockReset();
  mockSessionOptions = null;
  mockThreadParent = null;
  mockPhase = 'ready';
  mockResumeSession.mockReset();
  interrupted = [];
  path = JSON.parse(JSON.stringify(garden.path));
  mockGet.mockImplementation((url) => {
    if (url === '/drafts/interrupted') return Promise.resolve({ data: interrupted });
    if (url === '/voice/availability') return Promise.resolve({ data: { allowed: true } });
    if (url === '/alchemy') return Promise.resolve({ data: { sources: garden.sources, path } });
    return Promise.reject(new Error(`unexpected GET ${url}`));
  });
});

test('the book is named, the question is about what was tried, and the session gets the walk', async () => {
  renderAt('/voice?alchemy=5');
  expect(await screen.findByText('Keeping a Small Garden')).toBeInTheDocument();
  expect(screen.getByText('What happened with it?')).toBeInTheDocument();
  expect(screen.queryByText("What's on your mind?")).toBeNull();
  expect(mockSessionOptions.alchemy).toBe(5);
  expect(mockGet).toHaveBeenCalledWith('/alchemy', { params: { path: 5 } });
});

test('after the first turn the book stays and the question does not come again', async () => {
  const view = renderAt('/voice?alchemy=5');
  await screen.findByText('Keeping a Small Garden');
  mockThreadParent = 55;
  mockPhase = 'playback';
  act(() => { mockSessionOptions.onLLMComplete(55, 'A reply.'); });
  expect(screen.getByText('Keeping a Small Garden')).toBeInTheDocument();
  expect(view.container.textContent).not.toContain('What happened with it?');
});

test('Text Mode before anything is said goes back to the page', async () => {
  renderAt('/voice?alchemy=5');
  await screen.findByText('Keeping a Small Garden');
  fireEvent.click(screen.getByRole('button', { name: 'Text Mode' }));
  expect(screen.getByText('Alchemy page')).toBeInTheDocument();
});

test.each([
  ['the walk has ended', () => { path.state = 'ended'; }],
  ['the walk is not there', () => { path.id = 6; }],
])('%s: no meeting starts, the page opens', async (_, change) => {
  change();
  renderAt('/voice?alchemy=5');
  expect(await screen.findByText('Alchemy page')).toBeInTheDocument();
});

test('an ordinary Voice session has no book and no walk', async () => {
  renderAt('/voice');
  expect(await screen.findByText("What's on your mind?")).toBeInTheDocument();
  expect(mockSessionOptions.alchemy).toBeNull();
  expect(mockGet.mock.calls.map(([url]) => url)).not.toContain('/alchemy');
});

test('for a person who is not let in the address is an ordinary Voice session', async () => {
  renderAt('/voice?alchemy=5', { alchemy_available: undefined });
  expect(await screen.findByText("What's on your mind?")).toBeInTheDocument();
  expect(mockSessionOptions.alchemy).toBeNull();
});

describe('an interrupted recording', () => {
  const DRAFT = {
    id: 7, session_id: 's1', parent_id: null, label: 'Voice', content: '', chunk_count: 3,
    has_stored_chunks: true, streaming_mime_type: 'audio/webm',
  };
  const goOn = async (draft, address, user) => {
    interrupted = [draft];
    mockResumeSession.mockImplementation(() => { mockPhase = 'recording'; });
    renderAt(address, user);
    fireEvent.click(await screen.findByRole('button', { name: 'Continue recording' }));
    await act(async () => {});
  };

  test.each(['/voice', '/voice?alchemy=9', '/voice?parent=42'])('of a walk goes on in it, opened at %s', async (address) => {
    await goOn({ ...DRAFT, alchemy: 5 }, address);
    expect(mockResumeSession).toHaveBeenCalledWith(expect.objectContaining({ sessionId: 's1', parentId: null, alchemy: 5 }));
    expect(mockSessionOptions.alchemy).toBe(5);
    expect(await screen.findByText('Keeping a Small Garden')).toBeInTheDocument();
  });

  test('of no walk stays an ordinary one, also on the address of a walk', async () => {
    await goOn(DRAFT, '/voice?alchemy=5');
    expect(mockResumeSession.mock.calls[0][0]).not.toHaveProperty('alchemy');
    expect(mockSessionOptions.alchemy).toBeNull();
    expect(screen.queryByText('Keeping a Small Garden')).toBeNull();
  });

  test('under a thread keeps the walk of the address', async () => {
    await goOn({ ...DRAFT, parent_id: 42 }, '/voice?alchemy=5');
    expect(mockSessionOptions.alchemy).toBe(5);
  });

  test('of a walk stopped meanwhile is still finished here, without the name of the book', async () => {
    path.state = 'ended';
    await goOn({ ...DRAFT, alchemy: 5 }, '/voice');
    mockPhase = 'ready';
    act(() => { mockSessionOptions.onEntrySaved({}); });
    expect(screen.queryByText('Alchemy page')).toBeNull();
    expect(screen.queryByText('Keeping a Small Garden')).toBeNull();
  });
});
