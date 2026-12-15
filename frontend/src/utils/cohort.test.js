// First letters' helpers (utils/cohort.js): the kept code, the pages the
// profile banner stays off, the letter's own path, and the server's
// sentences.
import {
  claimRefusalIsFinal, rememberCohortCode, pendingCohortCode, forgetCohortCode,
  COHORT_CODE_MAX_AGE_DAYS, errorSentence, forgetCohortOnSignOut,
  isConversationPage, letterPath, letterShown, markLetterShown,
} from './cohort';

const CODE = 'Q2xvY2tfY29kZV9mb3JfdGVzdGluZzEy';

describe('the kept code', () => {
  beforeEach(() => window.localStorage.clear());

  test('is kept, read, and forgotten; separately from a referral invite', () => {
    expect(rememberCohortCode(CODE)).toBe(true);
    expect(pendingCohortCode()).toBe(CODE);
    expect(window.localStorage.getItem('loore:invite')).toBeNull();
    forgetCohortCode();
    expect(pendingCohortCode()).toBeNull();
  });

  test('a malformed code is refused, an old one dropped', () => {
    expect(rememberCohortCode('no spaces allowed')).toBe(false);
    rememberCohortCode(CODE, 0);
    expect(pendingCohortCode(COHORT_CODE_MAX_AGE_DAYS * 86400000 + 1)).toBeNull();
  });

  test('every refusal drops it (it can\'t succeed for this account); a server or network error keeps it', () => {
    expect(claimRefusalIsFinal(404)).toBe(true);
    expect(claimRefusalIsFinal(409)).toBe(true);
    expect(claimRefusalIsFinal(403)).toBe(true);
    expect(claimRefusalIsFinal(500)).toBe(false);
    expect(claimRefusalIsFinal(undefined)).toBe(false);
  });

  test('signing out forgets the code', () => {
    rememberCohortCode(CODE);
    forgetCohortOnSignOut();
    expect(pendingCohortCode()).toBeNull();
  });
});

test('the letter is marked as shown per invitation and part', () => {
  window.localStorage.clear();
  expect(letterShown(CODE, 'public')).toBe(false);
  markLetterShown(CODE, 'public');
  expect(letterShown(CODE, 'public')).toBe(true);
  expect(letterShown(CODE, 'private')).toBe(false);
  expect(letterShown('another', 'public')).toBe(false);
});

test('the conversation pages and the letter\'s own path', () => {
  expect(isConversationPage('/voice')).toBe(true);
  expect(isConversationPage('/node/12')).toBe(true);
  expect(isConversationPage('/log')).toBe(false);
  expect(letterPath('a/b')).toBe('/invitation/a%2Fb');
});

test('errorSentence shows the server\'s sentence, never an app-wide code', () => {
  const err = (data) => ({ response: { data } });
  expect(errorSentence(err({ error: 'This invitation is no longer open.', code: 'cohort_not_open' })))
    .toBe('This invitation is no longer open.');
  expect(errorSentence(err({ error: 'subscription_required', message: 'Loore needs a subscription.' })))
    .toBe('Loore needs a subscription.');
  expect(errorSentence({})).toBe('That did not work. Try again.');
  // The free period's code (#849): its sentence, never the code.
  expect(errorSentence(err({ error: 'free_period_not_started',
    message: 'Start your free period to open the rest of Loore.' })))
    .toBe('Start your free period to open the rest of Loore.');
});
