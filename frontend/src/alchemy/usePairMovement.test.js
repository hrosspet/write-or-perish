// The one movement of the Alchemy page: only when the words are kept in
// front of the person, and not at all with reduced motion.
jest.mock('../api', () => ({
  __esModule: true, default: { patch: () => Promise.resolve({ data: {} }) },
}));

import React, { useState } from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import AlchemyPair from './AlchemyPair';
import { MOVEMENT_MS } from './usePairMovement';
import garden from './__fixtures__/alchemy.json';

let animate;
let reduced;
const matchMedia = window.matchMedia;
const Host = ({ first }) => {
  const [pair, setPair] = useState(first);
  return <ul><AlchemyPair pair={pair} onChanged={setPair} /></ul>;
};

beforeEach(() => {
  animate = jest.fn(() => ({ finished: Promise.resolve() }));
  reduced = false;
  window.HTMLElement.prototype.animate = animate;
  window.matchMedia = (query) => ({ matches: reduced && query.includes('reduced-motion') });
});
afterEach(() => {
  delete window.HTMLElement.prototype.animate;
  window.matchMedia = matchMedia;
});

const keep = async () => {
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'First I look.' } });
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Save' })); });
};

test('kept words move once, slowly, and nothing of the movement stays on the page', async () => {
  const { container } = render(<Host first={garden.path.pairs[0]} />);
  expect(animate).not.toHaveBeenCalled();
  await keep();
  expect(animate).toHaveBeenCalled();
  expect(new Set(animate.mock.calls.map(([, options]) => options.duration))).toEqual(new Set([MOVEMENT_MS]));
  expect(container.querySelector('.alchemy-book-words')).toBeNull();
  expect(screen.getByText('First I look.')).toBeInTheDocument();
});

test('a pair that arrives in their own words does not move', () => {
  render(<Host first={garden.path.pairs[1]} />);
  expect(animate).not.toHaveBeenCalled();
});

test('with reduced motion the pair simply changes', async () => {
  reduced = true;
  render(<Host first={garden.path.pairs[0]} />);
  await keep();
  expect(animate).not.toHaveBeenCalled();
  expect(screen.getByText('First I look.')).toBeInTheDocument();
});
