// Somebody wrote in a thread of two: one line on Home until the thread
// was opened, and the switch for it in the thread's banner.
const mockGet = jest.fn();
const mockPut = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: { get: (...a) => mockGet(...a), put: (...a) => mockPut(...a) },
}));
let mockUser;
jest.mock('../contexts/UserContext', () => ({ useUser: () => ({ user: mockUser }) }));

import React from 'react';
import { render, screen, act, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import HomeThreadLine from './HomeThreadLine';
import ThreadTellsSwitch from './ThreadTellsSwitch';
import { hasTellsSwitch } from '../utils/circles';

const show = async () => {
  await act(async () => { render(<MemoryRouter><HomeThreadLine /></MemoryRouter>); });
};

beforeEach(() => {
  mockGet.mockReset();
  mockPut.mockReset();
  mockUser = { username: 'anna', circles_enabled: true };
});

test('says who wrote and opens the message', async () => {
  mockGet.mockResolvedValue({ data: { line: { entry_id: 5, node_id: 9, username: 'ben' } } });
  await show();
  expect(mockGet).toHaveBeenCalledWith('/circles/line-on-home');
  expect(screen.getByTestId('home-thread-line')).toHaveTextContent('@ben wrote to you. Open');
  expect(screen.getByRole('link', { name: 'Open' })).toHaveAttribute('href', '/node/9');
});

test('nothing without news, on an error, and without Circles', async () => {
  mockGet.mockResolvedValue({ data: { line: null } });
  await show();
  mockGet.mockRejectedValue(new Error('offline'));
  await show();
  expect(screen.queryByTestId('home-thread-line')).toBeNull();
  mockGet.mockClear();
  mockUser = { username: 'anna' };
  await show();
  expect(mockGet).not.toHaveBeenCalled();
});

test('a Home that stayed open asks again when the person comes back', async () => {
  mockGet.mockResolvedValueOnce({ data: { line: null } });
  await show();
  mockGet.mockResolvedValueOnce({ data: { line: { entry_id: 5, node_id: 9, username: 'ben' } } });
  await act(async () => { document.dispatchEvent(new Event('visibilitychange')); });
  expect(screen.getByTestId('home-thread-line')).toBeInTheDocument();
});

const audience = {
  entry_id: 5, by_loore: true, other: 'ben', readers: ['anna', 'ben'], tells: true,
};

test('the switch says what Home does and changes it', async () => {
  mockPut.mockResolvedValue({ data: { tells: false } });
  render(<ThreadTellsSwitch audience={audience} />);
  expect(screen.getByText(/Home has a line when @ben writes\./)).toBeInTheDocument();
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Turn it off' })); });
  expect(mockPut).toHaveBeenCalledWith('/circles/threads/5/tells', { on: false });
  expect(screen.getByText(/Home has no line when @ben writes\./)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Turn it on' })).toBeInTheDocument();
});

test('a change that failed is said and nothing changes', async () => {
  mockPut.mockRejectedValue(new Error('offline'));
  render(<ThreadTellsSwitch audience={audience} />);
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Turn it off' })); });
  expect(screen.getByRole('alert')).toHaveTextContent('That did not work. Try again.');
  expect(screen.getByRole('button', { name: 'Turn it off' })).toBeInTheDocument();
});

test('the switch is there only while both read a thread of two', () => {
  expect(hasTellsSwitch(audience)).toBe(true);
  expect(hasTellsSwitch({ ...audience, tells: null })).toBe(false);
  expect(hasTellsSwitch({ ...audience, other: null })).toBe(false);
  expect(hasTellsSwitch({ ...audience, readers: ['anna'] })).toBe(false);
  expect(hasTellsSwitch({ entry_id: 5, author: 'ben', readers: ['anna', 'chidi'] })).toBe(false);
});
