// A.245: the privacy level and AI usage a person chose by hand belong to the
// draft. They are saved with it and stand in the pickers again when the form
// is opened again; a setting nobody chose follows the form's own start. The
// real form and draft hook with a small stand-in for the server, which keeps
// one draft per place and answers as routes/drafts.py does.
import React from 'react';
import { render, screen, fireEvent, act, cleanup } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import NodeForm, { AUDIO_NEEDS_AI_ACCOUNT, ENTRY_WILL_BE_PUBLIC } from './NodeForm';

let mockUser;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser }),
}));
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: jest.fn() }),
}));
let mockMic;
jest.mock('./StreamingMicButton', () => ({
  __esModule: true,
  default: (props) => { mockMic = props; return null; },
}));

// The stand-in: drafts by place, the entry replied to, what was sent.
let mockServer;
const mockAnswer = (data) => Promise.resolve({ data });
const mockPlace = (url) => {
  const query = new URLSearchParams(url.split('?')[1]);
  return query.get('node_id') ? `edit ${query.get('node_id')}` : `under ${query.get('parent_id')}`;
};
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (url) => {
      if (url.startsWith('/drafts/?')) {
        const row = mockServer.drafts[mockPlace(url)];
        const answer = () => (row
          ? { data: { updated_at: '2026-12-25T01:00:00', ...row } } : null);
        return mockServer.draftAnswer(answer());
      }
      if (url.endsWith('/status')) return mockServer.statusAnswer(mockServer.status);
      return mockServer.parent
        ? mockAnswer(mockServer.parent) : Promise.reject(new Error('no parent'));
    },
    post: (url, body) => {
      if (url.endsWith('/transcribe-remaining')) return mockServer.recoverAnswer();
      if (url.endsWith('/settings')) {
        mockServer.forRecording.push([url, body]);
        return mockServer.recordingAnswer();
      }
      if (url !== '/drafts/') {
        mockServer.sent.push(body);
        return mockAnswer({ id: 90 });
      }
      const place = body.node_id ? `edit ${body.node_id}` : `under ${body.parent_id}`;
      mockServer.saves.push(body);
      const row = mockServer.drafts[place] || { id: 5, privacy_level: null, ai_usage: null };
      mockServer.drafts[place] = {
        ...row,
        content: body.content,
        ...('privacy_level' in body && { privacy_level: body.privacy_level }),
        ...('ai_usage' in body && { ai_usage: body.ai_usage }),
      };
      return mockServer.saveAnswer({ data: { id: row.id, updated_at: '2026-12-25T01:00:00' } });
    },
    put: (url, body) => {
      mockServer.sent.push(body);
      return mockAnswer({ node: {} });
    },
    delete: (url) => {
      if (url.startsWith('/drafts/?')) delete mockServer.drafts[mockPlace(url)];
      return mockAnswer({});
    },
  },
}));

beforeEach(() => {
  jest.useFakeTimers();
  localStorage.clear();
  mockUser = {
    id: 1, username: 'u', craft_mode: true,
    default_privacy_level: 'public', default_ai_usage: 'chat',
  };
  mockServer = {
    drafts: {}, parent: null, sent: [], saves: [], forRecording: [],
    recordingAnswer: () => Promise.resolve({ data: {} }),
    recoverAnswer: () => Promise.resolve({ data: {} }),
    statusAnswer: (status) => Promise.resolve({ data: status }),
    draftAnswer: (found) => (found ? Promise.resolve(found)
      : Promise.reject({ response: { status: 404 } })),
    saveAnswer: (answer) => Promise.resolve(answer),
  };
});
afterEach(() => {
  cleanup();
  jest.useRealTimers();
});

const settle = () => act(async () => { await Promise.resolve(); });
const openForm = async (props) => {
  render(<MemoryRouter><NodeForm onSuccess={jest.fn()} {...props} /></MemoryRouter>);
  await settle();
  await settle();
};
const leave = () => cleanup();
const box = () => screen.getByRole('textbox');
const write = (value) => fireEvent.change(box(), { target: { value } });
const autosave = () => act(async () => { jest.advanceTimersByTime(1000); });
const [privacy, aiUsage] = ['private', 'none'].map((own) => () => screen.getAllByRole('combobox')
  .find((select) => [...select.options].some((option) => option.value === own)));
const choose = async (picker, value) => {
  fireEvent.change(picker(), { target: { value } });
  await settle();
};
const pickers = () => [privacy().value, aiUsage().value];
const draft = () => mockServer.drafts['under null'];
const send = () => act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Send' })); });

