// /introductions, state by state (docs/INTRODUCTIONS.md). Everybody in it
// is invented (utils/introductionsFixtures).
import React from 'react';
import {
  render, screen, fireEvent, act, within,
} from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import api from '../api';
import IntroductionsPage from './IntroductionsPage';
import { AUTOSAVE_MS, forgetUnsaved } from '../hooks/useAutosave';
import { POLL_MS } from '../hooks/useIntroductions';
import { OWN, TEXT } from '../utils/introductions';
import {
  ASKED, CARD, DONE, OWN_INTENTION, SENDER, UNTIL, archived, introduction, over, overview, refused, request, search,
} from '../utils/introductionsFixtures';

jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: jest.fn(), post: jest.fn(), put: jest.fn(), patch: jest.fn(), delete: jest.fn(),
  },
}));
let mockUser;
const mockSetUser = jest.fn();
jest.mock('../contexts/UserContext', () => ({ useUser: () => ({ user: mockUser, setUser: mockSetUser }) }));
// The field stands in as its numbers.
jest.mock('../components/introductions/PeopleField', () => {
  const { forwardRef, useImperativeHandle } = jest.requireActual('react');
  return {
    __esModule: true,
    default: forwardRef(function Field({ people, phase, read, chosen, written, found }, ref) {
      useImperativeHandle(ref, () => ({ foundPoints: () => [] }));
      return <div data-testid="field">{[people, phase, read, chosen, written, found].join(' ')}</div>;
    }),
  };
});

const pass = (ms) => act(async () => { jest.advanceTimersByTime(ms); });
const answers = (data) => api.get.mockResolvedValue({ data: overview(data) });
const page = (at = '/introductions') => (
  <MemoryRouter initialEntries={[at]}>
    <Routes>
      <Route path="/introductions" element={<IntroductionsPage />} />
      <Route path="/introductions/:id" element={<IntroductionsPage />} />
    </Routes>
  </MemoryRouter>
);
async function open(data, at) {
  if (data) answers(data);
  const view = render(page(at));
  await act(async () => {});
  return view;
}
// One introduction at its own address.
const openAt = (id, found) => {
  api.get.mockResolvedValue({ data: { card: CARD, sender: SENDER, ...found } });
  return open(null, `/introductions/${id}`);
};
const button = (name) => screen.getByRole('button', { name });
const noButton = (name) => expect(screen.queryByRole('button', { name })).toBeNull();
const click = (name) => act(async () => { fireEvent.click(button(name)); });
const type = (el, value) => fireEvent.change(el, { target: { value } });
const one = (id) => screen.getByRole('article', { name: `Title ${id}` });
const field = () => screen.queryByTestId('field');
const comeBack = () => act(async () => { window.dispatchEvent(new Event('focus')); });
// A request answered by hand: [the promise, its answer].
const later = () => {
  let answer;
  const request = new Promise((ok, no) => { answer = { ok: () => ok({ data: {} }), no }; });
  return [request, answer];
};

beforeEach(() => {
  jest.useFakeTimers();
  jest.resetAllMocks();
  forgetUnsaved();
  mockUser = { id: 1, introductions_available: true, intention_matching: true };
});
afterEach(() => jest.useRealTimers());

test('an account without it reads one sentence, and nothing is asked', async () => {
  mockUser = { id: 1 };
  await open();
  expect(screen.getByText(OWN.unavailable)).toBeInTheDocument();
  expect(api.get).not.toHaveBeenCalled();
});

test('a page that cannot be loaded says so', async () => {
  api.get.mockRejectedValue(refused(500, 'x'));
  await open();
  expect(screen.getByText(OWN.loadFailed)).toBeInTheDocument();
});

describe('before a search', () => {
  test('what this is, how many people, the own intentions that are compared, one button', async () => {
    await open({});
    expect(screen.getByRole('heading', { level: 1, name: TEXT.title })).toBeInTheDocument();
    expect(screen.getByText(/with those of 1,228 people/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Community Archive' })).toHaveAttribute('href', 'https://www.community-archive.org');
    expect(field()).toHaveTextContent('1228 still 0 0 0 0');
    const own = within(screen.getByRole('region', { name: TEXT.compared }));
    expect(own.getByText('Build the rain organ.').closest('blockquote')).not.toBeNull();
    expect(own.getByText('Every valve sticks after the first frost.')).toBeInTheDocument();
    api.post.mockResolvedValue({ data: search('queued') });
    await click(TEXT.look);
    expect(api.post).toHaveBeenCalledWith('/introductions/search');
    expect(screen.getByText(TEXT.queued)).toBeInTheDocument();
    noButton(TEXT.look);
  });

  test('nothing published: said, with the way to the Intentions page', async () => {
    await open({ own: [], can_search: false });
    expect(screen.getByText(TEXT.nothingPublished)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: TEXT.toIntentions })).toHaveAttribute('href', '/artifacts/intentions');
    noButton(TEXT.look);
  });

  test('nobody to compare with is said', async () => {
    await open({ people: { total: 0, archive: false }, can_search: false });
    expect(screen.getAllByText(TEXT.nobodyYet).length).toBeGreaterThan(0);
    expect(screen.queryByRole('link', { name: 'Community Archive' })).toBeNull();
    noButton(TEXT.look);
  });

  test('an account that cannot search reads why, without a button', async () => {
    await open({ can_search: false, refusal: { code: 'capped', text: 'The month is used up.' } });
    expect(screen.getByText('The month is used up.')).toBeInTheDocument();
    noButton(TEXT.look);
  });

  test('while the switch is off it stands here; turned on, the page asks again', async () => {
    mockUser = { ...mockUser, intention_matching: false };
    const { rerender } = await open({ can_search: false, refusal: { code: 'matching_off', text: 'Off.' } });
    noButton(TEXT.look);
    expect(screen.queryByText('Off.')).toBeNull();
    const on = { ...mockUser, intention_matching: true };
    api.put.mockResolvedValue({ data: { user: on } });
    await act(async () => { fireEvent.click(screen.getByRole('switch')); });
    expect(api.put).toHaveBeenCalledWith('/dashboard/user', { intention_matching: true });
    expect(mockSetUser).toHaveBeenCalledWith(on);
    mockUser = on;
    answers({});
    rerender(page());
    await act(async () => {});
    expect(button(TEXT.look)).toBeEnabled();
    expect(screen.queryByRole('switch')).toBeNull();
  });

  test('a search that did not start says why', async () => {
    await open({});
    api.post.mockRejectedValue(refused(409, 'The next search is not open yet.'));
    await click(TEXT.look);
    expect(screen.getByRole('alert')).toHaveTextContent('The next search is not open yet.');
    expect(button(TEXT.look)).toBeEnabled();
  });
});

