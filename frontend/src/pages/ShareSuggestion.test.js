// Something to give (SHARE_SUGGEST_V1, docs/SHARE-SUGGESTIONS.md): the
// look on the Share page, one suggestion beside the entries it was made
// from, and who gets it. Nothing starts and nothing leaves without a press
// of its own, and while the feature is off the Share page is as before.
import React from 'react';
import { act, render, screen, fireEvent, within } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import api from '../api';
import SharePage from './SharePage';
import ShareSuggestionPage from './ShareSuggestionPage';
import { LOOK_LABEL } from '../utils/shareSuggestions';

jest.mock('../api', () => ({
  __esModule: true,
  default: { get: jest.fn(), post: jest.fn(), put: jest.fn(), patch: jest.fn(), delete: jest.fn() },
}));
let mockUser;
jest.mock('../contexts/UserContext', () => ({ useUser: () => ({ user: mockUser }) }));
jest.mock('../components/MarkdownBody', () => ({ children }) => <div data-testid="text">{children}</div>);

const PIECE = '# How a Saturday starts\n\nTools out the evening before.';
const CARD = {
  id: 7, state: 'new', title: 'How a Saturday starts', for_whom: 'Somebody who starts one.',
  about_own: null, share_draft_id: null, look_id: 3,
};
const SUGGESTION = {
  ...CARD, piece: PIECE, original: null, why: 'They need not work it out.', names: ['Thomas', 'Marit'],
  look_over: { names: [], contact: false }, sources_gone: 0,
  sources: [{
    id: 58, date: '2026-03-15', used: true,
    segments: [
      { text: 'Tools out the evening before.', kind: 'used', why: null },
      { text: ' Bus did not come. ', kind: 'left', why: null },
      { text: 'Thomas had been shouting at everybody.', kind: 'stays', why: 'person' },
      { text: ' ', kind: 'left', why: null },
      { text: 'Marit', kind: 'stays', why: 'person' },
    ],
  }],
};
const LOOK = {
  id: 3, state: 'done', node_id: null, everything: false, entries_total: 184, entries_read: 184,
  entries_none: 5, read_from: '2026-01-01', texts_total: 1, texts_done: 1, found: 1, withheld: 0,
  unread: 0, gone: 0, note: null, error: null,
};
const PAGE = {
  refused: null, recent: { entries: 184, none: 5 }, all: { entries: 590, none: 9 },
  look: null, suggestions: [], has_put_away: false,
};
const DRAFT = {
  id: 41, status: 'draft', share_type: 'offering', content: PIECE, public_node_id: null,
  created_at: '2026-12-30T10:00:00', published_at: null, suggestion_id: 7,
};
const GIVEN = {
  ...DRAFT, status: 'circles', read_by: 'people', readers: ['thomas', 'adaeze'], public_node_id: 90,
  published_at: '2026-12-30T10:05:00',
};
const OUT = { ...DRAFT, status: 'published', read_by: 'everybody', public_node_id: 90, published_at: '2026-12-30T10:05:00' };

// What the server answers, by address.
let answers;
const refusal = (status, error, more) => Object.assign(new Error(String(status)), {
  response: { status, data: { error, ...more } },
});
const server = (method) => (path, body) => {
  const answer = answers[`${method} ${path}`];
  const data = typeof answer === 'function' ? answer(body) : answer;
  if (data === undefined) return Promise.reject(new Error(`no answer for ${method} ${path}`));
  return data instanceof Error ? Promise.reject(data) : Promise.resolve({ data });
};
const shares = (list, more) => ({
  shares: list, can_give_to_people: false, can_publish: true, ...more,
});

beforeEach(() => {
  jest.clearAllMocks();
  mockUser = { username: 'ines', share_v1_enabled: true, share_suggest_available: true };
  answers = {
    'get /share': shares([]), 'get /share-suggestions': PAGE,
    'get /share-suggestions/7': SUGGESTION,
  };
  ['get', 'post', 'put', 'patch', 'delete'].forEach((m) => api[m].mockImplementation(server(m)));
});

