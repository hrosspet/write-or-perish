import {
  boundRefusalMessage, continueRefusalMessage, isStartRefusal, LONGEST_RECORDING_MESSAGE,
  RECORDING_LIMIT_MESSAGE, startFailureMessage, TOO_MANY_RECORDINGS_MESSAGE,
  untranscribedMessage,
} from './recordingLimits';

const refusal = (status, data) => ({ response: { status, data } });

describe('recordingLimits', () => {
  test('audio kept past the length limit has a message; a failure has none', () => {
    expect(untranscribedMessage('recording_too_long')).toMatch(/longer than two hours/);
    expect(untranscribedMessage(undefined)).toBeNull();
    expect(untranscribedMessage('init_parse_failed')).toBeNull();
    // The usage limit does not stop a started recording's transcription (#341).
    expect(untranscribedMessage('monthly_spend_limit_reached')).toBeNull();
  });

  test("why a recording can't be continued: the server's words, or nothing for another failure", () => {
    expect(continueRefusalMessage(refusal(402, {
      error: 'monthly_spend_limit_reached', message: 'Limit reached.',
    }))).toBe('Limit reached.');
    expect(continueRefusalMessage(refusal(429, {
      error: 'Too many.', code: 'too_many_recordings',
    }))).toBe('Too many.');
    expect(continueRefusalMessage(refusal(500, { error: 'boom' }))).toBeNull();
    expect(continueRefusalMessage(new Error('Network Error'))).toBeNull();
  });

  test('past what one recording may hold: the server words, only for the bound', () => {
    const words = 'This recording has reached the longest Loore takes, about four hours, '
      + 'and has stopped. Everything before this is saved.';
    expect(boundRefusalMessage(refusal(400, {
      error: words, code: 'chunk_index_out_of_range',
    }))).toBe(words);
    // Without words: the same text at the four-hour bound, a general one otherwise.
    expect(boundRefusalMessage(refusal(400, { code: 'chunk_index_out_of_range' })))
      .toBe(LONGEST_RECORDING_MESSAGE);
    expect(LONGEST_RECORDING_MESSAGE).toBe(words);
    expect(boundRefusalMessage(refusal(413, { code: 'recording_too_large' })))
      .toBe(RECORDING_LIMIT_MESSAGE);
    expect(boundRefusalMessage(refusal(413, { code: 'chunk_too_large' })))
      .toBe(RECORDING_LIMIT_MESSAGE);
    // A recording refused as a new start is not past its bound; keyed on
    // the code, not the words.
    expect(boundRefusalMessage(refusal(429, { error: 'Too many.', code: 'too_many_recordings' })))
      .toBeNull();
    expect(boundRefusalMessage(refusal(400, { error: words }))).toBeNull();
    expect(boundRefusalMessage(refusal(400, { error: 'Missing chunk_index' }))).toBeNull();
    expect(boundRefusalMessage(new Error('Network Error'))).toBeNull();
  });

  test('the start refusals', () => {
    expect(isStartRefusal(refusal(429, { code: 'too_many_recordings' }))).toBe(true);
    expect(isStartRefusal(refusal(402, { error: 'monthly_spend_limit_reached' }))).toBe(false);
  });
});

test.each([
  ['no answer', new Error('Network Error'),
    "Recording didn't start: Loore can't be reached. Check your connection and try again."],
  ['a server error', refusal(502, '<html>Bad Gateway</html>'),
    "Recording didn't start: Loore can't be reached right now. Try again in a moment."],
  ['too many open recordings', refusal(429, { code: 'too_many_recordings' }),
    TOO_MANY_RECORDINGS_MESSAGE],
  ['still catching up, a 503 in the server\'s words',
    refusal(503, { code: 'usage_catching_up', error: 'Loore is still working.' }),
    'Loore is still working.'],
  ['a refusal in the server\'s words', refusal(410, { error: 'Parent node has been deleted' }),
    'Parent node has been deleted'],
  ['a code with a message', refusal(402, { error: 'no_subscription', message: 'No plan yet.' }),
    'No plan yet.'],
  ['a refusal without words', refusal(401, { error: 'Unauthorized' }),
    "Recording didn't start. Reload the page and try again."],
  ['one without anything', refusal(400), "Recording didn't start. Reload the page and try again."],
])('why a recording did not start: %s', (_what, err, words) => {
  expect(startFailureMessage(err)).toBe(words);
});