describe('what others read about the person', () => {
  test('stands on the page and is changed there', async () => {
    await open({ card: { ...CARD, name: '', about: '', contact: '' } });
    const card = within(screen.getByRole('region', { name: TEXT.card }));
    expect(card.getByText('marek_o')).toBeInTheDocument();
    expect(card.getByText(TEXT.noContact)).toBeInTheDocument();
    await click(TEXT.cardChange);
    // The X account Loore knows is offered, and is given to nobody before it is saved.
    expect(screen.getByLabelText(TEXT.cardContact)).toHaveValue('@marek_records on X');
    type(screen.getByLabelText(TEXT.cardName), 'Marek Oduya');
    type(screen.getByLabelText(TEXT.cardAbout), '39, builds instruments');
    api.put.mockResolvedValue({ data: CARD });
    await click(TEXT.cardSave);
    expect(api.put).toHaveBeenCalledWith('/introductions/card', {
      name: 'Marek Oduya', about: '39, builds instruments', contact: '@marek_records on X',
    });
    expect(card.getByText('Marek Oduya')).toBeInTheDocument();
    expect(button(TEXT.cardChange)).toHaveFocus();
  });

  test('an emptied contact: what that does to the open requests is said before it is saved', async () => {
    await open({ introductions: [introduction(1, { state: 'asked', asked: ASKED })] });
    await click(TEXT.cardChange);
    expect(screen.queryByText(TEXT.cardContactEmptied)).toBeNull();
    type(screen.getByLabelText(TEXT.cardContact), '  ');
    expect(screen.getByText(TEXT.cardContactEmptied)).toBeInTheDocument();
    api.put.mockResolvedValue({ data: { ...CARD, contact: '' } });
    await click(TEXT.cardSave);
    expect(api.put.mock.calls[0][1].contact).toBe('');
    expect(within(one(1)).getByText(TEXT.takenBack('Person 1'))).toBeInTheDocument();
    expect(button(TEXT.introduce)).toBeEnabled();
    // Nothing given yet: nothing to take back.
    await click(TEXT.cardChange);
    type(screen.getByLabelText(TEXT.cardContact), '');
    expect(screen.queryByText(TEXT.cardContactEmptied)).toBeNull();
  });

  test('the username is no name; a text the server refuses stays in its field', async () => {
    await open({ card: { ...CARD, name: '' } });
    await click(TEXT.cardChange);
    api.put.mockRejectedValue(refused(400, 'The contact must be one line.'));
    await click(TEXT.cardSave);
    expect(api.put.mock.calls[0][1].name).toBe('');
    expect(screen.getByRole('alert')).toHaveTextContent('The contact must be one line.');
    expect(screen.getByLabelText(TEXT.cardContact)).toHaveValue(CARD.contact);
  });
});

describe('the search', () => {
  const SEARCHING = [
    ['queued', {}, 'Starting.', '1228 still 0 0 0 0'],
    // The model works out what could meet each intention: nobody is read yet.
    ['reading', {}, 'Working out whose intentions could meet yours.', '1228 still 0 0 0 0'],
    ['reading', { people_read: 75 }, 'Reading what 1,228 people are trying to do. 75 so far.', '1228 reading 75 0 0 0'],
    ['writing', { people_read: 1228, written_total: 24 }, 'Thinking through the 24 who might fit.', '1228 writing 1228 24 0 0'],
    ['writing', { people_read: 1228, written_total: 24, written: 6 }, 'Thinking through the 24 who might fit. 6 so far.', '1228 writing 1228 24 6 0'],
    ['choosing', { people_read: 1228, written_total: 24, written: 24 }, 'Choosing. At most three stay.', '1228 choosing 1228 24 24 0'],
  ];
  test.each(SEARCHING)('%s %j: in words and as the field', async (state, numbers, words, drawn) => {
    const { container } = await open({ search: search(state, numbers) });
    expect(container.querySelector('.intro-searching').textContent).toBe(words);
    expect(field().textContent).toBe(drawn);
    expect(screen.getByText(TEXT.leave)).toBeInTheDocument();
    noButton(TEXT.look);
  });

  test('the page follows it to the end: the field closes and the introductions are there', async () => {
    await open({ search: search('choosing', { people_read: 1228, written_total: 24, written: 24 }) });
    answers(DONE);
    await pass(POLL_MS);
    expect(field().textContent).toBe('1228 leaving 1228 24 24 2');
    await pass(5000);
    expect(field()).toBeNull();
    expect(screen.getByRole('heading', { level: 1, name: 'Two introductions' })).toBeInTheDocument();
  });

  test('a server that does not answer is told, and the numbers stay', async () => {
    await open({ search: search('reading', { people_read: 75 }) });
    api.get.mockRejectedValue(new Error('offline'));
    for (let i = 0; i < 3; i += 1) await pass(POLL_MS);
    expect(screen.getByRole('alert')).toHaveTextContent(OWN.lost);
    expect(field().textContent).toBe('1228 reading 75 0 0 0');
  });

  test('stopped before it was done: "Look again" starts one', async () => {
    await open({ search: search('failed', { error: 'x' }) });
    expect(screen.getByRole('alert')).toHaveTextContent("The search stopped before it was done. It doesn't count as your search for this week.");
    api.post.mockResolvedValue({ data: search('queued', { id: 8 }) });
    await click(TEXT.lookAgain);
    expect(api.post).toHaveBeenCalledWith('/introductions/search');
    expect(screen.getByText(TEXT.queued)).toBeInTheDocument();
  });

  test('nobody: said plainly, with the day of the next search', async () => {
    await open({
      can_search: false, next_search_at: '2026-12-27T12:00:00Z',
      search: search('done', { people_read: 1228, written_total: 24, written: 24 }),
    });
    expect(screen.getByRole('heading', { level: 1, name: TEXT.nobody })).toBeInTheDocument();
    expect(screen.getByText(/Loore compared your intentions with those of 1,228 people and found nobody/)).toBeInTheDocument();
    expect(screen.getByText(/The next search opens on December 27, 2026/)).toBeInTheDocument();
    expect(field()).toHaveTextContent('1228 nobody');
    noButton(TEXT.look);
  });
});

