// "Preparing your starting point…" (#698, A.202): after a Yes to "Your
// public tweets are in the Community Archive", the card says the starting
// point is being prepared at once (Loore knew it had material), and the
// profile opens once it is ready and the person is let in. Also after a
// reload while it runs. A failure says so. The tweets alone (no bundle)
// say the profile comes later. With onDone (the no-invitation flow) the
// wait ends at ready, failure, nothing, or the server's wait limit.
import React, { useState } from 'react';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';

let mockUserCtx;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => mockUserCtx,
}));
const mockGet = jest.fn();
const mockPut = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...args) => mockGet(...args),
    put: (...args) => mockPut(...args),
    post: jest.fn(),
  },
}));

// eslint-disable-next-line import/first
import PrefillConsentCard from './PrefillConsentCard';
// eslint-disable-next-line import/first
import StartingPointProgress, { STARTING_POINT_POLL_MS } from './StartingPointProgress';

const ASK = { state: 'ask', kind: 'bundle', profile: true, intentions: true };
const baseUser = {
  username: 'ana', twitter_login: true, twitter_handle: 'ana', approved: false,
  prefill_consent: null, prefilled_handle: null, starting_point: null,
  prefill_offer: ASK,
};

function WithUser({ initial, children }) {
  const [user, setUser] = useState(initial);
  mockUserCtx = { user, setUser };
  return children;
}

const renderAt = (ui, user) => render(
  <MemoryRouter initialEntries={['/beta-thank-you']}>
    <WithUser initial={{ ...baseUser, ...user }}>
      <Routes>
        <Route path="/beta-thank-you" element={ui} />
        <Route path="/profile" element={<div>PROFILE PAGE</div>} />
      </Routes>
    </WithUser>
  </MemoryRouter>,
);

beforeEach(() => {
  mockGet.mockReset();
  mockPut.mockReset();
  jest.useRealTimers();
});

test('a Yes says at once that the starting point is being prepared', async () => {
  mockGet.mockReturnValue(new Promise(() => {}));
  mockPut.mockResolvedValue({ data: { user: {
    ...baseUser, prefill_consent: 'yes', prefill_offer: null,
    starting_point: { status: 'checking', kind: 'bundle' },
  } } });
  renderAt(<PrefillConsentCard />, {});
  fireEvent.click(screen.getByRole('button', { name: 'Yes, fill my account' }));
  expect(await screen.findByText('Preparing your starting point…')).toBeInTheDocument();
  expect(screen.queryByText(/^Noted\./)).toBeNull();
  expect(screen.queryByText(/We'll seed your Loore/)).toBeNull();
});

test('the tweets alone are on their way, and the profile comes later', async () => {
  jest.useFakeTimers();
  mockGet.mockResolvedValue({ data: {
    starting_point: { status: 'ready', kind: 'tweets', profile_later: true },
    approved: true,
  } });
  renderAt(<StartingPointProgress initial="preparing" kind="tweets" />,
    { prefill_consent: 'yes' });
  expect(screen.getByText('Your public tweets are on their way into your Loore. This can take a few minutes.')).toBeInTheDocument();
  await act(async () => { jest.advanceTimersByTime(STARTING_POINT_POLL_MS); });
  jest.useRealTimers();
  expect(await screen.findByText('Your starting point is ready.')).toBeInTheDocument();
  expect(screen.getByText('Your public tweets are in your Loore. Your profile is being drafted from your tweets. It will be ready later today.')).toBeInTheDocument();
  // No profile to open yet.
  expect(screen.queryByText('PROFILE PAGE')).toBeNull();
});

test('on the Account page, a Yes that finds nothing says so', async () => {
  jest.useFakeTimers();
  mockGet.mockResolvedValue({ data: { starting_point: null, approved: true,
                                      prefill_refused: 'nothing_found' } });
  renderAt(<StartingPointProgress initial="checking" />, { prefill_consent: 'yes' });
  await act(async () => { jest.advanceTimersByTime(STARTING_POINT_POLL_MS); });
  jest.useRealTimers();
  expect(await screen.findByText('Loore did not find your tweets in the Community Archive. To bring them in, upload your X archive on the Import page.')).toBeInTheDocument();
  expect(mockGet).toHaveBeenCalledTimes(1);
});

test('after a reload the card still says it is being prepared', () => {
  mockGet.mockReturnValue(new Promise(() => {}));
  renderAt(<PrefillConsentCard />, {
    prefill_consent: 'yes', prefill_offer: null,
    starting_point: { status: 'preparing', done: 2, total: 8, kind: 'bundle' },
  });
  expect(screen.getByRole('status')).toHaveTextContent('Preparing your starting point…');
});

test('when it is ready and the person is let in, the profile opens', async () => {
  jest.useFakeTimers();
  mockGet.mockImplementation((url) => {
    if (url === '/dashboard/starting-point') {
      return Promise.resolve({ data: { starting_point: { status: 'ready', kind: 'bundle' }, approved: true } });
    }
    return Promise.resolve({ data: { user: { ...baseUser, approved: true } } });
  });
  renderAt(<StartingPointProgress />, { starting_point: { status: 'preparing' } });
  await act(async () => { jest.advanceTimersByTime(STARTING_POINT_POLL_MS); });
  jest.useRealTimers();
  expect(await screen.findByText('PROFILE PAGE')).toBeInTheDocument();
  expect(mockGet).toHaveBeenCalledWith('/dashboard', { params: { profile: 0 } });
});

test('a load that failed says so', async () => {
  jest.useFakeTimers();
  mockGet.mockResolvedValue({ data: { starting_point: { status: 'failed' }, approved: false } });
  renderAt(<StartingPointProgress />, {});
  await act(async () => { jest.advanceTimersByTime(STARTING_POINT_POLL_MS); });
  jest.useRealTimers();
  await waitFor(() => expect(screen.getByText("Your starting point isn't ready yet.")).toBeInTheDocument());
  expect(screen.getByText(/We've been alerted and will set it up for you\./)).toBeInTheDocument();
});

test.each([
  ['ready', { status: 'ready', kind: 'bundle' }],
  ['waited out', { status: 'preparing', kind: 'bundle', waited_out: true }],
  ['gone', null],
])('with onDone the wait ends when it is %s, and the user is read again', async (_label, point) => {
  jest.useFakeTimers();
  const fresh = { ...baseUser, approved: true, starting_point: point };
  mockGet.mockImplementation((url) => Promise.resolve(url === '/dashboard/starting-point'
    ? { data: { starting_point: point, approved: true } }
    : { data: { user: fresh } }));
  const onDone = jest.fn();
  renderAt(<StartingPointProgress initial="preparing" kind="bundle" asked onDone={onDone} />, {});
  expect(screen.getByText('Your public tweets and the profile drafted from them are on their way into your Loore. This can take a few minutes.')).toBeInTheDocument();
  await act(async () => { jest.advanceTimersByTime(STARTING_POINT_POLL_MS); });
  jest.useRealTimers();
  await waitFor(() => expect(onDone).toHaveBeenCalledWith(point));
  expect(mockUserCtx.user).toEqual(fresh);
  expect(screen.queryByText('PROFILE PAGE')).toBeNull();
});
