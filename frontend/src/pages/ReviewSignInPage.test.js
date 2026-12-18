// The review sign-in page (backend/utils/review_account.py): shown only
// while the server's switch is on; the username and the code go to the
// server as JSON, and the answer's address is followed, as after a
// sign-in link.
import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import ReviewSignInPage, { REVIEW_TEXT } from './ReviewSignInPage';

let assigned;
beforeEach(() => {
  assigned = null;
  delete window.location;
  window.location = {
    set href(v) { assigned = v; },
    get href() { return assigned || 'http://localhost/review-sign-in'; },
  };
  global.fetch = jest.fn();
});

const answer = (ok, data) => ({ ok, json: () => Promise.resolve(data) });

const renderPage = () => render(
  <MemoryRouter initialEntries={['/review-sign-in']}>
    <Routes>
      <Route path="/review-sign-in" element={<ReviewSignInPage />} />
      <Route path="/" element={<div>home page</div>} />
    </Routes>
  </MemoryRouter>,
);

const fill = async (username, code) => {
  fireEvent.change(await screen.findByLabelText(REVIEW_TEXT.username),
    { target: { value: username } });
  fireEvent.change(screen.getByLabelText(REVIEW_TEXT.code),
    { target: { value: code } });
  fireEvent.click(screen.getByRole('button', { name: REVIEW_TEXT.submit }));
};

test('with the switch off the page goes where an unknown address goes', async () => {
  global.fetch.mockResolvedValueOnce(answer(false, { error: 'Not found' }));
  renderPage();
  expect(await screen.findByText('home page')).toBeInTheDocument();
  expect(screen.queryByLabelText(REVIEW_TEXT.code)).toBeNull();
});

test('shows the two fields while the switch is on', async () => {
  global.fetch.mockResolvedValueOnce(answer(true, {}));
  renderPage();
  expect(await screen.findByText(REVIEW_TEXT.heading)).toBeInTheDocument();
  expect(screen.getByLabelText(REVIEW_TEXT.username)).toBeInTheDocument();
  expect(screen.getByLabelText(REVIEW_TEXT.code)).toHaveAttribute('type', 'password');
  const [url, init] = global.fetch.mock.calls[0];
  expect(url).toMatch(/\/auth\/review-sign-in$/);
  expect(init.credentials).toBe('include');
});

// The server's answer names References (Peter, 2026-12-17: "navigate
// right to /references", for the clipper's reviewer; review_account.
// LANDING_PATH, tested in backend/tests/test_review_account.py): the page
// loads it in full, so the app starts there with the new session.
test('signing in posts JSON and goes to References, as the answer says', async () => {
  global.fetch
    .mockResolvedValueOnce(answer(true, {}))
    .mockResolvedValueOnce(answer(true, { redirect: 'http://frontend.test/references' }));
  renderPage();
  await fill('reviewer', 'a-code-from-the-notes');
  await waitFor(() => expect(assigned).toBe('http://frontend.test/references'));
  const [url, init] = global.fetch.mock.calls[1];
  expect(url).toMatch(/\/auth\/review-sign-in$/);
  expect(init.method).toBe('POST');
  expect(init.headers['Content-Type']).toBe('application/json');
  expect(init.credentials).toBe('include');
  expect(JSON.parse(init.body)).toEqual({ username: 'reviewer', code: 'a-code-from-the-notes' });
});

test('a refusal shows the server\'s sentence and stays', async () => {
  global.fetch
    .mockResolvedValueOnce(answer(true, {}))
    .mockResolvedValueOnce(answer(false, { error: "That username and code don't match a review account." }));
  renderPage();
  await fill('reviewer', 'wrong');
  expect(await screen.findByRole('alert')).toHaveTextContent(
    "That username and code don't match a review account.");
  expect(assigned).toBeNull();
  expect(screen.getByRole('button', { name: REVIEW_TEXT.submit })).not.toBeDisabled();
});
