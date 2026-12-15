// A prompt the server marks as not editable (first letters' reflection
// prompt, `editable: false`) is read only: its version line opens no
// editor and its history offers no revert. Any other prompt as before.
const mockGet = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...a) => mockGet(...a),
    put: jest.fn(),
    post: jest.fn(),
  },
}));
jest.mock('../components/MarkdownBody', () => ({ children }) => <div>{children}</div>);
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: jest.fn() }),
}));

import React from 'react';
import { render, screen, act, fireEvent } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import PromptDetailPage from './PromptDetailPage';

const prompt = (editable) => ({
  id: 3, prompt_key: 'cohort_first_reflection', title: 'First reflection',
  content: 'The prompt text.', generated_by: 'cohort', created_at: '2026-12-07T10:00:00Z',
  version_number: 1, default_updated: false, editable,
});

async function renderAt(data) {
  mockGet.mockReset().mockResolvedValue({ data: { prompt: data } });
  await act(async () => {
    render(
      <MemoryRouter initialEntries={['/prompts/cohort_first_reflection']}>
        <Routes>
          <Route path="/prompts/:promptKey" element={<PromptDetailPage />} />
        </Routes>
      </MemoryRouter>,
    );
  });
}

test('a prompt that is not editable opens no editor', async () => {
  await renderAt(prompt(false));
  const version = screen.getByRole('button', { name: /v1/ });
  expect(version).toBeDisabled();
  fireEvent.click(version);
  expect(screen.queryByRole('textbox')).toBeNull();
  expect(screen.getByText('The prompt text.')).toBeInTheDocument();
});

test('an editable prompt still opens its editor', async () => {
  await renderAt(prompt(true));
  fireEvent.click(screen.getByRole('button', { name: /v1/ }));
  expect(screen.getByRole('textbox')).toHaveValue('The prompt text.');
});
