// Write new entry without craft mode (Peter, 2026-12-11: "a simplified view
// without the privacy, ai usage, agentic reply, and auto-generate should be
// shown. The choices should be prefilled as they are prefilled now"): the
// form hides the four controls (hidePowerFeatures, as the reply form and
// Text mode do without craft mode) and sends what they would have shown.
// Each case sends one entry from the full form (craft mode on, nothing
// touched) and one from the simplified form, with the same account and the
// same remembered choices, and the requests must be the same.
let mockUser;
jest.mock('../contexts/UserContext', () => ({ useUser: () => ({ user: mockUser }) }));
jest.mock('../contexts/ToastContext', () => ({ useToast: () => ({ addToast: jest.fn() }) }));
jest.mock('./StreamingMicButton', () => ({ __esModule: true, default: () => null }));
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

import React, { createRef } from 'react';
import { render, screen, fireEvent, act, cleanup } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import NodeForm, {
  AUDIO_NEEDS_AI_ACCOUNT, AUDIO_NEEDS_AI_CRAFT, ENTRY_WILL_BE_PUBLIC, LOORE_WILL_REPLY,
} from './NodeForm';

beforeEach(() => {
  localStorage.clear();
  mockGet.mockReset();
  mockPost.mockReset();
  mockGet.mockRejectedValue({ response: { status: 404 } });  // no draft
  mockPost.mockImplementation((url) => {
    if (url === '/textmode/start') {
      return Promise.resolve({ data: { conversation_id: 10, user_node_id: 20, tip_id: 20 } });
    }
    if (url === '/nodes/') return Promise.resolve({ data: { id: 20, tip_id: 20 } });
    if (url.endsWith('/llm')) return Promise.resolve({ data: { node_id: 80 } });
    return Promise.resolve({ data: {} });
  });
});

// The Write new entry form as App opens it; `simplified` = craft mode off.
async function sendEntry(simplified) {
  const ref = createRef();
  render(
    <MemoryRouter>
      <NodeForm ref={ref} parentId={null} allowAgenticPrompt hidePowerFeatures={simplified}
        onSuccess={jest.fn()} />
    </MemoryRouter>,
  );
  const controls = {
    privacy: screen.queryByText('Privacy Level'),
    aiUsage: screen.queryByText('AI Usage'),
    agentic: screen.queryByText('Agentic Reply'),
    autoGenerate: screen.queryByText('Auto-generate'),
  };
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'A thought.' } });
  await act(async () => { await ref.current.submit(); });
  const calls = mockPost.mock.calls.map(([url, body]) => [url, body]);
  mockPost.mockClear();
  cleanup();
  return { calls, controls };
}

// Both forms read the remembered choices, and the full one writes back
// what it showed; each starts from the same storage.
async function bothForms(remembered = {}) {
  const set = () => {
    localStorage.clear();
    Object.entries(remembered).forEach(([k, v]) => localStorage.setItem(k, v));
  };
  set();
  const full = await sendEntry(false);
  set();
  const simple = await sendEntry(true);
  return { full, simple };
}

const cases = [
  ['an account whose default AI usage is None', { default_ai_usage: 'none', default_privacy_level: 'private' }, {}],
  ['an account whose default AI usage is Chat', { default_ai_usage: 'chat', default_privacy_level: 'private' }, {}],
  ['remembered: Agentic Reply off, Auto-generate on', { default_ai_usage: 'chat' },
    { loore_agentic_reply: 'false', loore_auto_generate: 'true' }],
  ['remembered: Agentic Reply off, Auto-generate off', { default_ai_usage: 'chat' },
    { loore_agentic_reply: 'false', loore_auto_generate: 'false' }],
  ['remembered: Agentic Reply on, Auto-generate off', { default_ai_usage: 'chat' },
    { loore_agentic_reply: 'true', loore_auto_generate: 'false' }],
  ['remembered choices: Train, Private', { default_ai_usage: 'none' },
    { loore_last_ai_usage: 'train', loore_last_privacy_level: 'private' }],
  ['remembered AI usage None over an account default of Chat', { default_ai_usage: 'chat' },
    { loore_last_ai_usage: 'none' }],
  ['an account whose default privacy is Public', { default_ai_usage: 'chat', default_privacy_level: 'public' }, {}],
  ['a remembered Circles (no longer offered)', { default_ai_usage: 'chat', default_privacy_level: 'private' },
    { loore_last_privacy_level: 'circles' }],
];

