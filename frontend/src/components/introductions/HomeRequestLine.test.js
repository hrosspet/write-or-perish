// Somebody waits for an answer to an introduction: one line on Home.
const mockGet = jest.fn();
jest.mock('../../api', () => ({ __esModule: true, default: { get: (...a) => mockGet(...a) } }));
let mockUser;
jest.mock('../../contexts/UserContext', () => ({ useUser: () => ({ user: mockUser }) }));

import React from 'react';
import { render, screen, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import HomeRequestLine from './HomeRequestLine';

const until = '2027-01-19T12:00:00Z';
const show = async (line) => {
  mockGet.mockResolvedValue({ data: { line } });
  let view;
  await act(async () => { view = render(<MemoryRouter><HomeRequestLine /></MemoryRouter>); });
  return view;
};
const said = () => screen.queryByTestId('home-request-line');

beforeEach(() => {
  mockGet.mockReset();
  mockUser = { username: 'matis', introductions_available: true };
});

test('says who waits, until when, and opens the request', async () => {
  await show({ people: 1, id: 7, name: 'Selvaraj', until });
  expect(mockGet).toHaveBeenCalledTimes(1);
  expect(mockGet).toHaveBeenCalledWith('/introductions/line-on-home');
  expect(said()).toHaveTextContent(/^Selvaraj waits for your answer until January 19\. Open$/);
  expect(screen.getByRole('link', { name: 'Open' })).toHaveAttribute('href', '/introductions/7');
});

test('names nobody while the server names nobody', async () => {
  await show({ people: 1, id: 7, name: null, until });
  expect(said()).toHaveTextContent(/^Somebody waits for your answer until January 19\. Open$/);
});

test('several are one line, which opens the page', async () => {
  await show({ people: 3 });
  expect(said()).toHaveTextContent(/^3 people wait for your answer\. Open$/);
  expect(screen.getByRole('link', { name: 'Open' })).toHaveAttribute('href', '/introductions');
});

test('nothing without a request, on an error, and without Introductions', async () => {
  await show(null);
  expect(said()).toBeNull();
  mockGet.mockRejectedValue(new Error('offline'));
  await act(async () => { render(<MemoryRouter><HomeRequestLine /></MemoryRouter>); });
  expect(said()).toBeNull();
  mockGet.mockClear();
  mockUser = { username: 'matis', introductions_available: false };
  await act(async () => { render(<MemoryRouter><HomeRequestLine /></MemoryRouter>); });
  expect(mockGet).not.toHaveBeenCalled();
});

test('it goes when the person comes back and has answered elsewhere', async () => {
  await show({ people: 1, id: 7, name: 'Selvaraj', until });
  mockGet.mockResolvedValue({ data: { line: null } });
  await act(async () => { document.dispatchEvent(new Event('visibilitychange')); });
  expect(said()).toBeNull();
});
