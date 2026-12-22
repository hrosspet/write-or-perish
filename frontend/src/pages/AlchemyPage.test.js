// Alchemical Mode's page (A.230, docs/ALCHEMICAL-MODE.md): before the
// start, the walk with its pairs and locks, leaving, and the person's own
// material. The book here is an invented garden manual.
let mockUserCtx;
jest.mock('../contexts/UserContext', () => ({ useUser: () => mockUserCtx }));
const mockNavigate = jest.fn();
jest.mock('react-router-dom', () => ({
  ...jest.requireActual('react-router-dom'),
  useNavigate: () => mockNavigate,
}));
jest.mock('../components/MarkdownBody', () => ({ children }) => <div>{children}</div>);
jest.mock('../hooks/useNodePrefetch', () => ({
  __esModule: true,
  default: () => ({ pending: null, openNode: (id, go) => go(), cancel: () => {} }),
}));
const mockAddToast = jest.fn();
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: mockAddToast, removeToast: jest.fn() }),
}));
let mockPolled = null;
const mockPoll = jest.fn();
jest.mock('../hooks/useAsyncTaskPolling', () => ({
  useAsyncTaskPolling: (endpoint, options) => {
    mockPoll(endpoint, options);
    return { data: options.enabled ? mockPolled : null, status: 'idle', error: null };
  },
}));
const mockApi = { get: jest.fn(), post: jest.fn(), patch: jest.fn(), delete: jest.fn() };
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...a) => mockApi.get(...a), post: (...a) => mockApi.post(...a),
    patch: (...a) => mockApi.patch(...a), delete: (...a) => mockApi.delete(...a),
  },
}));

import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import AlchemyPage from './AlchemyPage';
import garden from '../alchemy/__fixtures__/alchemy.json';

const copy = (value) => JSON.parse(JSON.stringify(value));
let served;
// What GET /alchemy answers: the garden walk, changed by *change*.
const serve = (change = () => {}) => {
  const g = copy(garden);
  served = { sources: g.sources, path: g.path, paths: [] };
  change(served, g);
};

const open = async () => {
  const view = render(<MemoryRouter><AlchemyPage /></MemoryRouter>);
  await waitFor(() => expect(screen.queryByText('Loading…')).toBeNull());
  return view;
};
const press = async (name, scope = screen) => {
  await act(async () => { fireEvent.click(scope.getByRole('button', { name })); });
};
const STOPPED = { id: 5, source_id: 1, state: 'ended', started_at: '2026-11-20T09:00:00Z' };
const pairOf = (words) => screen.getByText(new RegExp(words)).closest('li');

beforeEach(() => {
  mockUserCtx = {
    user: { username: 'ana', default_ai_usage: 'chat', alchemy_available: true },
    markHasOwnEntries: jest.fn(),
  };
  mockNavigate.mockReset();
  mockAddToast.mockReset();
  mockPoll.mockReset();
  mockPolled = null;
  Object.values(mockApi).forEach((m) => m.mockReset());
  mockApi.get.mockImplementation((url) => (url === '/alchemy'
    ? Promise.resolve({ data: copy(served) })
    : Promise.reject(new Error(`unexpected GET ${url}`))));
  mockApi.post.mockResolvedValue({ data: {} });
  mockApi.patch.mockResolvedValue({ data: {} });
  mockApi.delete.mockResolvedValue({ data: {} });
  window.scrollTo = jest.fn();
  serve();
});

