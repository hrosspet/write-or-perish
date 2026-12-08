// Admin -> Cohorts -> "A letter from prepared material": the steps and
// their states, the used account the screen never reads, the review with
// the model's pick preselected, his edits saved, the raw output when it
// can't be parsed, and the link after Submit. Made-up handles and texts.
const mockGet = jest.fn();
const mockPost = jest.fn();
const mockPut = jest.fn();
const mockDelete = jest.fn();
jest.mock('../../api', () => ({
  __esModule: true,
  default: {
    get: (...a) => mockGet(...a),
    post: (...a) => mockPost(...a),
    put: (...a) => mockPut(...a),
    delete: (...a) => mockDelete(...a),
  },
}));
jest.mock('../MarkdownBody', () => ({ children }) => <div>{children}</div>);

import React from 'react';
import { render, screen, act, fireEvent, within } from '@testing-library/react';
import LetterDrafts, {
  formFromReview, isWorking, privatePart, stepState,
} from './LetterDrafts';

const COHORT = { id: 1, name: 'December letters', founder: 'Peter', about: 'Dear @[handle],' };

const review = (overrides = {}) => ({
  raw: 'RAW OUTPUT TEXT',
  letter_found: true,
  problems: [],
  parts: { opening: 'Dear @Rowan_K,', public: '@Rowan_K, you build boats.',
    covered: 'You make the water kinder.', closing: 'Come and see.\n\nSage' },
  questions: ['What does the next boat teach?', 'Whom do you build for?', 'What would a slow year ask?'],
  question_notes: ['three tweets', 'two threads', ''],
  chosen: 1,
  model_pick: 1,
  pick_note: '**My pick:** Candidate 2.',
  sections: { tweets: 'TWEETS SECTION', notes: 'NOTES SECTION', evidence: 'EVIDENCE SECTION',
    read_through: 'It reads as one letter.' },
  first_message: 'Welcome, Rowan. Only you read this. Whom do you build for?',
  edited_at: null,
  newer_output: false,
  ...overrides,
});

const draft = (overrides = {}) => ({
  id: 5, x_handle: 'rowan_k', handle: 'Rowan_K', state: 'none', submitted: false,
  x_id: '700', account: { user_id: 9, username: 'rowan_k' }, used: null,
  steps: { find: { state: 'done', bundle: null, bundle_error: 'Prepared material is switched off here.',
    x_id: '700', account: { user_id: 9, username: 'rowan_k', sign_in: 'never' } } },
  find: { state: 'done', bundle: null, bundle_error: 'Prepared material is switched off here.',
    x_id: '700', account: { user_id: 9, username: 'rowan_k', sign_in: 'never' } },
  chain: null,
  generation: { state: 'none', estimate_usd: 0.17, cost_usd: null, total_cost_usd: 0, error: null },
  review: null,
  invitation: null,
  ...overrides,
});

function serve(list = [], one = null) {
  mockGet.mockImplementation((url) => {
    if (url === '/admin/cohorts/1/letter-drafts') {
      return Promise.resolve({ data: { drafts: list, estimate_usd: 0.17 } });
    }
    if (one && url === `/admin/cohorts/1/letter-drafts/${one.id}`) {
      return Promise.resolve({ data: { draft: one } });
    }
    if (one && url === `/admin/cohorts/1/letter-drafts/${one.id}/previews`) {
      return Promise.resolve({ data: { links: { 'x.com/someone/status/1': { site: 'X', text: 'A CARD' } },
        notes: {} } });
    }
    return Promise.reject(new Error(url));
  });
}

beforeEach(() => {
  mockGet.mockReset();
  mockPost.mockReset();
  mockPut.mockReset();
  mockDelete.mockReset();
});

async function renderScreen(props = {}) {
  await act(async () => {
    render(<LetterDrafts cohort={COHORT} {...props} />);
  });
}

