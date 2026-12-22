// "Think about it in Loore" (docs/INTRODUCTIONS.md): the Write page opened
// from an introduction. The entry is private, the introduction goes with
// it as a reference, and nothing is stored before the entry is sent.
let mockUserCtx;
jest.mock('../contexts/UserContext', () => ({ useUser: () => mockUserCtx }));
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: jest.fn(), removeToast: jest.fn() }),
}));
const mockPost = jest.fn();
const mockGet = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: { get: (...args) => mockGet(...args), post: (...args) => mockPost(...args) },
}));
let mockForm;
jest.mock('../components/NodeForm', () => ({
  __esModule: true,
  default: (props) => { mockForm = props; return null; },
}));

import React from 'react';
import { act, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import WritePage from './WritePage';
import { TEXT } from '../utils/introductions';
import {
  archived, introduction, refused, request,
} from '../utils/introductionsFixtures';

const open = async (path, user = {}, found = { yours: introduction(1) }) => {
  mockUserCtx = {
    user: {
      username: 'ana', has_own_entries: true, introductions_available: true, default_ai_usage: 'chat', ...user,
    },
    markHasOwnEntries: jest.fn(),
  };
  mockGet.mockImplementation((at) => (at === '/introductions/1' && found
    ? Promise.resolve({ data: found }) : Promise.reject(refused(404, 'x'))));
  render(<MemoryRouter initialEntries={[path]}><WritePage /></MemoryRouter>);
  await act(async () => {});
};
const submit = (extra = {}) => mockForm.onSubmitOverride({
  content: 'I would ask first.', privacy_level: 'private', ai_usage: 'chat', ...extra,
});

beforeEach(() => {
  mockPost.mockReset();
  mockGet.mockReset();
  mockPost.mockImplementation((at) => Promise.resolve({ data: at.endsWith('/think') ? { id: 34 } : {} }));
  mockForm = null;
  localStorage.clear();
});

test.each([
  ['the one who searched', { yours: introduction(1) }, 'Intention 1'],
  ['the one who was asked', { theirs: request(1) }, 'Intention 1'],
  ['with somebody of the archive', { yours: archived(1) }, 'Post 1'],
])('a private entry, with the introduction shown under the form: %s', async (_, found, words) => {
  await open('/textmode?introduction=1', {}, found);
  expect(screen.getByRole('heading', { level: 1, name: TEXT.thinkTitle })).toBeInTheDocument();
  expect(screen.getByText(TEXT.thinkNote)).toBeInTheDocument();
  expect(screen.getByText('Why 1')).toBeInTheDocument();
  expect(screen.getByText(words)).toBeInTheDocument();
  expect(screen.getByRole('link', { name: TEXT.thinkBack })).toHaveAttribute('href', '/introductions/1');
  expect(mockForm.initialPrivacyLevel).toBe('private');
  expect(mockForm.hideAudioUpload).toBe(true);
  expect(mockPost).not.toHaveBeenCalled();
});

test('sent, typed or recorded, it quotes the introduction after the words', async () => {
  await open('/textmode?introduction=1');
  await submit();
  expect(mockPost.mock.calls.map(([at]) => at)).toEqual(['/introductions/1/think', '/textmode/start']);
  expect(mockPost.mock.calls[1][1]).toEqual(expect.objectContaining({
    content: 'I would ask first.\n\n{quote_ext:34}', privacy_level: 'private', auto_generate: true,
  }));
  await submit({ streaming_session_id: 'sess-1' });
  expect(mockPost).toHaveBeenLastCalledWith('/drafts/streaming/sess-1/save-as-node',
    expect.objectContaining({ content: 'I would ask first.\n\n{quote_ext:34}', agentic: true }));
});

test('without AI it is a plain private entry with the same reference', async () => {
  await open('/textmode?introduction=1', { default_ai_usage: 'none' });
  expect(screen.getByText(TEXT.thinkNoteAiOff)).toBeInTheDocument();
  await submit({ ai_usage: 'none' });
  expect(mockPost).toHaveBeenLastCalledWith('/nodes/', {
    content: 'I would ask first.\n\n{quote_ext:34}', privacy_level: 'private', ai_usage: 'none',
  });
});

test('gone meanwhile: nothing is sent, and the words can be sent without it', async () => {
  await open('/textmode?introduction=1');
  mockPost.mockRejectedValueOnce(refused(404, 'x', 'gone'));
  await act(async () => { await expect(submit()).rejects.toThrow(TEXT.thinkGone); });
  expect(mockPost).toHaveBeenCalledTimes(1);
  expect(screen.queryByText('Why 1')).toBeNull();
  await submit();
  expect(mockPost).toHaveBeenLastCalledWith('/textmode/start', expect.objectContaining({ content: 'I would ask first.' }));
});

test('an introduction that is not there is said', async () => {
  await open('/textmode?introduction=1', {}, null);
  expect(screen.getByText(TEXT.thinkGone)).toBeInTheDocument();
});

test.each([
  ['without the address', '/textmode', {}],
  ['with something else in it', '/textmode?introduction=x', {}],
  ['for an account without Introductions', '/textmode?introduction=1', { introductions_available: undefined }],
])('%s the page is as it always was', async (_, path, user) => {
  await open(path, user);
  expect(mockGet).not.toHaveBeenCalled();
  expect(screen.queryByText(TEXT.thinkNote)).toBeNull();
  expect(mockForm.initialPrivacyLevel).toBeUndefined();
  expect(mockForm.placeholder).toBe("Type what's on your mind…");
  await submit();
  expect(mockPost).toHaveBeenCalledTimes(1);
  expect(mockPost.mock.calls[0][1].content).toBe('I would ask first.');
});
