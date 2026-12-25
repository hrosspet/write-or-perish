import { createRecordings } from './recordings';
import { RATE } from './voice';

jest.mock('../api', () => ({ __esModule: true, default: {} }));

const tone = (seconds) => new Int16Array(Math.round(seconds * RATE)).fill(5000);
const secondsOf = (samples) => samples.length / RATE;

test('the sound that is sent again: all of it, or its end from a quiet place on', () => {
  const recordings = createRecordings();
  recordings.append(1, tone(4));
  recordings.append(1, new Int16Array(RATE / 5)); // 0.2 s between two words
  recordings.append(1, tone(4.2));
  recordings.append(2, tone(1));
  expect(recordings.endOf([3], 5)).toBe(null);
  expect(secondsOf(recordings.endOf([2, 3], null))).toBe(1);
  expect(secondsOf(recordings.endOf([1, 2], null))).toBeCloseTo(9.4);
  expect(secondsOf(recordings.endOf([1, 2], 20))).toBeCloseTo(9.4);
  const end = recordings.endOf([1, 2], 5);
  expect(secondsOf(end)).toBeGreaterThan(5);
  expect(secondsOf(end)).toBeLessThan(5.8);
  expect(end[0]).toBe(0);
});
