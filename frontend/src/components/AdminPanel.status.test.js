// The Users tab's Status cell and "new" marker (#697). Payments on: an
// account the admin blocked says so, and an account made in the last week
// is marked new (no email announces a sign-up then); payments off: Active
// or Inactive, as before.
jest.mock('../api', () => ({
  __esModule: true,
  default: { get: jest.fn(), post: jest.fn(), put: jest.fn() },
}));
jest.mock('../contexts/UserContext', () => ({ useUser: () => ({}) }));

import {
  NEW_ACCOUNT_DAYS, intentionsInFlightLabel, isNewAccount, statusLabel,
} from './AdminPanel';

test('an intentions run under way names its phase (A.161)', () => {
  expect(intentionsInFlightLabel({ state: 'generating', run: { phase: 'windows' } }))
    .toBe('⏳ intentions run · windows');
  expect(intentionsInFlightLabel({ state: 'generating', run: {} }))
    .toBe('⏳ intentions run · starting');
  // A batch of the earlier one-call path, submitted before the deploy.
  expect(intentionsInFlightLabel({ state: 'generating', batch: { batch_id: 'b-1' } }))
    .toBe('⏳ intentions batch');
});

test('payments on: Active, Blocked, Inactive', () => {
  expect(statusLabel({ approved: true, blocked: false }, true)).toBe('Active');
  expect(statusLabel({ approved: false, blocked: true }, true)).toBe('Blocked');
  expect(statusLabel({ approved: false, blocked: false }, true)).toBe('Inactive');
});

test('payments on: an account the spam mark holds (#713)', () => {
  expect(statusLabel({ approved: false, blocked: false, held_as_spam: true }, true))
    .toBe('Held (spam)');
  // Blocked and marked: Blocked, with its Unblock button.
  expect(statusLabel({ approved: false, blocked: true, held_as_spam: true }, true))
    .toBe('Blocked');
});

test('control: payments off, as before', () => {
  expect(statusLabel({ approved: true }, false)).toBe('Active');
  expect(statusLabel({ approved: false }, false)).toBe('Inactive');
});

test('new: made in the last week', () => {
  const now = Date.parse('2026-11-13T12:00:00Z');
  const day = 86400 * 1000;
  expect(NEW_ACCOUNT_DAYS).toBe(7);
  expect(isNewAccount({ created_at: new Date(now - 2 * day).toISOString() }, now)).toBe(true);
  expect(isNewAccount({ created_at: new Date(now - 8 * day).toISOString() }, now)).toBe(false);
  expect(isNewAccount({ created_at: null }, now)).toBe(false);
});

test('payments on: a new account held for approval reads Waiting', () => {
  expect(statusLabel({ approved: false, blocked: false, waits_for_approval: true }, true))
    .toBe('Waiting');
  expect(statusLabel({ approved: true, waits_for_approval: false }, true)).toBe('Active');
  expect(statusLabel({ approved: false, blocked: true, waits_for_approval: false }, true))
    .toBe('Blocked');
});
