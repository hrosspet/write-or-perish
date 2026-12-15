// Each Admin tab has its own address, /admin/<tab> (Peter, 2026-12-08:
// "reloading on Cohorts tab stays on cohorts"). Loading an address opens
// its tab; a press on a tab changes the address (Back returns); the bare
// /admin, an unknown name, and a tab that is not shown (Cohorts with
// COHORT_V1 off, Subscriptions with payments off) open the default tab.
const mockGet = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...args) => mockGet(...args),
    post: jest.fn(() => Promise.resolve({ data: {} })),
    put: jest.fn(() => Promise.resolve({ data: {} })),
  },
}));
let mockUser = null;
jest.mock('../contexts/UserContext', () => ({ useUser: () => ({ user: mockUser }) }));
// The tabs' own contents are their own files' tests.
jest.mock('./AdminCohorts', () => ({
  __esModule: true,
  default: ({ onShowActivity }) => (
    <button type="button" onClick={() => onShowActivity('ada')}>cohorts-content</button>
  ),
}));
jest.mock('./AdminSubscriptions', () => ({
  __esModule: true, default: () => <div>subscriptions-content</div>,
}));
jest.mock('./AdminUnclaimedAccounts', () => ({ __esModule: true, default: () => null }));
jest.mock('./AdminPrefillBundles', () => ({ __esModule: true, default: () => null }));

import React from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import AdminPanel, { adminTabFromAddress, adminTabPath, DEFAULT_ADMIN_TAB } from './AdminPanel';

const ANSWERS = {
  '/admin/users': { users: [], allowed_plans: [] },
  '/admin/signup_email': { enabled: true },
  '/admin/activity': { days: [], users: [] },
  '/admin/feedback': { feedback: [] },
  '/admin/polls': { polls: [] },
};

function Probe() {
  const location = useLocation();
  const navigate = useNavigate();
  return (
    <>
      <div data-testid="address">{location.pathname}</div>
      <button type="button" onClick={() => navigate(-1)}>back</button>
    </>
  );
}

async function renderAt(address) {
  await act(async () => {
    render(
      <MemoryRouter initialEntries={[address]}>
        <Routes>
          <Route path="/admin/:tab?" element={<><AdminPanel /><Probe /></>} />
        </Routes>
      </MemoryRouter>,
    );
  });
}

const shownTab = () => screen.getByRole('heading', { level: 1 }).textContent;
const address = () => screen.getByTestId('address').textContent;
const press = async (name) => {
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name }));
  });
};

beforeEach(() => {
  mockGet.mockReset();
  mockGet.mockImplementation((url) => Promise.resolve({ data: ANSWERS[url] || {} }));
  // COHORT_V1 on: the current user carries a `cohort` key.
  mockUser = { id: 1, username: 'founder', is_admin: true, cohort: null, payments_enabled: false };
});

test('the bare /admin opens the default tab', async () => {
  await renderAt('/admin');
  expect(shownTab()).toBe('Users');
  expect(address()).toBe('/admin');
});

test.each([
  ['/admin/users', 'Users'],
  ['/admin/activity', 'Activity'],
  ['/admin/feedback', 'Feedback'],
  ['/admin/polls', 'Polls'],
])('loading %s opens %s', async (path, label) => {
  await renderAt(path);
  expect(shownTab()).toBe(label);
  expect(address()).toBe(path);
});

test('reloading on Cohorts stays on Cohorts, loaded lazily', async () => {
  await renderAt('/admin/cohorts');
  expect(shownTab()).toBe('Cohorts');
  expect(await screen.findByRole('button', { name: 'cohorts-content' })).toBeInTheDocument();
});

test('Subscriptions has its address while payments are on', async () => {
  mockUser = { ...mockUser, payments_enabled: true };
  await renderAt('/admin/subscriptions');
  expect(shownTab()).toBe('Subscriptions');
  expect(screen.getByText('subscriptions-content')).toBeInTheDocument();
});

test('before the payment provider is live there is no Subscriptions tab', async () => {
  // The Beta's rules apply (payments_enabled) but no payment can be taken
  // (payments_open false): the subscriptions, discount codes and
  // referrals live at the payment provider, and their routes answer 404.
  mockUser = { ...mockUser, payments_enabled: true, payments_open: false };
  await renderAt('/admin/subscriptions');
  expect(shownTab()).toBe('Users');
  expect(screen.queryByRole('button', { name: 'Subscriptions' })).toBeNull();
  expect(mockGet).not.toHaveBeenCalledWith('/admin/subscriptions');
});

test('a press on a tab changes the address, and Back returns', async () => {
  await renderAt('/admin');
  await press('Cohorts');
  expect(address()).toBe('/admin/cohorts');
  expect(shownTab()).toBe('Cohorts');
  await press('Activity');
  expect(address()).toBe('/admin/activity');
  expect(shownTab()).toBe('Activity');
  await press('back');
  expect(address()).toBe('/admin/cohorts');
  expect(shownTab()).toBe('Cohorts');
  await press('back');
  expect(address()).toBe('/admin');
  expect(shownTab()).toBe('Users');
});

test('a press on the open tab adds no history entry', async () => {
  await renderAt('/admin');
  await press('Activity');
  await press('Activity');
  expect(address()).toBe('/admin/activity');
  await press('back');
  expect(address()).toBe('/admin');
});

test("Cohorts' way to the Activity tab moves the address there", async () => {
  await renderAt('/admin/cohorts');
  await press('cohorts-content');
  expect(address()).toBe('/admin/activity');
  expect(shownTab()).toBe('Activity');
});

test('an unknown name opens the default tab', async () => {
  await renderAt('/admin/nonsense');
  expect(shownTab()).toBe('Users');
});

test("Cohorts' address with COHORT_V1 off opens the default tab", async () => {
  mockUser = { id: 1, username: 'founder', is_admin: true, payments_enabled: false };
  await renderAt('/admin/cohorts');
  expect(shownTab()).toBe('Users');
  expect(screen.queryByRole('button', { name: 'Cohorts' })).toBeNull();
  expect(screen.queryByText('cohorts-content')).toBeNull();
});

test("Subscriptions' address with payments off opens the default tab", async () => {
  await renderAt('/admin/subscriptions');
  expect(shownTab()).toBe('Users');
  expect(screen.queryByText('subscriptions-content')).toBeNull();
});

test('the address helpers', () => {
  const tabs = [{ key: 'users' }, { key: 'cohorts' }];
  expect(DEFAULT_ADMIN_TAB).toBe('users');
  expect(adminTabPath('cohorts')).toBe('/admin/cohorts');
  expect(adminTabFromAddress('cohorts', tabs)).toBe('cohorts');
  expect(adminTabFromAddress(undefined, tabs)).toBe('users');
  expect(adminTabFromAddress('activity', tabs)).toBe('users');
});
