import {
  entryQuestion, firstQuestionWaits, isNewcomer, questionAt, welcomeQuestion, WELCOME_QUESTION,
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

test('an uninvited person: the first sentence of the question their first reflection opens with', () => {
  const question = 'What brought you here, at this point in your life?';
  const fp = { source: 'signup', state: 'running',
    question: { text: `${question} Take a moment to look back.`, lead: question } };
  expect(entryQuestion({ has_own_entries: false, free_period: fp })).toBe(question);
  expect(welcomeQuestion({ free_period: fp })).toBe(question);
  expect(entryQuestion({ has_own_entries: true, free_period: fp })).toBe(EVERYDAY_QUESTION);
  // An invited person's period, or none: the welcome question as before.
  const invited = { source: 'cohort', state: 'running' };
  expect(entryQuestion({ has_own_entries: false, free_period: invited })).toBe(WELCOME_QUESTION);
  expect(welcomeQuestion(null)).toBe(WELCOME_QUESTION);
});

test('the first question waits until the person has written something', () => {
  const user = (q, over = {}) => ({ has_own_entries: false, free_period: {
    source: 'signup', state: 'running', question: { text: 'Q?', pending: false, node_id: null, ...q }, ...over } });
  expect(firstQuestionWaits(user({ pending: true }))).toBe(true);
  // Its thread was opened and left unanswered: that one opens again.
  expect(firstQuestionWaits(user({ node_id: 12 }))).toBe(true);
  // Skipped on the phone, or no AI on the account.
  expect(firstQuestionWaits(user({}))).toBe(false);
  expect(firstQuestionWaits({ ...user({ pending: true }), has_own_entries: true })).toBe(false);
  expect(firstQuestionWaits(user({ pending: true }, { source: 'cohort' }))).toBe(false);
  expect(firstQuestionWaits(user({ pending: true }, { state: 'not_started' }))).toBe(false);
  // The thread was opened, then the account was set to No AI: the cards do
  // what they always do.
  expect(firstQuestionWaits({ ...user({ node_id: 12 }), default_ai_usage: 'none' })).toBe(false);
  expect(firstQuestionWaits({ ...user({ node_id: 12 }), default_ai_usage: 'chat' })).toBe(true);
  expect(firstQuestionWaits(null)).toBe(false);
});

test('Voice under the node that holds the first question: that question, and whether Loore says it', () => {
  const question = 'What brought you here, at this point in your life?';
  const user = { free_period: { source: 'signup', question: { text: question, node_id: 12 } } };
  expect(questionAt(user, '12')).toEqual({ text: question, spoken: false });
  user.free_period.question.audio = '/api/free-period/question.mp3?v=k';
  expect(questionAt(user, 12)).toEqual({ text: question, spoken: true });
  expect(questionAt(user, 13)).toBeNull();
  expect(questionAt({ free_period: { source: 'cohort' } }, 12)).toBeNull();
  expect(questionAt(null, 12)).toBeNull();
});
