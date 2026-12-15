// The first reflection's limit before the free period starts (first
// letters, #849, D4): once the server says it is reached, or a write was
// refused for it, the reply form gives way to a button that opens the
// dialog; the conversation stays readable.
const mockGet = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: { get: (...a) => mockGet(...a), post: jest.fn() },
}));

import React from 'react';
import { render, screen, fireEvent, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import FirstReflectionClosed, { FirstReflectionEnded, useFirstReflectionLimit } from './FirstReflectionClosed';
import { FREE_PERIOD_EVENT, LIMIT_BUTTON, LIMIT_LINE, LIMIT_REASON } from '../utils/freePeriod';

const held = { id: 5, free_period: { state: 'not_started', days: 14 } };

function Probe({ user, inReflection }) {
  const closed = useFirstReflectionLimit(user, inReflection, 12);
  return <div data-testid="closed">{closed ? 'closed' : 'open'}</div>;
}

const answer = (limitReached) => mockGet.mockResolvedValue({
  data: { reflection: { usage: { limit_reached: limitReached } } },
});

test('closed once the server says the limit is reached', async () => {
  answer(true);
  await act(async () => { render(<Probe user={held} inReflection />); });
  expect(mockGet).toHaveBeenCalledWith('/free-period');
  expect(screen.getByTestId('closed')).toHaveTextContent('closed');
});

test('open before the limit; closed when a write is refused for it', async () => {
  answer(false);
  await act(async () => { render(<Probe user={held} inReflection />); });
  expect(screen.getByTestId('closed')).toHaveTextContent('open');
  act(() => {
    window.dispatchEvent(new CustomEvent(FREE_PERIOD_EVENT, { detail: { reason: LIMIT_REASON } }));
  });
  expect(screen.getByTestId('closed')).toHaveTextContent('closed');
});

test('never once the period runs, nor outside the reflection', async () => {
  answer(true);
  await act(async () => {
    render(<Probe user={{ id: 5, free_period: { state: 'running' } }} inReflection />);
  });
  expect(screen.getByTestId('closed')).toHaveTextContent('open');
  expect(mockGet).not.toHaveBeenCalled();
});

test('the line and the button that opens the dialog', () => {
  const heard = [];
  const listener = (e) => heard.push(e.detail.reason);
  window.addEventListener(FREE_PERIOD_EVENT, listener);
  render(<MemoryRouter><FirstReflectionClosed readPath="/node/12" /></MemoryRouter>);
  expect(screen.getByText(LIMIT_LINE)).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Read the conversation' })).toHaveAttribute('href', '/node/12');
  fireEvent.click(screen.getByRole('button', { name: LIMIT_BUTTON }));
  expect(heard).toEqual([LIMIT_REASON]);
  window.removeEventListener(FREE_PERIOD_EVENT, listener);
});

test('after the free days ended: the subscribe page\'s words and the way to it', () => {
  render(<MemoryRouter><FirstReflectionEnded /></MemoryRouter>);
  expect(screen.getByTestId('first-reflection-ended')).toHaveTextContent(
    'Your free days have ended. Loore opens again as soon as a subscription starts.');
  expect(screen.getByRole('link', { name: 'Subscribe' })).toHaveAttribute('href', '/');
  // No button that would ask to start a period that has ended.
  expect(screen.queryByRole('button', { name: LIMIT_BUTTON })).toBeNull();
});