describe('a new entry', () => {
  test('opened again keeps the privacy and AI usage chosen for it', async () => {
    await openForm();
    expect(pickers()).toEqual(['public', 'chat']);
    write('A first line.');
    await choose(privacy, 'private');
    await choose(aiUsage, 'none');
    await autosave();
    leave();

    await openForm();
    expect(box()).toHaveValue('A first line.');
    expect(pickers()).toEqual(['private', 'none']);
    await send();
    expect(mockServer.sent).toEqual([expect.objectContaining({
      content: 'A first line.', privacy_level: 'private', ai_usage: 'none',
    })]);
  });

  test('a setting nobody chose follows the default, also a changed one', async () => {
    await openForm();
    write('A first line.');
    await autosave();
    await choose(aiUsage, 'none');
    leave();
    expect(draft()).toMatchObject({ privacy_level: null, ai_usage: 'none' });

    mockUser = { ...mockUser, default_privacy_level: 'private', default_ai_usage: 'train' };
    await openForm();
    expect(pickers()).toEqual(['private', 'none']);
  });

  test('a choice after the last letter counts at once', async () => {
    await openForm();
    write('A first line.');
    await autosave();
    await choose(privacy, 'private');
    leave(); // no autosave in between
    await openForm();
    expect(pickers()).toEqual(['private', 'chat']);
  });

  test('a choice made while a save is on its way is saved after it', async () => {
    let arrives;
    mockServer.saveAnswer = (answer) => new Promise((resolve) => { arrives = () => resolve(answer); });
    await openForm();
    write('A first line.');
    await autosave();
    await choose(privacy, 'private');
    await choose(aiUsage, 'none');
    leave();
    mockServer.saveAnswer = (answer) => Promise.resolve(answer);
    arrives();
    await settle();
    await settle();
    expect(draft()).toEqual({
      id: 5, content: 'A first line.', privacy_level: 'private', ai_usage: 'none',
    });
  });

  test('a choice before the first letter is saved with it, without text nothing is', async () => {
    await openForm();
    await choose(aiUsage, 'none');
    await act(async () => { jest.advanceTimersByTime(9000); });
    expect(mockServer.saves).toEqual([]);
    write('A');
    await autosave();
    expect(draft()).toMatchObject({ content: 'A', privacy_level: null, ai_usage: 'none' });
  });

  test('a choice over an emptied box goes with the text the draft still has', async () => {
    await openForm();
    write('A first line.');
    await autosave();
    write('');
    await choose(aiUsage, 'none');
    expect(draft()).toMatchObject({ content: 'A first line.', ai_usage: 'none' });
  });

  test('a choice made before the draft came in wins and is saved with it', async () => {
    mockServer.drafts['under null'] = {
      id: 5, content: 'From another day.', privacy_level: 'private', ai_usage: 'chat',
    };
    let arrives;
    mockServer.draftAnswer = (found) => new Promise((resolve) => { arrives = () => resolve(found); });
    await openForm();
    await choose(aiUsage, 'none');
    expect(mockServer.saves).toEqual([]);
    await act(async () => { arrives(); });
    expect(box()).toHaveValue('From another day.');
    expect(pickers()).toEqual(['private', 'none']);
    expect(draft()).toMatchObject({ privacy_level: 'private', ai_usage: 'none' });
  });

  test('but not over a stricter one of the draft: it was made for an empty box', async () => {
    mockServer.drafts['under null'] = {
      id: 5, content: 'From another day.', privacy_level: 'private', ai_usage: null,
    };
    let arrives;
    mockServer.draftAnswer = (found) => new Promise((resolve) => { arrives = () => resolve(found); });
    await openForm();
    await choose(privacy, 'private');
    await choose(privacy, 'public');
    await choose(aiUsage, 'train');
    await act(async () => { arrives(); });
    expect(box()).toHaveValue('From another day.');
    expect(pickers()).toEqual(['private', 'train']);
    expect(draft()).toMatchObject({ privacy_level: 'private', ai_usage: 'train' });
    // From now on it is a choice for this text.
    await choose(privacy, 'public');
    expect(draft()).toMatchObject({ privacy_level: 'public', ai_usage: 'train' });
  });

  test('a draft that brings no choice saves nothing when it is opened', async () => {
    mockServer.drafts['under null'] = {
      id: 5, content: 'From another day.', privacy_level: null, ai_usage: 'none',
    };
    await openForm();
    expect(pickers()).toEqual(['public', 'none']);
    await act(async () => { jest.advanceTimersByTime(9000); });
    expect(mockServer.saves).toEqual([]);
  });

  test('the draft\'s choice goes along with later text', async () => {
    // Another device may have deleted the row meanwhile: the new one has it.
    mockServer.drafts['under null'] = {
      id: 5, content: 'From another day.', privacy_level: 'private', ai_usage: 'none',
    };
    await openForm();
    mockServer.drafts = {};
    write('From another day, and on.');
    await autosave();
    expect(draft()).toMatchObject({ privacy_level: 'private', ai_usage: 'none' });
  });

  test('"Discard draft" forgets the choice', async () => {
    await openForm();
    write('A first line.');
    await choose(privacy, 'private');
    await choose(aiUsage, 'none');
    await act(async () => { fireEvent.click(screen.getByText('Discard draft')); });
    expect(mockServer.drafts).toEqual({});
    expect(pickers()).toEqual(['public', 'chat']);
    // A choice now does not bring the discarded text back.
    await choose(privacy, 'public');
    expect(mockServer.drafts).toEqual({});
    write('Another text.');
    await autosave();
    expect(draft()).toMatchObject({ privacy_level: 'public', ai_usage: null });
  });

  test('Send forgets the choice', async () => {
    await openForm();
    write('A first line.');
    await choose(privacy, 'private');
    await choose(aiUsage, 'none');
    await send();
    expect(mockServer.sent).toHaveLength(1);
    expect(mockServer.drafts).toEqual({});
    // The form may stay on the page.
    expect(box()).toHaveValue('');
    expect(pickers()).toEqual(['public', 'chat']);
    await choose(aiUsage, 'train');
    expect(mockServer.drafts).toEqual({});
  });

  test('a Send that is refused keeps it', async () => {
    jest.spyOn(console, 'error').mockImplementation(() => {});
    await openForm({ onSubmitOverride: () => Promise.reject(new Error('refused')) });
    write('A first line.');
    await choose(aiUsage, 'none');
    await send();
    expect(pickers()).toEqual(['public', 'none']);
    expect(draft()).toMatchObject({ ai_usage: 'none' });
    console.error.mockRestore();
  });

  test('an account at None: None stands, whatever the draft was begun with', async () => {
    // The server answers the None that stands (test_draft_settings.py).
    mockUser = { ...mockUser, default_ai_usage: 'none' };
    mockServer.drafts['under null'] = {
      id: 5, content: 'From another day.', privacy_level: 'private', ai_usage: 'none',
    };
    await openForm();
    expect(pickers()).toEqual(['private', 'none']);
    expect(mockMic.disabledReason).toBe(AUDIO_NEEDS_AI_ACCOUNT);
    await send();
    expect(mockServer.sent).toEqual([expect.objectContaining({
      privacy_level: 'private', ai_usage: 'none',
    })]);
  });

  test('the simplified form shows the pickers for a draft that brings a setting', async () => {
    mockServer.drafts['under null'] = {
      id: 5, content: 'From another day.', privacy_level: null, ai_usage: 'none',
    };
    await openForm({ hidePowerFeatures: true });
    // What will be used is there to see, and to change: without AI there
    // is no recording.
    expect(pickers()).toEqual(['public', 'none']);
    expect(mockMic).toMatchObject({ aiUsage: 'none', disabled: true });
    expect(mockMic.disabledReason).not.toBe(AUDIO_NEEDS_AI_ACCOUNT);
    await choose(aiUsage, 'chat');
    expect(mockMic).toMatchObject({ aiUsage: 'chat', disabled: false });
    expect(draft()).toMatchObject({ ai_usage: 'chat' });
    await send();
    expect(mockServer.sent).toEqual([expect.objectContaining({
      privacy_level: 'public', ai_usage: 'chat',
    })]);
    expect(screen.queryByRole('combobox')).toBeNull();
  });

  test('the simplified form stays without them for a draft that brings none', async () => {
    mockServer.drafts['under null'] = {
      id: 5, content: 'From another day.', privacy_level: null, ai_usage: null,
    };
    await openForm({ hidePowerFeatures: true });
    expect(box()).toHaveValue('From another day.');
    expect(screen.queryByRole('combobox')).toBeNull();
    expect(screen.getByText(ENTRY_WILL_BE_PUBLIC)).toBeInTheDocument();
  });
});

