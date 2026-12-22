// /alchemy (A.230) is a page only for those the user payload lets in; for
// everyone else it goes where an unknown address goes.
let mockUser = null;
const mockUserReaders = new Set();
jest.mock('./contexts/UserContext', () => {
  const { useSyncExternalStore } = jest.requireActual('react');
  const subscribe = (reader) => {
    mockUserReaders.add(reader);
    return () => mockUserReaders.delete(reader);
  };
  const setUser = (next) => {
    mockUser = typeof next === 'function' ? next(mockUser) : next;
    mockUserReaders.forEach((reader) => reader());
  };
  return {
    useUser: () => ({
      user: useSyncExternalStore(subscribe, () => mockUser),
      loading: false, setUser, markHasOwnEntries: () => {}, reloadUser: () => {},
    }),
  };
});
jest.mock('./contexts/ThemeContext', () => ({
  useTheme: () => ({ theme: 'dark', toggleTheme: () => {} }),
}));
jest.mock('./contexts/AudioContext', () => ({
  AudioProvider: ({ children }) => children,
  useAudio: () => ({}),
}));
let mockUpdates = null;
jest.mock('./hooks/useSessionUpdates', () => ({
  ...jest.requireActual('./hooks/useSessionUpdates'),
  useSessionUpdates: () => [mockUpdates, () => {}],
}));
let mockAskProviders = false;
jest.mock('./hooks/useBothProvidersQuestion', () => ({
  useBothProvidersQuestion: () => [mockAskProviders, () => {}],
}));
jest.mock('./hooks/useNodePrefetch', () => ({
  __esModule: true,
  default: () => ({ pending: null, openNode: () => {}, cancel: () => {} }),
  peekPrefetchedNode: () => null,
  prefetchNode: () => () => {},
  takePrefetchedNode: () => null,
}));
jest.mock('./api', () => ({
  __esModule: true,
  default: {
    get: () => new Promise(() => {}),
    post: () => new Promise(() => {}),
  },
}));
jest.mock('./components/TermsModal', () => () => <div role="dialog" aria-label="Terms">terms</div>);
jest.mock('./components/UpdatesModal', () => () => <div role="dialog" aria-label="Updates">updates</div>);
jest.mock('./components/BothProvidersDialog', () => () => <div role="dialog" aria-label="Providers">providers</div>);
jest.mock('./pages/HomePage', () => () => <div>home-page</div>);
jest.mock('./pages/AlchemyPage', () => () => <div>alchemy-page</div>);
jest.mock('./components/MarkdownBody', () => () => null);
jest.mock('./components/NodeDetailWrapper', () => () => <div>thread-page</div>);
jest.mock('./components/Log', () => () => <div>log-page</div>);
jest.mock('./pages/VoicePage', () => () => <div>voice-page</div>);
jest.mock('./pages/SubscribePage', () => () => <div>subscribe-page</div>);
jest.mock('./components/NavBar', () => () => null);
jest.mock('./components/SpendCapBanner', () => () => null);
jest.mock('./components/DataDeletionBanner', () => () => null);
jest.mock('./components/SearchModal', () => () => null);
jest.mock('./components/NodeFormModal', () => () => null);
jest.mock('./components/ProfileGenerationWatcher', () => () => null);

import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import App from './App';

const renderAt = (path, extra) => {
  mockUser = { id: 5, username: 'ana', approved: true, terms_up_to_date: true, ...extra };
  return render(<MemoryRouter initialEntries={[path]}><App /></MemoryRouter>);
};

test('let in: the page', () => {
  renderAt('/alchemy', { alchemy_available: true });
  expect(screen.getByText('alchemy-page')).toBeInTheDocument();
});

test('not let in: as an unknown address', () => {
  const { unmount } = renderAt('/alchemy', {});
  expect(screen.queryByText('alchemy-page')).toBeNull();
  expect(screen.getByText('home-page')).toBeInTheDocument();
  unmount();
  renderAt('/no-such-page', {});
  expect(screen.getByText('home-page')).toBeInTheDocument();
});