test.each(cases)('%s: the simplified form sends what the full form sends', async (_name, defaults, remembered) => {
  mockUser = { id: 1, username: 'u', ...defaults };
  const { full, simple } = await bothForms(remembered);
  expect(full.calls.length).toBeGreaterThan(0);
  expect(simple.calls).toEqual(full.calls);
  // The full form shows the controls; the simplified one none of them.
  expect(full.controls.privacy).not.toBeNull();
  expect(full.controls.aiUsage).not.toBeNull();
  expect(simple.controls).toEqual({ privacy: null, aiUsage: null, agentic: null, autoGenerate: null });
});

// The values themselves, for the cases Peter named.
test('Default AI usage None stays None, private, with no reply asked for', async () => {
  mockUser = { id: 1, username: 'u', default_ai_usage: 'none', default_privacy_level: 'private' };
  const { simple } = await bothForms();
  expect(simple.calls).toHaveLength(1);
  const [url, body] = simple.calls[0];
  expect(url).toBe('/nodes/');
  expect(body).toEqual(expect.objectContaining({ ai_usage: 'none', privacy_level: 'private' }));
  expect(body.agentic).toBeUndefined();
  expect(body.auto_generate).toBeUndefined();
});

test('a fresh account with Chat: the agentic path with Auto-generate on, as prefilled', async () => {
  mockUser = { id: 1, username: 'u', default_ai_usage: 'chat', default_privacy_level: 'private' };
  const { simple } = await bothForms();
  expect(simple.calls).toEqual([['/textmode/start', expect.objectContaining({
    content: 'A thought.', ai_usage: 'chat', privacy_level: 'private', auto_generate: true,
  })]]);
});

test('Auto-generate on with Agentic Reply off: the entry, then the reply', async () => {
  mockUser = { id: 1, username: 'u', default_ai_usage: 'chat' };
  const { simple } = await bothForms({ loore_agentic_reply: 'false', loore_auto_generate: 'true' });
  expect(simple.calls.map(([url]) => url)).toEqual(['/nodes/', '/nodes/20/llm']);
});

test('Auto-generate off as remembered: no reply', async () => {
  mockUser = { id: 1, username: 'u', default_ai_usage: 'chat' };
  const { simple } = await bothForms({ loore_agentic_reply: 'false', loore_auto_generate: 'false' });
  expect(simple.calls.map(([url]) => url)).toEqual(['/nodes/']);
});

