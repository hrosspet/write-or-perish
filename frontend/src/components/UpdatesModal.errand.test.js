// The notice of an errand's end: looking is what the person wants, so
// "Take a look" is the coloured button there, in the last place. Every
// other notice keeps "Got it" as its main button.
jest.mock('../api', () => ({
  __esModule: true,
  default: { get: jest.fn(), post: jest.fn(() => new Promise(() => {})) },
}));
jest.mock('./MarkdownBody', () => ({ children }) => <div>{children}</div>);
jest.mock('../hooks/useIsMobile', () => ({ useIsMobile: () => false }));

import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import api from '../api';
import UpdatesModal from './UpdatesModal';

const show = (notification) => {
  const onClose = jest.fn();
  render(
    <MemoryRouter>
      <UpdatesModal data={{ changelog: [], polls: [], notifications: [{ id: 7, ...notification }] }}
        onClose={onClose} />
      <Routes>
        <Route path="/" element={null} />
        <Route path="/node/:id" element={<p>The session</p>} />
      </Routes>
    </MemoryRouter>,
  );
  return onClose;
};
const names = () => screen.getAllByRole('button').map((b) => b.textContent.trim());
// jsdom drops the colours (they are variables); the coloured button's letters
// are the heavier ones.
const isColoured = (name) => screen.getByText(name).style.fontWeight === '400';

const errand = { type: 'errand', title: 'Your errand is back', link: '/node/12' };

beforeEach(() => api.post.mockImplementation(() => new Promise(() => {})));

test('an errand that is back: "Take a look" is the main button', () => {
  show(errand);
  expect(names()).toEqual(['Later', 'Got it', 'Take a look']);
  expect(isColoured('Take a look')).toBe(true);
  expect(isColoured('Got it')).toBe(false);
});

test('it opens the session; "Got it" still puts the notice away', () => {
  const onClose = show(errand);
  fireEvent.click(screen.getByText('Take a look'));
  expect(api.post).toHaveBeenLastCalledWith('/updates/notifications/7/skip');
  expect(onClose).toHaveBeenCalled();
  expect(screen.getByText('The session')).toBeInTheDocument();
  fireEvent.click(screen.getByText('Got it'));
  expect(api.post).toHaveBeenLastCalledWith('/updates/notifications/7/read');
});

test('every other notice is as before', () => {
  show({ type: 'profile_ready', title: 'Your profile was updated', link: '/profile' });
  expect(names()).toEqual(['Later', 'Take a look', 'Got it']);
  expect(isColoured('Take a look')).toBe(false);
  expect(isColoured('Got it')).toBe(true);
});

test('without a link there is nothing to look at: "Got it" is the main button', () => {
  show({ ...errand, link: null });
  expect(names()).toEqual(['Later', 'Got it']);
  expect(isColoured('Got it')).toBe(true);
});
