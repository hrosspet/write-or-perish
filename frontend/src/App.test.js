import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import App from './App';

// Only the routing table is under test: stub every page and shell piece.
jest.mock('./components/ProtectedRoute', () => ({ children }) => children);
jest.mock('./pages/ProfilePage', () => () => <div>profile-page</div>);
jest.mock('./pages/ArtifactsPage', () => () => <div>artifacts-page</div>);
jest.mock('./pages/ConfirmAccountDeletionPage', () => () => <div>confirm-deletion-page</div>);
jest.mock('./pages/AccountDeletedPage', () => () => <div>account-deleted-page</div>);
jest.mock('./pages/AccountRestorePage', () => () => <div>account-restore-page</div>);
jest.mock('./pages/SubscribePage', () => () => <div>subscribe-page</div>);
const APPROVED = { id: 1, approved: true, username: 'u' };
let mockUser = APPROVED;
jest.mock('./contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser, loading: false }),
}));
afterEach(() => { mockUser = APPROVED; });
jest.mock('./contexts/AudioContext', () => ({
  AudioProvider: ({ children }) => children,
  useAudio: () => ({}),
}));
jest.mock('./hooks/useSessionUpdates', () => ({
  ...jest.requireActual('./hooks/useSessionUpdates'),
  useSessionUpdates: () => [[], () => {}],
}));
jest.mock('./hooks/useNodePrefetch', () => () => ({ pending: null, openNode: () => {}, cancel: () => {} }));
jest.mock('./api', () => ({
  __esModule: true,
  default: { get: jest.fn(() => Promise.resolve({ data: {} })), post: jest.fn() },
}));
jest.mock('./components/MarkdownBody', () => () => null);
jest.mock('./components/NavBar',() => () => null);
jest.mock('./components/SpendCapBanner', () => () => null);
jest.mock('./components/DataDeletionBanner', () => () => null);
// The stub user has not accepted the current terms, so the dialog is up.
jest.mock('./components/TermsModal', () => () => <div>terms-modal</div>);
jest.mock('./components/UpdatesModal', () => () => null);
jest.mock('./components/SearchModal', () => ({ scope }) => <div data-testid="search">{scope}</div>);
jest.mock('./components/NodeFormModal', () => () => null);
jest.mock('./components/ProfileGenerationWatcher', () => () => null);

function Where() {
  return <div data-testid="where">{useLocation().pathname}</div>;
}

const renderAt = (path) =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <App />
      <Where />
    </MemoryRouter>
  );

test('/artifacts/profile redirects to the profile page', () => {
  renderAt('/artifacts/profile');
  expect(screen.getByTestId('where').textContent).toBe('/profile');
  expect(screen.getByText('profile-page')).toBeTruthy();
});

test('/profile still renders the profile page', () => {
  renderAt('/profile');
  expect(screen.getByText('profile-page')).toBeTruthy();
});

test('other artifact kinds still use the artifacts page', () => {
  renderAt('/artifacts/memory');
  expect(screen.getByTestId('where').textContent).toBe('/artifacts/memory');
  expect(screen.getByText('artifacts-page')).toBeTruthy();
});

// #440: the legal pages are public routes, and the terms dialog stays off
// them, so its links (opened in a new tab) can be read before agreeing.
test('/terms and /privacy render the legal pages without the terms dialog over them', () => {
  window.scrollTo = () => {};
  const { unmount } = renderAt('/terms');
  expect(screen.getByRole('heading', { level: 1, name: 'Terms of Service' })).toBeTruthy();
  expect(screen.queryByText('terms-modal')).toBeNull();
  unmount();
  renderAt('/privacy');
  expect(screen.getByRole('heading', { level: 1, name: 'Privacy Policy' })).toBeTruthy();
  expect(screen.queryByText('terms-modal')).toBeNull();
});

// A deletion started from the dialog is confirmed from the emailed link,
// on a page the dialog doesn't cover.
test('the account deletion pages have no terms dialog over them', () => {
  for (const [path, page] of [
    ['/confirm-account-deletion?token=abc', 'confirm-deletion-page'],
    ['/account-deleted', 'account-deleted-page'],
    ['/account-restore', 'account-restore-page'],
  ]) {
    const { unmount } = renderAt(path);
    expect(screen.getByText(page)).toBeTruthy();
    expect(screen.queryByText('terms-modal')).toBeNull();
    unmount();
  }
});

test('elsewhere the terms dialog shows while the terms are not accepted', () => {
  renderAt('/profile');
  expect(screen.getByText('terms-modal')).toBeTruthy();
});

// Payments on, an account not let in sees only the subscribe page (#438);
// the legal pages still open, without the terms dialog over them (#440).
test('an account not let in reaches the legal pages, without the terms dialog', () => {
  window.scrollTo = () => {};
  mockUser = {
    ...APPROVED, payments_enabled: true, subscription: { state: 'none' },
  };
  const { unmount } = renderAt('/terms');
  expect(screen.getByRole('heading', { level: 1, name: 'Terms of Service' })).toBeTruthy();
  expect(screen.queryByText('terms-modal')).toBeNull();
  unmount();
  renderAt('/profile');
  expect(screen.getByText('subscribe-page')).toBeTruthy();
  expect(screen.getByText('terms-modal')).toBeTruthy();
});

// The search shortcut works on every system (the pages name "⌘K" on Apple
// systems and "Ctrl+K" elsewhere, utils/searchShortcut), also with Caps
// Lock on; Shift+K is left alone. Only once the terms are accepted.
describe('the search shortcut', () => {
  beforeEach(() => { mockUser = { ...APPROVED, terms_up_to_date: true }; });

  test('not before the terms are accepted', () => {
    mockUser = APPROVED;
    renderAt('/profile');
    fireEvent.keyDown(window, { metaKey: true, key: 'k' });
    expect(screen.queryByTestId('search')).toBeNull();
  });

  test.each([
    ['Cmd+K', { metaKey: true, key: 'k' }],
    ['Ctrl+K', { ctrlKey: true, key: 'k' }],
    ['Ctrl+K with Caps Lock on', { ctrlKey: true, key: 'K' }],
  ])('%s opens search', (_name, keys) => {
    renderAt('/profile');
    expect(screen.queryByTestId('search')).toBeNull();
    fireEvent.keyDown(window, keys);
    expect(screen.getByTestId('search').textContent).toBe('archive');
  });

  test('on References it searches references', () => {
    window.history.pushState({}, '', '/references');
    renderAt('/profile');
    fireEvent.keyDown(window, { metaKey: true, key: 'k' });
    expect(screen.getByTestId('search').textContent).toBe('external');
    window.history.pushState({}, '', '/');
  });

  test('Shift+K and a plain K do not', () => {
    renderAt('/profile');
    fireEvent.keyDown(window, { metaKey: true, shiftKey: true, key: 'K' });
    fireEvent.keyDown(window, { key: 'k' });
    expect(screen.queryByTestId('search')).toBeNull();
  });
});
