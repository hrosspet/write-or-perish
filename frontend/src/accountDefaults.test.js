// Default privacy and Default AI usage are the account's: set on one device,
// they count on every other too (A.254). The real UserProvider and writing
// form, with a small stand-in for the server.
import React from 'react';
import { render, screen, fireEvent, act, cleanup } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { UserProvider, useUser } from './contexts/UserContext';
import NodeForm from './components/NodeForm';

jest.mock('./contexts/ToastContext', () => ({ useToast: () => ({ addToast: jest.fn() }) }));
let mockMic;
jest.mock('./components/StreamingMicButton', () => ({
  __esModule: true,
  default: (props) => { mockMic = props; return null; },
}));
let mockServer;
jest.mock('./api', () => ({
  __esModule: true,
  default: {
    get: (url) => {
      if (url === '/dashboard') {
        mockServer.reads += 1;
        return mockServer.answer({ data: { user: { ...mockServer.account } } });
      }
      if (url === '/nodes/7') return Promise.resolve({ data: { ...mockServer.parent } });
      return Promise.reject({ response: { status: 404 } });
    },
    post: (url, body) => {
      if (url === '/nodes/') mockServer.sent.push(body);
      return Promise.resolve({ data: { id: 90 } });
    },
    patch: () => Promise.resolve({}),
    delete: () => Promise.resolve({}),
  },
}));

const account = (privacy, aiUsage) => ({
  default_privacy_level: privacy, default_ai_usage: aiUsage,
});
const settle = async () => {
  for (let i = 0; i < 4; i += 1) {
    await act(async () => { await Promise.resolve(); }); // eslint-disable-line no-await-in-loop
  }
};
const wait = (seconds) => act(async () => { jest.advanceTimersByTime(seconds * 1000); });
let here;
function App({ form }) {
  here = useUser();
  return here.user && form ? <NodeForm onSuccess={jest.fn()} {...form} /> : null;
}
let page;
const show = (form) => <MemoryRouter><UserProvider><App form={form} /></UserProvider></MemoryRouter>;
const open = async (defaults, form = {}) => {
  Object.assign(mockServer.account, defaults);
  page = render(show(form));
  await settle();
};
const changedElsewhere = (defaults) => Object.assign(mockServer.account, defaults);
const comesBack = async () => {
  await act(async () => { document.dispatchEvent(new Event('visibilitychange')); });
  await settle();
};
const box = () => screen.getByRole('textbox');
const write = (value) => fireEvent.change(box(), { target: { value } });
const picker = (own) => screen.queryAllByRole('combobox')
  .find((select) => [...select.options].some((option) => option.value === own));
const pick = (own, value) => fireEvent.change(picker(own), { target: { value } });
const shown = () => [picker('private')?.value, picker('none')?.value];

beforeEach(() => {
  jest.useFakeTimers();
  localStorage.clear();
  mockServer = {
    account: {
      id: 5, username: 'ines', craft_mode: true,
      timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    },
    parent: { privacy_level: 'public', ai_usage: 'chat', reply_ai_usage: 'chat', user: { id: 5 } },
    reads: 0,
    sent: [],
    answer: (found) => Promise.resolve(found),
  };
});
afterEach(() => {
  cleanup();
  jest.useRealTimers();
});

describe('made stricter on another device', () => {
  const stricter = async (form) => {
    await open(account('public', 'chat'), form);
    expect(shown()).toEqual(['public', 'chat']);
  };
  const back = async () => {
    changedElsewhere(account('private', 'none'));
    await wait(31);
    await comesBack();
  };

  test('an empty form takes it', async () => {
    await stricter();
    await back();
    expect(shown()).toEqual(['private', 'none']);
  });

  test('a form with text takes it', async () => {
    await stricter();
    write('The river was high.');
    await back();
    expect(shown()).toEqual(['private', 'none']);
    expect(box()).toHaveValue('The river was high.');
  });

  test('what was picked stays, the other follows', async () => {
    await stricter();
    pick('private', 'public');
    await back();
    expect(shown()).toEqual(['public', 'none']);
  });

  test('both picked: both stay', async () => {
    await stricter();
    pick('private', 'public');
    pick('none', 'train');
    await back();
    expect(shown()).toEqual(['public', 'train']);
  });

  test('a reply keeps its thread\'s', async () => {
    await open(account('public', 'chat'), { parentId: 7, parentPrivacyLevel: 'public', parentReplyAiUsage: 'chat' });
    expect(shown()).toEqual(['public', 'chat']);
    await back();
    expect(shown()).toEqual(['public', 'chat']);
  });

  test('an edit keeps the entry\'s', async () => {
    await open(account('public', 'chat'), {
      editMode: true, nodeId: 9, initialContent: 'x', initialPrivacyLevel: 'public', initialAiUsage: 'chat',
    });
    await back();
    expect(shown()).toEqual(['public', 'chat']);
  });

  test('the next form starts with it', async () => {
    await open(account('public', 'chat'), null);
    await back();
    page.rerender(show({}));
    await settle();
    expect(shown()).toEqual(['private', 'none']);
  });

  test('Send before the answer sends what the form shows', async () => {
    await stricter({ hidePowerFeatures: false });
    write('The river was high.');
    changedElsewhere(account('private', 'none'));
    await wait(31);
    let answers;
    mockServer.answer = (found) => new Promise((resolve) => { answers = () => resolve(found); });
    await comesBack();
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Send' })); });
    await settle();
    expect(mockServer.sent).toEqual([expect.objectContaining({ privacy_level: 'public', ai_usage: 'chat' })]);
    await act(async () => answers());
  });
});

