jest.mock('../api', () => ({ get: jest.fn(), post: jest.fn() }));
const mockToast = jest.fn();
jest.mock('../contexts/ToastContext', () => ({ useToast: () => ({ addToast: mockToast }) }));

import React from 'react';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import api from '../api';
import SaveLinkField, {
  ALREADY_SAVED_MESSAGE, SAVED_MESSAGE, SAVED_WITHOUT_TEXT_MESSAGE,
  UNREACHABLE_MESSAGE, X_BOOKMARKS_NOTE, linkFromShare,
} from './SaveLinkField';

const LINK = 'https://example.com/essay';
const item = { id: 7, title: 'An essay', preview: 'Text', source: 'web_clip' };

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

const field = () => screen.getByRole('textbox', { name: 'Paste a link' });
const type = (value) => fireEvent.change(field(), { target: { value } });
const submit = () => fireEvent.submit(screen.getByTestId('save-link'));

beforeEach(() => {
  api.get.mockReset();
  api.post.mockReset();
  mockToast.mockReset();
  api.get.mockResolvedValue({ data: { connected: false, revoked: false } });
});

test('Save is off until there is a link', async () => {
  render(<SaveLinkField />);
  const button = screen.getByRole('button', { name: 'Save' });
  expect(button).toBeDisabled();
  type(LINK);
  expect(button).not.toBeDisabled();
  await waitFor(() => expect(api.get).toHaveBeenCalled());
});

test('Enter saves; while saving the button says so and the field waits', async () => {
  const pending = deferred();
  api.post.mockReturnValue(pending.promise);
  const onSaved = jest.fn();
  render(<SaveLinkField onSaved={onSaved} />);
  type(`  ${LINK} `);
  submit();
  expect(api.post).toHaveBeenCalledWith('/external/save-link', { url: LINK });
  expect(screen.getByRole('button', { name: 'Saving…' })).toBeDisabled();
  expect(field()).toBeDisabled();
  await act(async () => {
    pending.resolve({ data: { created: true, id: 7, text_missing: false, item } });
  });
  expect(mockToast).toHaveBeenCalledWith(SAVED_MESSAGE, 3000);
  expect(onSaved).toHaveBeenCalledWith(item, expect.objectContaining({ id: 7 }));
  expect(field()).toHaveValue('');
  expect(field()).not.toBeDisabled();
});

test('Cmd+Enter saves too', async () => {
  api.post.mockResolvedValue({ data: { created: true, id: 7, item } });
  render(<SaveLinkField />);
  type(LINK);
  fireEvent.keyDown(field(), { key: 'Enter', metaKey: true });
  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1));
});

test('a page Loore could not read is saved and said so', async () => {
  api.post.mockResolvedValue({
    data: { created: true, id: 7, text_missing: true, reason: 'too_short', item },
  });
  render(<SaveLinkField />);
  type(LINK);
  submit();
  await waitFor(() => expect(mockToast).toHaveBeenCalledWith(SAVED_WITHOUT_TEXT_MESSAGE, 6000));
});

test('a link already saved says so and hands the reference over', async () => {
  api.post.mockResolvedValue({ data: { created: false, updated: false, id: 7, item } });
  const onAlreadySaved = jest.fn();
  const onSaved = jest.fn();
  render(<SaveLinkField onSaved={onSaved} onAlreadySaved={onAlreadySaved} />);
  type(LINK);
  submit();
  await waitFor(() => expect(mockToast).toHaveBeenCalledWith(ALREADY_SAVED_MESSAGE, 3000));
  expect(onAlreadySaved).toHaveBeenCalledWith(item, expect.objectContaining({ id: 7 }));
  expect(onSaved).not.toHaveBeenCalled();
});