const open = (path) => render(
  <MemoryRouter initialEntries={[path]}>
    <Routes>
      <Route path="/share" element={<SharePage />} />
      <Route path="/share/suggestions/:id" element={<ShareSuggestionPage />} />
    </Routes>
  </MemoryRouter>,
);
const press = async (name, role = 'button') => {
  const target = await screen.findByRole(role, { name });
  await act(async () => { fireEvent.click(target); });
};
const posted = () => api.post.mock.calls.map(([path]) => path);

// ── On the Share page ───────────────────────────────────────────────────

test('without the feature the Share page is as before', async () => {
  mockUser = { username: 'ines', share_v1_enabled: true };
  answers['get /share'] = shares([DRAFT]);
  open('/share');
  expect(await screen.findByRole('button', { name: 'Publish' })).toBeInTheDocument();
  expect(screen.queryByText(LOOK_LABEL)).not.toBeInTheDocument();
  expect(screen.queryByText('Who gets it?')).not.toBeInTheDocument();
  expect(api.get.mock.calls.map(([p]) => p)).toEqual(['/share']);
});

test('nothing starts before the press, and it says what would be read', async () => {
  open('/share');
  expect(await screen.findByText(
    /Loore reads your 184 private entries of the last twelve months\. 5 more are not read, because their AI usage is None\./,
  )).toBeInTheDocument();
  expect(api.post).not.toHaveBeenCalled();
  answers['post /share-suggestions/looks'] = { ...LOOK, state: 'queued' };
  await press('Read all 590');
  expect(screen.getByText(/Loore reads all 590 private entries of yours\. 9 more/)).toBeInTheDocument();
  await press(LOOK_LABEL);
  expect(api.post).toHaveBeenCalledWith('/share-suggestions/looks', { everything: true });
});

test('while it looks it says what it does; what it found stands there after it', async () => {
  jest.useFakeTimers();
  try {
    answers['post /share-suggestions/looks'] = { ...LOOK, state: 'queued' };
    open('/share');
    await act(async () => {});
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: LOOK_LABEL })); });
    expect(screen.getByText('Loore starts in a moment.')).toBeInTheDocument();
    const step = async (state) => {
      answers['get /share-suggestions/looks/3'] = { ...LOOK, ...state };
      await act(async () => { jest.advanceTimersByTime(3000); });
      await act(async () => {});
    };
    await step({ state: 'reading', entries_read: 60 });
    expect(screen.getByText('Loore reads your entries: 60 of 184.')).toBeInTheDocument();
    await step({ state: 'writing', texts_total: 2, texts_done: 1 });
    expect(screen.getByText(/writes two texts, and checks every sentence .* One of two done\./)).toBeInTheDocument();
    answers['get /share-suggestions'] = { ...PAGE, look: LOOK, suggestions: [CARD] };
    await step({});
    expect(screen.getByRole('link', { name: 'How a Saturday starts' }))
      .toHaveAttribute('href', '/share/suggestions/7');
    expect(screen.getByText('For somebody who starts one.')).toBeInTheDocument();
    expect(screen.getByText(/Loore read 184 entries since January 1, 2026\. 5 more were not read/)).toBeInTheDocument();
    // It asks no more.
    const asked = api.get.mock.calls.length;
    await act(async () => { jest.advanceTimersByTime(20000); });
    expect(api.get.mock.calls.length).toBe(asked);
  } finally {
    jest.useRealTimers();
  }
});

test('"Stop" ends it', async () => {
  answers['get /share-suggestions'] = { ...PAGE, look: { ...LOOK, state: 'reading' } };
  answers['post /share-suggestions/looks/3/stop'] = { ...LOOK, state: 'stopped' };
  open('/share');
  await screen.findByRole('button', { name: 'Stop' });
  answers['get /share-suggestions'] = { ...PAGE, look: { ...LOOK, state: 'stopped' } };
  await press('Stop');
  expect(screen.getByText('You stopped it. Loore read nothing more after that.')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: LOOK_LABEL })).toBeInTheDocument();
});

