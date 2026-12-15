// "Write new entry" left the ⋮ menu (Peter, 2026-12-11): the Log's plus
// opens it now, for everyone. With craft mode on, the menu keeps the other
// craft items, in the group that glows once after turning the mode on.
let mockUser = { id: 1, username: 'ana', approved: true, craft_mode: true };
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser, setUser: jest.fn() }),
}));
jest.mock('../contexts/ThemeContext', () => ({
  useTheme: () => ({ theme: 'dark', toggleTheme: jest.fn() }),
}));
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: jest.fn() }),
}));
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: jest.fn(() => new Promise(() => {})),
    post: jest.fn(),
    put: jest.fn(() => Promise.resolve({ data: {} })),
  },
}));
jest.mock('./GlobalAudioPlayer', () => () => null);
// The confirmation's own test is elsewhere; here "Turn on" is pressed.
jest.mock('./CraftModeDialog', () => ({ open, onConfirm }) => (
  open ? <button type="button" onClick={onConfirm}>Turn on</button> : null
));

import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import NavBar from './NavBar';

function openMenu() {
  render(<MemoryRouter initialEntries={['/log']}><NavBar /></MemoryRouter>);
  fireEvent.click(screen.getByRole('button'));
}

beforeEach(() => {
  localStorage.clear();
  mockUser = { id: 1, username: 'ana', approved: true, craft_mode: true };
});

test('with craft mode on, the menu has no "Write new entry"; Export data and Prompts stay', () => {
  openMenu();
  expect(screen.queryByText('Write new entry')).toBeNull();
  expect(screen.getByRole('button', { name: 'Export data' })).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Prompts' })).toHaveAttribute('href', '/prompts');
});

test('with craft mode off, neither', () => {
  mockUser = { ...mockUser, craft_mode: false };
  openMenu();
  expect(screen.queryByText('Write new entry')).toBeNull();
  expect(screen.queryByRole('button', { name: 'Export data' })).toBeNull();
});

test('turning craft mode on makes the remaining craft items glow once', () => {
  mockUser = { ...mockUser, craft_mode: false };
  openMenu();
  fireEvent.click(screen.getByRole('button', { name: /Craft mode/ }));
  fireEvent.click(screen.getByRole('button', { name: 'Turn on' }));
  const group = screen.getByRole('button', { name: 'Export data' }).parentElement;
  expect(group).toHaveClass('craft-glow');
  expect(group).toContainElement(screen.getByRole('link', { name: 'Prompts' }));
  expect(group).not.toHaveTextContent('Write new entry');
  fireEvent.animationEnd(group);
  expect(group).not.toHaveClass('craft-glow');
});
