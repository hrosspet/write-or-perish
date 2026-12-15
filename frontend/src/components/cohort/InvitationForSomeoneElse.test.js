// Over the waiting page: this invitation is for someone else (Peter,
// 2026-12-07).
import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import InvitationForSomeoneElse from './InvitationForSomeoneElse';

const at = (state) => render(
  <MemoryRouter initialEntries={[{ pathname: '/beta-thank-you', state }]}>
    <InvitationForSomeoneElse />
    <p>the waiting page</p>
  </MemoryRouter>,
);

test('coming from a letter: whom it is for, the waiting list, and signing out', () => {
  at({ invitationFor: 'someone' });
  const dialog = screen.getByRole('dialog');
  expect(dialog).toHaveTextContent('This invitation is for @someone. You are on the waiting list for now.');
  expect(dialog).toHaveTextContent('If you are @someone, sign out and open this link again.');
  expect(screen.getByRole('link', { name: 'Sign out' })).toHaveAttribute('href', '/auth/logout');
  expect(screen.queryByText('Open the waiting list')).toBeNull();
});

test('a click beside it, or Escape, closes it and leaves the waiting page', () => {
  at({ invitationFor: 'someone' });
  fireEvent.click(screen.getByRole('dialog'));
  expect(screen.getByRole('dialog')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('dialog').parentElement);
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(screen.getByText('the waiting page')).toBeInTheDocument();
});

test('Escape closes it', () => {
  at({ invitationFor: '' });
  expect(screen.getByRole('dialog')).toHaveTextContent('This invitation is for one person. You are on the waiting list for now.');
  fireEvent.keyDown(window, { key: 'Escape' });
  expect(screen.queryByRole('dialog')).toBeNull();
});

test('opened any other way, the waiting page shows nothing over itself', () => {
  at(null);
  expect(screen.queryByRole('dialog')).toBeNull();
});