test.each([
  [{ found: 0 }, 'Loore found nothing to give this time.'],
  [{ found: 0, node_id: 58, note: 'It is all about Thomas.' }, 'It is all about Thomas.'],
  [{ withheld: 1 }, /One text said too little once everything that should stay with you was out/],
  [{ unread: 2 }, /Two texts could not be checked to the end/],
  [{ gone: 1 }, /One text came from an entry you changed, deleted or set to None meanwhile/],
  [{ entries_read: 100 }, /84 could not be read this time/],
  [{ state: 'failed', error: 'Loore did not finish. Please start it again.' }, 'Loore did not finish. Please start it again.'],
])('what is not there is said: %o', async (look, sentence) => {
  answers['get /share-suggestions'] = { ...PAGE, look: { ...LOOK, ...look } };
  open('/share');
  expect(await screen.findByText(sentence)).toBeInTheDocument();
});

test('why Loore reads nothing stands in the place of the button', async () => {
  answers['get /share-suggestions'] = { ...PAGE, refused: { code: 'ai_off', message: 'AI usage is off.' } };
  open('/share');
  expect(await screen.findByText('AI usage is off.')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: LOOK_LABEL })).not.toBeInTheDocument();
});

test('what was put away can come back', async () => {
  answers['get /share-suggestions'] = { ...PAGE, look: LOOK, has_put_away: true };
  answers['get /share-suggestions/put-away'] = { suggestions: [{ ...CARD, state: 'put_away' }] };
  answers['post /share-suggestions/7/bring-back'] = { state: 'new' };
  open('/share');
  await press('What you put away');
  expect(screen.getByRole('link', { name: 'How a Saturday starts' })).toBeInTheDocument();
  await press('Bring it back');
  expect(posted()).toEqual(['/share-suggestions/7/bring-back']);
});

// ── One suggestion ──────────────────────────────────────────────────────

test('what would leave, and in the entries what stays, with why', async () => {
  open('/share/suggestions/7');
  expect(await screen.findByTestId('text')).toHaveTextContent('Tools out the evening before.');
  const stays = screen.getByText('Thomas had been shouting at everybody.');
  expect(stays.tagName).toBe('MARK');
  expect(screen.getByText('about somebody else')).toBeInTheDocument();
  // A name alone is marked without a reason behind it.
  expect(screen.getByText('Marit').tagName).toBe('MARK');
  expect(screen.getAllByText('about somebody else')).toHaveLength(1);
  expect(screen.getByText('Tools out the evening before.', { selector: '.share-used' })).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'March 15, 2026' })).toHaveAttribute('href', '/node/58');
  expect(screen.getByText(
    'These entries name Thomas and Marit. Loore looked for these names in the text and found none.')).toBeInTheDocument();
});

test('a text about the own illness says so', async () => {
  answers['get /share-suggestions/7'] = { ...SUGGESTION, about_own: 'This is about your own illness.' };
  open('/share/suggestions/7');
  expect(await screen.findByText('This is about your own illness.')).toBeInTheDocument();
});

test('a change is saved while it is written, and a name in it is said', async () => {
  answers['put /share-suggestions/7/text'] = ({ text }) => ({
    title: 'x', look_over: { names: text.includes('Thomas') ? ['Thomas'] : [], contact: false },
    sources: SUGGESTION.sources,
  });
  open('/share/suggestions/7');
  await press('Change the text');
  const box = screen.getByRole('textbox', { name: 'The text that would leave' });
  fireEvent.change(box, { target: { value: `${PIECE} Thomas knows how.` } });
  expect(await screen.findByText('Thomas is named in the text now.')).toBeInTheDocument();
  expect(api.put).toHaveBeenCalledTimes(1);
  expect(screen.getByText('Saved')).toBeInTheDocument();
  // Loore's version, and theirs again.
  await press('Put back what Loore wrote');
  expect(box).toHaveValue(PIECE);
  await press('Put back what I wrote');
  expect(box).toHaveValue(`${PIECE} Thomas knows how.`);
});

