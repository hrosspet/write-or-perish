// The two pages of Introductions in the app (docs/INTRODUCTIONS.md):
// /introduction/<token> is public and stands alone, for whoever has the
// link; /introductions is behind the sign-in like every page of the app.
import React from 'react';
import { render, screen, act } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import api from './api';
import App from './App';
import { isLetterPath } from './hooks/useSessionUpdates';
import { opensBeforeStart } from './utils/freePeriod';

let mockUser;
jest.mock('./contexts/UserContext', () => ({
  useUser: () => ({
    user: mockUser, loading: false, setUser: () => {}, markHasOwnEntries: () => {}, reloadUser: () => Promise.resolve(),
  }),
}));
jest.mock('./contexts/ThemeContext', () => ({
  useTheme: () => ({ theme: 'dark', toggleTheme: () => {} }),
}));
jest.mock('./contexts/AudioContext', () => ({
  AudioProvider: ({ children }) => children,
  useAudio: () => ({}),
}));
jest.mock('./hooks/useNodePrefetch', () => () => ({ pending: null, openNode: () => {}, cancel: () => {} }));
jest.mock('./api', () => ({
  __esModule: true,
  default: { get: jest.fn(), post: jest.fn() },
}));
jest.mock('./components/MarkdownBody', () => () => null);
jest.mock('./components/NavBar', () => () => <nav>the-bar</nav>);
jest.mock('./components/TermsModal', () => () => <div>the-terms</div>);
jest.mock('./components/UpdatesModal', () => () => null);
jest.mock('./components/SearchModal', () => () => null);
jest.mock('./components/NodeFormModal', () => () => null);
jest.mock('./components/ProfileGenerationWatcher', () => () => null);
jest.mock('./pages/IntroductionsPage', () => () => <div>introductions-page</div>);

const Where = () => <div data-testid="where">{useLocation().pathname}</div>;
async function renderAt(path) {
  render(<MemoryRouter initialEntries={[path]}><App /><Where /></MemoryRouter>);
  await act(async () => {});
}
const LETTER = {
  sender: { name: 'Marek Oduya', handle: '' }, title: '', message: 'Hello', for_them: '', posts: [], answered: null,
};

beforeEach(() => {
  api.get.mockReset();
  api.get.mockImplementation((path) => (path === '/introductions/page/abc'
    ? Promise.resolve({ data: LETTER }) : new Promise(() => {})));
});

test.each([
  ['nobody signed in', null],
  ['a user with terms to accept', { id: 1, username: 'ana', approved: true, terms_up_to_date: false }],
  ['somebody not let in yet', { id: 2, username: 'sam', approved: false, terms_up_to_date: true }],
])('/introduction/<token> is the letter and nothing else: %s', async (_, user) => {
  mockUser = user;
  await renderAt('/introduction/abc');
  expect(screen.getByRole('heading', { name: 'Marek Oduya wrote to you' })).toBeInTheDocument();
  expect(screen.queryByText('the-bar')).toBeNull();
  expect(screen.queryByText('the-terms')).toBeNull();
  expect(api.get.mock.calls).toEqual([['/introductions/page/abc']]);
  expect(screen.getByTestId('where')).toHaveTextContent('/introduction/abc');
});

test('/introductions is the page for a signed-in user, with the bar', async () => {
  mockUser = { id: 1, username: 'ana', approved: true, terms_up_to_date: true, introductions_available: true };
  await renderAt('/introductions');
  expect(screen.getByText('introductions-page')).toBeInTheDocument();
  expect(screen.getByText('the-bar')).toBeInTheDocument();
});

test('/introductions is not there for nobody', async () => {
  mockUser = null;
  await renderAt('/introductions');
  expect(screen.queryByText('introductions-page')).toBeNull();
});

test('no dialog of the app opens over the letter', () => {
  expect(isLetterPath('/introduction/abc')).toBe(true);
  expect(isLetterPath('/introductions')).toBe(false);
  expect(opensBeforeStart('/introduction/abc')).toBe(true);
  expect(opensBeforeStart('/introductions')).toBe(false);
});