describe('an introduction', () => {
  // What a reader comes past, in this order.
  const order = (el, texts) => {
    const all = el.textContent;
    const at = texts.map((t) => all.indexOf(t));
    expect(at).not.toContain(-1);
    expect(at).toEqual([...at].sort((x, y) => x - y));
  };

  test('is there after a reload without being played: what could happen, and only then who it is', async () => {
    await open(DONE);
    expect(field()).toBeNull();
    order(one(1), ['Title 1', 'Why 1', 'Together 1', TEXT.youGet, 'You get 1', 'What Person 1 would have',
      'They get 1', TEXT.weak, 'Weak 1', 'About 1', 'Intention 1', TEXT.introduce]);
    const first = within(one(1));
    expect(first.getByText('Intention 1').parentElement.tagName).toBe('BLOCKQUOTE');
    expect(first.getByRole('link', { name: '@person_1 on Loore' })).toHaveAttribute('href', '/@person_1');
    expect(first.getByRole('link', { name: TEXT.think })).toHaveAttribute('href', '/textmode?introduction=1');
    expect(first.getByText("Person 1 doesn't know about this, and won't unless you ask to be introduced.")).toBeInTheDocument();
    // The same to everybody, whether or not that person has one now.
    expect(first.getByText('Everybody gets one request at a time, so yours may wait until Person 1 has answered another.')).toBeInTheDocument();
  });

  test('with somebody who is not on Loore: said, the guess is called one, and the person writes themselves', async () => {
    await open({ ...DONE, introductions: [archived(1)] });
    const first = within(one(1));
    order(one(1), ['Weak 1', TEXT.notOnLoore, '@person_1 on X', TEXT.guess, 'Guess 1', 'Post 1', TEXT.write]);
    expect(first.getByText('Post 1').parentElement.tagName).toBe('BLOCKQUOTE');
    expect(first.getByRole('link', { name: 'November 5, 2026' })).toHaveAttribute('href', 'https://x.com/person_1/status/1');
    expect(first.getByRole('link', { name: '@person_1 on X' })).toHaveAttribute('href', 'https://x.com/person_1');
    expect(first.getByRole('link', { name: TEXT.think })).toBeInTheDocument();
    noButton(TEXT.introduce);
    expect(first.queryByRole('button', { name: 'What Person 1 will read' })).toBeNull();
  });

  test('a long post is cut after a word, its blank lines are paragraphs, the date leads to all of it', async () => {
    const text = `First.\n\n\n\n${'word '.repeat(200)}`;
    const url = 'https://x.com/person_1/status/2';
    await open({ ...DONE, introductions: [archived(1, { posts: [{ text, date: '2026-11-06', url }] })] });
    const [first, second, ...more] = one(1).querySelectorAll('blockquote p');
    expect(more).toHaveLength(0);
    expect(first.textContent).toBe('First.');
    expect(second.textContent).toMatch(/^(word )+…$/);
    expect(first.textContent.length + second.textContent.length).toBeLessThanOrEqual(282);
    expect(screen.getByRole('link', { name: 'November 6, 2026' })).toHaveAttribute('href', url);
  });

  test('older ones stay under the day they were found', async () => {
    await open({
      ...DONE, introductions: [...DONE.introductions,
        introduction(3, { search_id: 5, position: 1, created_at: '2026-12-10T12:00:00Z' })],
    });
    expect(screen.getAllByRole('heading', { name: /introductions$|^December/ }).map((h) => h.textContent))
      .toEqual(['Two introductions', 'December 10, 2026']);
  });

  test('"Not for me" is one press, undone in its place; what was off can be said after it', async () => {
    await open(DONE);
    api.patch.mockResolvedValue({ data: {} });
    await act(async () => { fireEvent.click(within(one(1)).getByRole('button', { name: TEXT.notForMe })); });
    expect(api.patch).toHaveBeenLastCalledWith('/introductions/1', { state: 'set_aside', reason: null, note: '' });
    expect(screen.queryByRole('article', { name: 'Title 1' })).toBeNull();
    expect(screen.getByText(TEXT.isSetAside)).toBeInTheDocument();
    expect(button(TEXT.undo)).toHaveFocus();
    await click(TEXT.whatsOff);
    expect(button(TEXT.keepReason)).toBeDisabled();
    fireEvent.click(screen.getByRole('radio', { name: 'Too general' }));
    type(screen.getByRole('textbox', { name: TEXT.anythingElse }), 'Could be anybody.');
    await click(TEXT.keepReason);
    expect(api.patch).toHaveBeenLastCalledWith('/introductions/1', { state: 'set_aside', reason: 'too_general', note: 'Could be anybody.' });
    expect(screen.getByText(TEXT.reasonKept)).toBeInTheDocument();
    await click(TEXT.undo);
    expect(api.patch.mock.calls[2][1].state).toBe('new');
    expect(one(1)).toBeInTheDocument();
  });

  test('one set aside earlier is folded at the end, and comes back from there', async () => {
    await open({ ...DONE, introductions: [introduction(1), introduction(2, { state: 'set_aside' })] });
    expect(screen.getByRole('heading', { level: 1, name: 'One introduction' })).toBeInTheDocument();
    expect(screen.queryByText('Title 2')).toBeNull();
    await click(TEXT.setAsideList(1));
    api.patch.mockResolvedValue({ data: {} });
    await click(TEXT.undo);
    expect(one(2)).toBeInTheDocument();
    noButton(TEXT.setAsideList(1));
  });

  test('somebody who asked to be left out: one quiet sentence, not counted', async () => {
    // All the server still has of them (state "left_out").
    const left = (id, searchId) => ({
      id, search_id: searchId, position: id, state: 'left_out', created_at: '2026-12-10T12:00:00Z',
    });
    await open({ ...DONE, introductions: [archived(1), left(2, 7), left(3, 5)] });
    expect(screen.getByRole('heading', { level: 1, name: 'One introduction' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 2, name: 'December 10, 2026' })).toBeInTheDocument();
    expect(screen.getAllByText('Somebody you wrote to asked to be left out. Loore deleted this introduction and what it kept about them.')).toHaveLength(2);
    expect(screen.getAllByRole('article')).toHaveLength(1);
  });

  test('a refusal leaves it where it is and says why', async () => {
    await open(DONE);
    api.patch.mockRejectedValue(refused(500, 'x'));
    await act(async () => { fireEvent.click(within(one(1)).getByRole('button', { name: TEXT.notForMe })); });
    expect(within(one(1)).getByRole('alert')).toHaveTextContent(OWN.stateFailed);
  });

  test('the answer on a page stands with it', async () => {
    await open({
      ...DONE,
      introductions: [
        archived(1, { state: 'written', answer: { kind: 'yes', note: 'Send it.', at: 'x' } }),
        archived(2, { state: 'written', answer: { kind: 'no', note: '', at: 'x' } }),
      ],
    });
    expect(within(one(1)).getByText(TEXT.answeredYes)).toBeInTheDocument();
    expect(within(one(1)).getByText('Send it.')).toBeInTheDocument();
    expect(within(one(2)).getByText(TEXT.answeredNo)).toBeInTheDocument();
  });
});