test('the entries beside it follow the change: what stands in the text now, also inside a mark', async () => {
  const said = 'Part of what is marked in your entries stands in the text.';
  answers['put /share-suggestions/7/text'] = ({ text }) => ({
    title: 'x', look_over: { names: [], maybe: ['Frank'], contact: false, marked: text.includes('shouting') },
    sources: [{
      ...SUGGESTION.sources[0], used: false,
      segments: [
        { text: 'Tools out the evening before. Bus did not come. ', kind: 'left', why: null },
        {
          text: 'Thomas had been shouting at everybody. ', kind: 'stays', why: 'person', in_text: 'part',
          parts: [{ text: 'Thomas had ', in_text: false }, { text: 'been shouting at everybody.', in_text: true }, { text: ' ', in_text: false }],
        },
        { text: 'at once', kind: 'stays', why: 'person', in_text: 'all', parts: [{ text: 'at once', in_text: true }] },
      ],
    }],
  });
  open('/share/suggestions/7');
  await press('Change the text');
  expect(screen.queryByText(said)).not.toBeInTheDocument();
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'He had been shouting at everybody.' } });
  expect(await screen.findByText(said)).toBeInTheDocument();
  expect(screen.getByText('Frank may be named in the text now.')).toBeInTheDocument();
  expect(screen.getByText('nothing of it is in the text word for word')).toBeInTheDocument();
  const under = screen.getByText('been shouting at everybody.');
  expect(under).toHaveClass('share-used');
  expect(under.parentElement.tagName).toBe('MARK');
  expect(under.parentElement).toHaveTextContent('Thomas had been shouting at everybody.');
  expect(screen.getByText('Part of this stands in the text.')).toBeInTheDocument();
  expect(screen.getByText('This stands in the text.')).toBeInTheDocument();
  expect(screen.queryByText('Tools out the evening before.', { selector: '.share-used' })).not.toBeInTheDocument();
});

test('leaving the page saves what was typed last', async () => {
  answers['put /share-suggestions/7/text'] = { title: 'x', look_over: { names: [], contact: false } };
  const { unmount } = open('/share/suggestions/7');
  await press('Change the text');
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Mine.' } });
  expect(api.put).not.toHaveBeenCalled();
  unmount();
  await act(async () => {});
  expect(api.put).toHaveBeenCalledWith('/share-suggestions/7/text', { text: 'Mine.' });
});

test('a change that could not be saved stays in the box and says so', async () => {
  answers['put /share-suggestions/7/text'] = new Error('offline');
  open('/share/suggestions/7');
  await press('Change the text');
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Mine.' } });
  expect(await screen.findByText(/Your change could not be saved\. It is still here/)).toBeInTheDocument();
  expect(screen.getByRole('textbox')).toHaveValue('Mine.');
});

test('"Not this" puts it away, and it can come back', async () => {
  answers['post /share-suggestions/7/put-away'] = { state: 'put_away' };
  answers['post /share-suggestions/7/bring-back'] = { state: 'new' };
  open('/share/suggestions/7');
  await press('Not this');
  expect(screen.getByText('You put this away. Loore will not suggest it again, nor anything close to it.')).toBeInTheDocument();
  await press('Bring it back');
  expect(screen.getByRole('button', { name: 'Keep as a draft' })).toBeInTheDocument();
});

test('one that is gone says so', async () => {
  answers['get /share-suggestions/7'] = refusal(404, "This suggestion isn't here any more.");
  open('/share/suggestions/7');
  expect(await screen.findByText("This suggestion isn't here any more.")).toBeInTheDocument();
});

// ── Who gets it ─────────────────────────────────────────────────────────