async function findHandle(answer) {
  mockPost.mockResolvedValueOnce({ data: { draft: answer } });
  fireEvent.change(screen.getByLabelText('The X handle to prepare a letter for'),
    { target: { value: '@Rowan_K' } });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Find' }));
  });
}

test('helpers: step states, the private part, the review form', () => {
  expect(stepState(draft(), 'generate')).toBe('none');
  expect(stepState(draft({ generation: { state: 'generating' } }), 'generate')).toBe('running');
  expect(stepState(draft({ used: { code: 'used', message: 'x' } }), 'load')).toBe('skipped');
  expect(isWorking(draft({ steps: { tweets: { state: 'running' } } }))).toBe(true);
  expect(isWorking(draft({ chain: { done: false } }))).toBe(true);
  expect(isWorking(draft())).toBe(false);
  expect(privatePart('Covered.', 'Closing.')).toBe('Covered.\n\nClosing.');
  expect(privatePart('', 'Closing.')).toBe('Closing.');
  expect(formFromReview(review()).chosen).toBe(1);
  expect(formFromReview(review({ questions: ['one'] })).questions).toEqual(['one', '', '']);
});

test('find shows the six steps; intentions are on by default in Run steps 2-6', async () => {
  serve();
  await renderScreen();
  await findHandle(draft());
  expect(mockPost).toHaveBeenCalledWith('/admin/cohorts/1/letter-drafts', { x_handle: '@Rowan_K' });
  for (const key of ['find', 'load', 'tweets', 'profile', 'intentions', 'generate']) {
    expect(screen.getByTestId(`step-${key}`)).toBeInTheDocument();
  }
  expect(within(screen.getByTestId('step-find')).getByText(/nobody has signed in to it/)).toBeInTheDocument();
  expect(within(screen.getByTestId('step-generate')).getByRole('button', { name: 'Generate (about $0.17)' }))
    .toBeInTheDocument();
  const box = screen.getByRole('checkbox', { name: /Infer intentions \(windows on GPT-6 Luna/ });
  expect(box).toBeChecked();
  mockPost.mockResolvedValueOnce({ data: { draft: draft() } });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Run steps 2–6' }));
  });
  expect(mockPost).toHaveBeenLastCalledWith('/admin/cohorts/1/letter-drafts/5/run', { intentions: true });
  // Unticked, step 5 is left out.
  fireEvent.click(box);
  expect(box).not.toBeChecked();
  mockPost.mockResolvedValueOnce({ data: { draft: draft({ chain: { done: false, steps: [] } }) } });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Run steps 2–6' }));
  });
  expect(mockPost).toHaveBeenLastCalledWith('/admin/cohorts/1/letter-drafts/5/run', { intentions: false });
});

test('a used account: the sentence to write it by hand, and no step can start', async () => {
  serve();
  await renderScreen();
  await findHandle(draft({ used: { code: 'used', message: 'Someone uses this account. Write this letter by hand.' } }));
  expect(screen.getByText(/Write this letter by hand/)).toBeInTheDocument();
  expect(within(screen.getByTestId('step-load')).getByText('Skipped')).toBeInTheDocument();
  for (const key of ['load', 'tweets', 'profile', 'intentions', 'generate']) {
    expect(within(screen.getByTestId(`step-${key}`)).getByRole('button')).toBeDisabled();
  }
  expect(screen.getByRole('button', { name: 'Run steps 2–6' })).toBeDisabled();
});

