import {
  formatDate, formatDateTime, formatDay, formatDayMonthYear, formatYmd,
} from './date';

describe('date helpers', () => {
  test('formatYmd zero-pads month and day', () => {
    expect(formatYmd(new Date(2026, 0, 5))).toBe('2026/01/05');
  });

  // Day first (the first-visit stories, 2026-12-14).
  test('formatDayMonthYear reads day, short English month, year', () => {
    expect(formatDayMonthYear(new Date(2026, 11, 14))).toBe('14 Dec 2026');
    expect(formatDayMonthYear(new Date(2026, 0, 5))).toBe('5 Jan 2026');
  });

  test('formatDate renders "D Mon YYYY" for non-recent dates', () => {
    expect(formatDate('2024-03-07T12:00:00Z', { relative: false })).toMatch(/^[78] Mar 2024$/);
    expect(formatDate(new Date(2026, 11, 14, 9, 5), { relative: false })).toBe('14 Dec 2026');
  });

  test('formatDate keeps relative wording for today', () => {
    expect(formatDate(new Date())).toBe('today');
  });

  test('formatDateTime renders "D Mon YYYY, HH:MM", 24-hour, without seconds', () => {
    expect(formatDateTime(new Date(2026, 11, 14, 9, 5, 30))).toBe('14 Dec 2026, 09:05');
    expect(formatDateTime(new Date(2026, 8, 12, 21, 40))).toBe('12 Sep 2026, 21:40');
  });

  test('the month names are English whatever the browser\'s language', () => {
    const spy = jest.spyOn(Date.prototype, 'toLocaleDateString')
      .mockImplementation(() => '14. pro 2026');
    try {
      expect(formatDate(new Date(2026, 11, 14), { relative: false })).toBe('14 Dec 2026');
      expect(formatDateTime(new Date(2026, 11, 14, 9, 5))).toBe('14 Dec 2026, 09:05');
    } finally {
      spy.mockRestore();
    }
  });

  test('formatDay is the date alone, with a fallback', () => {
    expect(formatDay(new Date(2026, 11, 14, 9, 5))).toBe('14 Dec 2026');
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