// The review of PR 885: the simplified form stored the account's defaults
// the first time it opened, so a later change in Account never reached
// entries written there. A form without the controls stores nothing.
describe('the simplified form remembers nothing', () => {
  const renderSimplified = () => render(
    <MemoryRouter>
      <NodeForm parentId={null} allowAgenticPrompt hidePowerFeatures onSuccess={jest.fn()} />
    </MemoryRouter>,
  );

  test('opened once with Chat and Public, then Account set to None and Private: the next entry is private, None', async () => {
    mockUser = { id: 1, username: 'u', default_ai_usage: 'chat', default_privacy_level: 'public' };
    renderSimplified();          // opened and closed without sending
    cleanup();
    expect(localStorage.getItem('loore_last_privacy_level')).toBeNull();
    expect(localStorage.getItem('loore_last_ai_usage')).toBeNull();

    mockUser = { id: 1, username: 'u', default_ai_usage: 'none', default_privacy_level: 'private' };
    const { calls } = await sendEntry(true);
    expect(calls).toEqual([['/nodes/', expect.objectContaining({ privacy_level: 'private', ai_usage: 'none' })]]);
    expect(localStorage.getItem('loore_last_privacy_level')).toBeNull();
  });

  test('the full form still remembers what it shows, and the simplified form reads it', async () => {
    mockUser = { id: 1, username: 'u', default_ai_usage: 'chat', default_privacy_level: 'private' };
    render(
      <MemoryRouter>
        <NodeForm parentId={null} allowAgenticPrompt onSuccess={jest.fn()} />
      </MemoryRouter>,
    );
    fireEvent.change(screen.getByDisplayValue(/Chat · AI can use for responses/), { target: { value: 'train' } });
    cleanup();
    expect(localStorage.getItem('loore_last_ai_usage')).toBe('train');
    localStorage.setItem('loore_agentic_reply', 'false');
    localStorage.setItem('loore_auto_generate', 'false');
    const { calls } = await sendEntry(true);
    expect(calls).toEqual([['/nodes/', expect.objectContaining({ ai_usage: 'train', privacy_level: 'private' })]]);
  });
});

describe('a remembered Circles cannot block Send', () => {
  test('the simplified form sends the account default instead (Circles is refused by /textmode/start)', async () => {
    mockUser = { id: 1, username: 'u', default_ai_usage: 'chat', default_privacy_level: 'private' };
    localStorage.setItem('loore_last_privacy_level', 'circles');
    const { calls } = await sendEntry(true);
    expect(calls).toEqual([['/textmode/start', expect.objectContaining({ privacy_level: 'private' })]]);
  });

  test('the full form does not offer Circles', () => {
    mockUser = { id: 1, username: 'u', default_ai_usage: 'chat', default_privacy_level: 'private' };
    render(
      <MemoryRouter>
        <NodeForm parentId={null} allowAgenticPrompt onSuccess={jest.fn()} />
      </MemoryRouter>,
    );
    expect(screen.getByRole('option', { name: /Circles/ })).toBeDisabled();
  });
});

// Record and Upload are off with AI usage None; without the AI usage
// control the reason names what the person can change.
describe('why Record and Upload are off, in the simplified form', () => {
  const uploadReason = () => screen.getByRole('button', { name: 'Upload' }).parentElement.getAttribute('title');
  const renderForm = (simplified) => render(
    <MemoryRouter>
      <NodeForm parentId={null} allowAgenticPrompt hidePowerFeatures={simplified} onSuccess={jest.fn()} />
    </MemoryRouter>,
  );

  test('from the account default: the Account page\'s Default AI usage', () => {
    mockUser = { id: 1, username: 'u', default_ai_usage: 'none' };
    renderForm(true);
    expect(uploadReason()).toBe(AUDIO_NEEDS_AI_ACCOUNT);
  });

  test('from a choice made with craft mode on: craft mode', () => {
    mockUser = { id: 1, username: 'u', default_ai_usage: 'chat' };
    localStorage.setItem('loore_last_ai_usage', 'none');
    renderForm(true);
    expect(uploadReason()).toBe(AUDIO_NEEDS_AI_CRAFT);
  });

  test('the full form keeps naming its own AI Usage control', () => {
    mockUser = { id: 1, username: 'u', default_ai_usage: 'none' };
    renderForm(false);
    expect(uploadReason()).toMatch(/^Set AI Usage to Chat or Train/);
  });
});