test('the review: parts, the model pick chosen, the notes on the right, Save and Generate again', async () => {
  const ready = draft({ state: 'ready', generation: { state: 'ready', estimate_usd: 0.19, cost_usd: 0.18,
    total_cost_usd: 0.18, generated_at: '2026-12-07T10:00:00Z', error: null }, review: review() });
  serve([{ id: 5, handle: 'Rowan_K', state: 'ready' }], ready);
  await renderScreen();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: /@Rowan_K/ }));
  });
  expect(screen.getByLabelText(/For you, public/)).toHaveValue('@Rowan_K, you build boats.');
  expect(screen.getByLabelText('Question 2')).toHaveValue('Whom do you build for?');
  expect(screen.getByRole('radio', { name: /Use question 2 \(the model's pick\)/ })).toBeChecked();
  expect(screen.getByText('NOTES SECTION')).toBeInTheDocument();
  expect(screen.getByText('It reads as one letter.')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Generate again (about $0.19)' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();

  fireEvent.change(screen.getByLabelText('Question 3'), { target: { value: 'My own question?' } });
  fireEvent.click(screen.getByRole('radio', { name: /Use question 3/ }));
  mockPut.mockResolvedValueOnce({ data: { draft: { ...ready, review: review({
    questions: ['What does the next boat teach?', 'Whom do you build for?', 'My own question?'],
    chosen: 2, edited_at: '2026-12-07T10:05:00Z' }) } } });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  });
  expect(mockPut).toHaveBeenCalledWith('/admin/cohorts/1/letter-drafts/5', expect.objectContaining({
    questions: ['What does the next boat teach?', 'Whom do you build for?', 'My own question?'],
    chosen: 2,
  }));
  expect(screen.getByText(/Your edits, saved/)).toBeInTheDocument();
});

test("the preview gets the draft's own cards from the founder's route", async () => {
  const ready = draft({ generation: { state: 'ready', estimate_usd: 0.17, error: null }, review: review() });
  serve([{ id: 5, handle: 'Rowan_K' }], ready);
  const seen = [];
  const Preview = ({ letter }) => { seen.push(letter); return <div data-testid="preview">{letter}</div>; };
  await renderScreen({ Preview });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: /@Rowan_K/ }));
  });
  expect(mockGet).not.toHaveBeenCalledWith('/admin/cohorts/1/letter-drafts/5/previews');
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Preview the letter page' }));
  });
  expect(mockGet).toHaveBeenCalledWith('/admin/cohorts/1/letter-drafts/5/previews');
  expect(screen.getByTestId('preview')).toHaveTextContent('@Rowan_K, you build boats.');
  expect(screen.getByTestId('preview').closest('.loore-letter-draft-preview')).not.toBeNull();
});

test("an opening that differs from the cohort's template can be replaced by it", async () => {
  const ready = draft({ generation: { state: 'ready', estimate_usd: 0.17, error: null }, review: review() });
  serve([{ id: 5, handle: 'Rowan_K' }], ready);
  await act(async () => {
    render(<LetterDrafts cohort={{ ...COHORT, about: 'Dear @[handle], the new opening.' }} />);
  });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: /@Rowan_K/ }));
  });
  expect(screen.getByLabelText('The opening')).toHaveValue('Dear @Rowan_K,');
  fireEvent.click(screen.getByRole('button', { name: "Use the cohort's template" }));
  expect(screen.getByLabelText('The opening')).toHaveValue('Dear @Rowan_K, the new opening.');
  expect(screen.queryByRole('button', { name: "Use the cohort's template" })).toBeNull();
});

test("a refused run's text shows beside the draft, which stays", async () => {
  const kept = draft({ generation: { state: 'failed', estimate_usd: 0.17,
    error: 'The model declined to write the draft.', unused_output: 'I WILL NOT' }, review: review() });
  serve([{ id: 5, handle: 'Rowan_K' }], kept);
  await renderScreen();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: /@Rowan_K/ }));
  });
  expect(screen.getByTestId('unused-output')).toHaveTextContent('I WILL NOT');
  expect(screen.getByTestId('raw-output')).toHaveTextContent('RAW OUTPUT TEXT');
  expect(screen.getByLabelText(/For you, public/)).toHaveValue('@Rowan_K, you build boats.');
  expect(screen.getByText('The model declined to write the draft.')).toBeInTheDocument();
});

