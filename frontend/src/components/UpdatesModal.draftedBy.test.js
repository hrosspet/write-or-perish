// "Drafted by" under a poll's AI draft names the model that wrote it (the
// server's generated_by_name; the first-visit stories, 2026-12-14), not
// the model a new draft would use now (draft_terms.model). Only without a
// stored name does it say the latter.
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: jest.fn(() => new Promise(() => {})),
    post: jest.fn(() => new Promise(() => {})),
    put: jest.fn(() => new Promise(() => {})),
  },
}));
jest.mock('./MarkdownBody', () => ({ children }) => <div>{children}</div>);
jest.mock('../hooks/useIsMobile', () => ({ useIsMobile: () => false }));

import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import UpdatesModal from './UpdatesModal';

const poll = (response) => ({
  id: 3, question: "What's missing in Loore?", created_at: '2026-12-01T10:00:00Z',
  draft_terms: { model: 'Model Now', data_source: 'derived' },
  response,
});

const show = (response) => render(
  <MemoryRouter>
    <UpdatesModal data={{ changelog: [], notifications: [], polls: [poll(response)] }}
      onClose={jest.fn()} />
  </MemoryRouter>,
);

test('a draft names the model that wrote it', () => {
  show({
    status: 'draft', content: 'An AI draft.', generated_by: 'model-then',
    generated_by_name: 'Model Then',
  });
  expect(screen.getByText(/Drafted by Model Then from your profile/)).toBeInTheDocument();
  expect(screen.queryByText(/Drafted by Model Now/)).toBeNull();
  // Asking for a new draft still names the model it would use.
  expect(screen.getByText(/If you ask for a draft, Model Now will/)).toBeInTheDocument();
});

test('without a stored name: the model a draft would use now, as before', () => {
  show({ status: 'draft', content: 'An AI draft.', generated_by: 'model-then' });
  expect(screen.getByText(/Drafted by Model Now from your profile/)).toBeInTheDocument();
});

test('a hand-written answer says nothing about a model', () => {
  show({ status: 'draft', content: 'My own words.', generated_by: null, generated_by_name: null });
  expect(screen.queryByText(/Drafted by/)).toBeNull();
});
