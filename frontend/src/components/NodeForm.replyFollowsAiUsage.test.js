// A reply form starts with the AI usage the page holds for replies under the
// entry above it (parentReplyAiUsage, the server's reply_ai_usage) and follows
// it while it is open, as it does with the privacy level. Outside Craft mode
// the selector is not drawn, so nobody would see a stale one.
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({
    user: {
      id: 1, username: 'u', default_ai_usage: 'chat', default_privacy_level: 'private',
    },
  }),
}));
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: jest.fn() }),
}));
let mockMic;
jest.mock('./StreamingMicButton', () => ({
  __esModule: true, default: (props) => { mockMic = props; return null; },
}));
const mockGet = jest.fn();
const mockPost = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...a) => mockGet(...a),
    post: (...a) => mockPost(...a),
    put: jest.fn(() => Promise.resolve({ data: {} })),
    delete: jest.fn(() => Promise.resolve({ data: {} })),
  },
}));

import React from 'react';
import { render, screen, fireEvent, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import NodeForm from './NodeForm';

const none = () => Promise.reject({ response: { status: 404 } });
const answers = ({ parent = () => new Promise(() => {}), draft = none }) => mockGet
  .mockImplementation((url) => (url.startsWith('/nodes/10') ? parent() : draft()));
const entry = (reply_ai_usage) => () => Promise.resolve({
  data: { id: 10, node_type: 'user', user: { id: 1 }, privacy_level: 'private',
    ai_usage: 'chat', reply_ai_usage },
});

beforeEach(() => {
  localStorage.clear();
  mockGet.mockReset();
  mockPost.mockReset();
  mockPost.mockImplementation(() => Promise.resolve({ data: { id: 11 } }));
  jest.spyOn(console, 'error').mockImplementation(() => {});
});
afterEach(() => console.error.mockRestore());

const sent = () => mockPost.mock.calls.filter(([url]) => url === '/nodes/').map(([, body]) => body);

describe.each([
  ['with craft mode', false],
  ['without craft mode', true],
])('%s', (_name, hidePowerFeatures) => {
  const form = (parentReplyAiUsage) => (
    <MemoryRouter>
      <NodeForm parentId={10} parentPrivacyLevel="private" onSuccess={jest.fn()}
        parentReplyAiUsage={parentReplyAiUsage} hidePowerFeatures={hidePowerFeatures} />
    </MemoryRouter>
  );
  const open = async (usage) => {
    const view = render(form(usage));
    await act(async () => {});
    return { becomes: async (next) => { view.rerender(form(next)); await act(async () => {}); } };
  };
  const send = async () => {
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'My reply.' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Send' })); });
    return sent()[0].ai_usage;
  };

  test.each([
    ['has not answered', () => new Promise(() => {})],
    ['failed', () => Promise.reject({ response: { status: 500 } })],
  ])('starts with it while the request for the parent %s', async (_case, parent) => {
    answers({ parent });
    await open('none');
    expect(mockMic.aiUsage).toBe('none');
    expect(await send()).toBe('none');
  });

  test('follows the entry set to None, and back', async () => {
    answers({ parent: entry('chat') });
    const page = await open('chat');
    expect(mockMic.aiUsage).toBe('chat');
    await page.becomes('none');
    expect(mockMic.aiUsage).toBe('none');
    await page.becomes('chat');
    expect(mockMic.aiUsage).toBe('chat');
    await page.becomes('none');
    expect(await send()).toBe('none');
  });

  test('the server\'s answer at the opening stands over the page\'s older value', async () => {
    answers({ parent: entry('none') });
    const page = await open('chat');
    expect(mockMic.aiUsage).toBe('none');
    await page.becomes('chat'); // the same value again: nothing has changed
    expect(await send()).toBe('none');
  });

  test('a choice kept with the draft wins', async () => {
    answers({
      parent: entry('chat'),
      draft: () => Promise.resolve({
        data: { id: 5, content: 'Begun.', privacy_level: null, ai_usage: 'train' },
      }),
    });
    const page = await open('chat');
    await page.becomes('none');
    expect(await send()).toBe('train');
  });
});

test('a choice made in the selector wins, whatever the entry above becomes', async () => {
  answers({ parent: entry('chat') });
  const form = (usage) => (
    <MemoryRouter>
      <NodeForm parentId={10} parentPrivacyLevel="private" onSuccess={jest.fn()}
        parentReplyAiUsage={usage} />
    </MemoryRouter>
  );
  const view = render(form('chat'));
  await act(async () => {});
  const usage = () => screen.getAllByRole('combobox')
    .find((select) => [...select.options].some(({ value }) => value === 'none'));
  fireEvent.change(usage(), { target: { value: 'train' } });
  view.rerender(form('none'));
  await act(async () => {});
  expect(usage()).toHaveValue('train');
});

test('under another entry it has the settings of that one', async () => {
  mockGet.mockImplementation((url) => (url.startsWith('/nodes/')
    ? entry(url === '/nodes/10' ? 'chat' : 'train')() : none()));
  const form = (parentId, usage) => (
    <MemoryRouter>
      <NodeForm parentId={parentId} parentPrivacyLevel="private" onSuccess={jest.fn()}
        parentReplyAiUsage={usage} />
    </MemoryRouter>
  );
  const view = render(form(10, 'chat'));
  await act(async () => {});
  view.rerender(form(10, 'none'));
  await act(async () => {});
  expect(mockMic.aiUsage).toBe('none');
  view.rerender(form(11, 'none'));
  await act(async () => {});
  expect(mockMic.aiUsage).toBe('train');
});
