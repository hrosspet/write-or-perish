// "Your Loore is new and empty." on Home (A.202): for an account the
// server says is empty, once (the server is told when it is shown), with a
// link to the Import page, and it can be closed.
import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';

let mockUserCtx;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => mockUserCtx,
}));
const mockPost = jest.fn(() => Promise.resolve({ data: {} }));
jest.mock('../api', () => ({
  __esModule: true,
  default: { post: (...args) => mockPost(...args), get: jest.fn(), put: jest.fn() },
}));

// eslint-disable-next-line import/first
import EmptyAccountNotice from './EmptyAccountNotice';

const TEXT = 'Your Loore is new and empty. You can bring what you have already written: an export of your ChatGPT or Claude conversations, your X archive, or notes as Markdown, Word or PDF.';

const show = (user) => {
  mockUserCtx = { user, setUser: jest.fn() };
  return render(
    <MemoryRouter initialEntries={['/']}>
      <Routes>
        <Route path="/" element={<EmptyAccountNotice />} />
        <Route path="/import" element={<div>import-page</div>} />
      </Routes>
    </MemoryRouter>,
  );
};

beforeEach(() => {
  mockPost.mockReset();
  mockPost.mockResolvedValue({ data: {} });
});

test('an empty account is told once, with the way to Import', () => {
  show({ username: 'sam', empty_account_notice: true });
  expect(screen.getByTestId('empty-account-notice')).toHaveTextContent(TEXT);
  expect(mockPost).toHaveBeenCalledTimes(1);
  expect(mockPost).toHaveBeenCalledWith('/dashboard/empty-notice');
  fireEvent.click(screen.getByRole('link', { name: 'Import' }));
  expect(screen.getByText('import-page')).toBeInTheDocument();
});

test('it can be closed', () => {
  show({ username: 'sam', empty_account_notice: true });
  fireEvent.click(screen.getByRole('button', { name: 'Close' }));
  expect(screen.queryByTestId('empty-account-notice')).toBeNull();
});

test('nothing for an account with entries, or once shown', () => {
  show({ username: 'sam', empty_account_notice: false });
  expect(screen.queryByTestId('empty-account-notice')).toBeNull();
  expect(mockPost).not.toHaveBeenCalled();
});
