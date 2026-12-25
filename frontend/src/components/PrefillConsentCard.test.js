// "Your public tweets are in the Community Archive" (A.202): asked only
// when Loore found material for the person's X account, with the words for
// what a Yes brings in; never when it found nothing.
import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

let mockUserCtx;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => mockUserCtx,
}));
jest.mock('../api', () => ({
  __esModule: true,
  default: { get: jest.fn(() => new Promise(() => {})), put: jest.fn(), post: jest.fn() },
}));

// eslint-disable-next-line import/first
import PrefillConsentCard from './PrefillConsentCard';

const user = (offer, over = {}) => ({
  username: 'ana', twitter_login: true, twitter_handle: 'ana',
  prefill_consent: null, starting_point: null, prefill_offer: offer, ...over,
});

const show = (u) => {
  mockUserCtx = { user: u, setUser: jest.fn() };
  return render(<MemoryRouter><PrefillConsentCard /></MemoryRouter>);
};

test.each([
  ['a bundle with a profile and intentions',
   { state: 'ask', kind: 'bundle', profile: true, intentions: true },
   'Loore can start from them. Your tweets come into your account as private entries that no other user can read, together with a profile and a list of intentions Loore has drafted from them. Should Loore fill your account with them?'],
  ['a bundle with a profile only',
   { state: 'ask', kind: 'bundle', profile: true, intentions: false },
   'Loore can start from them. Your tweets come into your account as private entries that no other user can read, together with a profile Loore has drafted from them. Should Loore fill your account with them?'],
  ['the tweets alone',
   { state: 'ask', kind: 'tweets', profile: false, intentions: false },
   'Loore can start from them. Your tweets come into your account as private entries that no other user can read, and Loore drafts your profile from them. Should Loore fill your account with them?'],
  // An account that has a profile already (it holds writing of its own;
  // Peter, 2026-12-15): the import's hand-off rebuilds that profile,
  // reading all the writing.
  ['the tweets alone, for an account with a profile',
   { state: 'ask', kind: 'tweets', profile: false, intentions: false, has_profile: true },
   'Loore can start from them. Your tweets come into your account as private entries that no other user can read. Loore takes them into account when it next updates your profile. Should Loore fill your account with them?'],
])('%s', (_label, offer, body) => {
  show(user(offer));
  expect(screen.getByRole('heading', { name: 'Your public tweets are in the Community Archive' }))
    .toBeInTheDocument();
  expect(screen.getByText(body)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Yes, fill my account' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Not now' })).toBeInTheDocument();
  expect(screen.getByText('You can change your answer later on your Account page.')).toBeInTheDocument();
  expect(screen.getByText('While you wait')).toBeInTheDocument();
});

test.each([
  ['nothing found', null],
  ['still looking', { state: 'checking' }],
])('not asked when %s, also to an X sign-in', (_label, offer) => {
  const { container } = show(user(offer));
  expect(container).toBeEmptyDOMElement();
});

test('no old words anywhere', () => {
  show(user({ state: 'ask', kind: 'tweets' }));
  expect(screen.queryByText(/seed/i)).toBeNull();
  expect(screen.queryByText(/Start from what you've already written/)).toBeNull();
});
