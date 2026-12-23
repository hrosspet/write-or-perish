// What the person asked for (FIX_REQUESTS_V1) on the screens that were there
// before: the one line in "While you were away", the menu, and the words
// beside "Create issue". Off, all of them are as they were.
import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import api from '../api';
import ProposalInline from './ProposalInline';
import UpdatesModal from './UpdatesModal';

jest.mock('./MarkdownBody', () => ({ children }) => <div>{children}</div>);
jest.mock('../api', () => ({
  __esModule: true,
  default: { get: jest.fn(), post: jest.fn(), put: jest.fn() },
}));
let mockUser;
const mockSetUser = jest.fn();
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser, setUser: mockSetUser }),
}));

beforeEach(() => {
  mockUser = { fix_requests_enabled: true, has_fix_requests: false };
  mockSetUser.mockReset();
  api.post.mockReset().mockResolvedValue({ data: {} });
});

const line = (type, more) => ({
  changelog: [], polls: [],
  notifications: [{ id: 9, type, title: 'Revert acts at once', body: 'It asks first.', link: '/requests/3', ...more }],
});
const modal = (data, onClose = jest.fn()) => {
  render(
    <MemoryRouter>
      <Routes>
        <Route path="/" element={<UpdatesModal data={data} onClose={onClose} />} />
        <Route path="/requests/3" element={<p>the request</p>} />
      </Routes>
    </MemoryRouter>,
  );
  return onClose;
};

test('ready to try is told once: shown is read, and Later is not offered', async () => {
  modal(line('fix_ready_to_try'));
  expect(screen.getByText('What you asked for is ready to try')).toBeInTheDocument();
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/updates/notifications/9/read'));
  expect(screen.queryByText('Later')).toBeNull();
  expect(screen.getByRole('button', { name: 'Not now' })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Take a look' }));
  expect(await screen.findByText('the request')).toBeInTheDocument();
  expect(api.post).toHaveBeenCalledTimes(1);
});

test('a fix of the iPhone app is not called live', () => {
  modal(line('fix_in_next_app', { body: 'The next version of the iPhone app has it.' }));
  expect(screen.getByText('What you asked for is done')).toBeInTheDocument();
  expect(screen.queryByText('What you asked for is live')).toBeNull();
  expect(screen.queryByText('Later')).toBeNull();
});

test('other notifications are read only by "Got it", as before', () => {
  modal(line('fix_ready', { link: 'https://example.com/1' }));
  expect(api.post).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: 'Later' })).toBeInTheDocument();
});

const ISSUE = '### Issue Title\nT\n### Description\nD\n### Category\nbug';
const META = [{ name: 'propose_github_issue', status: 'success', apply_status: 'pending_approval' }];
const card = (meta = META) => render(
  <MemoryRouter>
    <ProposalInline content={ISSUE} nodeId={7} toolCallsMeta={meta} />
  </MemoryRouter>,
);

test('the issue is public without the name, and the card says where it stands', async () => {
  api.post.mockResolvedValue({ data: {
    status: 'completed', issue_url: 'https://x/9', issue_number: 9,
    issues: [{ index: 0, issue_url: 'https://x/9', issue_number: 9, followed: true }],
  } });
  card();
  expect(screen.getByText(/public on GitHub, without your name/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Create issue' }));
  expect(await screen.findByRole('link', { name: 'What you asked for' }))
    .toHaveAttribute('href', '/requests');
  // The menu has it from now on.
  const change = mockSetUser.mock.calls[0][0];
  expect(change({ id: 1 })).toEqual({ id: 1, has_fix_requests: true });
});

test('an issue filed before is not said to be followed', () => {
  card([{ ...META[0], apply_status: 'completed', filed: [{ index: 0, issue_url: 'https://x/2', issue_number: 2 }] }]);
  expect(screen.getByText('#2')).toBeInTheDocument();
  expect(screen.queryByText('What you asked for')).toBeNull();
});

test('off, the card says what is true then', () => {
  mockUser = {};
  card();
  expect(screen.getByText(/will show your Loore username/)).toBeInTheDocument();
});