test('an output that could not be read: the raw text shows and the fields are empty', async () => {
  const bad = draft({ generation: { state: 'ready', estimate_usd: 0.17, error: null },
    review: review({ letter_found: false, problems: ['no public block'], raw: 'SOMETHING ELSE',
      parts: { opening: '', public: '', covered: '', closing: '' }, questions: [], chosen: null,
      model_pick: null, pick_note: '', sections: {} }) });
  serve([{ id: 5, handle: 'Rowan_K' }], bad);
  await renderScreen();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: /@Rowan_K/ }));
  });
  expect(screen.getByText(/could not be read into the letter's parts/)).toBeInTheDocument();
  expect(screen.getByTestId('raw-output')).toHaveTextContent('SOMETHING ELSE');
  expect(screen.getByLabelText(/For you, public/)).toHaveValue('');
  // No question chosen: no Submit, and the reason beside it.
  expect(screen.queryByRole('radio', { name: /No prepared question/ })).toBeNull();
  expect(screen.getByRole('button', { name: 'Submit: make the invitation' })).toBeDisabled();
  expect(screen.getByText('Choose one of the questions.')).toBeInTheDocument();
});

test('submit shows the link to send and says Loore sends nothing', async () => {
  const ready = draft({ generation: { state: 'ready', estimate_usd: 0.17, error: null }, review: review() });
  serve([{ id: 5, handle: 'Rowan_K' }], ready);
  const onSubmitted = jest.fn();
  await renderScreen({ onSubmitted });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: /@Rowan_K/ }));
  });
  mockPost.mockResolvedValueOnce({ data: { draft: { ...ready,
    invitation: { id: 3, link: '/invitation/abc123', state: 'invited' } } } });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Submit: make the invitation' }));
  });
  expect(mockPost).toHaveBeenLastCalledWith('/admin/cohorts/1/letter-drafts/5/submit');
  expect(screen.getByText(/Loore sends nothing: send this link yourself/)).toBeInTheDocument();
  expect(screen.getByText(`${window.location.origin}/invitation/abc123`)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Copy link' })).toBeInTheDocument();
  expect(onSubmitted).toHaveBeenCalled();
});

test('no Submit while the intentions step runs, with the reason beside the button', async () => {
  const inferring = draft({ generation: { state: 'ready', estimate_usd: 0.17, error: null }, review: review(),
    steps: { ...draft().steps, intentions: { state: 'running', path: 'windows', phase: 'windows' } } });
  serve([{ id: 5, handle: 'Rowan_K' }], inferring);
  await renderScreen();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: /@Rowan_K/ }));
  });
  expect(screen.getByRole('button', { name: 'Submit: make the invitation' })).toBeDisabled();
  expect(screen.getByText('The intentions are being inferred: Submit waits until the step ends.'))
    .toBeInTheDocument();
});

test('Generate again: the screen asks again while it runs and fills the fields with the new draft', async () => {
  jest.useFakeTimers();
  try {
    const first = draft({ generation: { state: 'ready', estimate_usd: 0.17, error: null,
      generated_at: '2026-12-07T10:00:00Z' }, review: review() });
    serve([{ id: 5, handle: 'Rowan_K' }], first);
    await renderScreen();
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /@Rowan_K/ }));
    });
    const running = { ...first, generation: { ...first.generation, state: 'generating' } };
    mockPost.mockResolvedValueOnce({ data: { draft: running } });
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Generate again (about $0.17)' }));
    });
    expect(mockPost).toHaveBeenLastCalledWith('/admin/cohorts/1/letter-drafts/5/steps/generate', undefined);
    // No Submit while the new draft's batch is out.
    expect(screen.getByRole('button', { name: 'Submit: make the invitation' })).toBeDisabled();
    expect(screen.getByText(/Submit waits until it arrives/)).toBeInTheDocument();
    const second = { ...first, generation: { ...first.generation, generated_at: '2026-12-07T11:00:00Z' },
      review: review({ parts: { ...review().parts, public: '@Rowan_K, THE NEW DRAFT.' } }) };
    serve([{ id: 5, handle: 'Rowan_K' }], second);
    await act(async () => {
      jest.advanceTimersByTime(5000);
    });
    expect(screen.getByLabelText(/For you, public/)).toHaveValue('@Rowan_K, THE NEW DRAFT.');
  } finally {
    jest.useRealTimers();
  }
});

