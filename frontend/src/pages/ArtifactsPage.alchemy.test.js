// My instructions (Alchemical Mode, A.230) is an ordinary artifact. A line
// the guide wrote on the person's word is named in words on the page and in
// its history, never by the server's name for the writer ("alchemy").
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import api from '../api';
import ArtifactsPage from './ArtifactsPage';

jest.mock('../components/IntentionsView', () => () => null);
jest.mock('../components/ArtifactsNav', () => () => null);
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: jest.fn(), post: jest.fn(), put: jest.fn(), patch: jest.fn(), delete: jest.fn(),
  },
}));
jest.mock('../contexts/ToastContext', () => ({ useToast: () => ({ addToast: jest.fn() }) }));

test('who wrote My instructions is said in words', async () => {
  const artifact = {
    id: 5, kind: 'my-instructions', title: 'My instructions', content: '- Slow is enough.',
    description: 'What Ana understood', generated_by: 'alchemy', tokens_used: 0,
    created_at: '2026-12-19T10:00:00Z', privacy_level: 'private', ai_usage: 'chat', deletable: true,
  };
  api.post.mockResolvedValue({ data: {} });
  api.get.mockImplementation((url) => {
    if (url === '/artifacts') return Promise.resolve({ data: { artifacts: [artifact], deleted_kinds: [] } });
    if (url === '/artifacts/my-instructions/versions') {
      return Promise.resolve({ data: { versions: [{ ...artifact, version_number: 1 }] } });
    }
    return Promise.resolve({ data: { artifact } });
  });
  render(
    <MemoryRouter initialEntries={['/artifacts/my-instructions']}>
      <Routes><Route path="/artifacts/:kind" element={<ArtifactsPage />} /></Routes>
    </MemoryRouter>);
  expect(await screen.findByText(/last updated by Loore, in a session/)).toBeInTheDocument();
  fireEvent.click(await screen.findByText('history'));
  expect(await screen.findByText(/· Loore, in a session/)).toBeInTheDocument();
  expect(document.body.textContent).not.toMatch(/alchemy/);
});
