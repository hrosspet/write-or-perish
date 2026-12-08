// A sign-in link opened while another account is signed in (A.153): the
// question, the address the link carries and nothing more, and the two
// ways on.
import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import SwitchAccountPage from './SwitchAccountPage';

let assigned;
beforeEach(() => {
  assigned = null;
  delete window.location;
  window.location = {
    set href(v) { assigned = v; },
    get href() { return assigned || 'http://localhost/switch-account'; },
  };
  global.fetch = jest.fn();
});

const answer = (ok, data) => ({ ok, json: () => Promise.resolve(data) });

const renderPage = () => render(
  <MemoryRouter initialEntries={['/switch-account']}>
    <Routes>
      <Route path="/switch-account" element={<SwitchAccountPage />} />
      <Route path="/" element={<div>home page</div>} />
    </Routes>
  </MemoryRouter>,
);

test('asks, naming the account signed in and the link\'s address', async () => {
  global.fetch.mockResolvedValueOnce(answer(true, { signed_in_as: 'ana', email: 'bo@example.com' }));
  renderPage();
  expect(await screen.findByText('You are signed in as ana')).toBeInTheDocument();
  expect(screen.getByText(/The link you opened signs in with bo@example\.com\. Sign in with it instead\? You will be signed out of ana in this browser\./))
    .toBeInTheDocument();
  expect(screen.getByText('Stay signed in as ana')).toBeInTheDocument();
  expect(screen.getByText('Sign in with bo@example.com')).toBeInTheDocument();
  expect(global.fetch.mock.calls[0][0]).toMatch(/\/auth\/magic-link\/switch$/);
  expect(global.fetch.mock.calls[0][1].method).toBe('GET');
  expect(global.fetch.mock.calls[0][1].credentials).toBe('include');
});

test('signing in instead posts JSON and follows the answer', async () => {
  global.fetch
    .mockResolvedValueOnce(answer(true, { signed_in_as: 'ana', email: 'bo@example.com' }))
    .mockResolvedValueOnce(answer(true, { redirect: 'http://frontend.test/node/5' }));
  renderPage();
  fireEvent.click(await screen.findByText('Sign in with bo@example.com'));
  await waitFor(() => expect(assigned).toBe('http://frontend.test/node/5'));
  const [url, init] = global.fetch.mock.calls[1];
  expect(url).toMatch(/\/auth\/magic-link\/switch$/);
  expect(init.method).toBe('POST');
  expect(init.headers['Content-Type']).toBe('application/json');
  expect(init.credentials).toBe('include');
});

test('staying forgets the waiting sign-in and goes home', async () => {
  global.fetch
    .mockResolvedValueOnce(answer(true, { signed_in_as: 'ana', email: 'bo@example.com' }))
    .mockResolvedValueOnce(answer(true, { ok: true }));
  renderPage();
  fireEvent.click(await screen.findByText('Stay signed in as ana'));
  expect(await screen.findByText('home page')).toBeInTheDocument();
  expect(global.fetch.mock.calls[1][0]).toMatch(/\/auth\/magic-link\/switch\/cancel$/);
  expect(assigned).toBeNull();
});

test('nothing waiting: says so, with no buttons', async () => {
  global.fetch.mockResolvedValueOnce(answer(false, {
    error: 'This sign-in has expired. Open the link from your email again.', code: 'expired',
  }));
  renderPage();
  expect(await screen.findByText(/This sign-in has expired/)).toBeInTheDocument();
  expect(screen.queryByRole('button')).toBeNull();
});

test('a link that stopped working meanwhile: the error, still signed in', async () => {
  global.fetch
    .mockResolvedValueOnce(answer(true, { signed_in_as: 'ana', email: 'bo@example.com' }))
    .mockResolvedValueOnce(answer(false, { error: 'This sign-in link no longer works. Ask for a new one.' }));
  renderPage();
  fireEvent.click(await screen.findByText('Sign in with bo@example.com'));
  expect(await screen.findByText(/no longer works/)).toBeInTheDocument();
  expect(assigned).toBeNull();
});

test('signed out since: asks only about the link', async () => {
  global.fetch.mockResolvedValueOnce(answer(true, { signed_in_as: null, email: 'bo@example.com' }));
  renderPage();
  expect(await screen.findByText('Sign in with this link?')).toBeInTheDocument();
  expect(screen.getByText('Cancel')).toBeInTheDocument();
});