describe('a reply', () => {
  const parent = (fields) => ({
    id: 7, privacy_level: 'private', ai_usage: 'train', reply_ai_usage: 'train',
    node_type: 'user', user: { id: 1 }, ...fields,
  });

  test('opened again keeps its choice over the thread\'s settings', async () => {
    mockServer.parent = parent();
    await openForm({ parentId: 7, parentPrivacyLevel: 'private' });
    expect(pickers()).toEqual(['private', 'train']);
    write('My reply.');
    await choose(privacy, 'public');
    await choose(aiUsage, 'none');
    leave();
    await openForm({ parentId: 7, parentPrivacyLevel: 'private' });
    expect(pickers()).toEqual(['public', 'none']);
    // "Discard draft" goes back to the thread's settings.
    await act(async () => { fireEvent.click(screen.getByText('Discard draft')); });
    expect(pickers()).toEqual(['private', 'train']);
  });

  test('below someone else\'s public entry it stays public', async () => {
    mockServer.parent = parent({ privacy_level: 'public', user: { id: 2 } });
    mockServer.drafts['under 7'] = {
      id: 5, content: 'My reply.', privacy_level: 'private', ai_usage: 'none',
    };
    localStorage.setItem('loore_public_reply_ack', 'true');
    await openForm({ parentId: 7, parentPrivacyLevel: 'public' });
    expect(screen.getByText('Public — inherited from the thread.')).toBeInTheDocument();
    await send();
    expect(mockServer.sent).toEqual([expect.objectContaining({
      privacy_level: 'public', ai_usage: 'none',
    })]);
  });
});

describe('an edit', () => {
  const entry = {
    editMode: true, nodeId: 7, initialContent: 'The entry.',
    initialPrivacyLevel: 'public', initialAiUsage: 'train',
  };

  test('opened again keeps its choice', async () => {
    await openForm(entry);
    write('The entry, changed.');
    await choose(privacy, 'private');
    await choose(aiUsage, 'none');
    leave();
    await openForm(entry);
    expect(box()).toHaveValue('The entry, changed.');
    expect(pickers()).toEqual(['private', 'none']);
    await send();
    expect(mockServer.sent).toEqual([expect.objectContaining({
      privacy_level: 'private', ai_usage: 'none',
    })]);
  });

  test('without a change of the text there is no draft, and nothing is kept', async () => {
    await openForm(entry);
    await choose(aiUsage, 'none');
    await act(async () => { jest.advanceTimersByTime(9000); });
    expect(mockServer.saves).toEqual([]);
    write('The entry, changed.');
    await autosave();
    expect(mockServer.drafts['edit 7']).toMatchObject({ privacy_level: null, ai_usage: 'none' });
  });

  test('an edit of an older version is offered, its settings are not taken over', async () => {
    mockServer.drafts['edit 7'] = {
      id: 5, content: 'My older edit.', older_than_entry: true,
      privacy_level: 'private', ai_usage: 'none',
    };
    await openForm(entry);
    expect(screen.getByLabelText('Your unsaved edit')).toHaveValue('My older edit.');
    expect(pickers()).toEqual(['public', 'train']);
    await choose(aiUsage, 'chat');
    expect(mockServer.saves).toEqual([]);
  });
});

