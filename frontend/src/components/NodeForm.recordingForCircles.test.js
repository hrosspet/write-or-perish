// A recording that waits in the form's place, one level chosen here and another
// one it was made with or got elsewhere: the stricter one counts, and for Circles
// the people kept in this browser for the place are named before Send.
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({
    user: { id: 1, username: 'anna', default_ai_usage: 'chat', default_privacy_level: 'private', circles_enabled: true, craft_mode: true },
  }),
}));
const mockToast = jest.fn();
jest.mock('../contexts/ToastContext', () => ({ useToast: () => ({ addToast: mockToast }) }));
jest.mock('./StreamingMicButton', () => ({ __esModule: true, default: () => null }));
const mockGet = jest.fn();
const mockPost = jest.fn();
const mockPut = jest.fn();
const mockDelete = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...a) => mockGet(...a), post: (...a) => mockPost(...a),
    put: (...a) => mockPut(...a), delete: (...a) => mockDelete(...a),
  },
}));

import React, { createRef } from 'react';
import { cleanup, render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import NodeForm from './NodeForm';

const CIRCLES = { circles: [
  { id: 1, name: 'Close friends', members: [{ username: 'ben' }], shared_count: 1 },
  { id: 2, name: 'Family', members: [{ username: 'cara' }], shared_count: 1 },
] };
const MEMBERS = { 1: 'ben', 2: 'cara' };
const heard = () => act(async () => { await new Promise((done) => { setTimeout(done, 900); }); });

let answer; // of GET /drafts/, or { status: 404, data }
let status;
let posts;
beforeEach(() => {
  localStorage.clear();
  answer = null; status = null; posts = [];
  [mockGet, mockPost, mockPut, mockDelete, mockToast].forEach((m) => m.mockReset());
  mockDelete.mockResolvedValue({ data: {} });
  mockPut.mockImplementation((url, body) => { posts.push({ url: `PUT ${url}`, body }); return Promise.resolve({ data: { id: 41 } }); });
  mockGet.mockImplementation((url) => {
    if (url === '/circles') return Promise.resolve({ data: CIRCLES });
    if (url.includes('/status')) return Promise.resolve({ data: status });
    if (answer && url.startsWith('/drafts/?')) return Promise.resolve({ data: answer });
    return Promise.reject({ response: { status: 404, data: {} } });
  });
  mockPost.mockImplementation((url, body) => {
    if (url === '/circles/audience-preview') {
      return Promise.resolve({ data: { readers: (body.circle_ids || []).map((id) => MEMBERS[id]) } });
    }
    if (url === '/drafts/') return Promise.resolve({ data: { id: 3, updated_at: '2026-12-25T00:20:00' } });
    if (url.includes('/transcribe-remaining') || url.includes('/settings')) return Promise.resolve({ data: {} });
    posts.push({ url, body });
    return Promise.resolve({ data: { id: 41, user_node_id: 41, tip_id: 41, audience_set: false } });
  });
  jest.spyOn(console, 'error').mockImplementation(() => {});
});
afterEach(() => { cleanup(); console.error.mockRestore(); });

const show = (props) => {
  const ref = createRef();
  render(<MemoryRouter><NodeForm ref={ref} parentId={null} onSuccess={jest.fn()} {...props} /></MemoryRouter>);
  return ref;
};
const keep = (place, circleIds) => localStorage.setItem(`loore_draft_readers:${place}`,
  JSON.stringify({ user: 1, circleIds, namesText: '', threadOnly: false, sharePath: false }));
const names = (who) => !!screen.queryByText(new RegExp(`@${who} can read this`));
const result = () => ({
  ben: names('ben'), cara: names('cara'),
  sent: posts.filter((p) => p.body && ('privacy_level' in p.body || p.url.startsWith('PUT')))
    .map((p) => [p.url, p.body.privacy_level, p.body.circle_ids]),
});

const level = (label) => fireEvent.click(screen.getByRole('button', { name: label }));
const on = () => ['Only me', 'Circles', 'Everyone'].filter((name) =>
  screen.queryAllByRole('button', { name }).some((b) => b.getAttribute('aria-pressed') === 'true'));
const recording = (recorded, more) => ({
  id: 9, content: '', session_id: 'rec', has_stored_chunks: true, updated_at: '2026-12-25T06:20:00',
  privacy_level: recorded.privacy_level === 'circles' ? 'circles' : null, ai_usage: null, recorded, ...more });
const press = async () => {
  fireEvent.click(await screen.findByRole('button', { name: /Recover/ }));
};
const inBox = async (text = 'Spoken words.') => {
  await waitFor(() => expect(screen.getAllByRole('textbox')[0].value).toMatch(text), { timeout: 6000 });
  await heard();
};
const send = async (ref) => { await act(async () => { await ref.current.submit(); }); await heard(); };
const sentAs = () => result().sent.map(([url, privacy, people]) => [url.replace(/.*\//, ''), privacy, people]);
const circles = { privacy_level: 'circles', ai_usage: 'chat' };
const open = { privacy_level: 'public', ai_usage: 'chat' };
const done = (recorded) => { status = { streaming_status: 'completed', content: 'Spoken words.', recorded }; };

describe('Everyone chosen here', () => {
  test.each([
    ['Circles all along', circles],
    ['Circles since it was offered', open],
    ['Circles all along, once more', circles],
    ['Circles since it was offered, once more', open],
  ])('the recording: %s. It ends at Circles, its people named before Send', async (_, offered) => {
    keep('new', [1]);
    answer = recording(offered);
    const ref = show({});
    await screen.findByRole('button', { name: /Recover/ });
    level('Everyone');
    expect(on()).toEqual(['Everyone']);
    done(circles);
    await press();
    await inBox();
    await screen.findByText(/@ben can read this/);
    // The names are on the screen; the form hears of them with the next render,
    // and a Send before that says "Check the names above".
    await heard();
    expect(on()).toEqual(['Circles']);
    expect(posts).toEqual([]);
    await send(ref);
    const page = document.body.textContent.match(/The readers[^.]*\.|No other user could[^.]*\.|Check[^.]*\./g);
    await waitFor(() => expect({ page, sent: sentAs() }).toEqual({ page: null,
      sent: [['save-as-node', 'circles', undefined], ['audience', undefined, [1]]] }), { timeout: 5000 });
  }, 20000);

  test('no people kept: Send asks, nothing is sent', async () => {
    answer = recording(circles);
    const ref = show({});
    await screen.findByRole('button', { name: /Recover/ });
    level('Everyone');
    done(circles);
    await press();
    await inBox();
    expect(on()).toEqual(['Circles']);
    await send(ref);
    expect(result()).toEqual({ ben: false, cara: false, sent: [] });
    expect(document.body.textContent).toMatch(/No other user could read this entry yet/);
  }, 20000);

  test('after Recover was pressed, and Circles elsewhere after that', async () => {
    keep('new', [1]);
    answer = recording(open);
    show({});
    status = { streaming_status: 'recording', content: '' };
    await press();
    await heard();
    level('Everyone');
    done(circles);
    await inBox();
    await screen.findByText(/@ben can read this/);
    expect(on()).toEqual(['Circles']);
  }, 20000);

  test('beside a text typed here: Circles, and the kept people are not chosen by themselves', async () => {
    keep('new', [1]);
    answer = recording(circles);
    const ref = show({});
    await screen.findByRole('button', { name: /Recover/ });
    level('Everyone');
    fireEvent.change(screen.getAllByRole('textbox')[0], { target: { value: 'For everyone.' } });
    done(circles);
    await press();
    await inBox(/For everyone\.\s+Spoken words\./);
    expect(on()).toEqual(['Circles']);
    await send(ref);
    expect(result()).toEqual({ ben: false, cara: false, sent: [] });
  }, 20000);
});

test('Only me chosen here, Circles elsewhere: Only me, also when the server did not take it', async () => {
  keep('new', [1]);
  answer = recording(circles);
  const ref = show({});
  await screen.findByRole('button', { name: /Recover/ });
  level('Circles');
  level('Only me');
  done(circles);
  await press();
  await inBox();
  expect(on()).toEqual(['Only me']);
  await send(ref);
  expect(sentAs()).toEqual([['save-as-node', 'private', undefined]]);
}, 20000);

test('Circles chosen here with other people: they stay', async () => {
  keep('new', [1]);
  answer = recording(circles);
  show({});
  await screen.findByRole('button', { name: /Recover/ });
  level('Circles');
  fireEvent.click(await screen.findByRole('button', { name: 'Family' }));
  done(circles);
  await press();
  await inBox();
  await screen.findByText(/@cara can read this/);
  expect(names('ben')).toBe(false);
}, 20000);

test('Chat chosen here, None elsewhere: None', async () => {
  answer = recording({ privacy_level: 'private', ai_usage: 'chat' });
  const ref = show({});
  await screen.findByRole('button', { name: /Recover/ });
  const select = screen.getAllByRole('combobox').find((s) => [...s.options].some((o) => o.value === 'none'));
  fireEvent.change(select, { target: { value: 'none' } });
  fireEvent.change(select, { target: { value: 'chat' } });
  done({ privacy_level: 'private', ai_usage: 'none' });
  await press();
  await inBox();
  await send(ref);
  const body = posts.find((p) => /save-as-node/.test(p.url)).body;
  expect([body.privacy_level, body.ai_usage]).toEqual(['private', 'none']);
}, 20000);