// "This entry will be public." above Send when the privacy control is
// hidden (Peter, 2026-12-11: "yes pls" to one line when it is not Private).
describe('the line that says a new entry will be public', () => {
  const line = () => screen.queryByTestId('entry-privacy-line');
  const form = (props) => (
    <MemoryRouter>
      <NodeForm parentId={null} allowAgenticPrompt onSuccess={jest.fn()} {...props} />
    </MemoryRouter>
  );

  test('simplified form, account default Public: the line, above Send', () => {
    mockUser = { id: 1, username: 'u', default_ai_usage: 'chat', default_privacy_level: 'public' };
    render(form({ hidePowerFeatures: true }));
    expect(line()).toHaveTextContent(ENTRY_WILL_BE_PUBLIC);
    expect(ENTRY_WILL_BE_PUBLIC).toBe('This entry will be public.');
    const send = screen.getByRole('button', { name: 'Send' });
    expect(line().compareDocumentPosition(send) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  test('simplified form, Public remembered from the full form: the line', () => {
    mockUser = { id: 1, username: 'u', default_ai_usage: 'chat', default_privacy_level: 'private' };
    localStorage.setItem('loore_last_privacy_level', 'public');
    render(form({ hidePowerFeatures: true }));
    expect(line()).toHaveTextContent('This entry will be public.');
  });

  test('Private: no line', () => {
    mockUser = { id: 1, username: 'u', default_ai_usage: 'chat', default_privacy_level: 'private' };
    render(form({ hidePowerFeatures: true }));
    expect(line()).toBeNull();
  });

  test('the full form shows its selector, no line', () => {
    mockUser = { id: 1, username: 'u', default_ai_usage: 'chat', default_privacy_level: 'public' };
    render(form({ hidePowerFeatures: false }));
    expect(line()).toBeNull();
  });

  test('it follows the value while the form is open (craft mode switched while writing)', () => {
    mockUser = { id: 1, username: 'u', default_ai_usage: 'chat', default_privacy_level: 'private' };
    const { rerender } = render(form({ hidePowerFeatures: true }));
    expect(line()).toBeNull();
    rerender(form({ hidePowerFeatures: false }));
    fireEvent.change(screen.getByDisplayValue(/Private · Only I can see this/), { target: { value: 'public' } });
    rerender(form({ hidePowerFeatures: true }));
    expect(line()).toHaveTextContent('This entry will be public.');
    rerender(form({ hidePowerFeatures: false }));
    fireEvent.change(screen.getByDisplayValue(/Public · Anyone can see this/), { target: { value: 'private' } });
    rerender(form({ hidePowerFeatures: true }));
    expect(line()).toBeNull();
  });

  test('Text mode without craft mode (the same form, a new entry) shows it too', () => {
    mockUser = { id: 1, username: 'u', default_ai_usage: 'chat', default_privacy_level: 'public' };
    render(
      <MemoryRouter>
        <NodeForm parentId={null} hidePowerFeatures hideAudioUpload aiUsageFromGlobalDefault
          onSubmitOverride={jest.fn()} onSuccess={jest.fn()} />
      </MemoryRouter>,
    );
    expect(line()).toHaveTextContent('This entry will be public.');
  });

  test('not on a reply or an edit (a reply under a public node has its own dialog)', () => {
    mockUser = { id: 1, username: 'u', default_ai_usage: 'chat', default_privacy_level: 'public' };
    mockGet.mockResolvedValue({ data: { privacy_level: 'public', user: { id: 1 } } });
    render(
      <MemoryRouter>
        <NodeForm parentId={5} parentPrivacyLevel="public" hidePowerFeatures onSuccess={jest.fn()} />
      </MemoryRouter>,
    );
    expect(line()).toBeNull();
    cleanup();
    render(
      <MemoryRouter>
        <NodeForm editMode nodeId={7} initialContent="Old" initialPrivacyLevel="public"
          initialAiUsage="chat" hidePowerFeatures onSuccess={jest.fn()} />
      </MemoryRouter>,
    );
    expect(line()).toBeNull();
  });

  test('an account default the Account page cannot set (Circles) starts Private: no line, sent Private', async () => {
    mockUser = { id: 1, username: 'u', default_ai_usage: 'chat', default_privacy_level: 'circles' };
    render(form({ hidePowerFeatures: true }));
    expect(line()).toBeNull();
    cleanup();
    const { calls } = await sendEntry(true);
    expect(calls).toEqual([['/textmode/start', expect.objectContaining({ privacy_level: 'private' })]]);
  });
});

// "Loore will reply to this entry." above Send when the Auto-generate
// control is hidden and Send will make Loore reply by itself (the
// first-visit stories, 2026-12-14): where craft mode says "AI will reply
// automatically after you submit.", and nowhere else.
describe('the line that says Loore will reply', () => {
  const line = () => screen.queryByTestId('entry-reply-line');
  const form = (props) => (
    <MemoryRouter>
      <NodeForm parentId={null} allowAgenticPrompt onSuccess={jest.fn()} {...props} />
    </MemoryRouter>
  );

  test('a fresh account with Chat: the line, above Send; craft mode says its own sentence', () => {
    mockUser = { id: 1, username: 'u', default_ai_usage: 'chat', default_privacy_level: 'private' };
    render(form({ hidePowerFeatures: true }));
    expect(line()).toHaveTextContent(LOORE_WILL_REPLY);
    expect(LOORE_WILL_REPLY).toBe('Loore will reply to this entry.');
    const send = screen.getByRole('button', { name: 'Send' });
    expect(line().compareDocumentPosition(send) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    cleanup();
    render(form({ hidePowerFeatures: false }));
    expect(screen.getByText('AI will reply automatically after you submit.')).toBeInTheDocument();
    expect(line()).toBeNull();
  });

  test('Agentic Reply off, Auto-generate on: still a reply, still the line', () => {
    mockUser = { id: 1, username: 'u', default_ai_usage: 'chat' };
    localStorage.setItem('loore_agentic_reply', 'false');
    localStorage.setItem('loore_auto_generate', 'true');
    render(form({ hidePowerFeatures: true }));
    expect(line()).toHaveTextContent('Loore will reply to this entry.');
  });

  test.each([
    ['AI usage None', { default_ai_usage: 'none', default_privacy_level: 'private' }, {}],
    ['Auto-generate off as remembered', { default_ai_usage: 'chat' }, { loore_auto_generate: 'false' }],
    ['a public entry (no automatic reply)', { default_ai_usage: 'chat', default_privacy_level: 'public' }, {}],
    ['remembered AI usage None over Chat', { default_ai_usage: 'chat' }, { loore_last_ai_usage: 'none' }],
  ])('%s: no line, and no reply is asked for', async (_name, defaults, remembered) => {
    mockUser = { id: 1, username: 'u', ...defaults };
    Object.entries(remembered).forEach(([k, v]) => localStorage.setItem(k, v));
    render(form({ hidePowerFeatures: true }));
    expect(line()).toBeNull();
    cleanup();
    const { calls } = await sendEntry(true);
    expect(calls.map(([url]) => url).some((u) => u.endsWith('/llm'))).toBe(false);
    const start = calls.find(([url]) => url === '/textmode/start');
    expect(start ? start[1].auto_generate : false).toBe(false);
  });

  test('not on a reply, an edit, or Text mode', () => {
    mockUser = { id: 1, username: 'u', default_ai_usage: 'chat', default_privacy_level: 'private' };
    mockGet.mockResolvedValue({ data: { privacy_level: 'private', user: { id: 1 } } });
    render(form({ hidePowerFeatures: true, parentId: 5 }));
    expect(line()).toBeNull();
    cleanup();
    render(
      <MemoryRouter>
        <NodeForm editMode nodeId={7} initialContent="Old" initialPrivacyLevel="private"
          initialAiUsage="chat" hidePowerFeatures onSuccess={jest.fn()} />
      </MemoryRouter>,
    );
    expect(line()).toBeNull();
    cleanup();
    render(
      <MemoryRouter>
        <NodeForm parentId={null} hidePowerFeatures hideAudioUpload aiUsageFromGlobalDefault
          onSubmitOverride={jest.fn()} onSuccess={jest.fn()} />
      </MemoryRouter>,
    );
    expect(line()).toBeNull();
  });
});