describe('"Introduce us"', () => {
  const openOne = (rest, more) => open({ ...DONE, introductions: [introduction(1, rest)], ...more });
  const waiting = introduction(1, { state: 'asked', asked: ASKED });

  test('is one press for somebody who said how they can be reached', async () => {
    await openOne();
    api.post.mockResolvedValue({ data: waiting });
    await click(TEXT.introduce);
    expect(api.post).toHaveBeenCalledWith('/introductions/1/ask');
    const said = screen.getByText(/You asked to be introduced on December 22, 2026/);
    expect(said).toHaveTextContent("Everybody gets one request at a time, so yours may wait until Person 1 has answered another. Then they have two weeks. If they say no, or don't answer, you read only that it did not come about.");
    expect(said).toHaveFocus();
    noButton(TEXT.introduce);
    noButton(TEXT.notForMe);
    api.delete.mockResolvedValue({ data: introduction(1, { taken_back: true }) });
    await click(TEXT.takeBack);
    expect(api.delete).toHaveBeenCalledWith('/introductions/1/ask');
    expect(button(TEXT.introduce)).toBeEnabled();
    // They may have read it, so it isn't said that they know nothing.
    expect(screen.getByText(TEXT.takenBack('Person 1'))).toBeInTheDocument();
    expect(screen.queryByText(TEXT.unaware('Person 1'))).toBeNull();
    api.patch.mockResolvedValue({ data: {} });
    await click(TEXT.notForMe);
    expect(screen.getByText(TEXT.isSetAsideArchive)).toBeInTheDocument();
  });

  test('from an old tab: the server says why not', async () => {
    const why = 'You said “Not for me” to this introduction.';
    await openOne();
    api.post.mockRejectedValue(refused(409, why, 'set_aside'));
    await click(TEXT.introduce);
    expect(screen.getByRole('alert')).toHaveTextContent(why);
  });

  test('asks first how the person can be reached, once', async () => {
    await openOne({}, { card: { ...CARD, contact: '', suggested_contact: '' } });
    await click(TEXT.introduce);
    expect(api.post).not.toHaveBeenCalled();
    expect(screen.getByText(TEXT.cardAsk)).toBeInTheDocument();
    await click(TEXT.introduce);
    expect(api.put).not.toHaveBeenCalled();
    expect(screen.getByRole('alert')).toHaveTextContent(OWN.contactNeeded);
    expect(screen.getByLabelText(TEXT.cardContact)).toHaveFocus();
    type(screen.getByLabelText(TEXT.cardContact), 'marek@example.org');
    api.put.mockResolvedValue({ data: { ...CARD, contact: 'marek@example.org' } });
    api.post.mockResolvedValue({ data: waiting });
    await click(TEXT.introduce);
    expect(api.put.mock.calls[0][1].contact).toBe('marek@example.org');
    expect(api.post).toHaveBeenCalledWith('/introductions/1/ask');
    expect(screen.getByText(/You asked to be introduced on/)).toBeInTheDocument();
  });

  test('a request that was not sent says why, and can be sent again', async () => {
    await openOne();
    api.post.mockRejectedValue(refused(500, 'x'));
    await click(TEXT.introduce);
    expect(screen.getByRole('alert')).toHaveTextContent(OWN.notAsked);
    expect(button(TEXT.introduce)).toBeEnabled();
  });

  test('before it: exactly what the other person will read', async () => {
    await openOne();
    expect(screen.queryByText('Their Why 1')).toBeNull();
    await click('What Person 1 will read');
    ['Their Title 1', 'Their Why 1', 'Their Together 1', 'Their You get 1', 'Their They get 1', 'Their Weak 1',
      CARD.about].forEach((text) => expect(within(one(1)).getByText(text)).toBeInTheDocument());
    expect(within(one(1)).getByText(TEXT.theyReadContact(CARD.contact))).toBeInTheDocument();
    expect(within(one(1)).getByText('Build the rain organ.')).toBeInTheDocument();
  });

  test('a yes: how to reach each other, at the top', async () => {
    await openOne({ state: 'met', asked: ASKED, contact: '@person_1 on X' });
    const said = within(one(1));
    expect(one(1).firstChild).toHaveTextContent('Person 1 said yes.');
    expect(said.getByRole('link', { name: '@person_1 on X' })).toHaveAttribute('href', 'https://x.com/person_1');
    expect(said.getByText(TEXT.haveYours(CARD.contact))).toBeInTheDocument();
    noButton(TEXT.takeBack);
  });

  test('a contact is a link only where it is certain where it leads', async () => {
    await openOne({ state: 'met', asked: ASKED, contact: 'javascript:alert(1)' });
    expect(screen.getByText('javascript:alert(1)').tagName).toBe('SPAN');
  });

  test('no, or no answer: it did not come about, and nothing about the other person', async () => {
    await open({ ...DONE, introductions: [over(1)] });
    expect(screen.getByText(TEXT.over)).toBeInTheDocument();
    expect(screen.getByText('You asked to be introduced to somebody on December 22, 2026.')).toBeInTheDocument();
    expect(screen.getByText('Build the rain organ.', { selector: '.intro-over blockquote *' })).toBeInTheDocument();
    expect(screen.queryByText(/Person 1/)).toBeNull();
    expect(screen.queryByRole('article')).toBeNull();
  });

  test('while it waits, an intention that is no longer public is not shown', async () => {
    await openOne({
      state: 'asked', asked: ASKED, title: null, person: null, intention: null, their_side: null,
    });
    expect(screen.getByText(TEXT.waitingUnknown)).toBeInTheDocument();
    expect(button(TEXT.takeBack)).toBeEnabled();
  });

  test.each([
    ['their own intention changed', { title: null, person: null, intention: null }],
    ['they switched it off', {}],
  ])('while it waits, %s: told that nobody reads it now', async (_, gone) => {
    await openOne({ state: 'asked', asked: { ...ASKED, ended_by_you: true }, their_side: null, ...gone });
    expect(screen.getByText(TEXT.endedByYou, { exact: false })).toBeInTheDocument();
    expect(screen.queryByText(/to answer\./)).toBeNull();
    expect(button(TEXT.takeBack)).toBeEnabled();
  });
});

