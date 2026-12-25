import {
  boundRefusalMessage, continueRefusalMessage, isStartRefusal, LONGEST_RECORDING_MESSAGE,
  RECORDING_LIMIT_MESSAGE, untranscribedMessage,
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
