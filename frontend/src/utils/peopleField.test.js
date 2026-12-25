import { alongPath, makeField, pickLights, towards } from './peopleField';

test('one light for every person, all on the plain, each read once', () => {
  [0, 1, 228, 5000].forEach((people) => {
    const { lights, order } = makeField(people);
    expect(lights).toHaveLength(people);
    expect(lights.every((l) => l.x > 0 && l.x < 1 && l.y > 0 && l.y < 1)).toBe(true);
    expect([...order].sort((a, b) => a - b)).toEqual(lights.map((_, i) => i));
  });
});

test('the same pool is the same field on every visit', () => {
  expect(makeField(228)).toEqual(makeField(228));
});

test('reading goes from one light to a near one', () => {
  const { lights, order } = makeField(1000);
  const step = (a, b) => Math.hypot(lights[a].x - lights[b].x, lights[a].y - lights[b].y);
  const mean = (list) => list.slice(1).reduce((sum, i, k) => sum + step(list[k], i), 0) / (list.length - 1);
  expect(mean(order)).toBeLessThan(mean(lights.map((_, i) => i)) / 4);
  expect(alongPath(0, 0)).toBe(0);
});

test('the chosen are different lights of those read, and stay the same ones', () => {
  const { lights, order } = makeField(228);
  const read = order.slice(0, 100);
  const chosen = pickLights(lights, read, 24, 7);
  expect(new Set(chosen).size).toBe(24);
  expect(chosen.every((i) => read.includes(i))).toBe(true);
  expect(pickLights(lights, read, 24, 7)).toEqual(chosen);
  // Never more than there are.
  expect(pickLights(lights, read.slice(0, 2), 3, 7)).toHaveLength(2);
});

test('the number shown never passes the real one', () => {
  expect(towards(25, 50, 0.01, 1000)).toBe(35);
  expect(towards(49, 50, 0.01, 1000)).toBe(50);
  expect(towards(60, 50, 0.01, 1000)).toBe(50);
});