describe('what somebody else asked', () => {
  test('stands first on the page, and leads to its own', async () => {
    await open({ requests: [request(5), request(6, { state: 'met', contact: 'ring twice', asked: ASKED })] });
    expect(within(screen.getByRole('region', { name: TEXT.requests })).getByRole('link', { name: 'Title 5' }))
      .toHaveAttribute('href', '/introductions/5');
    expect(screen.getByText(TEXT.answerBy(UNTIL))).toBeInTheDocument();
    expect(within(screen.getByRole('region', { name: TEXT.requestsMet })).getByText('ring twice')).toBeInTheDocument();
  });

  test('yes is one press; both read how to reach each other', async () => {
    await openAt(5, { theirs: request(5) });
    expect(screen.getByRole('heading', { level: 1, name: 'Title 5' })).toBeInTheDocument();
    expect(screen.getByText(TEXT.requestLead)).toBeInTheDocument();
    expect(screen.getByText('Intention 5')).toBeInTheDocument();
    expect(screen.getByText(TEXT.ifNo(UNTIL))).toBeInTheDocument();
    api.post.mockResolvedValue({ data: { theirs: request(5, { state: 'met', contact: 'ring twice', asked: ASKED }) } });
    await click(TEXT.yes);
    expect(api.post).toHaveBeenCalledWith('/introductions/5/answer', { kind: 'yes' });
    expect(screen.getByText(TEXT.bothYes)).toHaveFocus();
    expect(screen.getByText('ring twice')).toBeInTheDocument();
    noButton(TEXT.yes);
    noButton(TEXT.no);
  });

  test('yes without a contact asks for it first', async () => {
    await openAt(5, { theirs: request(5), card: { ...CARD, contact: '' } });
    await click(TEXT.yes);
    expect(api.post).not.toHaveBeenCalled();
    api.put.mockResolvedValue({ data: CARD });
    api.post.mockResolvedValue({ data: { theirs: request(5, { state: 'met', contact: 'ring twice', asked: ASKED }) } });
    await click(TEXT.yes);
    expect(api.put.mock.calls[0][1].contact).toBe(CARD.suggested_contact);
    expect(screen.getByText('ring twice')).toBeInTheDocument();
  });

  test('no is one press, and can become a yes', async () => {
    await openAt(5, { theirs: request(5) });
    api.post.mockResolvedValue({ data: { theirs: request(5, { state: 'no' }) } });
    await click(TEXT.no);
    expect(api.post).toHaveBeenCalledWith('/introductions/5/answer', { kind: 'no' });
    expect(screen.getByText(/You said no. Person 5 isn't told./)).toHaveFocus();
    noButton(TEXT.no);
    expect(button(TEXT.yes)).toBeEnabled();
  });

  test('an address that is not theirs, or no longer there', async () => {
    api.get.mockRejectedValue(refused(404, 'x'));
    await open(null, '/introductions/5');
    expect(screen.getByText(OWN.gone)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: TEXT.all })).toHaveAttribute('href', '/introductions');
  });

  test('the person who asked finds their own at the same address', async () => {
    await openAt(5, { yours: introduction(5, { state: 'met', asked: ASKED, contact: 'ring twice' }) });
    expect(screen.getByRole('heading', { level: 1, name: 'Title 5' })).toBeInTheDocument();
    expect(screen.getByText('Person 5 said yes.')).toBeInTheDocument();
  });
});

