// The live call once had a page of its own (docs/LIVE-CALL.md). Its address
// leads to the Voice page, in the thread it named.
import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import App from './App';

const mockUser = { id: 1, approved: true, username: 'u', terms_up_to_date: true };
jest.mock('./components/ProtectedRoute', () => ({ children }) => children);
jest.mock('./contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser, loading: false, setUser: () => {}, markHasOwnEntries: () => {} }),
}));
jest.mock('./contexts/AudioContext', () => ({
  AudioProvider: ({ children }) => children, useAudio: () => ({}),
}));
jest.mock('./hooks/useSessionUpdates', () => ({
  ...jest.requireActual('./hooks/useSessionUpdates'), useSessionUpdates: () => [null, () => {}],
}));
jest.mock('./api', () => ({
  __esModule: true,
  default: { get: () => Promise.resolve({ data: {} }), post: () => Promise.resolve({ data: {} }) },
}));
jest.mock('./components/MarkdownBody', () => () => null);
jest.mock('./components/NavBar', () => () => null);
jest.mock('./components/SpendCapBanner', () => () => null);
jest.mock('./components/DataDeletionBanner', () => () => null);
jest.mock('./components/TermsModal', () => () => null);
jest.mock('./components/UpdatesModal', () => () => null);
jest.mock('./components/SearchModal', () => () => null);
jest.mock('./components/ProfileGenerationWatcher', () => () => null);
const mockWhere = () => {
  const { pathname, search } = useLocation();
  return <p>{`Voice at ${pathname}${search}`}</p>;
};
jest.mock('./pages/VoicePage', () => () => mockWhere());

test.each([
  ['/call', '/voice'],
  ['/call?node=7', '/voice?parent=7'],
  ['/call?node=x', '/voice'],
])('%s leads to %s', async (from, to) => {
  render(<MemoryRouter initialEntries={[from]}><App /></MemoryRouter>);
  expect(await screen.findByText(`Voice at ${to}`)).toBeInTheDocument();
});
