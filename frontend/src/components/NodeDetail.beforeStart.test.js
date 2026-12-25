// The first reflection's thread before the free days start (#849), with
// Glean's three sources on for everyone, as from the launch. There the
// server refuses everything but a short list (backend/utils/free_period.py,
// _ALWAYS_EXACT and _NODE_METHODS), and api.js makes the dialog that starts
// the days out of a refusal. So whatever the page asks for by itself has to
// be on that list, or the dialog lies over the reflection with nobody having
// pressed anything. Pressing Glean does open it. The real api.js, with an
// answer in place of the server.
let mockUser = null;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser, setUser: () => {} }),
}));
jest.mock('../contexts/ToastContext', () => {
  const toasts = { addToast: () => {}, removeToast: () => {} };
  return { useToast: () => toasts };
});
// A player with nothing in it: its state is empty, its functions do nothing.
jest.mock('../contexts/AudioContext', () => {
  const nothing = () => {};
  const player = new Proxy({}, {
    get: (_, name) => (/^(is|current|waiting|queue)/.test(name) ? null : nothing),
  });
  return { useAudio: () => player, useOptionalAudio: () => null };
});
jest.mock('../hooks/useSSE', () => {
  const stream = { disconnect: () => {} };
  return { useLlmTextStream: () => ({ text: '', done: false }), useTTSStreamSSE: () => stream };
});
jest.mock('./StreamingMicButton', () => ({ __esModule: true, default: () => null }));
jest.mock('./MarkdownBody', () => ({ children }) => <div>{children}</div>);
jest.mock('./QuotedContent', () => ({ content }) => <div>{content}</div>);

import React from 'react';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import api from '../api';
import { FREE_PERIOD_EVENT } from '../utils/freePeriod';
import NodeDetailWrapper from './NodeDetailWrapper';

const mara = {
  id: 1, username: 'mara', approved: true, craft_mode: false, is_admin: false,
  terms_up_to_date: true, default_ai_usage: 'chat',
  subscription: { state: 'none', ai_replies: true },
  cohort: { role: 'invited', code: 'abc' },
  free_period: {
    state: 'not_started', days: 14, started_at: null, ends_at: null,
    ending_soon: false, price: null,
    paths: { letter: '/invitation/abc', reflection: '/node/4' },
  },
  glean_enabled: true, glean_source: 'people',
  glean_sources: [
    { key: 'people', name: 'People' }, { key: 'news', name: 'News' },
    { key: 'world_risks', name: 'World risks' },
  ],
};

const own = (id, content, more) => ({
  id, content, username: 'mara', user: { id: 1, username: 'mara' }, user_id: 1,
  node_type: 'user', ai_usage: 'chat', privacy_level: 'private', child_count: 1, ...more,
});
const said = (id, content, more) => ({
  id, content, node_type: 'llm', llm_model: 'gpt-6-luna', llm_task_status: 'completed',
  user: { id: 9, username: 'gpt-6-luna' }, user_id: 9, parent_user_id: 1,
  ai_usage: 'chat', privacy_level: 'private', child_count: 1, ...more,
});
const PROMPT = own(1, 'You are talking with Mara.', {
  is_system_prompt: true, prompt_key: 'cohort_first_reflection', prompt_title: 'First reflection',
});
const THREAD = [PROMPT, said(2, 'Welcome. Are you ready?'), own(3, 'Yes, I am ready.'),
  said(4, 'What would you build if nobody watched?')];
const page = (id) => ({
  ...THREAD[id - 1], ancestors: THREAD.slice(0, id - 1), children: THREAD.slice(id, id + 1),
  child_count: id < 4 ? 1 : 0, in_read_thread: false, read_reply_above: false,
  glean_thread: false, thread_length: null,
});

// What the server leaves open there, with an answer for each.
const OPEN = [
  [/^get \/nodes\/([1-4])$/, (m) => page(Number(m[1]))],
  [/^get \/nodes\/[1-4]\/resolve-quotes$/, () => ({ quotes: {}, external_quotes: {}, has_quotes: false })],
  [/^get \/nodes\/[1-4]\/suggested-model$/, () => ({ suggested_model: 'gpt-6-luna' })],
  [/^get \/nodes\/[1-4]\/(tts-chapters|llm-status|tts-status|audio|audio-chunks)$/, () => ({})],
  [/^get \/nodes\/models$/, () => ({ models: [{ id: 'gpt-6-luna', name: 'GPT-6 Luna' }] })],
  [/^get \/nodes\/default-model$/, () => ({ suggested_model: 'gpt-6-luna' })],
  [/^get \/(tool-approvals|voice\/approval-announcement|voice\/availability)$/, () => ({})],
  [/^get \/(free-period|drafts\/interrupted|export\/profile-progress)$/, () => ({})],
  [/^get \/read\/sources$/, () => ({ sources: [
    { key: 'people', name: 'People', waiting: '1,240 tweets, last day' },
    { key: 'news', name: 'News', waiting: '635 articles, last day' },
    { key: 'world_risks', name: 'World risks', waiting: '410 items from Sentinel' },
  ] })],
];

let asked;
let refused;
let dialog;
beforeEach(() => {
  Element.prototype.scrollIntoView = () => {};
  localStorage.clear();
  mockUser = mara;
  asked = [];
  refused = [];
  dialog = jest.fn();
  window.addEventListener(FREE_PERIOD_EVENT, dialog);
  jest.spyOn(console, 'error').mockImplementation(() => {});
  api.defaults.adapter = async (config) => {
    const call = `${config.method} ${config.url}`;
    asked.push(call);
    const reply = (status, data) => ({ status, data, headers: {}, config, statusText: '' });
    const found = OPEN.map(([path, answer]) => [call.match(path), answer]).find(([m]) => m);
    if (found) return reply(200, found[1](found[0]));
    const noDraft = /^get \/drafts\/\?parent_id=[1-4](&|$)/.test(call);
    if (!noDraft) refused.push(call);
    const error = new Error('refused');
    error.response = noDraft ? reply(404, { error: 'No draft' })
      : reply(402, { error: 'free_period_not_started', message: '' });
    throw error;
  };
});
afterEach(() => {
  window.removeEventListener(FREE_PERIOD_EVENT, dialog);
  console.error.mockRestore();
});

const openReflection = async (id = 4) => {
  render(
    <MemoryRouter initialEntries={[`/node/${id}`]}>
      <Routes>
        <Route path="/node/:id" element={<NodeDetailWrapper />} />
      </Routes>
    </MemoryRouter>,
  );
  await screen.findByRole('button', { name: 'Glean: People' });
  await waitFor(() => expect(asked).toContain('get /read/sources'));
};

test('the thread asks for nothing that opens the dialog, nor does the list of sources', async () => {
  await openReflection();
  fireEvent.click(screen.getByRole('button', { name: /^Glean source:/ }));
  const list = await screen.findByRole('listbox', { name: 'Glean source' });
  expect(await within(list).findByText('410 items from Sentinel')).toBeInTheDocument();
  // Later requests of the page's parts too.
  await new Promise((done) => { setTimeout(done, 100); });
  expect(refused).toEqual([]);
  expect(dialog).not.toHaveBeenCalled();
});

test('a press on Glean opens it', async () => {
  await openReflection();
  fireEvent.click(screen.getByRole('button', { name: 'Glean: People' }));
  await waitFor(() => expect(dialog).toHaveBeenCalledTimes(1));
  // Under the person's own newest entry.
  expect(refused).toEqual(['post /read/from-node/3']);
});
