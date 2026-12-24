// An entry saved on a route that takes no readers (Text mode, a recording,
// an upload) is shared by a second request. When that one fails, the form
// says that no other user can read the entry only if Loore itself refused:
// after a proxy's 502 or no answer at all the entry may be shared.
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({
    user: { id: 1, username: 'anna', default_ai_usage: 'chat', circles_enabled: true },
  }),
}));
const mockToast = jest.fn();
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: mockToast }),
}));
jest.mock('./StreamingMicButton', () => ({ __esModule: true, default: () => null }));
const mockGet = jest.fn();
const mockPost = jest.fn();
const mockPut = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...a) => mockGet(...a),
    post: (...a) => mockPost(...a),
    put: (...a) => mockPut(...a),
    delete: jest.fn(() => Promise.resolve({ data: {} })),
  },
}));

import React, { createRef } from 'react';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import NodeForm from './NodeForm';

const REFUSED = 'The entry is saved and no other user can read it. Sharing it did not work: ';
const UNKNOWN = 'The entry is saved. Loore got no answer about sharing it. Open the entry to see who can read it.';
const PAGE = '<html><title>502 Bad Gateway</title></html>';

beforeEach(() => {
  localStorage.clear();
  [mockGet, mockPost, mockPut, mockToast].forEach((m) => m.mockReset());
  mockGet.mockImplementation((url) => (url === '/circles'
    ? Promise.resolve({ data: { circles: [
      { id: 1, name: 'Close friends', members: [{ username: 'ben' }], shared_count: 1 },
    ] } })
    : Promise.reject({ response: { status: 404 } })));
  mockPost.mockImplementation((url) => Promise.resolve({
    data: url === '/circles/audience-preview' ? { readers: ['ben'] }
      : url === '/textmode/start' ? { user_node_id: 41, tip_id: 41 } : {} }));
  jest.spyOn(console, 'error').mockImplementation(() => {});
});
afterEach(() => console.error.mockRestore());

test.each([
  ['a refusal', { status: 400, data: { error: 'Nobody is in this circle.' } }, `${REFUSED}Nobody is in this circle.`],
  ['an error of Loore\'s', { status: 500, data: { error: 'DB error sharing the entry' } }, `${REFUSED}DB error sharing the entry`],
  ['a proxy\'s 502', { status: 502, data: PAGE }, UNKNOWN],
  ['a proxy\'s 504', { status: 504, data: PAGE }, UNKNOWN],
  ['a 503 in JSON', { status: 503, data: { error: 'Service unavailable' } }, UNKNOWN],
  ['a page instead of JSON', { status: 500, data: '<html></html>' }, UNKNOWN],
  ['an empty answer', { status: 500, data: '' }, UNKNOWN],
  ['no answer', undefined, UNKNOWN],
])('%s', async (_, response, said) => {
  mockPut.mockImplementation(() => Promise.reject(
    Object.assign(new Error('Request failed'), { response })));
  const ref = createRef();
  const onSuccess = jest.fn();
  render(
    <MemoryRouter>
      <NodeForm ref={ref} parentId={null} onSuccess={onSuccess} allowAgenticPrompt />
    </MemoryRouter>,
  );
  fireEvent.change(screen.getAllByRole('textbox')[0], { target: { value: 'A new entry.' } });
  fireEvent.click(await screen.findByRole('button', { name: 'Circles' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Close friends' }));
  await screen.findByText('@ben can read this entry and reply to it. No other user can.');
  // The form hears of the readers right after the sentence shows them.
  await act(async () => { await new Promise((done) => { setTimeout(done, 30); }); });
  await act(async () => { await ref.current.submit(); });
  await waitFor(() => expect(onSuccess).toHaveBeenCalledTimes(1));
  expect(mockPut.mock.calls.map(([url]) => url)).toEqual(['/nodes/41/audience']);
  expect(mockToast.mock.calls.map(([text]) => text)).toEqual([said]);
});
