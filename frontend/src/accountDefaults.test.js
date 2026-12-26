// Default privacy and Default AI usage are the account's: set on one device,
// they count on every other too (A.254). The real UserProvider and writing
// form, with a small stand-in for the server.
import React from 'react';
import { render, screen, fireEvent, act, cleanup } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { UserProvider, useUser } from './contexts/UserContext';
import NodeForm from './components/NodeForm';
import { noteUnder } from './utils/writtenUnder';
import { forgetUnsavedForTests } from './utils/unsavedDrafts';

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
      if (url.startsWith('/drafts/?') && mockServer.draft) {
        return Promise.resolve({ data: { ...mockServer.draft } });
      }
      return Promise.reject({ response: { status: 404 } });
    },
    post: (url, body) => {
      if (url === '/nodes/') mockServer.sent.push(body);
      if (url === '/drafts/') {
        mockServer.saved.push(body);
        const { content, privacy_level = null, ai_usage = null } = body;
        mockServer.draft = {
          id: 1, content, privacy_level, ai_usage, version: `v${mockServer.saved.length}`,
          updated_at: '2026-12-25T01:00:00Z',
        };
        if (mockServer.isLost) return Promise.reject(new Error('Network Error'));
        return Promise.resolve({ data: { ...mockServer.draft } });
      }
      return mockServer.sending || Promise.resolve({ data: { id: 90 } });
    },
    patch: () => Promise.resolve({}),
    delete: (url) => {
      if (mockServer.isLost) return Promise.reject(new Error('Network Error'));
      if (mockServer.isOther) return Promise.reject({ response: { status: 404 } });
      if (url.startsWith('/drafts/')) mockServer.draft = null;
      return Promise.resolve({});
    },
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
  forgetUnsavedForTests();
  mockServer = {
    account: {
      id: 5, username: 'ines', craft_mode: true,
      timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    },
    parent: { privacy_level: 'public', ai_usage: 'chat', reply_ai_usage: 'chat', user: { id: 5 } },
    // Saves arrive and deletions don't, and none is answered.
    isLost: false,
    // The draft was changed elsewhere: it isn't the one that is deleted.
    isOther: false,
    // The answer to Send; null: at once.
    sending: null,
    reads: 0,
    sent: [],
    saved: [],
    draft: null,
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

// What a text was written under stays with it on this device, in every form
// that takes it, also after the page was loaded again.
describe('a text written under Private and None', () => {
  const typed = 'The river was high.';
  const closed = async () => { page.rerender(show(null)); await settle(); };
  const openedAgain = async (form = {}) => { page.rerender(show(form)); await settle(); };
  // Loaded again: nothing of the page is left but what the browser stores.
  const loadedAgain = async (defaults) => {
    page.unmount();
    await settle();
    await open(defaults);
  };
  const saved = async (text = typed) => {
    write(text);
    await wait(2);
    await settle();
  };
  const elsewhere = account('public', 'chat');
  const written = async () => {
    await open(account('private', 'none'));
    await saved();
    expect(mockServer.saved).toHaveLength(1);
    expect(mockServer.saved[0]).not.toHaveProperty('ai_usage');
  };
  const notes = () => JSON.parse(localStorage.getItem('loore_written_under:5'));

  test('the change saves nothing: it can have been sent on the other device', async () => {
    await written();
    changedElsewhere(elsewhere);
    await comesBack();
    await wait(10);
    expect(shown()).toEqual(['private', 'none']);
    expect(mockServer.saved).toHaveLength(1);
  });

  test('is that when it is closed and opened again', async () => {
    await written();
    changedElsewhere(elsewhere);
    await comesBack();
    await closed();
    await openedAgain();
    expect(box()).toHaveValue(typed);
    expect(shown()).toEqual(['private', 'none']);
  });

  test('and in a second form beside the first', async () => {
    await written();
    changedElsewhere(elsewhere);
    await comesBack();
    render(show({}));
    await settle();
    expect(screen.getAllByRole('textbox').map((one) => one.value)).toEqual([typed, typed]);
    const all = screen.getAllByRole('combobox').map((select) => select.value);
    expect(all.filter((value) => value === 'none')).toHaveLength(2);
    expect(all.filter((value) => value === 'private')).toHaveLength(2);
  });

  test('and when the page was loaded again after the change', async () => {
    await written();
    await loadedAgain(elsewhere);
    expect(box()).toHaveValue(typed);
    expect(shown()).toEqual(['private', 'none']);
    // The next letter changes nothing in that, nor does the time after it.
    await saved(`${typed} It`);
    expect(mockServer.saved[1]).not.toHaveProperty('ai_usage');
    await loadedAgain(elsewhere);
    expect(shown()).toEqual(['private', 'none']);
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Send' })); });
    expect(mockServer.sent[0]).toMatchObject({ privacy_level: 'private', ai_usage: 'none' });
  });

  test('without selectors they show then', async () => {
    mockServer.account.craft_mode = false;
    await open(account('private', 'none'), { hidePowerFeatures: true });
    await saved();
    page.unmount();
    await open(elsewhere, { hidePowerFeatures: true });
    expect(shown()).toEqual(['private', 'none']);
  });

  test('a stricter default still reaches a text', async () => {
    await open(elsewhere);
    await saved();
    await loadedAgain(account('public', 'none'));
    expect(shown()).toEqual(['public', 'none']);
    // It has been under None now.
    await loadedAgain(elsewhere);
    expect(shown()).toEqual(['public', 'none']);
  });

  test('what was chosen by hand counts', async () => {
    await written();
    changedElsewhere(elsewhere);
    await comesBack();
    pick('none', 'chat');
    await settle();
    expect(mockServer.saved[1]).toMatchObject({ ai_usage: 'chat' });
    await loadedAgain(elsewhere);
    expect(shown()).toEqual(['private', 'chat']);
  });

  test('changed on another device it is that too, unless something was chosen there', async () => {
    await written();
    Object.assign(mockServer.draft, { content: 'The river was high there.', version: 'v9' });
    await loadedAgain(elsewhere);
    expect(box()).toHaveValue('The river was high there.');
    expect(shown()).toEqual(['private', 'none']);
    Object.assign(mockServer.draft, { version: 'v10', ai_usage: 'train' });
    await loadedAgain(elsewhere);
    expect(shown()).toEqual(['private', 'train']);
  });

  const both = () => ['private', 'none'].map((own) => screen.getAllByRole('combobox')
    .filter((select) => [...select.options].some((option) => option.value === own))
    .map((select) => select.value));

  test('changed on another device, in a form beside the one that has it as it was', async () => {
    await written();
    Object.assign(mockServer.draft, { content: 'The river was high there.', version: 'v9' });
    changedElsewhere(elsewhere);
    await comesBack();
    render(show({}));
    await settle();
    expect(screen.getAllByRole('textbox').map((one) => one.value)).toEqual([typed, 'The river was high there.']);
    expect(both()).toEqual([['private', 'private'], ['none', 'none']]);
  });

  test('changed on another device and sent here as it was', async () => {
    await written();
    Object.assign(mockServer.draft, { content: 'The river was high there.', version: 'v9' });
    mockServer.isOther = true;
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Send' })); });
    await settle();
    await loadedAgain(elsewhere);
    expect(box()).toHaveValue('The river was high there.');
    expect(shown()).toEqual(['private', 'none']);
  });

  test('beside a form whose save got no answer', async () => {
    mockServer.isLost = true;
    await open(account('private', 'none'));
    await saved();
    changedElsewhere(elsewhere);
    await comesBack();
    render(show({}));
    await settle();
    expect(screen.getAllByRole('textbox').map((one) => one.value)).toEqual([typed, typed]);
    expect(both()).toEqual([['private', 'private'], ['none', 'none']]);
  });

  test('beside another form\'s draft it is the account\'s', async () => {
    await written();
    Object.assign(mockServer.draft, { id: 2, content: 'From the train.', version: 'v9' });
    changedElsewhere(elsewhere);
    await comesBack();
    render(show({}));
    await settle();
    expect(both()).toEqual([['private', 'public'], ['none', 'chat']]);
  });

  test.each([true, false])(
    'discarded without an answer, it can come back (its save was answered: %s)', async (isAnswered) => {
      await open(account('private', 'none'));
      mockServer.isLost = !isAnswered;
      await saved();
      mockServer.isLost = true;
      await act(async () => {
        fireEvent.click(screen.getByRole('button', { name: 'Discard draft' }));
      });
      await settle();
      mockServer.isLost = false;
      await loadedAgain(elsewhere);
      expect(box()).toHaveValue(typed);
      expect(shown()).toEqual(['private', 'none']);
      await act(async () => {
        fireEvent.click(screen.getByRole('button', { name: 'Discard draft' }));
      });
      await settle();
      expect(notes()).toBeNull();
      expect(shown()).toEqual(['public', 'chat']);
    });

  test('saved for the first time while it is sent, nothing of it stays', async () => {
    let arrives;
    mockServer.sending = new Promise((resolve) => { arrives = () => resolve({ data: { id: 90 } }); });
    await open(account('private', 'none'));
    write(typed);
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Send' })); });
    await wait(2);
    await settle();
    expect(notes()).toHaveLength(1);
    await act(async () => { arrives(); });
    await settle();
    expect(mockServer.draft).toBeNull();
    expect(notes()).toBeNull();
  });

  test('sent on another device, it says nothing about a new one here', async () => {
    await written();
    mockServer.draft = null;
    await loadedAgain(elsewhere);
    expect(shown()).toEqual(['public', 'chat']);
    await saved('The bridge is gone.');
    // Changed elsewhere, so that no version fits.
    mockServer.draft.version = 'v9';
    await loadedAgain(elsewhere);
    expect(box()).toHaveValue('The bridge is gone.');
    expect(shown()).toEqual(['public', 'chat']);
  });

  test.each(['Send', 'Discard draft'])('%s forgets it', async (name) => {
    await written();
    expect(notes()).toEqual([{ version: 'v1', privacy_level: 'private', ai_usage: 'none' }]);
    await act(async () => { fireEvent.click(screen.getByRole('button', { name })); });
    await settle();
    expect(notes()).toBeNull();
    changedElsewhere(elsewhere);
    await comesBack();
    expect(shown()).toEqual(['public', 'chat']);
  });

  test('another account doesn\'t get it', async () => {
    await written();
    mockServer.account.id = 6;
    await loadedAgain(elsewhere);
    expect(shown()).toEqual(['public', 'chat']);
    mockServer.account.id = 5;
    await loadedAgain(elsewhere);
    expect(shown()).toEqual(['private', 'none']);
  });

  test.each(['{', 'null', '7', '[null, 3, "x"]', '[{"version": "v1", "ai_usage": "whatever"}]'])(
    'a note that can\'t be read (%s) keeps no text from opening', async (stored) => {
      await written();
      localStorage.setItem('loore_written_under:5', stored);
      await loadedAgain(elsewhere);
      expect(box()).toHaveValue(typed);
      expect(shown()).toEqual(['public', 'chat']);
    });

  test('left before the answer to its save came', async () => {
    const taken = [];
    navigator.sendBeacon = (url, body) => { taken.push(body); return true; };
    await open(account('private', 'none'));
    write(typed);
    await act(async () => { window.dispatchEvent(new Event('pagehide')); });
    expect(taken).toHaveLength(1);
    delete navigator.sendBeacon;
    expect(notes()).toEqual([{ version: null, privacy_level: 'private', ai_usage: 'none' }]);
    mockServer.draft = {
      id: 1, content: typed, privacy_level: null, ai_usage: null, version: 'v1',
      updated_at: '2026-12-25T01:00:00Z',
    };
    await loadedAgain(elsewhere);
    expect(shown()).toEqual(['private', 'none']);
  });

  test('a note without a version is another draft\'s than the one saved first now', () => {
    noteUnder(5, null, { privacy_level: 'private', ai_usage: 'none' });
    noteUnder(5, 'v1', { privacy_level: 'public', ai_usage: 'chat' }, null);
    expect(notes()).toEqual([
      { version: null, privacy_level: 'private', ai_usage: 'none' },
      { version: 'v1', privacy_level: 'public', ai_usage: 'chat' },
    ]);
  });

  test('a stricter one that another tab noted stays', async () => {
    await open(elsewhere);
    await saved();
    localStorage.setItem('loore_written_under:5', JSON.stringify(
      [{ version: 'v1', privacy_level: 'private', ai_usage: 'chat' }],
    ));
    await saved(`${typed} It`);
    expect(notes()).toEqual([{ version: 'v2', privacy_level: 'private', ai_usage: 'chat' }]);
  });

  test('a file taken out of an empty form leaves nothing of it', async () => {
    await open(account('private', 'none'));
    const file = new File(['a'], 'river.m4a', { type: 'audio/m4a' });
    fireEvent.change(document.querySelector('input[type="file"]'), { target: { files: [file] } });
    changedElsewhere(elsewhere);
    await comesBack();
    expect(shown()).toEqual(['private', 'none']);
    fireEvent.click(screen.getByRole('button', { name: 'Remove' }));
    expect(shown()).toEqual(['public', 'chat']);
  });

  test.each([true, false])(
    'an emptied box still has its draft (emptied before the change: %s)', async (before) => {
      await written();
      if (before) write('');
      changedElsewhere(elsewhere);
      await comesBack();
      if (!before) write('');
      expect(shown()).toEqual(['private', 'none']);
      // Undo.
      write(typed);
      expect(shown()).toEqual(['private', 'none']);
      write('');
      await closed();
      await openedAgain();
      expect(box()).toHaveValue(typed);
      expect(shown()).toEqual(['private', 'none']);
      await act(async () => {
        fireEvent.click(screen.getByRole('button', { name: 'Discard draft' }));
      });
      expect(shown()).toEqual(['public', 'chat']);
    });

  test('a reply is not concerned', async () => {
    await written();
    await closed();
    await openedAgain({ parentId: 7, parentPrivacyLevel: 'public', parentReplyAiUsage: 'chat' });
    expect(box()).toHaveValue(typed);
    expect(shown()[1]).toBe('chat');
    expect(notes()).toHaveLength(1);
  });
});

describe('reading the account again', () => {
  const says = async (name) => {
    await act(async () => { window.dispatchEvent(new Event(name)); });
    await settle();
  };
  // The answers come when the test says so, each with the account as it was
  // when it was asked for.
  const held = () => {
    const answers = [];
    mockServer.answer = (found) => new Promise((resolve) => { answers.push(() => resolve(found)); });
    return async (which) => {
      await act(async () => answers[which]());
      await settle();
    };
  };
  // Account's save on this page, answered before an older reading.
  const savedHere = (defaults) => {
    changedElsewhere(defaults);
    act(() => here.setUser({ ...here.user, ...defaults }));
  };

  test('at every return to the page', async () => {
    await open(account('public', 'chat'));
    expect(mockServer.reads).toBe(1);
    await comesBack();
    expect(mockServer.reads).toBe(2);
    await says('focus');
    expect(mockServer.reads).toBe(3);
    await says('online');
    expect(mockServer.reads).toBe(4);
  });

  test('changed a few seconds after the page was opened here', async () => {
    await open(account('public', 'chat'));
    changedElsewhere(account('private', 'none'));
    await wait(20);
    await comesBack();
    expect(shown()).toEqual(['private', 'none']);
  });

  test('at openings of a form once in 30 seconds', async () => {
    const opens = async () => {
      page.rerender(show(null));
      page.rerender(show({}));
      await settle();
    };
    await open(account('public', 'chat'));
    await wait(29);
    await opens();
    expect(mockServer.reads).toBe(1);
    await wait(2);
    await opens();
    await opens();
    expect(mockServer.reads).toBe(2);
  });

  test.each([
    ['the connection is back', () => says('online')],
    ['the next form opens', () => page.rerender(show({}))],
  ])('a failed one does not count: %s', async (_, next) => {
    await open(account('public', 'chat'), null);
    await wait(3600);
    changedElsewhere(account('private', 'none'));
    mockServer.answer = () => Promise.reject(new Error('Network Error'));
    await comesBack();
    expect(here.user).toMatchObject(account('public', 'chat'));
    mockServer.answer = (found) => Promise.resolve(found);
    await wait(2);
    await next();
    await settle();
    expect(here.user).toMatchObject(account('private', 'none'));
  });

  test('a form that opens while an answer is on its way asks for no other', async () => {
    await open(account('public', 'chat'), null);
    await wait(31);
    const arrives = held();
    changedElsewhere(account('private', 'none'));
    await comesBack();
    page.rerender(show({}));
    await settle();
    expect(mockServer.reads).toBe(2);
    await arrives(0);
    expect(shown()).toEqual(['private', 'none']);
  });

  test('a question that hangs does not hold up the next return', async () => {
    await open(account('public', 'chat'));
    held();
    await comesBack();
    mockServer.answer = (found) => Promise.resolve(found);
    changedElsewhere(account('private', 'none'));
    await comesBack();
    expect(shown()).toEqual(['private', 'none']);
  });

  test('only the answer to the newest question counts', async () => {
    await open(account('private', 'none'));
    const arrives = held();
    changedElsewhere(account('public', 'chat'));
    await comesBack();
    changedElsewhere(account('private', 'none'));
    await comesBack();
    await arrives(1);
    await arrives(0);
    expect(shown()).toEqual(['private', 'none']);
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

  test('an answer older than a change made here is dropped, and the account read once more', async () => {
    await open(account('public', 'chat'));
    const arrives = held();
    await comesBack();
    savedHere(account('private', 'chat'));
    changedElsewhere(account('private', 'none'));
    await arrives(0);
    expect(shown()).toEqual(['private', 'chat']);
    expect(mockServer.reads).toBe(3);
    await arrives(1);
    expect(shown()).toEqual(['private', 'none']);
  });

  test('also when it was changed here and back', async () => {
    await open(account('private', 'none'));
    const arrives = held();
    changedElsewhere(account('public', 'chat'));
    await comesBack();
    savedHere(account('public', 'chat'));
    savedHere(account('private', 'none'));
    await arrives(0);
    expect(shown()).toEqual(['private', 'none']);
  });

  test('the whole user, read again after a refusal, brings no older default back', async () => {
    await open(account('public', 'chat'));
    const arrives = held();
    changedElsewhere({ approved: true });
    await act(async () => { window.dispatchEvent(new CustomEvent('loore:no-subscription')); });
    savedHere(account('private', 'none'));
    await arrives(0);
    expect(shown()).toEqual(['private', 'none']);
    expect(here.user.approved).toBe(true);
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