test('keeping is no publishing: who gets it is a step of its own', async () => {
  answers['post /share-suggestions/7/keep'] = { share_draft_id: 41 };
  answers['get /share'] = shares([DRAFT]);
  open('/share/suggestions/7');
  await press('Keep as a draft');
  expect(posted()).toEqual(['/share-suggestions/7/keep']);
  expect(screen.getByText('Kept as a draft. No other user sees it.')).toBeInTheDocument();
  expect(screen.queryByRole('radio', { name: 'People I choose' })).not.toBeInTheDocument();
  await press('Everybody', 'radio');
  expect(screen.getByText(/Whoever has read it by then has read it/)).toBeInTheDocument();
  expect(posted()).toHaveLength(1);
  answers['post /share/41/publish'] = {
    ...DRAFT, status: 'published', read_by: 'everybody', public_node_id: 90, permalink: '/@ines/saturday',
    published_at: '2026-12-30T10:05:00',
  };
  await press('Publish to Loore');
  expect(api.post).toHaveBeenLastCalledWith('/share/41/publish', { text: PIECE });
  expect(screen.getByText(/Published on December 30, 2026\. Everybody can read it\./)).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: 'What left' })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Change the text' })).not.toBeInTheDocument();
});

test('people one chooses: named before the press, and taken back after it', async () => {
  answers['get /share'] = shares([DRAFT], { can_give_to_people: true, can_publish: false });
  answers['get /circles'] = { circles: [{ id: 5, name: 'Saturday helpers' }] };
  answers['post /circles/audience-preview'] = { readers: ['thomas', 'adaeze'] };
  answers['post /share/41/give'] = GIVEN;
  answers['post /share/41/revoke'] = { ...DRAFT, status: 'revoked' };
  open('/share');
  await press('Who gets it?');
  expect(screen.getByText(/Sharing with everybody is off for your account/)).toBeInTheDocument();
  expect(screen.queryByRole('radio', { name: 'Everybody' })).not.toBeInTheDocument();
  await press('People I choose', 'radio');
  expect(screen.getByRole('button', { name: 'Share' })).toBeDisabled();
  await press('Saturday helpers');
  expect(await screen.findByText(/@thomas and @adaeze can read this/)).toBeInTheDocument();
  await press('Share with Saturday helpers');
  expect(api.post).toHaveBeenCalledWith('/share/41/give', { circle_ids: [5], usernames: [], text: PIECE });
  expect(await screen.findByText(
    /Shared on December 30, 2026\. @thomas and @adaeze can read it\. No other user can\./)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Edit' })).not.toBeInTheDocument();
  await press('Take it back');
  expect(posted()).not.toContain('/share/41/revoke');
  expect(screen.getByText(/Whoever has read it has read it, and may have copied it/)).toBeInTheDocument();
  await press('Take it back');
  expect(posted()).toContain('/share/41/revoke');
});

test('what was typed last is saved before it is kept or given, and shown as it will be read', async () => {
  const calls = [];
  answers['put /share-suggestions/7/text'] = ({ text }) => {
    calls.push(text);
    return { title: 'x', look_over: { names: [], contact: false } };
  };
  answers['post /share-suggestions/7/keep'] = () => { calls.push('keep'); return { share_draft_id: 41 }; };
  answers['get /share'] = shares([DRAFT]);
  answers['post /share/41/publish'] = ({ text }) => {
    calls.push(`publish ${text}`);
    return { ...DRAFT, status: 'published', public_node_id: 90, published_at: '2026-12-30T10:05:00' };
  };
  open('/share/suggestions/7');
  await press('Change the text');
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'One.' } });
  await press('Keep as a draft');
  expect(calls).toEqual(['One.', 'keep']);
  expect(screen.getByTestId('text')).toHaveTextContent('One.');
  await press('Change the text');
  await press('Everybody', 'radio');
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Two.' } });
  await press('Publish to Loore');
  expect(calls).toEqual(['One.', 'keep', 'Two.', 'publish Two.']);
  expect(screen.getByTestId('text')).toHaveTextContent('Two.');
});

