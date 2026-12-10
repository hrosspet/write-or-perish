// The row "+" in an artifact is the one an entry has (Peter, 2026-12-09:
// "Checklists on artifacts don't inherit the functionality of easy adding new
// items from node checklist on iPhone"). The web page already had it; these
// tests hold it there: the same button and input as on an entry, Enter adds
// one item below the row (one save, none while typing), Esc and an empty blur
// add nothing, and an add on the AI's version moves the page to the new
// version as a tick does. The artifact renders through the real MarkdownBody
// and react-markdown. Equal rows: ArtifactsPage.tickEqualLabels.test.js.
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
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

const PLAN = '## Plan\n- [ ] Review\n  - [ ] Notes\n- [ ] Ship';
const devMap = (content, extra = {}) => ({
  id: 5, kind: 'dev-map', title: 'Dev Map', content, description: 'Ideas',
  generated_by: 'claude-opus-5.5', created_at: '2026-11-24T10:00:00Z',
  privacy_level: 'private', ai_usage: 'chat', deletable: true, ...extra,
});

let artifact;
let versions;
beforeEach(() => {
  jest.clearAllMocks();
  artifact = devMap(PLAN);
  versions = [{ id: 5 }];
  api.get.mockImplementation((url) => {
    if (url === '/artifacts') {
      return Promise.resolve({ data: { artifacts: [artifact], deleted_kinds: [] } });
    }
    if (url === '/artifacts/dev-map/versions') return Promise.resolve({ data: { versions } });
    return Promise.reject(new Error(`unexpected GET ${url}`));
  });
  api.post.mockResolvedValue({ data: {} });
  // The AI wrote the shown version: the first click starts a new user version.
  api.patch.mockImplementation((url, body) => {
    versions = [{ id: 6 }, { id: 5 }];
    return Promise.resolve({ data: { artifact: devMap(body.content, { id: 6, generated_by: 'user' }) } });
  });
});

const renderPage = () => render(
  <MemoryRouter initialEntries={['/artifacts/dev-map']}>
    <Routes>
      <Route path="/artifacts/:kind" element={<ArtifactsPage />} />
    </Routes>
  </MemoryRouter>,
);

const rowOf = (label) => screen.getAllByRole('checkbox')
  .map((box) => box.closest('li'))
  .find((li) => li.querySelector('.loore-task-row').textContent.replace(/[+✓]/g, '').trim() === label);
const plusOf = (label) => rowOf(label).querySelector('.loore-task-row button.loore-add-task');

test('every row of the artifact has the entry\'s "+" with its wording', async () => {
  renderPage();
  await screen.findByText('Review');
  const buttons = screen.getAllByRole('button', { name: 'Add an item below' });
  expect(buttons).toHaveLength(3);
  buttons.forEach((b) => {
    expect(b).toHaveAttribute('title', 'Add an item below');
    expect(b.textContent).toBe('+');
    // In the row, after the label: hidden until the row is hovered (index.css).
    expect(b.closest('.loore-task-row')).not.toBeNull();
  });
});

test('Enter adds the item below the row and its sub-items, in one save over the shown text', async () => {
  renderPage();
  await screen.findByText('Review');
  fireEvent.click(plusOf('Review'));
  const input = screen.getByPlaceholderText('New item…');
  expect(input).toHaveFocus();
  // The input opens under the row it was opened from.
  expect(rowOf('Review').contains(input)).toBe(true);
  fireEvent.change(input, { target: { value: '  Plan the week  ' } });
  expect(api.patch).not.toHaveBeenCalled();
  fireEvent.keyDown(input, { key: 'Enter' });

  const added = '## Plan\n- [ ] Review\n  - [ ] Notes\n- [ ] Plan the week\n- [ ] Ship';
  expect(screen.queryByPlaceholderText('New item…')).toBeNull();
  expect(await screen.findByText('Plan the week')).toBeInTheDocument();
  await waitFor(() => expect(api.patch).toHaveBeenCalledTimes(1));
  expect(api.patch).toHaveBeenCalledWith('/artifacts/dev-map', { content: added, base_content: PLAN });
  expect(mockAddToast).not.toHaveBeenCalled();
});

test('the added item is a row with its own tick and "+"', async () => {
  renderPage();
  await screen.findByText('Review');
  fireEvent.click(plusOf('Ship'));
  const input = screen.getByPlaceholderText('New item…');
  fireEvent.change(input, { target: { value: 'Celebrate' } });
  fireEvent.keyDown(input, { key: 'Enter' });
  await screen.findByText('Celebrate');
  expect(plusOf('Celebrate')).not.toBeNull();
  await waitFor(() => expect(api.patch).toHaveBeenCalledTimes(1));
});

test('Esc, and leaving the input empty, add nothing', async () => {
  renderPage();
  await screen.findByText('Review');
  fireEvent.click(plusOf('Ship'));
  let input = screen.getByPlaceholderText('New item…');
  fireEvent.change(input, { target: { value: 'Half typed' } });
  fireEvent.keyDown(input, { key: 'Escape' });
  expect(screen.queryByPlaceholderText('New item…')).toBeNull();

  fireEvent.click(plusOf('Ship'));
  input = screen.getByPlaceholderText('New item…');
  fireEvent.keyDown(input, { key: 'Enter' });
  expect(screen.getByPlaceholderText('New item…')).toBeInTheDocument();
  fireEvent.blur(input);
  expect(screen.queryByPlaceholderText('New item…')).toBeNull();

  await act(async () => { await Promise.resolve(); });
  expect(api.patch).not.toHaveBeenCalled();
});

test('an add on the AI\'s version moves the page to the new version, as a tick does', async () => {
  renderPage();
  await screen.findByText('Review');
  expect(await screen.findByText('v1')).toBeInTheDocument();
  expect(screen.getByText(/last updated by claude-opus-5\.5/)).toBeInTheDocument();
  fireEvent.click(plusOf('Ship'));
  const input = screen.getByPlaceholderText('New item…');
  fireEvent.change(input, { target: { value: 'Celebrate' } });
  fireEvent.keyDown(input, { key: 'Enter' });

  expect(await screen.findByText('v2')).toBeInTheDocument();
  expect(screen.getByText(/last updated by edited manually/)).toBeInTheDocument();
  expect(screen.getByText('Celebrate')).toBeInTheDocument();
});

test('an artifact with no version yet has no checklist to add to', async () => {
  artifact = devMap('', { id: null, created_at: null, generated_by: null });
  renderPage();
  expect(await screen.findByText('Write Dev Map')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Add an item below' })).toBeNull();
});