test('a newer draft after his edits is offered in a dialog, never taken silently', async () => {
  const edited = draft({ generation: { state: 'ready', estimate_usd: 0.17, error: null },
    review: review({ edited_at: '2026-12-07T10:00:00Z', newer_output: true }) });
  serve([{ id: 5, handle: 'Rowan_K' }], edited);
  await renderScreen();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: /@Rowan_K/ }));
  });
  expect(screen.getByText(/A newer draft arrived after your edits/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Use the newer draft' }));
  const dialog = screen.getByRole('dialog');
  mockDelete.mockResolvedValueOnce({ data: { draft: { ...edited, review: review() } } });
  await act(async () => {
    fireEvent.click(within(dialog).getByRole('button', { name: 'Use the newer draft' }));
  });
  expect(mockDelete).toHaveBeenCalledWith('/admin/cohorts/1/letter-drafts/5/edits');
});

test('8. the first message: Draft it asks the server, its state shows, and it is in the field', async () => {
  const drafted = 'Welcome, Rowan. Only you read this. Whom do you build for?';
  const ready = draft({
    generation: { state: 'ready', estimate_usd: 0.17, cost_usd: 0.18, total_cost_usd: 0.18,
      generated_at: '2026-12-07T10:00:00Z', error: null },
    review: review({ first_message: '', first_message_at: null }),
  });
  const listed = [{ id: 5, x_handle: 'rowan_k', handle: 'Rowan_K', state: 'ready', submitted: false }];
  serve(listed, ready);
  await renderScreen();
  await findHandle(ready);
  // Without a first message there is no Submit.
  expect(screen.getByRole('button', { name: 'Submit: make the invitation' })).toBeDisabled();
  expect(screen.getByText('Write the first message of their reflection, or have it drafted.')).toBeInTheDocument();
  expect(screen.getByLabelText('The first message of their reflection')).toHaveValue('');
  const drafting = { ...ready, first_message_job: { id: 3, state: 'drafting', model: 'claude-opus-5.5' } };
  mockPost.mockResolvedValueOnce({ data: { job: drafting.first_message_job } });
  serve(listed, drafting);
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Draft it' }));
  });
  expect(mockPost).toHaveBeenCalledWith('/admin/cohorts/1/first-message', { letter_draft_id: 5 });
  expect(screen.getByRole('button', { name: 'Drafting…' })).toBeDisabled();
  expect(isWorking(drafting)).toBe(true);
  // The server put the text on the draft: the field shows it.
  const done = {
    ...ready,
    review: review({ first_message: drafted, first_message_at: '2026-12-07T10:05:00Z' }),
    first_message_job: { id: 3, state: 'done', model: 'claude-opus-5.5', cost_usd: 0.04 },
  };
  serve(listed, done);
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: /^@Rowan_K · draft/ }));
  });
  expect(screen.getByLabelText('The first message of their reflection')).toHaveValue(drafted);
  expect(screen.getByText('Drafted by claude-opus-5.5, $0.04, on their account.')).toBeInTheDocument();
  // This message holds the chosen question itself: pointed out, and not
  // for a question it does not hold.
  expect(screen.getByText(/The first message contains the question/)).toBeInTheDocument();
  fireEvent.click(screen.getByLabelText(/Use question 3/));
  expect(screen.queryByText(/The first message contains the question/)).toBeNull();
});