test('a change that is not saved is neither kept nor left out in silence', async () => {
  answers['put /share-suggestions/7/text'] = new Error('offline');
  answers['get /share'] = shares([DRAFT]);
  open('/share/suggestions/7');
  await press('Change the text');
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'One.' } });
  await press('Keep as a draft');
  expect(screen.getByText(/Your change could not be saved/)).toBeInTheDocument();
  fireEvent.change(screen.getByRole('textbox'), { target: { value: ' ' } });
  await press('Keep as a draft');
  expect(screen.getByText('An empty text is not saved.')).toBeInTheDocument();
  expect(posted()).toEqual([]);
});

test('nobody gets it whom the sentence does not name', async () => {
  answers['get /share'] = shares([DRAFT], { can_give_to_people: true });
  answers['get /circles'] = { circles: [{ id: 5, name: 'Saturday helpers' }] };
  answers['post /circles/audience-preview'] = ({ usernames }) => ({ readers: ['thomas', ...usernames] });
  answers['post /share/41/give'] = { ...DRAFT, status: 'circles', readers: ['thomas', 'marit'] };
  open('/share');
  await press('Who gets it?');
  await press('People I choose', 'radio');
  await press('Saturday helpers');
  expect(await screen.findByText(/@thomas can read this/)).toBeInTheDocument();
  // Typed, and the field not left yet.
  fireEvent.change(screen.getByRole('textbox'), { target: { value: '@marit' } });
  await press(/^Share with/);
  expect(screen.getByText('Who can read this has changed. Check the names above, then share again.')).toBeInTheDocument();
  expect(posted()).not.toContain('/share/41/give');
  expect(await screen.findByText(/@thomas and @marit can read this/)).toBeInTheDocument();
  await press(/^Share with/);
  expect(posted()).toContain('/share/41/give');
});

test('a refusal of the server stands under the button', async () => {
  answers['get /share-suggestions/7'] = { ...SUGGESTION, state: 'kept', share_draft_id: 41 };
  answers['get /share'] = shares([DRAFT]);
  answers['post /share/41/publish'] = refusal(409, 'This quotes a private entry.');
  open('/share/suggestions/7');
  await press('Everybody', 'radio');
  await press('Publish to Loore');
  expect(within(screen.getByRole('alert')).getByText('This quotes a private entry.')).toBeInTheDocument();
});

// ── Who can read it now: the server says it, never the page's memory ────

const NOBODY = 'Kept as a draft. No other user sees it.';
const UNKNOWN = 'Loore could not find out who can read it now.';
const lost = new Error('Network Error');
const sharesNow = (share) => shares(share ? [share] : [], { can_give_to_people: true });
const keptPage = async (share = DRAFT) => {
  answers['get /share-suggestions/7'] = { ...SUGGESTION, state: 'kept', share_draft_id: 41 };
  answers['get /share'] = sharesNow(share);
  answers['get /circles'] = { circles: [{ id: 5, name: 'Saturday helpers' }] };
  answers['post /circles/audience-preview'] = { readers: ['thomas', 'adaeze'] };
  open('/share/suggestions/7');
  await screen.findByText('Who gets it?');
};
const give = async () => {
  await press('People I choose', 'radio');
  await press('Saturday helpers');
  await screen.findByText(/@thomas and @adaeze can read this/);
  await press('Share with Saturday helpers');
};

test('the answer is lost after the server gave it: the page says who reads it', async () => {
  await keptPage();
  expect(screen.getByText(NOBODY)).toBeInTheDocument();
  answers['post /share/41/give'] = () => { answers['get /share'] = sharesNow(GIVEN); return lost; };
  await give();
  expect(await screen.findByText(/@thomas and @adaeze can read it\. No other user can\./)).toBeInTheDocument();
  expect(screen.queryByText(NOBODY)).not.toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  // And back the same way.
  answers['post /share/41/revoke'] = () => { answers['get /share'] = sharesNow({ ...DRAFT, status: 'revoked' }); return lost; };
  await press('Take it back');
  await press('Take it back');
  expect(await screen.findByText('You took it back. No other user can read it here.')).toBeInTheDocument();
});

