import {
  entryQuestion, isNewcomer, questionAt, welcomeQuestion, WELCOME_QUESTION,
  EVERYDAY_QUESTION,
} from './entryPrompt';

test('no entry written in Loore yet: the welcome question', () => {
  expect(isNewcomer({ has_own_entries: false })).toBe(true);
  expect(entryQuestion({ has_own_entries: false })).toBe(WELCOME_QUESTION);
  expect(WELCOME_QUESTION).toBe(
    'What brought you to Loore — and what are you hoping to find here?');
});

test('after the first entry: the everyday question', () => {
  expect(entryQuestion({ has_own_entries: true })).toBe(EVERYDAY_QUESTION);
  expect(EVERYDAY_QUESTION).toBe("What's on your mind?");
});

test('no flag (loading, or a response without it): the everyday question', () => {
  expect(isNewcomer(null)).toBe(false);
  expect(isNewcomer(undefined)).toBe(false);
  expect(entryQuestion({ username: 'alice' })).toBe(EVERYDAY_QUESTION);
});

test('an uninvited person: the question their first reflection opens with', () => {
  const question = 'What brought you here, at this point in your life?';
  const fp = { source: 'signup', state: 'running', question: { text: question } };
  expect(entryQuestion({ has_own_entries: false, free_period: fp })).toBe(question);
  expect(welcomeQuestion({ free_period: fp })).toBe(question);
  expect(entryQuestion({ has_own_entries: true, free_period: fp })).toBe(EVERYDAY_QUESTION);
  // An invited person's period, or none: the welcome question as before.
  const invited = { source: 'cohort', state: 'running' };
  expect(entryQuestion({ has_own_entries: false, free_period: invited })).toBe(WELCOME_QUESTION);
  expect(welcomeQuestion(null)).toBe(WELCOME_QUESTION);
});

test('Voice under the node that holds the first question shows that question', () => {
  const question = 'What brought you here, at this point in your life?';
  const user = { free_period: { source: 'signup', question: { text: question, node_id: 12 } } };
  expect(questionAt(user, '12')).toBe(question);
  expect(questionAt(user, 13)).toBeNull();
  expect(questionAt({ free_period: { source: 'cohort' } }, 12)).toBeNull();
  expect(questionAt(null, 12)).toBeNull();
});
