// Sign out everywhere on the Account page (A.153): asked first, then a
// JSON POST to the server, then the page the server names.
let mockUserCtx;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => mockUserCtx,
}));
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    post: jest.fn(),
    delete: jest.fn(),
    put: jest.fn(),
    get: jest.fn(() => new Promise(() => {})),
  },
}));
jest.mock('../components/ModelSelector', () => () => null);

import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import AccountPage from './AccountPage';

const user = {
  username: 'ana', email: 'ana@example.com', twitter_login: false,
  pending_email: null, pending_email_expired: false, plan: 'alpha',
};

let assigned;
beforeEach(() => {
  assigned = null;
  delete window.location;
  window.location = {
    set href(v) { assigned = v; },
    get href() { return assigned || 'http://localhost/account'; },
  };
  global.fetch = jest.fn();
  mockUserCtx = { user, setUser: jest.fn() };
});

const renderPage = () => render(<MemoryRouter><AccountPage /></MemoryRouter>);

test('the button asks first; Cancel changes nothing', () => {
  renderPage();
  fireEvent.click(screen.getByText('Sign out everywhere…'));
  expect(screen.getByRole('dialog', { name: 'Sign out everywhere?' })).toBeInTheDocument();
  expect(screen.getByText(/Every browser and phone signed in to this account is signed out, this one too\./))
    .toBeInTheDocument();
  fireEvent.click(screen.getByText('Cancel'));
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(global.fetch).not.toHaveBeenCalled();
});

test('confirming posts JSON with the cookies and follows the answer', async () => {
  global.fetch.mockResolvedValue({
    ok: true, json: () => Promise.resolve({ redirect: 'http://frontend.test' }),
  });
  renderPage();
  fireEvent.click(screen.getByText('Sign out everywhere…'));
  fireEvent.click(screen.getByRole('button', { name: 'Sign out everywhere' }));
  await waitFor(() => expect(assigned).toBe('http://frontend.test'));
  const [url, init] = global.fetch.mock.calls[0];
  expect(url).toMatch(/\/auth\/sign-out-everywhere$/);
  expect(init.method).toBe('POST');
  expect(init.headers['Content-Type']).toBe('application/json');
  expect(init.credentials).toBe('include');
});

test('a refusal is shown in the dialog', async () => {
  global.fetch.mockResolvedValue({
    ok: false, json: () => Promise.resolve({ error: 'Unauthorized' }),
  });
  renderPage();
  fireEvent.click(screen.getByText('Sign out everywhere…'));
  fireEvent.click(screen.getByRole('button', { name: 'Sign out everywhere' }));
  expect(await screen.findByText('Unauthorized')).toBeInTheDocument();
  expect(assigned).toBeNull();
});