test.each([
  [{ created: true, text_missing: true, source: 'twitter_bookmark' },
    'Saved the link. Loore could not read this tweet; open it to paste the text.'],
  [{ created: false, updated: true, text_missing: false, source: 'web_clip' },
    'Saved. The text is in now.'],
  [{ created: false, updated: false, text_missing: true, source: 'web_clip' },
    'Already in your references. Loore still could not read this page; open it to paste the text.'],
  [{ created: false, updated: false, text_missing: true, source: 'twitter_bookmark' },
    'Already in your references. Loore still could not read this tweet; open it to paste the text.'],
])('saving again or a tweet says what happened (%#)', async (answer, toast) => {
  api.post.mockResolvedValue({ data: { id: 7, item, ...answer } });
  render(<SaveLinkField />);
  type(LINK);
  submit();
  await waitFor(() => expect(mockToast).toHaveBeenCalledWith(toast, expect.any(Number)));
});

test.each([
  ['not_a_link', 'That is not a link. Paste an address that starts with https://.'],
  ['not_public', 'Loore could not open that address as a public web page. Check the link.'],
  ['too_many_clips', 'You saved many pages today. Please try again tomorrow'],
  ['save_in_progress', 'A link is still being saved. Try again in a moment.'],
  ['busy', 'Loore is busy saving other links. Try again in a moment.'],
])('a refusal (%s) stays under the field until the link changes', async (code, error) => {
  api.post.mockRejectedValue({ response: { status: 400, data: { code, error } } });
  render(<SaveLinkField />);
  type('http://10.0.0.1/admin');
  submit();
  const alert = await screen.findByRole('alert');
  expect(alert).toHaveTextContent(/[.!?]$/.test(error) ? error : `${error}.`);
  expect(alert.textContent).not.toMatch(/sorry/i);
  expect(field()).toHaveValue('http://10.0.0.1/admin');
  expect(mockToast).not.toHaveBeenCalled();
  type('https://example.com/');
  expect(screen.queryByRole('alert')).toBeNull();
});

test('no answer at all says Loore could not be reached', async () => {
  api.post.mockRejectedValue(new Error('Network Error'));
  render(<SaveLinkField />);
  type(LINK);
  submit();
  expect(await screen.findByRole('alert')).toHaveTextContent(UNREACHABLE_MESSAGE);
});

test('the note on X bookmarks shows only with X connected', async () => {
  const { unmount } = render(<SaveLinkField />);
  await waitFor(() => expect(api.get).toHaveBeenCalledWith('/external/twitter/status'));
  expect(screen.queryByText(X_BOOKMARKS_NOTE)).toBeNull();
  unmount();
  api.get.mockResolvedValue({ data: { connected: true, revoked: false, handle: 'jane' } });
  render(<SaveLinkField />);
  expect(await screen.findByText(X_BOOKMARKS_NOTE)).toBeInTheDocument();
});

test('a revoked X connection shows no note', async () => {
  api.get.mockResolvedValue({ data: { connected: true, revoked: true } });
  render(<SaveLinkField />);
  await waitFor(() => expect(api.get).toHaveBeenCalled());
  expect(screen.queryByText(X_BOOKMARKS_NOTE)).toBeNull();
});

test('a shared link only fills the field', async () => {
  render(<SaveLinkField initialUrl={LINK} />);
  expect(field()).toHaveValue(LINK);
  await waitFor(() => expect(api.get).toHaveBeenCalled());
  expect(api.post).not.toHaveBeenCalled();
});

test('the link is found in what a share sends', () => {
  expect(linkFromShare(`?save=${encodeURIComponent(LINK)}`)).toBe(LINK);
  expect(linkFromShare(`?text=${encodeURIComponent(`Look at this ${LINK}.`)}`)).toBe(LINK);
  expect(linkFromShare(`?title=Essay&text=${encodeURIComponent(LINK)}`)).toBe(LINK);
  const wiki = 'https://en.wikipedia.org/wiki/Foo_(bar)';
  expect(linkFromShare(`?save=${encodeURIComponent(wiki)}`)).toBe(wiki);
  expect(linkFromShare('?title=Nothing+here')).toBe('');
  expect(linkFromShare('')).toBe('');
});