describe('before the start', () => {
  const before = (change = () => {}) => serve((s, g) => { s.path = null; change(s, g); });
  const question = () => screen.getByRole('textbox', { name: 'Is there anything Loore should know before you begin?' });

  test('the book, what will happen, the warnings, one question and one button', async () => {
    before();
    await open();
    expect(screen.getByRole('heading', { level: 1, name: 'Keeping a Small Garden' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /The author's site/ })).toHaveAttribute('href', 'https://example.org/small-garden');
    expect(screen.getByText(/one passage at a\s+time/)).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'What the author warns of' })).toHaveTextContent('Digging for hours');
    expect(screen.getByRole('link', { name: /The warnings in the author's own words/ }))
      .toHaveAttribute('href', 'https://example.org/small-garden#before-you-dig');
    expect(question()).toHaveValue('');
    // Nothing is ticked or confirmed.
    expect(screen.queryByRole('checkbox')).toBeNull();
    expect(screen.queryByRole('radio')).toBeNull();
    expect(screen.getByRole('button', { name: 'Begin' })).toBeEnabled();
  });

  test('a book without warnings has no such part', async () => {
    before((s) => { s.sources[0].warnings = ''; });
    await open();
    expect(screen.queryByText('What the author warns of')).toBeNull();
    expect(screen.queryByRole('link', { name: /The warnings/ })).toBeNull();
  });

  test.each([['', ''], [' My back is old. ', 'My back is old.']])('begun with %j', async (typed, sent) => {
    before();
    await open();
    fireEvent.change(question(), { target: { value: typed } });
    mockApi.post.mockImplementation(() => {
      serve((s) => { s.path.about_me = sent; });
      return Promise.resolve({ data: { path: copy(served.path) } });
    });
    await press('Begin');
    expect(mockApi.post).toHaveBeenCalledWith('/alchemy/paths', { source_id: 1, about_me: sent });
    expect(await screen.findByRole('button', { name: 'Answer by voice' })).toBeInTheDocument();
  });

  test('a lost connection keeps what was written', async () => {
    before();
    await open();
    fireEvent.change(question(), { target: { value: 'My back is old.' } });
    mockApi.post.mockRejectedValue(new Error('Network Error'));
    await press('Begin');
    expect(screen.getByRole('alert')).toHaveTextContent('The walk did not begin.');
    expect(question()).toHaveValue('My back is old.');
  });

  test('with several books, which one comes first', async () => {
    before((s, g) => { s.sources.push(g.secondBook); });
    await open();
    expect(screen.getByRole('heading', { name: 'Which book would you like to walk through?' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Begin' })).toBeNull();
    await press(/Letters on Pruning/);
    expect(screen.getByRole('heading', { level: 1, name: 'Letters on Pruning' })).toBeInTheDocument();
    await press('Cancel');
    expect(screen.getByRole('button', { name: /Keeping a Small Garden/ })).toBeInTheDocument();
  });

  test('no book yet: something of their own can be brought', async () => {
    before((s) => { s.sources = []; });
    await open();
    expect(screen.getByRole('heading', { name: 'There is no book here yet' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Choose a file' })).toBeInTheDocument();
  });

  test('AI usage off for the account: nothing begins', async () => {
    mockUserCtx.user.default_ai_usage = 'none';
    before();
    await open();
    expect(screen.getByRole('button', { name: 'Begin' })).toBeDisabled();
  });
});

describe('the walk', () => {
  test('what they try comes with its time, its reason to stop and where it is from', async () => {
    await open();
    const trying = screen.getByText(garden.path.trying[0].text).closest('section');
    expect(trying).toHaveTextContent('Take 2 to 5 minutes.');
    expect(trying).toHaveTextContent('When to stop: your back begins to hurt');
    expect(within(trying).getByRole('link', { name: /On water/ })).toHaveAttribute('href', 'https://example.org/small-garden#water');
    expect(screen.getByRole('heading', { name: 'What happened with it?' })).toBeInTheDocument();
  });

  test('nothing being tried: nothing is said about it, and the question is how they are', async () => {
    serve((s) => { s.path.trying = []; });
    await open();
    expect(screen.queryByText('What you are trying')).toBeNull();
    expect(screen.getByRole('heading', { name: 'How are you today?' })).toBeInTheDocument();
  });

  test('several tries: the newest first; one set aside goes with its passage', async () => {
    serve((s, g) => { s.path.trying.push(g.olderTry); });
    await open();
    const trying = screen.getByRole('region', { name: 'What you are trying' });
    expect(trying.textContent.indexOf('Water one bed')).toBeLessThan(trying.textContent.indexOf('Leave the tools'));
    expect(screen.getByRole('heading', { name: 'What happened with what you tried?' })).toBeInTheDocument();
    await act(async () => {
      fireEvent.click(within(trying).getAllByRole('button', { name: 'Set it aside' })[0]);
    });
    expect(mockApi.patch).toHaveBeenCalledWith('/alchemy/steps/31', { state: 'set_aside' });
    expect(trying).not.toHaveTextContent('Water one bed');
    expect(trying).toHaveTextContent('Leave the tools');
    expect(document.querySelector('.alchemy-pairs')).not.toHaveTextContent('Water slowly');
  });

  test.each([['missing', null, null], ['empty', [], '']])('no time and no reason to stop (%s): neither is said', async (_, minutes, stopWhen) => {
    serve((s) => { Object.assign(s.path.trying[0], { minutes, stop_when: stopWhen }); });
    await open();
    const trying = screen.getByRole('region', { name: 'What you are trying' });
    expect(trying).toHaveTextContent('Water one bed');
    expect(trying).not.toHaveTextContent(/Take |When to stop/);
  });

  test('a try set aside leaves their own words where they are', async () => {
    serve((s) => { s.path.pairs[0].my_words = 'First I look.'; });
    await open();
    await press('Set it aside');
    expect(mockApi.patch).toHaveBeenCalledWith('/alchemy/steps/31', { state: 'met' });
    expect(screen.queryByText('What you are trying')).toBeNull();
    expect(screen.getByText('First I look.').closest('li')).toHaveAttribute('data-own', 'true');
  });

  test.each([
    ['What Loore will remember for next time', 'note'],
    ['What Loore should know', 'about_me'],
  ])('"%s" is shown whole, changed in place, and may be emptied', async (title, field) => {
    await open();
    const part = screen.getByRole('region', { name: title });
    expect(part).toHaveTextContent(garden.path[field]);
    await press('Change', within(part));
    const box = within(part).getByRole('textbox', { name: title });
    expect(box).toHaveFocus();
    expect(box).toHaveValue(garden.path[field]);
    expect(within(part).getByRole('button', { name: 'Save' })).toBeDisabled();
    fireEvent.change(box, { target: { value: '' } });
    mockApi.patch.mockRejectedValueOnce(new Error('Network Error'));
    await press('Save', within(part));
    expect(within(part).getByRole('alert')).toHaveTextContent('This was not saved.');
    await press('Save', within(part));
    expect(mockApi.patch).toHaveBeenLastCalledWith('/alchemy/paths/5', { [field]: '' });
    expect(within(part).queryByRole('textbox')).toBeNull();
    expect(within(part).getByRole('button', { name: 'Write something' })).toHaveFocus();
  });

  test('before the first meeting there is no note to remember', async () => {
    serve((s) => { s.path.note = ''; s.path.meetings = []; });
    await open();
    expect(screen.queryByText('What Loore will remember for next time')).toBeNull();
  });

  test('a meeting by voice opens the Voice page for this walk', async () => {
    await open();
    await press('Answer by voice');
    expect(mockNavigate).toHaveBeenCalledWith('/voice?alchemy=5');
  });

  test('a meeting in text starts the thread and opens it with the reply on its way', async () => {
    await open();
    await press('Answer in text');
    const field = screen.getByRole('textbox', { name: 'What happened with it?' });
    expect(field).toHaveFocus();
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled();
    fireEvent.change(field, { target: { value: ' I flooded the path. ' } });
    mockApi.post.mockResolvedValue({ data: { thread_id: 900, node_id: 901, task_node_id: 902 } });
    await press('Send');
    expect(mockApi.post).toHaveBeenCalledWith('/alchemy/paths/5/meet', { content: 'I flooded the path.' });
    expect(mockNavigate).toHaveBeenCalledWith('/node/901?awaitLlm=902');
  });

  test('a meeting that did not start keeps what was written', async () => {
    await open();
    await press('Answer in text');
    const field = () => screen.getByRole('textbox', { name: 'What happened with it?' });
    fireEvent.change(field(), { target: { value: 'I flooded the path.' } });
    mockApi.post.mockRejectedValue(new Error('Network Error'));
    await press('Send');
    expect(screen.getByRole('alert')).toHaveTextContent('The session did not start.');
    expect(field()).toHaveValue('I flooded the path.');
    expect(mockNavigate).not.toHaveBeenCalled();
  });

  test('a book too large for the model: the server says what to do, and the words stay', async () => {
    await open();
    await press('Answer in text');
    const field = () => screen.getByRole('textbox', { name: 'What happened with it?' });
    fireEvent.change(field(), { target: { value: 'I flooded the path.' } });
    mockApi.post.mockRejectedValue(Object.assign(new Error('refused'), { response: {
      status: 409, data: { error: 'too_large', text: 'The map of this book does not fit. Choose another model.' },
    } }));
    await press('Send');
    expect(screen.getByRole('alert')).toHaveTextContent('Choose another model.');
    expect(field()).toHaveValue('I flooded the path.');
  });

  test.each([
    ['the reply was refused', { llm_error: 'This thread has too many replies.' }, 1],
    ['the month is used up', { spend_capped: true, spend_cap_lifts_on: '2027-01-01' }, 0],
  ])('%s: the entry is kept and opened, without waiting for a reply', async (_, why, toasts) => {
    await open();
    await press('Answer in text');
    fireEvent.change(screen.getByRole('textbox', { name: 'What happened with it?' }), { target: { value: 'I flooded the path.' } });
    mockApi.post.mockResolvedValue({ data: { thread_id: 900, node_id: 901, task_node_id: null, ...why } });
    await press('Send');
    expect(mockNavigate).toHaveBeenCalledWith('/node/901');
    expect(mockAddToast).toHaveBeenCalledTimes(toasts);
  });

  test('on several walks: one is shown, the others are a press away', async () => {
    serve((s, g) => {
      s.sources.push(g.secondBook);
      s.paths = [{ id: 5, source_id: 1, state: 'active' }, { id: 9, source_id: 2, state: 'active' }];
    });
    await open();
    mockApi.get.mockImplementation((url, options) => {
      expect(options).toEqual({ params: { path: 9 } });
      served.path = { ...served.path, id: 9, source_id: 2, trying: null };
      return Promise.resolve({ data: copy(served) });
    });
    await press('Letters on Pruning');
    expect(await screen.findByRole('heading', { level: 1, name: 'Letters on Pruning' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Keeping a Small Garden' })).toBeInTheDocument();
  });

  test("a pair without own words: the book's words large, and a place to write", async () => {
    await open();
    const pair = pairOf('Water slowly');
    expect(pair).toHaveAttribute('data-own', 'false');
    expect(pair.querySelector('blockquote')).toHaveTextContent('Water slowly');
    expect(within(pair).getByRole('textbox', { name: /^In your words/ })).toHaveAttribute('placeholder', 'In your words');
    expect(within(pair).getByRole('button', { name: 'I already do this' })).toBeInTheDocument();
    expect(within(pair).queryByRole('button', { name: 'Save' })).toBeNull();
  });

  test('own words are kept: theirs take the space, the book shrinks to a line that opens', async () => {
    await open();
    const pair = pairOf('Water slowly');
    fireEvent.change(within(pair).getByRole('textbox'), { target: { value: 'First I look what is thirsty.' } });
    expect(within(pair).queryByRole('button', { name: 'I already do this' })).toBeNull();
    await press('Save', within(pair));
    expect(mockApi.patch).toHaveBeenCalledWith('/alchemy/steps/31', { my_words: 'First I look what is thirsty.' });
    expect(pair).toHaveAttribute('data-own', 'true');
    expect(pair).not.toHaveTextContent('You had found this yourself');
    expect(screen.getByText('First I look what is thirsty.')).toHaveFocus();
    expect(pair.querySelector('blockquote')).toBeNull();
    const line = within(pair).getByRole('button', { name: /Water slowly/ });
    expect(line).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(line);
    expect(line).toHaveAttribute('aria-expanded', 'true');
  });

  test('"I already do this" asks how, and is kept as found before', async () => {
    await open();
    const pair = pairOf('Water slowly');
    await press('I already do this', within(pair));
    const field = within(pair).getByRole('textbox', { name: /^How do you do it\?/ });
    expect(field).toHaveFocus();
    await press('Cancel', within(pair));
    expect(within(pair).getByRole('button', { name: 'I already do this' })).toHaveFocus();
    await press('I already do this', within(pair));
    fireEvent.change(within(pair).getByRole('textbox'), { target: { value: 'I water the roots by hand.' } });
    await press('Save', within(pair));
    expect(mockApi.patch).toHaveBeenCalledTimes(1);
    expect(mockApi.patch).toHaveBeenCalledWith('/alchemy/steps/31', {
      my_words: 'I water the roots by hand.', found_before: true,
    });
    expect(pair).toHaveTextContent('You had found this yourself');
    expect(pair).toHaveAttribute('data-own', 'true');
  });

  test('words that were not saved stay in the field', async () => {
    await open();
    const pair = pairOf('Water slowly');
    fireEvent.change(within(pair).getByRole('textbox'), { target: { value: 'First I look.' } });
    mockApi.patch.mockRejectedValue(new Error('Network Error'));
    await press('Save', within(pair));
    expect(within(pair).getByRole('alert')).toHaveTextContent('Your words were not saved.');
    expect(within(pair).getByRole('textbox')).toHaveValue('First I look.');
    expect(pair).toHaveAttribute('data-own', 'false');
  });

  test('changed words stay found before; taken back, neither is left', async () => {
    await open();
    const pair = pairOf('An empty evening');
    expect(pair).toHaveTextContent('You had found this yourself');
    mockApi.patch.mockImplementation((url, body) => Promise.resolve({
      data: { step: { step_id: 22, state: 'mine', ...body } },
    }));
    const change = async (value) => {
      await press('Change', within(pair));
      fireEvent.change(within(pair).getByRole('textbox'), { target: { value } });
      await press('Save', within(pair));
    };
    await change('An open hour fills itself.');
    expect(mockApi.patch).toHaveBeenLastCalledWith('/alchemy/steps/22', { my_words: 'An open hour fills itself.' });
    expect(pair).toHaveTextContent('You had found this yourself');
    await change('');
    expect(mockApi.patch).toHaveBeenLastCalledWith('/alchemy/steps/22', { my_words: '', found_before: false });
    expect(pair).toHaveAttribute('data-own', 'false');
    expect(pair).not.toHaveTextContent('You had found this yourself');
  });

  test('"Not for me" sets a passage aside, folded at the end, and it can come back', async () => {
    await open();
    await press('Not for me', within(pairOf('Water slowly')));
    expect(mockApi.patch).toHaveBeenCalledWith('/alchemy/steps/31', { state: 'set_aside' });
    const fold = screen.getByRole('button', { name: 'Set aside' });
    expect(fold).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(fold);
    const aside = pairOf('Water slowly');
    expect(aside).not.toHaveAttribute('data-own');
    await press(/^Bring it back/, within(aside));
    expect(mockApi.patch).toHaveBeenLastCalledWith('/alchemy/steps/31', { state: 'met' });
    expect(pairOf('Water slowly')).toHaveAttribute('data-own', 'false');
  });

  test('My instructions and the earlier meetings are a link away', async () => {
    await open();
    expect(screen.getByRole('link', { name: 'My instructions' })).toHaveAttribute('href', '/artifacts/my-instructions');
    fireEvent.click(screen.getByRole('button', { name: 'Earlier sessions' }));
    expect(screen.getByRole('link', { name: 'Itching hands' })).toHaveAttribute('href', '/node/871');
  });

  test('nothing on the page is counted', async () => {
    const { container } = await open();
    expect(container.textContent).not.toMatch(/%|streak|\d+ (passages|sessions|days|of \d)/i);
    expect(screen.queryByRole('progressbar')).toBeNull();
  });
});

describe('what is locked', () => {
  const TITLE = 'What is locked, and why';
  const part = () => screen.getByRole('button', { name: TITLE }).closest('section');

  test('folded: each lock with its reason, what opened it or what opens it, and nothing to press', async () => {
    await open();
    expect(screen.getByRole('button', { name: TITLE })).toHaveAttribute('aria-expanded', 'false');
    await press(TITLE);
    expect(part()).toHaveTextContent('Talk about it in a session: the lock opens as soon as it is not needed.');
    expect(within(part()).getByRole('link', { name: /The book itself/ })).toHaveAttribute('href', garden.sources[0].url);
    const [closed, opened] = within(part()).getAllByRole('listitem');
    expect(closed).toHaveTextContent('Digging in frost');
    expect(closed).toHaveTextContent('Frozen ground does not give way');
    expect(closed).toHaveTextContent('Opens when: you have told Loore how your back is');
    expect(opened).toHaveTextContent('Opening the hive');
    expect(opened).toHaveTextContent('Open since December 8, 2026. You kept bees for six summers');
    expect(opened).not.toHaveTextContent('Opens when');
    // The fold itself is the one button.
    expect(within(part()).getAllByRole('button')).toHaveLength(1);
    // Ids of elements reach error reports, and a lock can say how they are.
    const values = Array.from(part().querySelectorAll('*'))
      .flatMap((el) => Array.from(el.attributes).map((a) => a.value));
    expect(values.filter((v) => /frost|hive/.test(v))).toEqual([]);
  });

  test.each([['without own words', ''], ['with own words', 'I stay inside.']])('a pair whose lock has closed again (%s) says why the words are gone', async (_, mine) => {
    serve((s) => { Object.assign(s.path.pairs[0], { book_words: '', my_words: mine, locked: true }); });
    await open();
    const [pair, other] = [...document.querySelectorAll('.alchemy-pair')];
    expect(pair).toHaveTextContent('Locked at the moment. “What is locked, and why”, below, says what opens it.');
    expect(pair).not.toHaveTextContent('“”');
    expect(within(pair).getByRole('link', { name: /On water/ })).toBeInTheDocument();
    expect(other).not.toHaveTextContent('Locked at the moment');
  });

  test('a passage the book has only as a title is its link, without a quote', async () => {
    serve((s) => { Object.assign(s.path.pairs[0], { book_words: '', my_words: '' }); });
    await open();
    const pair = document.querySelector('.alchemy-pair');
    expect(pair.querySelector('blockquote')).toBeNull();
    expect(within(pair).getAllByText('On water')).toHaveLength(1);
    expect(within(pair).getByRole('textbox', { name: 'In your words: On water' })).toBeInTheDocument();
  });

  test.each([['none', []], ['not sent', undefined]])('without locks (%s) there is no such part', async (_, locks) => {
    serve((s) => { s.path.locks = locks; });
    await open();
    expect(screen.queryByText(TITLE)).toBeNull();
  });

  test('a book with no address of its own is named without a link', async () => {
    serve((s) => { s.sources[0].url = null; });
    await open();
    expect(part()).toHaveTextContent('The book itself is always open to you.');
    expect(within(part()).queryByRole('link', { hidden: true })).toBeNull();
  });
});

describe('leaving', () => {
  test('stopping is asked once; afterwards the page stands as before a start', async () => {
    await open();
    await press('Stop walking with this book');
    const dialog = screen.getByRole('dialog');
    expect(dialog).toHaveTextContent('My instructions and the threads of your sessions stay');
    expect(dialog).toHaveTextContent('This page stays too, under “Walks you stopped”');
    mockApi.patch.mockImplementation(() => {
      serve((s) => { s.path = null; s.paths = [STOPPED]; });
      return Promise.resolve({ data: {} });
    });
    await press('Stop walking', within(dialog));
    expect(mockApi.patch).toHaveBeenCalledWith('/alchemy/paths/5', { state: 'ended' });
    // The server is asked for the page, not for the walk just stopped.
    expect(mockApi.get).toHaveBeenLastCalledWith('/alchemy', undefined);
    expect(await screen.findByRole('button', { name: 'Begin' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Walks you stopped' })).toHaveAttribute('aria-expanded', 'false');
  });

  test('deleting says what goes and what stays; keeping deletes nothing', async () => {
    await open();
    await press('Delete this walk');
    const dialog = screen.getByRole('dialog');
    expect(dialog).toHaveTextContent('This deletes everything on its page');
    expect(dialog).toHaveTextContent('My instructions and the threads of your sessions stay');
    await press('Keep it', within(dialog));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(mockApi.delete).not.toHaveBeenCalled();
  });

  test('a refusal stays in the dialog', async () => {
    await open();
    await press('Delete this walk');
    mockApi.delete.mockRejectedValue(new Error('Network Error'));
    await press('Delete this walk', within(screen.getByRole('dialog')));
    expect(within(screen.getByRole('dialog')).getByRole('alert')).toHaveTextContent('The walk was not deleted. Try again.');
  });
});

describe('walks they stopped', () => {
  // As the server does: the walk that is asked for, else one that goes on.
  const walks = (paths, now) => {
    serve((s, g) => { s.sources.push(g.secondBook); s.paths = paths; s.path = null; });
    mockApi.get.mockImplementation((url, options) => {
      const wanted = options && options.params.path;
      const one = served.paths.find((p) => p.id === wanted) || served.paths.find((p) => p.id === now);
      return Promise.resolve({ data: copy({ ...served, path: one ? { ...garden.path, ...one } : null }) });
    });
  };
  const OTHER = { id: 9, source_id: 2, state: 'active', started_at: '2026-12-01T09:00:00Z' };
  const stoppedItem = () => screen.getByText(/You began it on November 20, 2026/).closest('li');

  test('looked at: everything can be read and nothing changed, and "Back" leads to the walk that goes on', async () => {
    walks([OTHER, STOPPED], 9);
    await open();
    expect(screen.queryByText(/You also walk through/)).toBeNull();
    await press('Walks you stopped');
    expect(stoppedItem()).toHaveTextContent('Keeping a Small Garden');
    await press('Look at it', within(stoppedItem()));
    expect(mockApi.get).toHaveBeenLastCalledWith('/alchemy', { params: { path: 5 } });
    expect(await screen.findByText(/You stopped this walk/)).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 1, name: 'Keeping a Small Garden' })).toBeInTheDocument();
    expect(screen.getByText(/I keep fixing things/)).toBeInTheDocument();
    expect(screen.getByText(/Water slowly/)).toBeInTheDocument();
    expect(screen.getByText(garden.path.about_me)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Itching hands', hidden: true })).toHaveAttribute('href', '/node/871');
    expect(screen.queryByRole('textbox', { hidden: true })).toBeNull();
    ['Change', 'Not for me', 'I already do this', 'Bring it back', 'Answer by voice', 'Answer in text', 'Stop walking with this book']
      .forEach((name) => expect(screen.queryByRole('button', { name, hidden: true })).toBeNull());
    await press('Back');
    expect(mockApi.get).toHaveBeenLastCalledWith('/alchemy', { params: { path: 9 } });
    expect(await screen.findByRole('heading', { level: 1, name: 'Letters on Pruning' })).toBeInTheDocument();
  });

  test.each([['the list', false], ['its page', true]])('taken up again from %s, it is the walk on the page', async (_, looked) => {
    walks([STOPPED], null);
    await open();
    await press('Walks you stopped');
    if (looked) await press('Look at it');
    mockApi.patch.mockRejectedValueOnce(new Error('Network Error'));
    await press('Take it up again');
    expect(screen.getByRole('alert')).toHaveTextContent('The walk did not start again. Try again.');
    mockApi.patch.mockImplementation(() => {
      served.paths = [{ ...STOPPED, state: 'active' }];
      return Promise.resolve({ data: {} });
    });
    await press('Take it up again');
    expect(mockApi.patch).toHaveBeenLastCalledWith('/alchemy/paths/5', { state: 'active' });
    expect(await screen.findByRole('button', { name: 'Answer by voice' })).toBeInTheDocument();
    expect(screen.queryByText('Walks you stopped')).toBeNull();
  });

  test('beside a new walk with the same book there is nothing to take up', async () => {
    walks([{ ...OTHER, source_id: 1 }, STOPPED], 9);
    await open();
    await press('Walks you stopped');
    expect(within(stoppedItem()).queryByRole('button', { name: 'Take it up again' })).toBeNull();
    await press('Look at it');
    expect(await screen.findByText(/You stopped this walk/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Take it up again' })).toBeNull();
  });

  test('deleted from the list: asked once, and the walk on the page stays', async () => {
    walks([OTHER, STOPPED], 9);
    await open();
    await press('Walks you stopped');
    await press('Delete this walk', within(stoppedItem()));
    expect(screen.getByRole('dialog')).toHaveTextContent('This deletes everything on its page');
    mockApi.delete.mockImplementation(() => {
      served.paths = [OTHER];
      return Promise.resolve({ data: '' });
    });
    await press('Delete this walk', within(screen.getByRole('dialog')));
    expect(mockApi.delete).toHaveBeenCalledWith('/alchemy/paths/5');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.queryByText('Walks you stopped')).toBeNull();
    expect(screen.getByRole('heading', { level: 1, name: 'Letters on Pruning' })).toBeInTheDocument();
  });

  test('a server that answers with a stopped walk nobody asked for: the page stands as before a start', async () => {
    walks([STOPPED], 5);
    await open();
    expect(screen.queryByText(/You stopped this walk/)).toBeNull();
    expect(screen.getByRole('heading', { name: 'Which book would you like to walk through?' })).toBeInTheDocument();
  });

  test('one that did not load leaves the page as it is, and says so', async () => {
    walks([OTHER, STOPPED], 9);
    await open();
    await press('Walks you stopped');
    mockApi.get.mockRejectedValueOnce(new Error('Network Error'));
    await press('Look at it');
    expect(mockAddToast).toHaveBeenCalledWith(expect.stringContaining('did not load'), 8000);
    expect(screen.getByRole('heading', { level: 1, name: 'Letters on Pruning' })).toBeInTheDocument();
  });
});

test('beside a walk, the other ready books come first under "something else"', async () => {
  serve((s, g) => {
    s.sources.push(g.secondBook, { ...g.secondBook, id: 3, title: 'On Hedges', status: 'preparing' });
    s.paths = [{ id: 5, source_id: 1, state: 'active' }];
  });
  await open();
  await press('Walk through something else');
  const part = screen.getByRole('button', { name: 'Walk through something else' }).closest('section');
  expect(part).toHaveTextContent(/Letters on Pruning by a neighbour.*Something of your own.*Choose a file/);
  expect(part).not.toHaveTextContent('Keeping a Small Garden');
  expect(part).not.toHaveTextContent('On Hedges');
  await press('Walk through it');
  expect(screen.getByRole('heading', { level: 1, name: 'Letters on Pruning' })).toBeInTheDocument();
  mockApi.post.mockResolvedValue({ data: { path: { id: 9 } } });
  await press('Begin');
  expect(mockApi.post).toHaveBeenCalledWith('/alchemy/paths', { source_id: 2, about_me: '' });
  expect(mockApi.get).toHaveBeenLastCalledWith('/alchemy', { params: { path: 9 } });
});

describe('something of their own', () => {
  const withOwn = (own) => serve((s, g) => { s.sources.push({ ...g.ownSource, ...own }); });
  const openFold = () => press('Walk through something else');
  const pick = (container, name) => fireEvent.change(container.querySelector('input[type="file"]'), {
    target: { files: [new File(['earth'], name, { type: 'text/plain' })] },
  });

  test('a file, its title and author; then what preparing takes', async () => {
    const { container } = await open();
    await openFold();
    pick(container, 'notes-on_compost.md');
    expect(screen.getByLabelText('Title')).toHaveValue('notes on compost');
    fireEvent.change(screen.getByLabelText('Title'), { target: { value: 'Notes on compost' } });
    fireEvent.change(screen.getByLabelText('Who wrote it'), { target: { value: 'my grandmother' } });
    mockApi.post.mockResolvedValue({ data: copy(garden.ownSource) });
    await press('Upload');
    expect(mockApi.post.mock.calls[0][0]).toBe('/alchemy/sources');
    expect(mockApi.post.mock.calls[0][1].get('title')).toBe('Notes on compost');
    expect(screen.getByText('Notes on compost by my grandmother')).toBeInTheDocument();
    expect(screen.getByText(/Preparing it takes about 18 minutes/)).toBeInTheDocument();
    mockApi.post.mockResolvedValue({ data: { status: 'preparing', id: 7 } });
    await press('Prepare it');
    expect(mockApi.post).toHaveBeenLastCalledWith('/alchemy/sources/7/prepare');
    expect(screen.getByText(/Loore is reading it\./)).toBeInTheDocument();
  });

  test('another kind of file is refused with what to choose', async () => {
    const { container } = await open();
    await openFold();
    pick(container, 'garden.jpg');
    expect(screen.getByRole('alert')).toHaveTextContent('Choose a PDF, a Markdown file or a text file.');
    expect(screen.queryByRole('button', { name: 'Upload' })).toBeNull();
  });

  test('while it is prepared the page asks how far it is, and shows when it is ready', async () => {
    withOwn({ status: 'preparing', status_text: 'Loore is reading the middle of it.' });
    mockPolled = { id: 7, status: 'ready', status_text: null };
    await open();
    expect(mockPoll).toHaveBeenCalledWith('/alchemy/sources/7', expect.objectContaining({ enabled: true }));
    expect(await screen.findByText('It is ready.')).toBeInTheDocument();
    await press('Walk through it');
    expect(screen.getByRole('heading', { level: 1, name: 'Notes on compost' })).toBeInTheDocument();
  });

  test("a failure says the server's reason and offers another try; delete says what goes", async () => {
    withOwn({ status: 'failed', status_text: 'Loore found no text in this file.' });
    await open();
    expect(screen.getByText('Loore found no text in this file.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Prepare it again' })).toBeInTheDocument();
    await press('Delete', within(pairOf('Notes on compost by my grandmother')));
    expect(screen.getByRole('dialog')).toHaveTextContent('This deletes the file');
    await press('Delete it', within(screen.getByRole('dialog')));
    expect(mockApi.delete).toHaveBeenCalledWith('/alchemy/sources/7');
  });

  test('after a failure what is left to prepare is said, also without a time or a share', async () => {
    withOwn({ status: 'failed', status_text: 'Your monthly allowance ran out.', estimate: undefined });
    const get = mockApi.get.getMockImplementation();
    mockApi.get.mockImplementation((url, options) => (url === '/alchemy/sources/7'
      ? Promise.resolve({ data: { source: { id: 7, status: 'failed', estimate: { words: 84210, minutes: null, allowance_share: null } } } })
      : get(url, options)));
    await open();
    expect(await screen.findByText('It has about 84,000 words.')).toBeInTheDocument();
  });

  test.each([
    [409, { error: 'This one is prepared already.', text: 'This one is prepared already.' }, 'This one is prepared already.'],
    [402, { error: 'spend_cap_reached', message: 'New AI requests are paused until January 1, 2027.' }, 'New AI requests are paused until January 1, 2027.'],
  ])('preparing refused with %i: the server says why', async (status, data, said) => {
    withOwn({});
    await open();
    const get = mockApi.get.getMockImplementation();
    mockApi.get.mockImplementation((url, options) => (url === '/alchemy/sources/7'
      ? Promise.resolve({ data: { source: { id: 7, status: 'ready' } } }) : get(url, options)));
    mockApi.post.mockRejectedValue(Object.assign(new Error('refused'), { response: { status, data } }));
    await press('Prepare it');
    expect(screen.getByRole('alert')).toHaveTextContent(said);
    // A conflict means it stands otherwise by now.
    expect(!!screen.queryByText('It is ready.')).toBe(status === 409);
  });

  test('already walked through beside the book: it opens that walk, never a second start', async () => {
    withOwn({ status: 'ready' });
    served.paths = [{ id: 5, source_id: 1, state: 'active' }, { id: 9, source_id: 7, state: 'active' }];
    await open();
    expect(screen.queryByRole('button', { name: 'Walk through it' })).toBeNull();
    await press('Open this walk');
    expect(mockApi.get).toHaveBeenLastCalledWith('/alchemy', { params: { path: 9 } });
  });
});

test('a page that did not load says what to do, and tries again', async () => {
  mockApi.get.mockRejectedValueOnce(new Error('Network Error'));
  render(<MemoryRouter><AlchemyPage /></MemoryRouter>);
  expect(await screen.findByRole('alert')).toHaveTextContent('Check your connection and try again.');
  await press('Try again');
  expect(await screen.findByRole('heading', { name: 'Keeping a Small Garden' })).toBeInTheDocument();
});
