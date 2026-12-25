// "Introductions" (INTRODUCTIONS_V1) is in the ⋮ menu, and its link under
// the intentions, only for an account whose payload says it has it.
import React from 'react';
import {
  act, render, screen, fireEvent, renderHook,
} from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import NavBar from './NavBar';
import IntroductionsLink from './introductions/IntroductionsLink';
import useAutosave from '../hooks/useAutosave';

let mockUser;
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
  default: { get: jest.fn(() => new Promise(() => {})), post: jest.fn(), put: jest.fn() },
}));
jest.mock('./GlobalAudioPlayer', () => () => null);
jest.mock('./CraftModeDialog', () => () => null);

const USER = { id: 1, username: 'ana', approved: true };

function openMenu(path = '/') {
  render(<MemoryRouter initialEntries={[path]}><NavBar /></MemoryRouter>);
  fireEvent.click(screen.getByRole('button'));
}

test('without the flag there is nothing in the menu and nothing under the intentions', () => {
  mockUser = USER;
  openMenu();
  expect(screen.getByRole('link', { name: 'Import data' })).toBeInTheDocument();
  expect(screen.queryByText(/Introductions/)).toBeNull();
  render(<MemoryRouter><IntroductionsLink /></MemoryRouter>);
  expect(screen.queryByText(/Look for somebody/)).toBeNull();
});

test('with it, the item comes after "Import data" and marks its page', () => {
  mockUser = { ...USER, introductions_available: true };
  openMenu('/introductions');
  const item = screen.getByRole('link', { name: 'Introductions' });
  expect(item).toHaveAttribute('href', '/introductions');
  expect(item).toHaveAttribute('aria-current', 'page');
  expect(screen.getByRole('link', { name: 'Import data' }).nextElementSibling).toBe(item);
  fireEvent.click(item);
  expect(screen.queryByRole('link', { name: 'Import data' })).toBeNull();
});

test('with it, the intentions lead there', () => {
  mockUser = { ...USER, introductions_available: true };
  render(<MemoryRouter><IntroductionsLink /></MemoryRouter>);
  expect(screen.getByRole('link', { name: 'Look for somebody whose intention meets yours' }))
    .toHaveAttribute('href', '/introductions');
});

test('signing out: a text that was kept because it could not be saved is gone', async () => {
  mockUser = USER;
  const offline = () => Promise.reject(new Error('offline'));
  const field = renderHook(() => useAutosave(offline, '1 lines'));
  await act(async () => { field.result.current.changed('mine'); await field.result.current.flush(); });
  field.unmount();
  await act(async () => {});
  const kept = () => {
    const { result, unmount } = renderHook(() => useAutosave(offline, '1 lines'));
    unmount();
    return result.current.kept;
  };
  expect(kept()).toBe('mine');
  openMenu();
  const link = screen.getByRole('link', { name: 'Logout' });
  link.addEventListener('click', (e) => e.preventDefault()); // jsdom doesn't navigate
  fireEvent.click(link);
  expect(kept()).toBeNull();
});