// Both have Circles: Loore opens a thread for the two (docs/INTRODUCTIONS.md).
describe('meeting in a thread', () => {
  const NO_CONTACT = { ...CARD, contact: '', suggested_contact: '', contact_used: false };
  const inThread = (id, rest) => introduction(id, { in_thread: true, ...rest });
  const asked = { ...ASKED, contact: '' };

  test('where they would meet is said before "Introduce us", which is one press', async () => {
    await open({ ...DONE, introductions: [inThread(1)], card: NO_CONTACT });
    expect(one(1)).toHaveTextContent(TEXT.threadIfYes('Person 1'));
    api.post.mockResolvedValue({ data: inThread(1, { state: 'asked', asked }) });
    await click(TEXT.introduce);
    expect(api.post).toHaveBeenCalledWith('/introductions/1/ask');
    const said = screen.getByText(TEXT.asked(ASKED.at), { exact: false });
    expect(said).toHaveFocus();
    expect(said).toHaveTextContent('If they say yes, a thread opens for the two of you, which no other user can read. If they say no,');
    await click(TEXT.theyRead('Person 1'));
    expect(screen.getByText('Their Why 1')).toBeInTheDocument();
    expect(screen.queryByText(/how to reach you/)).toBeNull();
  });

  test('the first time: what the other person reads, without a word about a contact', async () => {
    await open({ ...DONE, introductions: [inThread(1)], card: { ...NO_CONTACT, name: '', about: '', saved: false } });
    await click(TEXT.introduce);
    expect(api.post).not.toHaveBeenCalled();
    const form = screen.getByRole('form', { name: TEXT.card });
    expect(within(form).getAllByRole('textbox')).toHaveLength(2);
    expect(within(form).getByText(TEXT.cardTextThread)).toBeInTheDocument();
    api.put.mockResolvedValue({ data: { ...NO_CONTACT, name: 'Ines' } });
    api.post.mockResolvedValue({ data: inThread(1, { state: 'asked', asked }) });
    type(within(form).getByLabelText(TEXT.cardName), 'Ines');
    await act(async () => { fireEvent.click(within(form).getByRole('button', { name: TEXT.introduce })); });
    expect(api.put).toHaveBeenCalledWith('/introductions/card', { name: 'Ines', about: '', contact: '' });
    expect(api.post).toHaveBeenCalledWith('/introductions/1/ask');
  });

  test('a card with only a name: the other person reads that there is no more', async () => {
    await open({ ...DONE, introductions: [inThread(1)], card: { ...NO_CONTACT, about: '' } });
    await click(TEXT.theyRead('Person 1'));
    expect(screen.getByText(`${CARD.name} hasn't written anything about themselves.`)).toBeInTheDocument();
  });

  test('what the other person will read follows what is typed', async () => {
    const own = introduction(1).their_side;
    await open({ ...DONE,
      introductions: [inThread(1, { their_side: { ...own, why: '{name} wants a choir.' } })],
      card: { ...NO_CONTACT, name: '', about: '', saved: false } });
    await click(TEXT.introduce);
    await click(TEXT.theyRead('Person 1'));
    type(screen.getByLabelText(TEXT.cardName), 'Ines');
    type(screen.getByLabelText(TEXT.cardAbout), 'Sings alto.');
    expect(screen.getByText('Ines wants a choir.')).toBeInTheDocument();
    expect(screen.getByText('Sings alto.')).toBeInTheDocument();
    expect(within(one(1)).queryByRole('button', { name: TEXT.cardChange })).toBeNull();
    expect(api.put).not.toHaveBeenCalled();
    await click(TEXT.cancel);
    expect(screen.queryByText('Ines wants a choir.')).toBeNull();
  });

  test('a yes: the thread, at the top', async () => {
    await open({ ...DONE, introductions: [inThread(1, { state: 'met', asked, thread: { id: 77 } })], card: NO_CONTACT });
    const met = screen.getAllByRole('status').find((el) => el.textContent.includes(TEXT.saidYes('Person 1')));
    expect(within(met).getByText(TEXT.thread)).toBeInTheDocument();
    expect(within(met).getByRole('link', { name: TEXT.openThread })).toHaveAttribute('href', '/node/77');
    expect(screen.queryByText(TEXT.reach('Person 1'))).toBeNull();
  });

  test('the other person: where, what the one who asked read, and one press', async () => {
    await openAt(5, {
      theirs: request(5, { in_thread: true, their_side: { ...introduction(5).their_side } }), card: NO_CONTACT,
    });
    expect(screen.getByText(TEXT.ifYesThread('Person 5'))).toBeInTheDocument();
    expect(screen.getByText(TEXT.ifNo(UNTIL))).toBeInTheDocument();
    await click(TEXT.theyHaveRead('Person 5'));
    expect(screen.getByText('Their Why 5')).toBeInTheDocument();
    api.post.mockResolvedValue({
      data: { theirs: request(5, { state: 'met', in_thread: true, asked, thread: { id: 77 } }) },
    });
    await click(TEXT.yes);
    expect(api.post).toHaveBeenCalledWith('/introductions/5/answer', { kind: 'yes' });
    expect(screen.getByText(TEXT.bothYes)).toHaveFocus();
    expect(screen.getByRole('link', { name: TEXT.openThread })).toHaveAttribute('href', '/node/77');
    expect(screen.queryByRole('button', { name: TEXT.theyHaveRead('Person 5') })).toBeNull();
  });

  test('a yes the server refuses says why, and can be given again', async () => {
    await openAt(5, { theirs: request(5, { in_thread: true }), card: NO_CONTACT });
    api.post.mockRejectedValue(refused(409, 'Loore can\'t open a thread for the two of you right now.', 'no_thread'));
    await click(TEXT.yes);
    expect(screen.getByRole('alert')).toHaveTextContent('right now');
    expect(button(TEXT.yes)).toBeEnabled();
  });

  test('left: said, without a way back', async () => {
    await open({
      ...DONE, card: NO_CONTACT,
      introductions: [inThread(1, { state: 'met', asked, thread: { id: null } })],
      requests: [request(5, { state: 'met', in_thread: true, asked, thread: { id: 78 } })],
    });
    expect(screen.getByText(TEXT.threadGone)).toBeInTheDocument();
    const links = screen.getAllByRole('link', { name: TEXT.openThread });
    expect(links.map((l) => l.getAttribute('href'))).toEqual(['/node/78']);
  });

  test('a contact given earlier: said that it goes to nobody new, and it can be deleted', async () => {
    await open({ card: { ...CARD, contact_used: false } });
    const part = screen.getByRole('region', { name: TEXT.card });
    expect(within(part).getByText(TEXT.contactWas(CARD.contact))).toBeInTheDocument();
    await click(TEXT.cardChange);
    type(within(part).getByLabelText(TEXT.cardContactEarlier), '');
    // No request depends on it: nothing to warn of.
    expect(within(part).queryByText(TEXT.cardContactEmptied)).toBeNull();
    api.put.mockResolvedValue({ data: NO_CONTACT });
    await act(async () => { fireEvent.click(within(part).getByRole('button', { name: TEXT.cardSave })); });
    expect(api.put.mock.calls[0][1].contact).toBe('');
    expect(within(part).queryByText(/contact|reach you/)).toBeNull();
  });
});

