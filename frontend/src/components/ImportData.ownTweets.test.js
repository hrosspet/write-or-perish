// Your own tweets from the Community Archive, as entries (A.184; Peter,
// 2026-12-11: "yes, but we need to explain the choice"). The Import page
// shows the card to an account whose X account Loore knows
// (user.own_tweets_handle); the card says what entries mean against
// references and what the archive has against the X archive file. The
// fetch names no handle (the server takes the account's), runs in the
// background, and opens the X archive's confirm dialog with how many
// tweets are new; the confirm sends that dialog's values to the
// Community Archive's confirm.
const mockPost = jest.fn();
const mockGet = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    post: (...args) => mockPost(...args),
    get: (...args) => mockGet(...args),
  },
}));

let mockUser = null;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser }),
}));

import React from 'react';
import { render, screen, fireEvent, waitFor, within, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import ImportData, {
  ownTweetsNewLine, ownTweetsReadLine, ownTweetsInLooreLine, ownTweetsWithheldLine, ownTweetsRepliesLine,
} from './ImportData';

const fetched = {
  import_token: 'ca-1', source: 'community_archive', handle: 'alice_x',
  total_tweets: 4, original_count: 3, reply_count: 1, skipped_retweets: 1,
  total_tokens: 40, original_tokens: 30, total_size: 160,
  new_count: 3, new_original_count: 2, capped: false, max_tweets: 10000,
  stopped: 'end', replies_complete: true, in_loore_count: 0, in_loore_original_count: 0,
  prefill_count: 0, withheld_count: 0,
};

const finished = {
  message: 'Import successful', created: 2, skipped: 1, restored: 0,
  updated: 0, thread_count: 2, nodes_created: 2,
};

function renderImport(props = {}) {
  return render(<MemoryRouter><ImportData inline {...props} /></MemoryRouter>);
}

// The fetch's status polls: one "running" with a count, then *last*.
function statusAnswers(last) {
  const answers = [
    { status: 'running', done: 200, total: null },
    last,
  ];
  mockGet.mockImplementation(() => Promise.resolve({ data: answers.length > 1 ? answers.shift() : answers[0] }));
}

beforeEach(() => {
  jest.useFakeTimers();
  mockPost.mockReset();
  mockGet.mockReset();
  mockUser = { id: 1, default_ai_usage: 'chat', own_tweets_handle: 'alice_x' };
});

afterEach(() => {
  jest.useRealTimers();
});

const card = () => screen.getByTestId('own-tweets-card');

test('the card shows only when Loore knows the X account', () => {
  mockUser = { id: 1, default_ai_usage: 'chat', own_tweets_handle: null };
  const { unmount } = renderImport();
  expect(screen.queryByTestId('own-tweets-card')).toBeNull();
  expect(screen.getByLabelText('Import Tweets')).toBeInTheDocument();
  unmount();
  mockUser = { id: 1, default_ai_usage: 'chat', own_tweets_handle: 'alice_x' };
  renderImport();
  expect(card()).toHaveAttribute('id', 'own-tweets');
});

test('not in the picker of the Welcome page, only on the Import page', () => {
  render(<MemoryRouter><ImportData /></MemoryRouter>);
  expect(screen.queryByTestId('own-tweets-card')).toBeNull();
  mockUser = { id: 1, default_ai_usage: 'chat', own_tweets_handle: null };
  render(<MemoryRouter><ImportData /></MemoryRouter>);
  expect(screen.queryByTestId('own-tweets-hint')).toBeNull();
});

// Peter, 2026-12-11, on one line pointing to Connect X: "yes pls".
test('without a known X account, one line points to Connect X on Account', () => {
  mockUser = { id: 1, default_ai_usage: 'chat', own_tweets_handle: null };
  renderImport();
  const hint = screen.getByTestId('own-tweets-hint');
  expect(within(hint).getByRole('heading', { level: 3 }))
    .toHaveTextContent('Your tweets from the Community Archive');
  expect(hint).toHaveTextContent(
    'Loore can bring in your tweets as entries once it knows your X account: '
    + 'connect X on your Account page.');
  expect(within(hint).getByRole('link', { name: 'connect X on your Account page' }))
    .toHaveAttribute('href', '/account#x');
  expect(within(hint).queryByRole('button')).toBeNull();
  expect(screen.queryByTestId('own-tweets-card')).toBeNull();
});

test('with a known X account the card shows, not the line', () => {
  renderImport();
  expect(card()).toBeInTheDocument();
  expect(screen.queryByTestId('own-tweets-hint')).toBeNull();
});

test('nothing shows before the account is known', () => {
  mockUser = null;
  renderImport();
  expect(screen.queryByTestId('own-tweets-hint')).toBeNull();
  expect(screen.queryByTestId('own-tweets-card')).toBeNull();
});

test('the card explains entries against references, and the archive against the file', () => {
  renderImport();
  expect(within(card()).getByRole('heading', { level: 3 }))
    .toHaveTextContent('Your tweets from the Community Archive');
  expect(card()).toHaveTextContent(
    'Bring in your own tweets as entries. Loore treats them as your writing: they shape '
    + 'your profile and intentions, and the AI reads them like anything else you wrote. '
    + 'If you only want to search and quote them, save them as references on the '
    + 'References page instead.',
  );
  expect(within(card()).getByRole('link', { name: 'References page' }))
    .toHaveAttribute('href', '/references#sources');
  expect(card()).toHaveTextContent(
    'Loore reads the tweets of @alice_x, your X account, from the open Community '
    + 'Archive. The archive has only what was uploaded to it, so it may miss your newest '
    + 'tweets. Import Tweets below, with the archive file X lets you download, brings in '
    + 'everything up to the day you downloaded it.',
  );
});

test('the fetch names no handle and opens the X archive dialog with the new tweets', async () => {
  mockPost.mockResolvedValueOnce({ data: { task_id: 't-1', status: 'queued', handle: 'alice_x' } });
  statusAnswers({ status: 'completed', result: fetched });
  renderImport();
  fireEvent.click(within(card()).getByRole('button', { name: 'Fetch my tweets' }));
  expect(mockPost).toHaveBeenCalledWith('/import/community-archive/analyze');
  expect(mockPost.mock.calls[0]).toHaveLength(1);
  // The file imports wait while the archive is read.
  expect(screen.getByLabelText('Import Tweets')).toBeDisabled();
  await act(async () => { await Promise.resolve(); });
  await waitFor(() => expect(mockGet).toHaveBeenCalledWith('/import/status/t-1'));
  expect(await within(card()).findByText('200')).toBeInTheDocument();
  await act(async () => { jest.advanceTimersByTime(1500); });

  expect(await screen.findByText('Confirm Twitter Import')).toBeInTheDocument();
  expect(screen.getByTestId('own-tweets-read')).toHaveTextContent(
    'Found 4 tweets of @alice_x in the Community Archive (3 original, 1 replies)');
  // Replies are off by default, as for the archive file: 2 new originals.
  expect(screen.getByTestId('own-tweets-new')).toHaveTextContent(
    '2 of them would be imported now. 1 reply is left out because Include replies is off.');
  fireEvent.click(screen.getByLabelText('Include replies (1)'));
  expect(screen.getByTestId('own-tweets-new')).toHaveTextContent('3 of them would be imported now.');
  expect(screen.queryByTestId('own-tweets-capped')).toBeNull();
  expect(screen.getByText('Skipped 1 retweets')).toBeInTheDocument();
});

test('the confirm sends the dialog\'s values to the Community Archive\'s confirm', async () => {
  mockPost.mockImplementation((url) => {
    if (url === '/import/community-archive/analyze') {
      return Promise.resolve({ data: { task_id: 't-1' } });
    }
    return Promise.resolve({ data: { task_id: 'imp-1', status: 'queued', total: 4 } });
  });
  mockGet.mockImplementation((url) => Promise.resolve({
    data: url.endsWith('t-1')
      ? { status: 'completed', result: fetched }
      : { status: 'completed', result: finished },
  }));
  renderImport();
  fireEvent.click(within(card()).getByRole('button', { name: 'Fetch my tweets' }));
  await screen.findByText('Confirm Twitter Import');
  fireEvent.click(screen.getByLabelText(/Import as a single thread/));
  fireEvent.click(screen.getByRole('button', { name: 'Confirm Import' }));
  await waitFor(() => expect(mockPost).toHaveBeenCalledWith(
    '/import/community-archive/confirm', {
      import_token: 'ca-1', import_type: 'single_thread', include_replies: false,
      privacy_level: 'private', ai_usage: 'chat',
    }));
  expect(mockPost).not.toHaveBeenCalledWith('/import/twitter/confirm', expect.anything());
  expect(await screen.findByText('Import Finished')).toBeInTheDocument();
});

test('nothing new: the dialog says so', async () => {
  mockPost.mockResolvedValueOnce({ data: { task_id: 't-1' } });
  mockGet.mockResolvedValue({ data: { status: 'completed', result: {
    ...fetched, new_count: 0, new_original_count: 0 } } });
  renderImport();
  fireEvent.click(within(card()).getByRole('button', { name: 'Fetch my tweets' }));
  expect(await screen.findByTestId('own-tweets-new'))
    .toHaveTextContent('None of them would be imported now.');
});

test('a large account is told the dialog holds its newest tweets', async () => {
  mockPost.mockResolvedValueOnce({ data: { task_id: 't-1' } });
  mockGet.mockResolvedValue({ data: { status: 'completed', result: { ...fetched, capped: true } } });
  renderImport();
  fireEvent.click(within(card()).getByRole('button', { name: 'Fetch my tweets' }));
  expect(await screen.findByTestId('own-tweets-capped')).toHaveTextContent(
    'Loore reads up to your newest 10,000 tweets from the archive at once, and this read reached that limit. '
    + 'Retweets count toward it but are not imported. '
    + 'For older ones, use Import Tweets with your X archive file.');
});

test('a fetch that fails says why in the card, and nothing opens', async () => {
  const notThere = 'The Community Archive has no tweets of @alice_x. It holds only the tweets '
    + 'people have uploaded to it. To bring in your tweets, use Import Tweets with the archive '
    + 'file X lets you download.';
  mockPost.mockResolvedValueOnce({ data: { task_id: 't-1' } });
  mockGet.mockResolvedValue({ data: { status: 'failed', error: notThere } });
  renderImport();
  fireEvent.click(within(card()).getByRole('button', { name: 'Fetch my tweets' }));
  expect(await within(card()).findByRole('alert')).toHaveTextContent(notThere);
  expect(screen.queryByText('Confirm Twitter Import')).toBeNull();
  expect(within(card()).getByRole('button', { name: 'Fetch my tweets' })).toBeEnabled();
});

test('a fetch that never moves stops being followed after 10 minutes', async () => {
  mockPost.mockResolvedValueOnce({ data: { task_id: 't-1' } });
  mockGet.mockResolvedValue({ data: { status: 'queued', done: 0, total: null } });
  renderImport();
  fireEvent.click(within(card()).getByRole('button', { name: 'Fetch my tweets' }));
  for (let i = 0; i < 405; i += 1) {
    // eslint-disable-next-line no-await-in-loop
    await act(async () => { jest.advanceTimersByTime(1500); });
  }
  expect(within(card()).getByRole('alert')).toHaveTextContent('Lost track of the fetch. Please try again.');
  expect(screen.getByLabelText('Import Tweets')).toBeEnabled();
});

test('a refused fetch shows the server\'s sentence', async () => {
  mockPost.mockRejectedValueOnce({ response: { status: 429, data: {
    error: 'You fetched from the Community Archive many times today. Please try again tomorrow.',
    code: 'too_many_fetches' } } });
  renderImport();
  fireEvent.click(within(card()).getByRole('button', { name: 'Fetch my tweets' }));
  expect(await within(card()).findByRole('alert')).toHaveTextContent(
    'You fetched from the Community Archive many times today. Please try again tomorrow.');
  expect(mockGet).not.toHaveBeenCalled();
});

test('the new-tweets line counts the way the replies choice says', () => {
  expect(ownTweetsNewLine({ new_count: 1, new_original_count: 1 }, false))
    .toBe('1 of them would be imported now.');
  expect(ownTweetsNewLine({ new_count: 1200, new_original_count: 0 }, false))
    .toBe('None of them would be imported now.');
  expect(ownTweetsNewLine({ new_count: 1200, new_original_count: 0 }, true))
    .toBe('1,200 of them would be imported now.');
});

test('the new-tweets line names a reason for the rest only when its count is above zero', () => {
  const data = { new_count: 2241, new_original_count: 2241, reply_count: 6952,
                 held_count: 0, held_original_count: 0 };
  expect(ownTweetsNewLine(data, false)).toBe(
    '2,241 of them would be imported now. 6,952 replies are left out because Include replies is off.');
  expect(ownTweetsNewLine({ ...data, new_count: 9193 }, true))
    .toBe('9,193 of them would be imported now.');
  expect(ownTweetsNewLine({ ...data, reply_count: 1, held_count: 5, held_original_count: 1 }, false)).toBe(
    '2,241 of them would be imported now. 1 reply is left out because Include replies is off. '
    + '1 is already in Loore.');
  expect(ownTweetsNewLine({ ...data, reply_count: 0, held_count: 5, held_original_count: 1 }, true))
    .toBe('2,241 of them would be imported now. 5 are already in Loore.');
});

// The review of #890: the dialog says what happens to tweets already in
// Loore, and how far the read went.
test('the first line says whether the read reached the end', () => {
  const base = { ...fetched, total_tweets: 200, original_count: 180, reply_count: 20 };
  expect(ownTweetsReadLine({ ...base, stopped: 'end' })).toBe(
    'Found 200 tweets of @alice_x in the Community Archive (180 original, 20 replies)');
  expect(ownTweetsReadLine({ ...base, stopped: 'known_page' })).toBe(
    'Read the 200 newest tweets of @alice_x in the Community Archive (180 original, 20 replies). '
    + 'Older tweets are already in Loore, so the read stopped there.');
  expect(ownTweetsReadLine({ ...base, stopped: 'cap' })).toBe(
    'Read the 200 newest tweets of @alice_x in the Community Archive (180 original, 20 replies).');
});

test('tweets already in Loore: how many take the AI usage chosen here', () => {
  const data = { in_loore_count: 450, in_loore_original_count: 400 };
  expect(ownTweetsInLooreLine(data, true)).toBe(
    '450 tweets already in Loore become part of this import and take the AI usage chosen here.');
  expect(ownTweetsInLooreLine(data, false)).toBe(
    '400 tweets already in Loore become part of this import and take the AI usage chosen here.');
  expect(ownTweetsInLooreLine({ in_loore_count: 1, in_loore_original_count: 1 }, false)).toBe(
    '1 tweet already in Loore becomes part of this import and takes the AI usage chosen here.');
  expect(ownTweetsInLooreLine({ in_loore_count: 0, in_loore_original_count: 0 }, true)).toBeNull();
});

test('after a no to the tweet seed, the dialog says the AI reads them from now on', () => {
  expect(ownTweetsWithheldLine({ withheld_count: 450 })).toBe(
    'You said no to “Start from your tweets”, so the AI has not read the 450 tweets Loore prepared '
    + 'for you. After this import it reads them, unless AI usage is None.');
  expect(ownTweetsWithheldLine({ withheld_count: 1 })).toBe(
    'You said no to “Start from your tweets”, so the AI has not read the tweet Loore prepared '
    + 'for you. After this import it reads it, unless AI usage is None.');
  expect(ownTweetsWithheldLine({ withheld_count: 0 })).toBeNull();
});

test('the dialog of a pre-filled account after a no, as the person sees it', async () => {
  mockPost.mockResolvedValueOnce({ data: { task_id: 't-1' } });
  mockGet.mockResolvedValue({ data: { status: 'completed', result: {
    ...fetched, total_tweets: 200, original_count: 180, reply_count: 20,
    new_count: 0, new_original_count: 0, stopped: 'known_page', replies_complete: true,
    in_loore_count: 450, in_loore_original_count: 450, prefill_count: 450, withheld_count: 450 } } });
  renderImport();
  fireEvent.click(within(card()).getByRole('button', { name: 'Fetch my tweets' }));
  expect(await screen.findByTestId('own-tweets-read')).toHaveTextContent(
    'Read the 200 newest tweets of @alice_x in the Community Archive (180 original, 20 replies). '
    + 'Older tweets are already in Loore, so the read stopped there.');
  expect(screen.getByTestId('own-tweets-new')).toHaveTextContent('None of them would be imported now.');
  expect(screen.getByTestId('own-tweets-in-loore')).toHaveTextContent(
    '450 tweets already in Loore become part of this import and take the AI usage chosen here.');
  expect(screen.getByTestId('own-tweets-withheld')).toHaveTextContent(
    'so the AI has not read the 450 tweets Loore prepared for you.');
  expect(screen.queryByTestId('own-tweets-replies')).toBeNull();
});

test('older replies: said only when replies are included and the read stopped before them', async () => {
  mockPost.mockResolvedValueOnce({ data: { task_id: 't-1' } });
  mockGet.mockResolvedValue({ data: { status: 'completed', result: {
    ...fetched, stopped: 'known_page', replies_complete: false } } });
  renderImport();
  fireEvent.click(within(card()).getByRole('button', { name: 'Fetch my tweets' }));
  await screen.findByTestId('own-tweets-new');
  expect(screen.queryByTestId('own-tweets-replies')).toBeNull();
  fireEvent.click(screen.getByLabelText('Include replies (1)'));
  expect(screen.getByTestId('own-tweets-replies')).toHaveTextContent(
    'Replies older than the point where this read stopped were not read, so older replies may be missing. '
    + 'To bring in all your replies, use Import Tweets with your X archive file.');
  expect(ownTweetsRepliesLine({ stopped: 'end', replies_complete: true }, true)).toBeNull();
  expect(ownTweetsRepliesLine({ stopped: 'known_page', replies_complete: true }, true)).toBeNull();
});

test('the archive file\'s dialog stays as it was', async () => {
  mockPost.mockResolvedValueOnce({ data: { ...fetched, source: undefined, handle: undefined, import_token: 'tw-1' } });
  renderImport();
  fireEvent.change(screen.getByLabelText('Import Tweets'), {
    target: { files: [new File(['zip'], 'x.zip', { type: 'application/zip' })] } });
  await screen.findByText('Confirm Twitter Import');
  expect(screen.getByText(/Found/).closest('p')).toHaveTextContent('Found 4 tweets (3 original, 1 replies)');
  expect(screen.queryByTestId('own-tweets-new')).toBeNull();
});
