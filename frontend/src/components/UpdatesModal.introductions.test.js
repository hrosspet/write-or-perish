// The notices of Introductions in "While you were away" (docs/
// INTRODUCTIONS.md): their page is the whole of them, so going there is
// the main button and reads the notice. Every other notice stays unread
// when it is only looked at.
const mockPost = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: { get: jest.fn(() => new Promise(() => {})), post: (...args) => mockPost(...args) },
}));
jest.mock('./MarkdownBody', () => ({ children }) => <div>{children}</div>);
jest.mock('../hooks/useIsMobile', () => ({ useIsMobile: () => false }));

import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import UpdatesModal from './UpdatesModal';

const Where = () => <div data-testid="where">{useLocation().pathname}</div>;
const show = (notice) => render(
  <MemoryRouter>
    <UpdatesModal data={{ changelog: [], polls: [], notifications: [{ id: 5, title: 'A notice', body: '', ...notice }] }}
      onClose={jest.fn()} />
    <Where />
  </MemoryRouter>,
);
// The runner resets every mock before a test, its answer too.
beforeEach(() => mockPost.mockResolvedValue({ data: {} }));

const names = () => screen.getAllByRole('button').map((b) => b.textContent).filter((t) => /Later|look|Got/.test(t));

test.each(['introduction_request', 'introduction_made'])('%s: "Take a look" comes last, as the main one, and reads it', (type) => {
  show({ type, link: '/introductions/3' });
  expect(names()).toEqual(['Later', 'Got it', 'Take a look']);
  fireEvent.click(screen.getByRole('button', { name: 'Take a look' }));
  expect(mockPost).toHaveBeenLastCalledWith('/updates/notifications/5/read');
  expect(screen.getByTestId('where')).toHaveTextContent('/introductions/3');
});

test('any other notice is as before', () => {
  show({ type: 'profile_ready', link: '/profile' });
  expect(names()).toEqual(['Later', 'Take a look', 'Got it']);
  fireEvent.click(screen.getByRole('button', { name: 'Take a look' }));
  expect(mockPost).toHaveBeenLastCalledWith('/updates/notifications/5/skip');
});
