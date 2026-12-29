// The dialog that starts the free period (first letters, #849; Peter's
// design of 2026-12-10): its words, the price only when the server sends
// one (O1), the row of marks with today and the end date, "Not now" by its
// button, Escape and a click beside the card, and the focus on Start.
let mockTheme = 'dark';
jest.mock('../contexts/ThemeContext', () => ({
  useTheme: () => ({ theme: mockTheme }),
}));
jest.mock('../api', () => ({
  __esModule: true,
  default: { get: () => new Promise(() => {}), post: () => new Promise(() => {}) },
}));

import React from 'react';
import { cleanup, render, screen, fireEvent } from '@testing-library/react';
import FreePeriodDialog from './FreePeriodDialog';
import {
  NO_PRICE_TEXT, NOT_NOW_NOTE, NOT_NOW_NOTE_LETTER, endDayText,
  opensBeforeStart, notNowPath, freePeriodNotStarted,
} from '../utils/freePeriod';

const FP = {
  state: 'not_started', days: 14, started_at: null, ends_at: null,
  ending_soon: false, price: { cents: 3000, currency: 'usd' },
  paths: { letter: '/invitation/abc', reflection: '/node/12' },
};
// December 10, 2026, at noon in the person's own time.
const NOW = new Date(2026, 11, 10, 12, 0);

const renderDialog = (props = {}) => {
  const onStart = jest.fn();
  const onNotNow = jest.fn();
  render(<FreePeriodDialog freePeriod={FP} onStart={onStart} onNotNow={onNotNow}
    now={NOW} {...props} />);
  return { onStart, onNotNow };
};

