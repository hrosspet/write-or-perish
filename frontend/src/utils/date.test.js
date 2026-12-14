import {
  formatDate, formatDateTime, formatDay, formatYmd,
} from './date';

describe('date helpers', () => {
  test('formatYmd zero-pads month and day', () => {
    expect(formatYmd(new Date(2026, 0, 5))).toBe('2026/01/05');
  });

  test('formatDate renders "Mon D, YYYY" for non-recent dates', () => {
    expect(formatDate('2024-03-07T12:00:00Z', { relative: false })).toMatch(/^Mar [78], 2024$/);
  });

  test('formatDate keeps relative wording for today', () => {
    expect(formatDate(new Date())).toBe('today');
  });

  test('formatDateTime renders yyyy/mm/dd HH:MM without seconds', () => {
    expect(formatDateTime(new Date(2026, 8, 12, 9, 5, 30))).toBe('2026/09/12 09:05');
  });

  test('formatDay is the date alone, month first, with a fallback', () => {
    expect(formatDay(new Date(2026, 11, 14, 9, 5))).toBe('Dec 14, 2026');
    expect(formatDay(new Date())).not.toBe('today');
    expect(formatDay(null, '?')).toBe('?');
    expect(formatDay('not a date', '?')).toBe('?');
  });

  test('a time without a zone marker is read as UTC', () => {
    const local = formatDateTime(new Date(Date.UTC(2026, 11, 14, 9, 5)));
    expect(formatDateTime('2026-12-14T09:05:00')).toBe(local);
  });

  test('empty input returns the fallback', () => {
    expect(formatDate(null, { fallback: 'default' })).toBe('default');
    expect(formatDateTime('')).toBe('');
  });
});