describe('writing to them', () => {
  const DRAFT = { state: 'ready', message: 'Dear 1', for_them: 'You would listen.', error: null };
  const PAGE = { url: 'https://loore.test/introduction/abc', made_at: '2026-12-20T10:00:00Z', name: 'marek_o' };
  const openOne = (rest) => open({ ...DONE, introductions: [archived(1, rest)] });
  const message = () => screen.getByRole('textbox', { name: TEXT.message });
  const forThem = () => screen.getByRole('textbox', { name: TEXT.forThem });

  test('an empty message with a hint; a draft fills both texts', async () => {
    await openOne();
    await click(TEXT.write);
    expect(message()).toHaveAttribute('placeholder', TEXT.messagePlaceholder);
    expect(button(TEXT.makePage)).toBeDisabled();
    api.post.mockResolvedValue({ data: {} });
    await click(TEXT.draft);
    expect(api.post).toHaveBeenCalledWith('/introductions/1/message/draft');
    expect(screen.getByText(TEXT.draftingMessage)).toBeInTheDocument();
    answers({ ...DONE, introductions: [archived(1, { message: DRAFT })] });
    await pass(POLL_MS);
    expect(message()).toHaveValue('Dear 1');
    expect(forThem()).toHaveValue('You would listen.');
    // A draft never replaces words.
    noButton(TEXT.draft);
  });

  test('a draft that failed is told, with the reason when there is one', async () => {
    const { unmount } = await openOne({ message: { state: 'failed', message: '', for_them: '', error: 'The month is used up.' } });
    expect(screen.getByRole('alert')).toHaveTextContent('The month is used up.');
    expect(button(TEXT.draft)).toBeEnabled();
    unmount();
    await openOne({ message: { state: 'failed', message: '', for_them: '', error: null } });
    expect(screen.getByRole('alert')).toHaveTextContent(TEXT.messageFailed);
  });

  test('a draft would replace both texts: offered only while both are empty', async () => {
    await openOne();
    await click(TEXT.write);
    expect(button(TEXT.draft)).toBeEnabled();
    type(forThem(), 'My own words.');
    noButton(TEXT.draft);
    type(forThem(), '');
    expect(button(TEXT.draft)).toBeEnabled();
  });

  test('a draft waits for the save before it, and stays off when that fails', async () => {
    await openOne();
    await click(TEXT.write);
    const [request, saved] = later();
    api.put.mockReturnValueOnce(request).mockResolvedValue({ data: {} });
    api.post.mockResolvedValue({ data: {} });
    // Something typed and taken away again: that is a save, too.
    type(message(), 'x');
    type(message(), '');
    await click(TEXT.draft);
    expect(api.put).toHaveBeenCalledTimes(1);
    expect(api.post).not.toHaveBeenCalled();
    expect(message()).toBeDisabled();
    await act(async () => { saved.no(new Error('offline')); });
    expect(api.post).not.toHaveBeenCalled();
    expect(screen.getByRole('alert')).toHaveTextContent(OWN.saveFailed);
    expect(message()).toBeEnabled();
    await click(TEXT.draft);
    expect(api.post).toHaveBeenCalledWith('/introductions/1/message/draft');
  });

  test('what is typed saves by itself and is there after a reload', async () => {
    const { unmount } = await openOne({ message: DRAFT });
    api.put.mockResolvedValue({ data: {} });
    type(message(), 'Dear 1, hello');
    await pass(AUTOSAVE_MS);
    expect(api.put).toHaveBeenCalledWith('/introductions/1/message', { message: 'Dear 1, hello', for_them: 'You would listen.' });
    unmount();
    await openOne({ message: { ...DRAFT, message: 'Dear 1, hello' } });
    expect(message()).toHaveValue('Dear 1, hello');
  });

  test('a message that is not saved is there after another page of the app', async () => {
    const { unmount } = await openOne({ message: DRAFT });
    api.put.mockRejectedValue(new Error('offline'));
    type(message(), 'Dear 1, hello');
    await pass(AUTOSAVE_MS);
    unmount();
    await act(async () => {});
    await openOne({ message: DRAFT });
    expect(message()).toHaveValue('Dear 1, hello');
    expect(forThem()).toHaveValue('You would listen.');
    api.put.mockResolvedValue({ data: {} });
    await click(TEXT.tryAgain);
    expect(screen.queryByRole('alert')).toBeNull();
    expect(api.put).toHaveBeenLastCalledWith('/introductions/1/message', { message: 'Dear 1, hello', for_them: 'You would listen.' });
  });

  test('closed and opened again while the save is on its way: the newest text', async () => {
    await openOne({ message: DRAFT });
    api.put.mockReturnValue(new Promise(() => {}));
    api.patch.mockResolvedValue({ data: {} });
    type(message(), 'Dear 1, hello');
    fireEvent.blur(message());
    await click(TEXT.haveWritten);
    expect(screen.queryByRole('textbox', { name: TEXT.message })).toBeNull();
    await click(TEXT.message);
    expect(message()).toHaveValue('Dear 1, hello');
  });

  test('changed in another tab: taken over on coming back, not over what is typed here', async () => {
    const there = (m, f, page = null) => answers({
      ...DONE, introductions: [archived(1, { message: { ...DRAFT, message: m, for_them: f }, page })],
    });
    await openOne({ message: DRAFT });
    there('From the phone.', 'You would count.', { ...PAGE, name: 'Marek' });
    await comeBack();
    expect(message()).toHaveValue('From the phone.');
    expect(forThem()).toHaveValue('You would count.');
    expect(screen.getByRole('textbox', { name: TEXT.yourName })).toHaveValue('Marek');

    // The field the person is in keeps its text until they leave it.
    act(() => message().focus());
    there('Once more.', 'You would wait.');
    await comeBack();
    expect(message()).toHaveValue('From the phone.');
    expect(forThem()).toHaveValue('You would wait.');
    await act(async () => { message().blur(); });
    expect(message()).toHaveValue('Once more.');

    type(message(), 'Mine.');
    there('Theirs.', 'You would wait.');
    await comeBack();
    expect(message()).toHaveValue('Mine.');
  });

  test('"Copy" says "Copied", and that it failed', async () => {
    const writeText = jest.fn().mockResolvedValue();
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });
    await openOne({ message: DRAFT });
    await click(TEXT.copy);
    expect(writeText).toHaveBeenCalledWith('Dear 1');
    expect(button(TEXT.copied)).toBeInTheDocument();
    await pass(2000);
    writeText.mockRejectedValue(new Error('denied'));
    await click(TEXT.copy);
    expect(screen.getByRole('alert')).toHaveTextContent(OWN.copyFailed);
  });

  test('a page is made with both texts, updated and taken down', async () => {
    await openOne({ message: DRAFT });
    api.post.mockResolvedValue({ data: archived(1, { message: DRAFT, page: PAGE }) });
    await click(TEXT.makePage);
    expect(api.post).toHaveBeenCalledWith('/introductions/1/page', { message: 'Dear 1', for_them: 'You would listen.', name: 'marek_o' });
    expect(screen.getByRole('link', { name: 'loore.test/introduction/abc' })).toHaveAttribute('href', PAGE.url);
    expect(screen.getByText(TEXT.notTold)).toBeInTheDocument();
    expect(button(TEXT.copyLink)).toBeInTheDocument();
    await click(TEXT.updatePage);
    expect(button(OWN.updated)).toBeInTheDocument();
    // The link may be sent already: taking it down asks first.
    api.delete.mockRejectedValueOnce(refused(500, 'x')).mockResolvedValue({ data: {} });
    await click(TEXT.takeDown);
    expect(screen.getByText(TEXT.takeDownQuestion)).toBeInTheDocument();
    await click(TEXT.cancel);
    expect(api.delete).not.toHaveBeenCalled();
    await click(TEXT.takeDown);
    await click(TEXT.takeDown);
    expect(screen.getByRole('alert')).toHaveTextContent('The page may still be up. Try again.');
    await click(TEXT.takeDown);
    expect(api.delete).toHaveBeenCalledWith('/introductions/1/page');
    expect(button(TEXT.makePage)).toHaveFocus();
  });

  test('a page that is up: whether it shows what stands here', async () => {
    const { unmount } = await openOne({ message: DRAFT });
    expect(screen.queryByText(TEXT.pageChanges)).toBeNull();
    api.put.mockResolvedValue({ data: {} });
    api.post.mockResolvedValue({ data: archived(1, { message: DRAFT, page: PAGE }) });
    await click(TEXT.makePage);
    expect(screen.getByText(TEXT.pageChanges)).toBeInTheDocument();
    const name = screen.getByRole('textbox', { name: TEXT.yourName });
    for (const [el, was] of [[message(), 'Dear 1'], [forThem(), 'You would listen.'], [name, 'marek_o']]) {
      type(el, 'Changed.');
      await pass(AUTOSAVE_MS);
      expect(screen.getByText(TEXT.pageBehind)).toBeInTheDocument();
      type(el, was);
      await pass(AUTOSAVE_MS);
      expect(screen.getByText(TEXT.pageChanges)).toBeInTheDocument();
    }
    unmount();
    // After a reload Loore can't tell, but for the name.
    await openOne({ message: { ...DRAFT, message: 'Changed.' }, page: PAGE });
    expect(screen.getByText(TEXT.pageChanges)).toBeInTheDocument();
    type(screen.getByRole('textbox', { name: TEXT.yourName }), 'Marek');
    expect(screen.getByText(TEXT.pageBehind)).toBeInTheDocument();
  });

  test('text typed while the page is being made is saved after it, also when it fails', async () => {
    await openOne({ message: DRAFT });
    api.put.mockResolvedValue({ data: {} });
    for (const [end, text] of [['no', 'Newer.'], ['ok', 'Newest.']]) {
      const [request, made] = later();
      api.post.mockReturnValue(request);
      await click(TEXT.makePage);
      type(message(), text);
      await pass(AUTOSAVE_MS);
      expect(api.put).not.toHaveBeenCalled();
      await act(async () => { made[end](refused(500, 'x')); });
      await act(async () => {});
      expect(message()).toHaveValue(text);
      expect(api.put.mock.calls).toEqual([['/introductions/1/message', { message: text, for_them: 'You would listen.' }]]);
      api.put.mockClear();
    }
  });

  test('the name they will see: the page\'s, else the sender\'s; changed, it is in the preview and the page', async () => {
    const name = () => screen.getByRole('textbox', { name: TEXT.yourName });
    const { unmount } = await openOne({ message: DRAFT });
    expect(name()).toHaveValue('marek_o');
    expect(name()).toHaveAccessibleDescription('The page also shows your X account, @marek_records.');
    type(name(), ' Marek ');
    expect(name()).toHaveAccessibleDescription('The page also shows your name on Loore, marek_o, and your X account, @marek_records.');
    await click(TEXT.preview);
    expect(screen.getByRole('dialog', { name: 'Marek wrote to you' })).toBeInTheDocument();
    expect(within(screen.getByRole('dialog')).getByText('@marek_o on Loore')).toBeInTheDocument();
    await click(OWN.close);
    api.post.mockResolvedValue({ data: archived(1, { message: DRAFT, page: { ...PAGE, name: 'Marek' } }) });
    await click(TEXT.makePage);
    expect(api.post.mock.calls[0][1].name).toBe('Marek');
    // A page needs a name.
    type(name(), ' ');
    expect(button(TEXT.updatePage)).toBeDisabled();
    expect(button(TEXT.preview)).toBeDisabled();
    unmount();
    await openOne({ message: DRAFT, page: { ...PAGE, name: 'Marek' } });
    expect(name()).toHaveValue('Marek');
  });

  test('a page the server refuses says why and keeps the words', async () => {
    await openOne({ message: DRAFT });
    api.post.mockRejectedValue(refused(409, 'Their posts are gone.'));
    await click(TEXT.makePage);
    expect(screen.getByRole('alert')).toHaveTextContent('Their posts are gone.');
    expect(message()).toHaveValue('Dear 1');
  });

  test('"See it as they will" shows their page, without anything to answer', async () => {
    await openOne({ message: DRAFT });
    await click(TEXT.preview);
    const preview = within(screen.getByRole('dialog', { name: 'marek_o wrote to you' }));
    expect(preview.getByText('Dear 1')).toBeInTheDocument();
    expect(preview.getByText('Post 1')).toBeInTheDocument();
    expect(preview.getByText(TEXT.ownPage)).toBeInTheDocument();
    expect(preview.getAllByRole('button').map((b) => b.textContent)).toEqual([OWN.close]);
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(button(TEXT.preview)).toHaveFocus();
  });

  test('"I\'ve written to them", and back', async () => {
    await openOne({ message: DRAFT });
    api.patch.mockResolvedValue({ data: {} });
    await click(TEXT.haveWritten);
    expect(api.patch).toHaveBeenLastCalledWith('/introductions/1', { state: 'written', reason: null, note: '' });
    expect(screen.getByText(TEXT.youWrote)).toBeInTheDocument();
    await click(TEXT.notYet);
    expect(api.patch.mock.calls[1][1].state).toBe('new');
    expect(screen.queryByText(TEXT.youWrote)).toBeNull();
  });
});