describe('made more open on another device', () => {
  const back = async () => {
    changedElsewhere(account('public', 'chat'));
    await wait(31);
    await comesBack();
  };

  test('an empty form takes it', async () => {
    await open(account('private', 'none'));
    await back();
    expect(shown()).toEqual(['public', 'chat']);
  });

  test('a form with text stays as it is', async () => {
    await open(account('private', 'none'));
    write('The river was high.');
    await back();
    expect(shown()).toEqual(['private', 'none']);
  });

  test('without selectors the form shows them then, so it can be changed', async () => {
    await open(account('private', 'none'), { hidePowerFeatures: true });
    write('The river was high.');
    expect(shown()).toEqual([undefined, undefined]);
    await back();
    expect(shown()).toEqual(['private', 'none']);
    pick('none', 'chat');
    expect(shown()).toEqual(['private', 'chat']);
    fireEvent.click(screen.getByRole('button', { name: 'Discard draft' }));
    await settle();
    expect(box()).toHaveValue('');
    expect(shown()).toEqual([undefined, undefined]);
  });

  test('what was picked stays', async () => {
    await open(account('private', 'chat'));
    pick('private', 'private');
    pick('none', 'none');
    await back();
    expect(shown()).toEqual(['private', 'none']);
  });

  test('a form with a recording stays as it is', async () => {
    await open(account('private', 'chat'));
    await act(async () => { mockMic.onRecordingStart(); });
    changedElsewhere(account('public', 'train'));
    await wait(31);
    await comesBack();
    expect(shown()).toEqual(['private', 'chat']);
  });

  test('a form with a file stays as it is', async () => {
    await open(account('private', 'chat'));
    const chooser = document.querySelector('input[type="file"]');
    fireEvent.change(chooser, { target: { files: [new File(['x'], 'river.webm', { type: 'audio/webm' })] } });
    changedElsewhere(account('public', 'train'));
    await wait(31);
    await comesBack();
    expect(shown()).toEqual(['private', 'chat']);
  });
});

describe('reading the account again', () => {
  test('once in 30 seconds', async () => {
    await open(account('public', 'chat'));
    expect(mockServer.reads).toBe(1);
    await wait(29);
    await comesBack();
    expect(mockServer.reads).toBe(1);
    await wait(2);
    await comesBack();
    await comesBack();
    expect(mockServer.reads).toBe(2);
    await wait(31);
    await act(async () => { window.dispatchEvent(new Event('focus')); });
    expect(mockServer.reads).toBe(3);
  });

  test('when a form for a new entry opens', async () => {
    await open(account('public', 'chat'), null);
    changedElsewhere(account('private', 'none'));
    await wait(31);
    page.rerender(show({}));
    await settle();
    expect(mockServer.reads).toBe(2);
    expect(shown()).toEqual(['private', 'none']);
  });

  test('not for a reply\'s', async () => {
    await open(account('public', 'chat'), null);
    await wait(31);
    page.rerender(show({ parentId: 7 }));
    await settle();
    expect(mockServer.reads).toBe(1);
  });

  test('without a connection nothing changes', async () => {
    await open(account('public', 'chat'));
    write('The river was high.');
    changedElsewhere(account('private', 'none'));
    mockServer.answer = () => Promise.reject(new Error('Network Error'));
    await wait(31);
    await comesBack();
    expect(mockServer.reads).toBe(2);
    expect(shown()).toEqual(['public', 'chat']);
    expect(here.error).toBeNull();
    expect(here.user.username).toBe('ines');
  });

  test('an answer older than a change made here is dropped', async () => {
    await open(account('public', 'chat'));
    let answers;
    const old = { data: { user: { ...mockServer.account } } };
    mockServer.answer = () => new Promise((resolve) => { answers = () => resolve(old); });
    await wait(31);
    await comesBack();
    // Account's save, answered before the older reading.
    act(() => here.setUser({ ...here.user, ...account('private', 'none') }));
    await act(async () => answers());
    await settle();
    expect(shown()).toEqual(['private', 'none']);
  });

  test('takes only the two defaults, and nothing when they are the same', async () => {
    await open(account('public', 'chat'));
    const before = here.user;
    changedElsewhere({ username: 'renamed', approved: false });
    await wait(31);
    await comesBack();
    expect(here.user).toBe(before);
    changedElsewhere(account('private', 'chat'));
    await wait(31);
    await comesBack();
    expect(here.user).toEqual({ ...before, default_privacy_level: 'private' });
  });
});