test('a press that did nothing says so, and who reads it stays right', async () => {
  await keptPage();
  answers['post /share/41/give'] = lost;
  await give();
  expect(await screen.findByRole('alert')).toHaveTextContent('This did not work. Please try again.');
  expect(screen.getByText(NOBODY)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Share with Saturday helpers' })).toBeEnabled();
});

test.each(['give', 'revoke'])('%s: when nobody can say who reads it, the page says that', async (step) => {
  await keptPage(step === 'give' ? DRAFT : GIVEN);
  answers[`post /share/41/${step}`] = () => { answers['get /share'] = lost; return lost; };
  if (step === 'give') await give();
  else { await press('Take it back'); await press('Take it back'); }
  expect(await screen.findByText(UNKNOWN)).toBeInTheDocument();
  expect(screen.queryByText(NOBODY)).not.toBeInTheDocument();
  expect(screen.queryByText(/can read it\. No other user can/)).not.toBeInTheDocument();
  expect(screen.getByRole('heading', { name: 'The text' })).toBeInTheDocument();
  await press('Ask again');
  expect(screen.getByText(UNKNOWN)).toBeInTheDocument();
  answers['get /share'] = sharesNow(GIVEN);
  await press('Ask again');
  expect(screen.getByText(/@thomas and @adaeze can read it\. No other user can\./)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Take it back' })).toBeInTheDocument();
});

test('given in another window: this one says so when it is looked at again', async () => {
  await keptPage();
  answers['get /share'] = sharesNow(GIVEN);
  await act(async () => { document.dispatchEvent(new Event('visibilitychange')); });
  expect(screen.getByText(/@thomas and @adaeze can read it\. No other user can\./)).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: 'What left' })).toBeInTheDocument();
});

test('the same on the Share page', async () => {
  answers['get /share'] = sharesNow(DRAFT);
  open('/share');
  await press('Who gets it?');
  await press('Everybody', 'radio');
  answers['post /share/41/publish'] = () => { answers['get /share'] = sharesNow(OUT); return lost; };
  await press('Publish to Loore');
  expect(await screen.findByText(/Everybody can read it\./)).toBeInTheDocument();
  expect(screen.queryByText(NOBODY)).not.toBeInTheDocument();
});

test.each([
  [OUT, 'Published on December 30, 2026. Everybody can read it.'],
  [{ ...GIVEN, read_by: 'everybody' }, 'Shared on December 30, 2026. Everybody can read it now.'],
  [{ ...OUT, read_by: 'only_you' }, 'Published on December 30, 2026. Its entry is private now, so no other user can read it.'],
  [{ ...GIVEN, read_by: 'gone' }, 'Shared on December 30, 2026. Its entry is deleted, so no other user can read it.'],
  [{ ...GIVEN, readers: [] }, 'Nobody is in the circle you gave it to, so no other user can read it now.'],
  [{ ...OUT, read_by: undefined }, UNKNOWN],
])('who can read it follows the entry %#', async (share, sentence) => {
  answers['get /share'] = sharesNow(share);
  open('/share');
  expect(await screen.findByText((_, el) => el.tagName === 'P' && el.textContent.replace(' Open it', '') === sentence))
    .toBeInTheDocument();
});

test('why it is Chat stands beside who can read it', async () => {
  answers['get /share'] = sharesNow({ ...OUT, chat_only: true });
  open('/share');
  expect(await screen.findByText(
    'Its AI usage is Chat, because not every entry it was made from allows Train.')).toBeInTheDocument();
});

test('switched off, what people read can still be taken back', async () => {
  mockUser = { username: 'ines', share_v1_enabled: true };
  answers['get /share'] = sharesNow(GIVEN);
  answers['post /share/41/revoke'] = { ...DRAFT, status: 'revoked' };
  open('/share');
  await press('Revoke');
  expect(posted()).toEqual(['/share/41/revoke']);
  expect(screen.queryByRole('button', { name: 'Publish' })).not.toBeInTheDocument();
});
