// An artifact with several checklist rows that say the same thing: a tick or
// the row "+" changes only the row that was clicked (Peter, 2026-12-08). The
// artifact renders through the real MarkdownBody and react-markdown.
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import api from '../api';
import ArtifactsPage from './ArtifactsPage';

jest.mock('../components/IntentionsView', () => () => null);
jest.mock('../components/VersionHistoryDrawer', () => () => null);
jest.mock('../components/ArtifactsNav', () => () => null);
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: jest.fn(), post: jest.fn(), put: jest.fn(), patch: jest.fn(), delete: jest.fn(),
  },
}));
const mockAddToast = jest.fn();
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: mockAddToast }),
}));

const LIST = '## Week 1\n- [ ] Review\n- [ ] Done.\n\n## Week 2\n- [ ] Review\n- [ ] Done.';
const devMap = (content, extra = {}) => ({
  id: 5, kind: 'dev-map', title: 'Dev Map', content, description: 'Ideas',
  generated_by: 'claude-opus-5.5', created_at: '2026-11-24T10:00:00Z',
  privacy_level: 'private', ai_usage: 'chat', deletable: true, ...extra,
});

beforeEach(() => {
  jest.clearAllMocks();
  api.get.mockImplementation((url) => {
    if (url === '/artifacts') {
      return Promise.resolve({ data: { artifacts: [devMap(LIST)], deleted_kinds: [] } });
    }
    if (url.endsWith('/versions')) return Promise.resolve({ data: { versions: [{ id: 5 }] } });
    return Promise.reject(new Error(`unexpected GET ${url}`));
  });
  api.post.mockResolvedValue({ data: {} });
  api.patch.mockImplementation((url, body) => Promise.resolve({
    data: { artifact: devMap(body.content, { id: 6, generated_by: 'user' }) },
  }));
});

const renderPage = () => render(
  <MemoryRouter initialEntries={['/artifacts/dev-map']}>
    <Routes>
      <Route path="/artifacts/:kind" element={<ArtifactsPage />} />
    </Routes>
  </MemoryRouter>,
);

const rowBoxes = (label) => screen.getAllByRole('checkbox')
  .filter((b) => b.closest('li').textContent.replace(/[+✓]/g, '').trim() === label);

test('a tick on Week 2\'s "Done." saves only that line', async () => {
  renderPage();
  await screen.findAllByText('Review');
  fireEvent.click(rowBoxes('Done.')[1]);

  expect(rowBoxes('Done.').map((b) => b.getAttribute('aria-checked'))).toEqual(['false', 'true']);
  await waitFor(() => expect(api.patch).toHaveBeenCalledWith('/artifacts/dev-map', {
    content: '## Week 1\n- [ ] Review\n- [ ] Done.\n\n## Week 2\n- [ ] Review\n- [x] Done.',
    base_content: LIST,
  }));
  expect(mockAddToast).not.toHaveBeenCalled();
});

test('the row "+" under Week 2\'s "Review" adds below that row', async () => {
  renderPage();
  await screen.findAllByText('Review');
  const plusOf = (box) => box.closest('li').querySelector('button[aria-label="Add an item below"]');
  fireEvent.click(plusOf(rowBoxes('Review')[1]));
  expect(screen.getAllByPlaceholderText('New item…')).toHaveLength(1);
  const input = screen.getByPlaceholderText('New item…');
  fireEvent.change(input, { target: { value: 'Plan' } });
  fireEvent.keyDown(input, { key: 'Enter' });

  await waitFor(() => expect(api.patch).toHaveBeenCalledWith('/artifacts/dev-map', {
    content: '## Week 1\n- [ ] Review\n- [ ] Done.\n\n## Week 2\n- [ ] Review\n- [ ] Plan\n- [ ] Done.',
    base_content: LIST,
  }));
});