describe('a dictation', () => {
  test('its text is saved with the choice', async () => {
    await openForm();
    await choose(privacy, 'private');
    await act(async () => { mockMic.onComplete({ content: 'Said aloud.', sessionId: 's' }); });
    await autosave();
    expect(draft()).toMatchObject({
      content: 'Said aloud.', privacy_level: 'private', ai_usage: 'chat',
    });
  });

  // The recording's own draft gets what is chosen before its text is in.
  const settingsOf = (id) => `/drafts/streaming/${id}/settings`;
  // The form's own, not chosen for the recording: the server takes only what is
  // stricter than what that has by then.
  const ifStricter = (body) => ({ ...body, only_stricter: Object.keys(body) });
  const record = async () => {
    await act(async () => { mockMic.onRecordingStart(); });
    await act(async () => { mockMic.onSession('s'); });
  };

  test('a choice made while it runs is saved with the recording at once', async () => {
    await openForm();
    await record();
    expect(mockServer.forRecording).toEqual([]);
    await choose(privacy, 'private');
    await choose(aiUsage, 'none');
    expect(pickers()).toEqual(['private', 'none']);
    expect(mockServer.forRecording).toEqual([
      [settingsOf('s'), { privacy_level: 'private' }],
      [settingsOf('s'), { ai_usage: 'none' }],
    ]);
    // Without a text there is no other draft; nothing is saved twice.
    await act(async () => { jest.advanceTimersByTime(60000); });
    expect(mockServer.saves).toEqual([]);
    expect(mockServer.forRecording).toHaveLength(2);
    leave();

    mockServer.drafts['under null'] = {
      id: 6, content: 'Said aloud.', session_id: 's', has_stored_chunks: false,
      privacy_level: 'private', ai_usage: 'none',
    };
    await openForm();
    expect(box()).toHaveValue('Said aloud.');
    expect(pickers()).toEqual(['private', 'none']);
  });

  test('chosen before the recording has its draft, it goes there as soon as it has', async () => {
    await openForm();
    await act(async () => { mockMic.onRecordingStart(); });
    await choose(aiUsage, 'none');
    expect(mockServer.forRecording).toEqual([]);
    await act(async () => { mockMic.onSession('s'); });
    expect(mockServer.forRecording).toEqual([[settingsOf('s'), { ai_usage: 'none' }]]);
  });

  test('a second choice waits for the answer to the first', async () => {
    let answer;
    mockServer.recordingAnswer = () => new Promise((resolve) => { answer = resolve; });
    await openForm();
    await record();
    await choose(aiUsage, 'none');
    await choose(aiUsage, 'train');
    await choose(aiUsage, 'chat');
    expect(mockServer.forRecording).toHaveLength(1);
    await act(async () => { answer({ data: {} }); });
    expect(mockServer.forRecording.map(([, body]) => body))
      .toEqual([{ ai_usage: 'none' }, { ai_usage: 'chat' }]);
    await act(async () => { answer({ data: {} }); });
    expect(mockServer.forRecording).toHaveLength(2);
  });

  test('each choice goes there once, also when the next one is made before its answer', async () => {
    let answer;
    mockServer.recordingAnswer = () => new Promise((resolve) => { answer = resolve; });
    const isAnswered = () => act(async () => { answer({ data: {} }); });
    await openForm();
    await record();
    await choose(aiUsage, 'none');
    await choose(privacy, 'private');
    await isAnswered();
    await isAnswered();
    expect(mockServer.forRecording.map(([, body]) => body))
      .toEqual([{ ai_usage: 'none' }, { privacy_level: 'private' }]);
  });

  test('chosen for the recording itself while the same goes there as the form\'s own', async () => {
    let answer;
    mockServer.recordingAnswer = () => new Promise((resolve) => { answer = resolve; });
    mockServer.drafts['under null'] = {
      ...leftBehind, recorded: { privacy_level: 'public', ai_usage: 'train' },
    };
    mockServer.status = { streaming_status: 'recording', content: '' };
    await openForm();
    await choose(aiUsage, 'none');
    await act(async () => { fireEvent.click(screen.getByText('Recover')); });
    await choose(aiUsage, 'chat');
    await choose(aiUsage, 'none');
    await act(async () => { answer({ data: {} }); });
    await act(async () => { answer({ data: {} }); });
    expect(mockServer.forRecording.map(([, body]) => body))
      .toEqual([ifStricter({ ai_usage: 'none' }), { ai_usage: 'none' }]);
  });

  test.each([404, 402])('a request that fails is sent again, unless the server refused it (%s)', async (status) => {
    await openForm();
    await record();
    mockServer.recordingAnswer = () => Promise.reject(new Error('Network Error'));
    await choose(aiUsage, 'none');
    expect(mockServer.forRecording).toHaveLength(1);
    mockServer.recordingAnswer = () => Promise.reject({ response: { status: 502 } });
    await act(async () => { jest.advanceTimersByTime(3000); });
    expect(mockServer.forRecording).toHaveLength(2);
    mockServer.recordingAnswer = () => Promise.reject({ response: { status } });
    await act(async () => { jest.advanceTimersByTime(3000); });
    expect(mockServer.forRecording).toHaveLength(3);
    await act(async () => { jest.advanceTimersByTime(30000); });
    expect(mockServer.forRecording).toHaveLength(3);
    // The choice stays in the form and goes with the text.
    await act(async () => { mockMic.onComplete({ content: 'Said aloud.', sessionId: 's' }); });
    await autosave();
    expect(draft()).toMatchObject({ content: 'Said aloud.', ai_usage: 'none' });
  });

  test('with text typed before it, both drafts take the choice', async () => {
    await openForm();
    write('Typed before.');
    await autosave();
    await record();
    await choose(aiUsage, 'none');
    expect(draft()).toMatchObject({ content: 'Typed before.', ai_usage: 'none' });
    expect(mockServer.forRecording).toEqual([[settingsOf('s'), { ai_usage: 'none' }]]);
  });

  test('once its text is in the box, a choice goes with the text', async () => {
    await openForm();
    await record();
    await act(async () => { mockMic.onComplete({ content: 'Said aloud.', sessionId: 's' }); });
    await choose(aiUsage, 'none');
    expect(draft()).toMatchObject({ content: 'Said aloud.', ai_usage: 'none' });
    expect(mockServer.forRecording).toEqual([]);
  });

  const leftBehind = {
    id: 5, content: '', session_id: 's', has_stored_chunks: true,
    privacy_level: 'private', ai_usage: null,
  };

  test('one left behind brings its settings when it is recovered', async () => {
    mockServer.drafts['under null'] = leftBehind;
    mockServer.status = { streaming_status: 'completed', content: 'Said aloud.' };
    await openForm();
    expect(pickers()).toEqual(['public', 'chat']);
    await act(async () => { fireEvent.click(screen.getByText('Recover')); });
    await act(async () => { jest.advanceTimersByTime(3000); });
    expect(box()).toHaveValue('Said aloud.');
    expect(pickers()).toEqual(['private', 'chat']);
  });

  // #1027: a text typed at the same place is in the box already.
  test.each([
    ['of the typed text', { ai_usage: 'none' }, {}, ['public', 'none'],
      [{ ai_usage: 'none' }]],
    ['of the recording', { privacy_level: 'private', ai_usage: 'train' },
      { ai_usage: 'none' }, ['private', 'none'], [{ privacy_level: 'private' }]],
    ['of the form, for a more open one', { ai_usage: 'train' }, {}, ['public', 'chat'], []],
    ['the recording has already', {}, { ai_usage: 'none' }, ['public', 'none'], []],
  ])('beside a typed text the stricter setting holds: %s', async (
    _whose, typed, recorded, together, forRecording,
  ) => {
    const choice = { privacy_level: null, ai_usage: null };
    mockServer.drafts['under null'] = {
      ...leftBehind, ...choice, ...recorded,
      older_draft: { id: 4, version: '4-', content: 'Typed before.', ...choice, ...typed },
    };
    mockServer.status = { streaming_status: 'recording' };
    await openForm({ hidePowerFeatures: true });
    expect(box()).toHaveValue('Typed before.');
    const shown = () => screen.queryAllByRole('combobox').map(({ value }) => value);
    const before = shown();
    await act(async () => { fireEvent.click(screen.getByText('Recover')); });
    await act(async () => { jest.advanceTimersByTime(3000); });
    // The typed text has its own until the recording's is in, and what is
    // stricter there holds for the recording too.
    expect(shown()).toEqual(before);
    expect(mockServer.forRecording).toEqual(
      forRecording.map((body) => [settingsOf('s'), ifStricter(body)]));
    mockServer.status = { streaming_status: 'completed', content: 'Said aloud.' };
    await act(async () => { jest.advanceTimersByTime(3000); });
    expect(box()).toHaveValue('Typed before.\n\nSaid aloud.');
    expect(pickers()).toEqual(together);
    await send();
    expect(mockServer.sent).toEqual([expect.objectContaining({
      content: 'Typed before.\n\nSaid aloud.',
      privacy_level: together[0], ai_usage: together[1],
    })]);
  });

  // Words of a recording never stand in a form, or in its draft, with looser
  // settings than the recording's (A.247).
  describe('the words of a recording keep its settings', () => {
    const words = (soFar) => act(async () => { mockMic.onTranscriptUpdate(soFar); });
    const later = (ms = 3000) => act(async () => { jest.advanceTimersByTime(ms); });
    const recover = async (recorded, typed = {}) => {
      mockServer.drafts['under null'] = {
        ...leftBehind, privacy_level: null, ...recorded,
        older_draft: { id: 4, version: '4-', content: 'Typed before.', ...typed },
      };
      mockServer.status = { streaming_status: 'recording', content: 'Said' };
      await openForm();
      await act(async () => { fireEvent.click(screen.getByText('Recover')); });
    };
    const textIsIn = async (content = 'Said aloud.') => {
      mockServer.status = { streaming_status: 'completed', content };
      await later();
    };

    test('also when the entry above becomes more open meanwhile', async () => {
      const reply = (level, edits) => (
        <MemoryRouter>
          <NodeForm onSuccess={jest.fn()} parentId={7} hidePowerFeatures
            parentPrivacyLevel={level} parentReplyAiUsage="chat" parentEdits={edits} />
        </MemoryRouter>);
      mockServer.parent = {
        privacy_level: 'private', reply_ai_usage: 'chat', node_type: 'user', user: { id: 1 },
      };
      const { rerender } = render(reply('private', 0));
      await settle();
      await settle();
      // Without the pickers.
      const itFollowsTheEntry = () => {
        expect(screen.queryAllByRole('combobox')).toEqual([]);
        expect(mockMic.privacyLevel).toBe('public');
      };
      await record();
      rerender(reply('public', 1));
      itFollowsTheEntry();
      await words('Said');
      expect(pickers()).toEqual(['private', 'chat']);
      write('Said, and typed.');
      await autosave();
      expect(mockServer.drafts['under 7']).toMatchObject({
        content: 'Said, and typed.', privacy_level: 'private', ai_usage: 'chat',
      });
      await act(async () => { mockMic.onComplete({ content: 'Said aloud.', sessionId: 's' }); });
      expect(pickers()).toEqual(['private', 'chat']);
      // Once none of them is left.
      fireEvent.click(screen.getByText('Discard draft'));
      await settle();
      itFollowsTheEntry();
    });

    test('a draft that comes in after the dictation began is offered, with its settings', async () => {
      let comes;
      mockServer.draftAnswer = () => new Promise((resolve) => { comes = resolve; });
      mockUser.default_privacy_level = 'private';
      await openForm();
      await record();
      await act(async () => {
        comes({ data: {
          id: 4, content: 'Typed before.', privacy_level: 'public', ai_usage: 'train',
          updated_at: '2026-12-25T01:00:00',
        } });
      });
      await words('Said');
      expect(screen.getAllByRole('textbox').map(({ value }) => value))
        .toEqual(['Said', 'Typed before.']);
      expect(pickers()).toEqual(['private', 'chat']);
      expect(mockServer.forRecording).toEqual([]);
      // What the person chooses now counts.
      await choose(privacy, 'public');
      await words('Said aloud');
      expect(pickers()).toEqual(['public', 'chat']);
      expect(mockServer.forRecording).toEqual([[settingsOf('s'), { privacy_level: 'public' }]]);
    });

    test('a choice made while the text is coming counts for the whole', async () => {
      await recover({ privacy_level: 'private', ai_usage: 'none' }, { ai_usage: 'train' });
      expect(pickers()).toEqual(['public', 'train']);
      // The earlier choice was for the typed text only.
      expect(mockServer.forRecording).toEqual([]);
      await choose(privacy, 'public');
      expect(mockServer.forRecording).toEqual([[settingsOf('s'), { privacy_level: 'public' }]]);
      expect(draft()).toMatchObject({ content: 'Typed before.', privacy_level: 'public' });
      await textIsIn();
      expect(pickers()).toEqual(['public', 'none']);
      expect(draft()).toMatchObject({
        content: 'Typed before.\n\nSaid aloud.', privacy_level: 'public', ai_usage: 'none',
      });
    });

    test('and also when the text comes only at the second "Recover"', async () => {
      await recover({ privacy_level: 'private', ai_usage: 'none' });
      await choose(aiUsage, 'chat');
      mockServer.statusAnswer = () => Promise.reject(new Error('Network Error'));
      await later(5 * 60 * 1000);
      await later();
      expect(box()).toHaveValue('Typed before.');
      expect(pickers()).toEqual(['public', 'chat']);
      mockServer.statusAnswer = (status) => Promise.resolve({ data: status });
      await act(async () => { fireEvent.click(screen.getByText('Recover')); });
      await textIsIn();
      expect(box()).toHaveValue('Typed before.\n\nSaid aloud.');
      expect(pickers()).toEqual(['private', 'chat']);
    });

    test.each([
      ['on offer', async () => {
        mockServer.drafts['under null'] = leftBehind;
        mockServer.status = { streaming_status: 'recording', content: 'Said' };
        await openForm();
        await choose(privacy, 'public');
        await choose(aiUsage, 'none');
        await act(async () => { fireEvent.click(screen.getByText('Recover')); });
        // Only what is stricter than what it has.
        expect(mockServer.forRecording).toEqual([[settingsOf('s'), ifStricter({ ai_usage: 'none' })]]);
        await textIsIn();
      }],
      ['finished, and its text comes in a moment later', async () => {
        let comes;
        mockServer.draftAnswer = (found) => new Promise((resolve) => { comes = () => resolve(found); });
        mockServer.drafts['under null'] = {
          ...leftBehind, content: 'Said aloud.', has_stored_chunks: false,
        };
        await openForm();
        await choose(privacy, 'public');
        await choose(aiUsage, 'none');
        await act(async () => { comes(); });
      }],
    ])('a choice made before they were there counts where it is stricter: one %s', async (_which, arrive) => {
      await arrive();
      expect(box()).toHaveValue('Said aloud.');
      expect(pickers()).toEqual(['private', 'none']);
      expect(draft()).toMatchObject({ privacy_level: 'private', ai_usage: 'none' });
    });

    test('they go with the text that is discarded: the next recording comes with its own', async () => {
      mockServer.drafts['under null'] = {
        ...leftBehind, content: 'The first one.', has_stored_chunks: false,
        interrupted: { ...leftBehind, session_id: 't', privacy_level: null, ai_usage: 'none' },
      };
      mockServer.status = { streaming_status: 'completed', content: 'Said aloud.' };
      await openForm();
      expect(pickers()).toEqual(['private', 'chat']);
      fireEvent.click(screen.getByText('Discard draft'));
      await settle();
      await act(async () => { fireEvent.click(screen.getByText('Recover')); });
      await later();
      expect(box()).toHaveValue('Said aloud.');
      expect(pickers()).toEqual(['public', 'none']);
    });

    // The server names what the recording has (`recorded`). This page would fill
    // in something more open for the null beside it.
    describe('also when this page knows less than the server', () => {
      const nothingStricter = { ...leftBehind, privacy_level: null, ai_usage: null };
      const taken = async (recorded) => {
        await act(async () => { fireEvent.click(screen.getByText('Recover')); });
        mockServer.status = { streaming_status: 'completed', content: 'Said aloud.', recorded };
        await later();
        expect(box()).toHaveValue('Said aloud.');
      };

      test('the account became Private elsewhere, like the recording', async () => {
        const recorded = { privacy_level: 'private', ai_usage: 'chat' };
        mockServer.drafts['under null'] = { ...nothingStricter, recorded };
        mockServer.status = { streaming_status: 'recording', content: 'Said' };
        await openForm();
        expect(pickers()).toEqual(['public', 'chat']);
        await taken(recorded);
        expect(pickers()).toEqual(['private', 'chat']);
        expect(draft()).toMatchObject({ privacy_level: 'private', ai_usage: 'chat' });
      });

      test('the same with one whose text is there already', async () => {
        mockServer.drafts['under null'] = {
          ...nothingStricter, content: 'Said aloud.', has_stored_chunks: false,
          recorded: { privacy_level: 'private', ai_usage: 'chat' },
        };
        await openForm();
        expect(box()).toHaveValue('Said aloud.');
        expect(pickers()).toEqual(['private', 'chat']);
        write('Said aloud, and changed.');
        await autosave();
        expect(draft()).toMatchObject({ privacy_level: 'private', ai_usage: 'chat' });
      });

      test('None was chosen for it there after Chat was chosen in this form', async () => {
        let arrives;
        mockServer.recordingAnswer = () => new Promise((resolve) => { arrives = resolve; });
        const recorded = { privacy_level: 'public', ai_usage: 'train' };
        mockServer.drafts['under null'] = { ...nothingStricter, recorded };
        mockServer.status = { streaming_status: 'recording', content: 'Said' };
        await openForm();
        await choose(aiUsage, 'chat');
        await act(async () => { fireEvent.click(screen.getByText('Recover')); });
        // The server compares it once more with what the recording has by then.
        expect(mockServer.forRecording).toEqual([
          [settingsOf('s'), ifStricter({ ai_usage: 'chat' })]]);
        mockServer.status = {
          streaming_status: 'completed', content: 'Said aloud.', recorded: { ...recorded, ai_usage: 'none' },
        };
        await later();
        expect(box()).toHaveValue('Said aloud.');
        expect(pickers()).toEqual(['public', 'none']);
        expect(draft().ai_usage).toBe('none');
        await act(async () => { arrives({ data: {} }); });
      });

      test.each([
        ['None there after Chat here', 'chat', 'none', 'none'],
        ['None here, which the server didn\'t take', 'none', 'chat', 'none'],
        ['Train here, and nothing else since', 'train', 'train', 'train'],
      ])('chosen for it after "Recover": %s', async (_what, here, hasThen, holds) => {
        const recorded = { privacy_level: 'public', ai_usage: 'chat' };
        mockServer.drafts['under null'] = { ...nothingStricter, recorded };
        mockServer.status = { streaming_status: 'recording', content: 'Said' };
        await openForm();
        await act(async () => { fireEvent.click(screen.getByText('Recover')); });
        await choose(aiUsage, 'none');
        if (here !== 'none') await choose(aiUsage, here);
        await choose(privacy, 'private');
        // Each choice goes there once: a second time it could replace what was
        // chosen on another device since.
        expect(mockServer.forRecording.map(([, body]) => body)).toEqual([
          { ai_usage: 'none' }, ...(here === 'none' ? [] : [{ ai_usage: here }]),
          { privacy_level: 'private' }]);
        mockServer.status = {
          streaming_status: 'completed', content: 'Said aloud.',
          recorded: { privacy_level: 'private', ai_usage: hasThen },
        };
        await later();
        expect(box()).toHaveValue('Said aloud.');
        expect(pickers()).toEqual(['private', holds]);
        expect(draft()).toMatchObject({ privacy_level: 'private', ai_usage: holds });
      });

      test('an older one, offered below another text, says what it was set to', async () => {
        mockServer.drafts['under null'] = {
          id: 4, version: '4-', content: 'Typed since.', privacy_level: null, ai_usage: null,
          older_draft: {
            ...nothingStricter, content: 'Said aloud.', has_stored_chunks: false,
            recorded: { privacy_level: 'private', ai_usage: 'chat' },
          },
        };
        await openForm();
        expect(screen.getByDisplayValue('Typed since.')).toBeInTheDocument();
        expect(pickers()).toEqual(['public', 'chat']);
        expect(screen.getByTestId('older-draft')).toHaveTextContent('It was set to Private.');
      });

      test('None was chosen for it on another device after it was offered here', async () => {
        mockServer.drafts['under null'] = {
          ...nothingStricter, recorded: { privacy_level: 'public', ai_usage: 'chat' },
        };
        mockServer.status = { streaming_status: 'recording', content: 'Said' };
        await openForm();
        await taken({ privacy_level: 'public', ai_usage: 'none' });
        expect(pickers()).toEqual(['public', 'none']);
        expect(draft().ai_usage).toBe('none');
      });

      test.each([
        ['by its text', { content: 'Said aloud.', has_stored_chunks: false }, () => {}],
        ['by "Recover"', {}, taken],
      ])('the server doesn\'t have a choice made in the form before: taken %s', async (_how, found, take) => {
        let arrives;
        mockServer.recordingAnswer = () => new Promise((resolve) => { arrives = resolve; });
        await openForm();
        await record();
        await choose(aiUsage, 'none');
        expect(mockServer.forRecording).toEqual([[settingsOf('s'), { ai_usage: 'none' }]]);
        leave();
        const recorded = { privacy_level: 'public', ai_usage: 'chat' };
        mockServer.drafts['under null'] = { ...nothingStricter, recorded, ...found };
        await openForm();
        await take(recorded);
        expect(box()).toHaveValue('Said aloud.');
        expect(pickers()).toEqual(['public', 'none']);
        await act(async () => { arrives({ data: {} }); });
      });
    });

    test('one without words: its sound goes with the entry', async () => {
      await recover({ privacy_level: 'private', ai_usage: 'none' });
      await textIsIn('');
      expect(box()).toHaveValue('Typed before.');
      expect(pickers()).toEqual(['private', 'none']);
      expect(draft()).toMatchObject({ privacy_level: 'private', ai_usage: 'none' });
    });
  });

  test('a choice made while "Recover" turns it into text is saved with it', async () => {
    mockServer.drafts['under null'] = leftBehind;
    mockServer.status = { streaming_status: 'recording', content: '' };
    await openForm();
    await act(async () => { fireEvent.click(screen.getByText('Recover')); });
    await choose(privacy, 'public');
    await choose(aiUsage, 'none');
    expect(mockServer.forRecording).toEqual([
      [settingsOf('s'), { privacy_level: 'public' }],
      [settingsOf('s'), { ai_usage: 'none' }],
    ]);
    mockServer.status = { streaming_status: 'completed', content: 'Said aloud.' };
    await act(async () => { jest.advanceTimersByTime(3000); });
    expect(pickers()).toEqual(['public', 'none']);
  });

  test('nothing goes to the recording once its text is in the box', async () => {
    mockServer.drafts['under null'] = { ...leftBehind, privacy_level: null };
    mockServer.status = { streaming_status: 'completed', content: 'Said aloud.' };
    await openForm();
    await act(async () => { fireEvent.click(screen.getByText('Recover')); });
    await act(async () => { jest.advanceTimersByTime(3000); });
    await choose(aiUsage, 'none');
    expect(draft()).toMatchObject({ content: 'Said aloud.', ai_usage: 'none' });
    expect(mockServer.forRecording).toEqual([]);
  });

  test('nor when another tab turns out to be recording it', async () => {
    mockServer.drafts['under null'] = { ...leftBehind, privacy_level: null };
    mockServer.status = { streaming_status: 'recording', live: true };
    await openForm();
    await act(async () => { fireEvent.click(screen.getByText('Recover')); });
    await act(async () => { jest.advanceTimersByTime(3000); });
    await choose(aiUsage, 'none');
    expect(mockServer.forRecording).toEqual([]);
  });

  test.each([
    ['goes on elsewhere', { fatal: true, sessionEnded: true }, 0],
    ['waits here without its text', { fatal: true }, 1],
    ['may still go on', {}, 1],
  ])('after an error a choice goes to it unless it is gone: it %s', async (_how, flags, sent) => {
    await openForm();
    await record();
    await act(async () => { mockMic.onError(Object.assign(new Error('No.'), flags)); });
    await choose(aiUsage, 'none');
    expect(mockServer.forRecording).toHaveLength(sent);
  });

  describe('a choice that is still on its way when the form lets go of the recording', () => {
    const connection = (there) => {
      mockServer.recordingAnswer = () => (there
        ? Promise.resolve({ data: {} }) : Promise.reject(new Error('Network Error')));
    };
    const later = (ms = 3000) => act(async () => { jest.advanceTimersByTime(ms); });
    // What is sent for the recording once the connection is back.
    const arrives = async () => {
      mockServer.forRecording = [];
      connection(true);
      await later();
      const arrived = mockServer.forRecording.map(([url, body]) => {
        expect(url).toBe(settingsOf('s'));
        return body;
      });
      await later(60000);
      expect(mockServer.forRecording).toHaveLength(arrived.length);
      return arrived;
    };

    const dictating = async () => { await openForm(); await record(); };
    const recovering = async () => {
      mockServer.drafts['under null'] = { ...leftBehind, privacy_level: null };
      mockServer.status = { streaming_status: 'recording' };
      await openForm();
      await act(async () => { fireEvent.click(screen.getByText('Recover')); });
    };
    // What the form sees when it looks again.
    const sees = (status) => () => { mockServer.status = status; return later(); };
    const error = () => act(async () => {
      mockMic.onError(Object.assign(new Error('No.'), { fatal: true, sessionEnded: true }));
    });
    const textIsIn = () => act(async () => {
      mockMic.onComplete({ content: 'Said aloud.', sessionId: 's' });
    });

    test.each([
      ['after an error', dictating, error],
      ['with its text in the box', dictating, textIsIn],
      ['when "Recover" has its text', recovering,
        sees({ streaming_status: 'completed', content: 'Said aloud.' })],
      ['when another tab records it', recovering,
        sees({ streaming_status: 'recording', live: true })],
      ['when the form is closed', dictating, leave],
    ])('it arrives %s', async (_when, begin, end) => {
      await begin();
      connection(false);
      await choose(aiUsage, 'none');
      await end();
      expect(await arrives()).toEqual([{ ai_usage: 'none' }]);
    });

    test('what is chosen in a form opened after it arrives with it', async () => {
      await dictating();
      connection(false);
      await choose(aiUsage, 'none');
      leave();
      await recovering();
      await choose(privacy, 'private');
      expect(await arrives()).toEqual([{ ai_usage: 'none', privacy_level: 'private' }]);
    });

    test('with its text in the box, a later choice takes its place', async () => {
      await dictating();
      connection(false);
      await choose(aiUsage, 'none');
      await textIsIn();
      await choose(aiUsage, 'train');
      expect(await arrives()).toEqual([{ ai_usage: 'train' }]);
      // It is there: from now on a choice goes with the text only.
      await choose(aiUsage, 'chat');
      expect(mockServer.forRecording).toHaveLength(1);
      expect(draft()).toMatchObject({ content: 'Said aloud.', ai_usage: 'chat' });
    });

    test.each([
      ['an error', error],
      ['"Discard draft"', async () => {
        await textIsIn();
        fireEvent.click(screen.getByText('Discard draft'));
        await settle();
      }],
    ])('a choice after %s is for the next text only', async (_what, end) => {
      await dictating();
      connection(false);
      await choose(aiUsage, 'none');
      await end();
      await choose(aiUsage, 'train');
      expect(await arrives()).toEqual([{ ai_usage: 'none' }]);
      expect(pickers()).toEqual(['public', 'train']);
    });
  });

  describe('"Discard draft" beside a recording', () => {
    const discard = async () => {
      fireEvent.click(screen.getByText('Discard draft'));
      await settle();
    };
    const later = (ms = 3000) => act(async () => { jest.advanceTimersByTime(ms); });
    const typed = async () => { write('Typed before.'); await autosave(); };
    const chosen = async () => { await choose(privacy, 'private'); await choose(aiUsage, 'none'); };
    const error = (flags) => act(async () => {
      mockMic.onError(Object.assign(new Error('No.'), flags));
    });
    const textIsIn = () => act(async () => {
      mockMic.onComplete({ content: 'Said aloud.', sessionId: 's' });
    });
    const recover = async (form, ai_usage = 'none') => {
      mockServer.drafts['under null'] = { ...leftBehind, ai_usage };
      mockServer.status = { streaming_status: 'recording', content: '' };
      await openForm(form);
      await typed();
      await act(async () => { fireEvent.click(screen.getByText('Recover')); });
    };

    test.each([
      ['records', () => {}],
      ['goes on after an upload that failed', () => error()],
    ])('what was chosen for one that %s stays', async (_how, meanwhile) => {
      await openForm();
      await typed();
      await record();
      await chosen();
      await meanwhile();
      await discard();
      expect(pickers()).toEqual(['private', 'none']);
      await textIsIn();
      expect(box().value).toContain('Said aloud.');
      expect(pickers()).toEqual(['private', 'none']);
      // Its text is in: now they go together.
      await discard();
      expect(pickers()).toEqual(['public', 'chat']);
    });

    test.each([
      ['with craft mode', {}],
      ['without craft mode', { hidePowerFeatures: true }],
    ])('one that is turned into text brings its settings with the text, %s', async (_mode, form) => {
      await openForm(form);
      const before = screen.queryAllByRole('combobox').map(({ value }) => value);
      leave();
      await recover(form);
      await later();
      // The text typed before has its own until then.
      expect(screen.queryAllByRole('combobox').map(({ value }) => value)).toEqual(before);
      expect(draft()).toMatchObject({ content: 'Typed before.' });
      expect(mockServer.saves.some((save) => save.privacy_level || save.ai_usage)).toBe(false);
      mockServer.status = { streaming_status: 'completed', content: 'Said aloud.' };
      await later();
      expect(box().value).toContain('Said aloud.');
      expect(pickers()).toEqual(['private', 'none']);
    });

    const noAnswer = () => Promise.reject(new Error('Network Error'));
    // Each holds a recording with Private, chosen for it, and Chat.
    const dictated = (flags) => async () => {
      await openForm();
      await typed();
      await record();
      await choose(privacy, 'private');
      await error(flags);
    };
    const recovered = (how, wait) => async () => {
      Object.assign(mockServer, how);
      await recover({}, null);
      await later(wait);
    };
    test.each([
      ['a start that got no answer', async () => {
        await openForm();
        await typed();
        await act(async () => { mockMic.onRecordingStart(); });
        await choose(privacy, 'private');
        await error();
      }, false],
      ['a start without a microphone', dictated({ startup: true }), false],
      ['a dictation that goes on elsewhere', dictated({ fatal: true, sessionEnded: true }), false],
      ['a dictation that failed', dictated({ fatal: true }), true],
      ['a "Recover" that failed', recovered({ recoverAnswer: noAnswer }), true],
      ['a "Recover" whose end is not known',
        recovered({ statusAnswer: noAnswer }, 5 * 60 * 1000), true],
      // The form holds that one: its sound would go with what is written.
      ['a "Recover" without a text', recovered({
        statusAnswer: () => Promise.resolve({ data: { streaming_status: 'failed', content: '' } }),
      }), false],
      ['a "Recover" that takes too long', recovered({}, 5 * 60 * 1000), true],
    ])('after %s it forgets the choice', async (_what, begin, waits) => {
      await begin();
      await discard();
      expect(pickers()).toEqual(['public', 'chat']);
      // What is chosen now is for another text. The recording that waits here
      // takes it only where it is stricter than what it has.
      mockServer.forRecording = [];
      await choose(aiUsage, 'train');
      expect(mockServer.forRecording).toEqual([]);
      await choose(aiUsage, 'none');
      await choose(aiUsage, 'chat');
      expect(mockServer.forRecording).toEqual(
        waits ? [[settingsOf('s'), ifStricter({ ai_usage: 'none' })]] : []);
    });

    test('after a failure only what is stricter than what the recording has goes to it', async () => {
      mockServer.recoverAnswer = noAnswer;
      await recover({}, 'train');  // Private and Train were chosen for it
      await choose(privacy, 'private');
      expect(mockServer.forRecording).toEqual([]);
      await choose(aiUsage, 'none');
      await choose(aiUsage, 'chat');
      expect(mockServer.forRecording).toEqual([[settingsOf('s'), ifStricter({ ai_usage: 'none' })]]);
    });

    test('a "Recover" that failed: of what was chosen beside it the stricter goes there', async () => {
      mockServer.drafts['under null'] = leftBehind; // Private
      mockServer.recoverAnswer = noAnswer;
      await openForm();
      await choose(privacy, 'private');
      await choose(privacy, 'public');
      await choose(aiUsage, 'none');
      expect(mockServer.forRecording).toEqual([]);
      await act(async () => { fireEvent.click(screen.getByText('Recover')); });
      expect(mockServer.forRecording).toEqual([[settingsOf('s'), ifStricter({ ai_usage: 'none' })]]);
    });

    test('a "Recover" that is over does not end the dictation after it', async () => {
      await recover();
      mockServer.status = { streaming_status: 'completed', content: 'Said aloud.' };
      await later();
      await discard();
      expect(pickers()).toEqual(['public', 'chat']);
      await typed();
      await record();
      await chosen();
      await later(5 * 60 * 1000);
      await discard();
      expect(pickers()).toEqual(['private', 'none']);
    });
  });

  test('once it is discarded, the typed draft below it comes with its own', async () => {
    mockServer.drafts['under null'] = leftBehind;
    await openForm();
    mockServer.drafts['under null'] = {
      id: 4, content: 'Typed before.', privacy_level: null, ai_usage: 'none',
    };
    await act(async () => { fireEvent.click(screen.getByText('Discard')); });
    expect(box()).toHaveValue('Typed before.');
    expect(pickers()).toEqual(['public', 'none']);
    await choose(privacy, 'private');
    expect(draft()).toMatchObject({
      content: 'Typed before.', privacy_level: 'private', ai_usage: 'none',
    });
  });
});
