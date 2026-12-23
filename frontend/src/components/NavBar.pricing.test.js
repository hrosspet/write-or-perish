// Pricing in the About menu (Peter, 2026-12-22): in the signed-out bar's
// dropdown and in the ⋮ menu's About part, once the server says the Beta is
// open; before that /pricing leads nowhere, so the menu does not name it.
let mockUser = null;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser, loading: false, setUser: jest.fn() }),
}));
jest.mock('../contexts/ThemeContext', () => ({
  useTheme: () => ({ theme: 'dark', toggleTheme: jest.fn() }),
}));
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: jest.fn() }),
}));
const mockGet = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: { get: (...args) => mockGet(...args), post: jest.fn(), put: jest.fn() },
}));
jest.mock('./GlobalAudioPlayer', () => () => null);
jest.mock('./CraftModeDialog', () => () => null);

import React from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import NavBar from './NavBar';
import { forgetBetaWording } from '../hooks/useBetaWording';

const open = async (user, beta) => {
  mockUser = user;
  forgetBetaWording();
  mockGet.mockImplementation((url) => (url === '/public/status'
    ? Promise.resolve({ data: { beta_wording: beta } }) : new Promise(() => {})));
  const { container } = render(<MemoryRouter initialEntries={['/vision']}><NavBar /></MemoryRouter>);
  await act(async () => {});
  // The ⋮ button is the bar's last and has no text of its own.
  const buttons = container.querySelectorAll('nav button');
  fireEvent.click(user ? buttons[buttons.length - 1]
    : screen.getByRole('button', { name: 'About' }));
};
const member = { id: 1, username: 'ana', approved: true };

test.each([['signed out', null], ['signed in', member]])('%s: Pricing after How To once the Beta is open', async (_, user) => {
  await open(user, true);
  const names = screen.getAllByRole('link').map((l) => l.textContent);
  expect(screen.getByRole('link', { name: 'Pricing' })).toHaveAttribute('href', '/pricing');
  expect(names.indexOf('Pricing')).toBe(names.indexOf('How To') + 1);
});

test.each([['signed out', null], ['signed in', member]])('%s: no Pricing before the Beta opens', async (_, user) => {
  await open(user, false);
  expect(screen.getByRole('link', { name: 'How To' })).toBeInTheDocument();
  expect(screen.queryByRole('link', { name: 'Pricing' })).toBeNull();
});
