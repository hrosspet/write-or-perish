// /clipper-privacy: the Loore Clipper's privacy page, which its Chrome Web
// Store listing links to. Public like /terms: it opens signed out, with no
// navigation bar and no terms dialog, and shows the contact address and
// Google's Limited Use statement word for word as its last paragraph.
let mockUser = null;
jest.mock('./contexts/UserContext', () => ({
  useUser: () => ({
    user: mockUser, loading: false, setUser: () => {},
    markHasOwnEntries: () => {}, reloadUser: () => {},
  }),
}));
jest.mock('./contexts/AudioContext', () => ({
  AudioProvider: ({ children }) => children,
  useAudio: () => ({}),
}));
jest.mock('./hooks/useSessionUpdates', () => ({
  ...jest.requireActual('./hooks/useSessionUpdates'),
  useSessionUpdates: () => [null, () => {}],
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
jest.mock('./components/NavBar', () => () => <nav>nav-bar</nav>);
jest.mock('./components/TermsModal', () => () => (
  <div role="dialog" aria-label="Terms">terms</div>));
jest.mock('./components/MarkdownBody', () => () => null);
jest.mock('./components/SpendCapBanner', () => () => null);
jest.mock('./components/DataDeletionBanner', () => () => null);
jest.mock('./components/UpdatesModal', () => () => null);
jest.mock('./components/SearchModal', () => () => null);
jest.mock('./components/NodeFormModal', () => () => null);
jest.mock('./components/ProfileGenerationWatcher', () => () => null);
jest.mock('./components/LandingPage', () => () => <div>landing-page</div>);
jest.mock('./components/LoginPage', () => () => <div>login-page</div>);

import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import App from './App';
import clipperPrivacy from './legal/clipperPrivacy';

// Google's required sentence, as the Chrome Web Store asks for it.
const LIMITED_USE = 'The use of information received from the Loore Clipper '
  + 'adheres to the Chrome Web Store User Data Policy, including the Limited '
  + 'Use requirements.';

function Where() {
  return <div data-testid="where">{useLocation().pathname}</div>;
}

const renderAt = (path) => render(
  <MemoryRouter initialEntries={[path]}>
    <App />
    <Where />
  </MemoryRouter>,
);

beforeEach(() => {
  mockUser = null;
  window.scrollTo = jest.fn();
});

test('signed out, /clipper-privacy shows the page itself, with no navigation bar', () => {
  renderAt('/clipper-privacy');
  expect(screen.getByTestId('where').textContent).toBe('/clipper-privacy');
  expect(screen.getByRole('heading', { level: 1, name: clipperPrivacy.heading })).toBeInTheDocument();
  expect(screen.queryByText('landing-page')).toBeNull();
  expect(screen.queryByText('login-page')).toBeNull();
  expect(screen.queryByText('nav-bar')).toBeNull();
  expect(document.title).toBe(clipperPrivacy.documentTitle);
});

test('it gives the contact address as a mail link', () => {
  renderAt('/clipper-privacy');
  const contact = screen.getByRole('link', { name: 'info@loore.org' });
  expect(contact).toHaveAttribute('href', 'mailto:info@loore.org');
});

test("Google's Limited Use statement is there word for word, as the last paragraph", () => {
  const { container } = renderAt('/clipper-privacy');
  const paragraphs = container.querySelectorAll('p');
  expect(paragraphs[paragraphs.length - 1].textContent).toBe(LIMITED_USE);
});

test('every section of the text is shown, under its heading', () => {
  renderAt('/clipper-privacy');
  for (const section of clipperPrivacy.sections.filter((s) => s.heading)) {
    expect(screen.getByRole('heading', { level: 2, name: section.heading })).toBeInTheDocument();
  }
});

test('the page names no price, subscription or Beta', () => {
  const { container } = renderAt('/clipper-privacy');
  expect(container.textContent).not.toMatch(/[$€£]|\bprice|subscri|\bBeta\b/i);
});

test('a trailing slash opens the same page', () => {
  renderAt('/clipper-privacy/');
  expect(screen.getByRole('heading', { level: 1, name: clipperPrivacy.heading })).toBeInTheDocument();
});

test('signed in with the terms not yet accepted: the page, and no terms dialog over it', () => {
  mockUser = { id: 5, username: 'mara', approved: true, terms_up_to_date: false };
  renderAt('/clipper-privacy');
  expect(screen.getByRole('heading', { level: 1, name: clipperPrivacy.heading })).toBeInTheDocument();
  expect(screen.queryByRole('dialog', { name: 'Terms' })).toBeNull();
  expect(screen.queryByText('nav-bar')).toBeNull();
});
