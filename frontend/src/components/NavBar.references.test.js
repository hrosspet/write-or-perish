// References stands first in the ⋮ menu, above "Import data" (Peter,
// 2026-12-09: "make references more accessible for beta"; the bar itself
// has no room on a phone). On the References pages the item is in the
// accent, as the bar's links show the current page.
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: { id: 1, username: 'ana', approved: true }, setUser: jest.fn() }),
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

import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import NavBar from './NavBar';

function openMenu(path) {
  render(<MemoryRouter initialEntries={[path]}><NavBar /></MemoryRouter>);
  // Signed in, the ⋮ button is the bar's only button.
  fireEvent.click(screen.getByRole('button'));
}

test('"References" is the menu\'s first item, above "Import data"', () => {
  openMenu('/');
  const references = screen.getByRole('link', { name: 'References' });
  const importData = screen.getByRole('link', { name: 'Import data' });
  expect(references).toHaveAttribute('href', '/references');
  const menu = importData.parentElement;
  expect(menu.firstElementChild).toBe(references);
  expect(references.nextElementSibling).toBe(importData);
});

// jsdom drops `var(...)` colours from inline styles, so the tests read
// aria-current, which is set from the same check as the accent colour;
// the colour itself is checked in screenshots.
test('the item is marked as the current page on /references', () => {
  openMenu('/references');
  expect(screen.getByRole('link', { name: 'References' })).toHaveAttribute('aria-current', 'page');
});

test('the item is marked on one reference\'s page', () => {
  openMenu('/references/42');
  expect(screen.getByRole('link', { name: 'References' })).toHaveAttribute('aria-current', 'true');
});

test('elsewhere the item is unmarked and styled like its neighbours', () => {
  openMenu('/log');
  const references = screen.getByRole('link', { name: 'References' });
  const importData = screen.getByRole('link', { name: 'Import data' });
  expect(references).not.toHaveAttribute('aria-current');
  expect(references.style.fontSize).toBe(importData.style.fontSize);
  expect(references.style.padding).toBe(importData.style.padding);
  expect(references.style.fontFamily).toBe(importData.style.fontFamily);
});

test('choosing it closes the menu', () => {
  openMenu('/log');
  fireEvent.click(screen.getByRole('link', { name: 'References' }));
  expect(screen.queryByRole('link', { name: 'Import data' })).toBeNull();
});