test('the design\'s words, with the price, the marks and the end date', () => {
  renderDialog();
  const dialog = screen.getByRole('dialog', { name: 'Start your 14 free days' });
  expect(dialog).toHaveAttribute('aria-modal', 'true');
  expect(dialog).toHaveTextContent(
    'You can read your letter and your first reflection either way. The rest of '
    + 'Loore opens when you start your free period: 14 days of everything, with no card.');
  expect(dialog).toHaveTextContent('Today');
  expect(dialog).toHaveTextContent('Ends December 24');
  expect(dialog).toHaveTextContent(
    'Before the days end, Loore tells you. When they end, it offers a subscription, $30 a month '
    + 'plus tax where it applies. Nothing is charged unless you choose it then.');
  expect(dialog.querySelectorAll('i')).toHaveLength(14);
  expect(screen.getByRole('button', { name: 'Start the 14 days' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Not now' })).toBeInTheDocument();
  expect(dialog).toHaveTextContent(NOT_NOW_NOTE);
});

test('without a price (O1\'s other answer), and the length from the server', () => {
  renderDialog({ freePeriod: { ...FP, days: 21, price: null } });
  const dialog = screen.getByRole('dialog', { name: 'Start your 21 free days' });
  expect(dialog).toHaveTextContent(NO_PRICE_TEXT);
  expect(dialog).not.toHaveTextContent('$');
  expect(dialog).toHaveTextContent('Ends December 31');
  expect(dialog.querySelectorAll('i')).toHaveLength(21);
  expect(screen.getByRole('button', { name: 'Start the 21 days' })).toBeInTheDocument();
});

test('before the reflection was opened, "Not now" says it leads to the letter', () => {
  renderDialog({ reflectionOpened: false });
  expect(screen.getByRole('dialog')).toHaveTextContent(NOT_NOW_NOTE_LETTER);
});

test('Start starts; Not now, Escape and a click beside the card are "Not now"', () => {
  const { onStart, onNotNow } = renderDialog();
  // The focus is on Start when the dialog opens.
  expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Start the 14 days' }));
  fireEvent.click(screen.getByRole('button', { name: 'Start the 14 days' }));
  expect(onStart).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole('button', { name: 'Not now' }));
  fireEvent.keyDown(window, { key: 'Escape' });
  fireEvent.click(screen.getByTestId('free-period-veil'));
  expect(onNotNow).toHaveBeenCalledTimes(3);
  // A click on the card itself is not one.
  fireEvent.click(screen.getByRole('dialog'));
  expect(onNotNow).toHaveBeenCalledTimes(3);
});

test('Tab stays inside the dialog: the pricing link, Start, Not now, round again', () => {
  renderDialog();
  const link = screen.getByRole('link', { name: 'See pricing (opens in a new tab)' });
  const start = screen.getByRole('button', { name: 'Start the 14 days' });
  const notNow = screen.getByRole('button', { name: 'Not now' });
  // The focus still opens on Start, though the link comes first.
  expect(document.activeElement).toBe(start);
  const order = Array.from(screen.getByRole('dialog').querySelectorAll(
    'button:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])'));
  expect(order).toEqual([link, start, notNow]);
  notNow.focus();
  fireEvent.keyDown(window, { key: 'Tab' });
  expect(document.activeElement).toBe(link);
  fireEvent.keyDown(window, { key: 'Tab', shiftKey: true });
  expect(document.activeElement).toBe(notNow);
  // From outside the card, Tab comes back to its first item.
  document.body.focus();
  start.blur();
  fireEvent.keyDown(window, { key: 'Tab' });
  expect(document.activeElement).toBe(link);
});

test('"See pricing" opens the public prices in a new tab, with the price named or not', () => {
  for (const fp of [FP, { ...FP, price: null }]) {
    const { onNotNow } = renderDialog({ freePeriod: fp });
    const link = screen.getByRole('link', { name: 'See pricing (opens in a new tab)' });
    expect(link).toHaveTextContent('See pricing');
    expect(link).toHaveAttribute('href', '/pricing');
    expect(link).toHaveAttribute('target', '_blank');
    expect(link.getAttribute('rel')).toContain('noopener');
    // It sits after the price sentence, inside the card: a click on it
    // is not "Not now".
    expect(link.closest('p')).toHaveTextContent(
      fp.price ? 'Nothing is charged unless you choose it then. See pricing'
        : `${NO_PRICE_TEXT} See pricing`);
    link.addEventListener('click', (e) => e.preventDefault()); // jsdom: no tabs
    fireEvent.click(link);
    expect(onNotNow).not.toHaveBeenCalled();
    cleanup();
  }
});

test('while it starts, the buttons wait; a failure is said', () => {
  const { onNotNow } = renderDialog({ busy: true, error: "Couldn't start your free period. Please try again." });
  expect(screen.getByRole('button', { name: 'Starting…' })).toBeDisabled();
  expect(screen.getByRole('alert')).toHaveTextContent("Couldn't start your free period.");
  fireEvent.keyDown(window, { key: 'Escape' });
  expect(onNotNow).not.toHaveBeenCalled();
});

test('the light theme lightens the veil', () => {
  mockTheme = 'light';
  renderDialog();
  expect(screen.getByTestId('free-period-veil').style.background).toBe('rgba(0, 0, 0, 0.45)');
  mockTheme = 'dark';
});

test('which pages open before the start, and where "Not now" leads', () => {
  for (const open of ['/invitation/abc', '/node/12', '/account', '/account#subscription',
    '/account/voice', '/voice', '/why-loore', '/confirm-account-deletion']) {
    const [path, ] = open.split('#');
    const search = path === '/voice' ? '?parent=12' : '';
    expect(opensBeforeStart(path, search)).toBe(true);
  }
  for (const outside of ['/', '/log', '/profile', '/artifacts/todo', '/import',
    '/references', '/prompts', '/admin', '/textmode', '/@ana', '/commons']) {
    expect(opensBeforeStart(outside, '')).toBe(false);
  }
  // A fresh Voice session would start a new thread.
  expect(opensBeforeStart('/voice', '')).toBe(false);
  expect(notNowPath(FP, '/voice?resume=13&parent=13', null)).toBe('/voice?resume=13&parent=13');
  expect(notNowPath(FP, null, null)).toBe('/node/12');
  expect(notNowPath({ ...FP, paths: { letter: '/invitation/abc', reflection: null } }, null, null))
    .toBe('/invitation/abc');
  expect(notNowPath(null, null, { code: 'xyz' })).toBe('/invitation/xyz');
  expect(endDayText(14, new Date(2026, 11, 25))).toBe('January 8');
  expect(freePeriodNotStarted({ free_period: FP })).toBe(true);
  expect(freePeriodNotStarted({ free_period: { ...FP, state: 'running' } })).toBe(false);
  expect(freePeriodNotStarted({ free_period: null })).toBe(false);
});
