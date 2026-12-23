// Todo items with the same text (Peter, 2026-12-08): a tick or the row "+"
// changes only the item that was clicked, not every item with that text.
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import api from '../api';
import TodoPage from './TodoPage';

jest.mock('../components/MarkdownBody', () => ({ children }) =>
  require('react').createElement('span', null, children));
jest.mock('../components/VersionHistoryDrawer', () => () => null);
jest.mock('../components/ArtifactsNav', () => () => null);
jest.mock('../api', () => ({
  __esModule: true,
  default: { get: jest.fn(), patch: jest.fn(), put: jest.fn(), post: jest.fn() },
}));
const mockAddToast = jest.fn();
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: mockAddToast }),
}));

const todo = (content, revision) => ({
  id: 1, content, revision, version_number: 1,
  generated_by: 'user', created_at: '2026-12-08T10:00:00Z',
});
const LIST = '## Today\n- [ ] Done.\n- [ ] Call\n\n## Tomorrow\n- [ ] Done.\n- [ ] Done.';

// The round checkbox before each "Done." item, in page order.
const doneBoxes = () => screen.getAllByText('Done.').map((label) => label.parentElement.parentElement.firstChild);
const isTicked = (box) => box.textContent.includes('✓');

beforeEach(() => {
  jest.clearAllMocks();
  api.get.mockResolvedValue({ data: { todo: todo(LIST, 'r1') } });
});

test('ticking the 2nd of three equal items ticks and saves only that one', async () => {
  const ticked = '## Today\n- [ ] Done.\n- [ ] Call\n\n## Tomorrow\n- [x] Done.\n- [ ] Done.';
  api.patch.mockResolvedValueOnce({ data: { todo: todo(ticked, 'r2') } });
  render(<TodoPage />);
  await screen.findByText('Call');
  fireEvent.click(doneBoxes()[1]);

  expect(doneBoxes().map(isTicked)).toEqual([false, true, false]);
  await waitFor(() => expect(api.patch).toHaveBeenCalledTimes(1));
  expect(api.patch.mock.calls[0][1]).toEqual({ content: ticked, base_revision: 'r1' });
  await waitFor(() => expect(doneBoxes().map(isTicked)).toEqual([false, true, false]));
});

test('unticking one of three ticked equal items unticks only that one', async () => {
  const allTicked = LIST.replace(/- \[ \] Done\./g, '- [x] Done.');
  api.get.mockResolvedValue({ data: { todo: todo(allTicked, 'r1') } });
  api.patch.mockReturnValueOnce(new Promise(() => {}));
  render(<TodoPage />);
  await screen.findByText('Call');
  fireEvent.click(doneBoxes()[0]);

  expect(doneBoxes().map(isTicked)).toEqual([false, true, true]);
  await waitFor(() => expect(api.patch).toHaveBeenCalledTimes(1));
  expect(api.patch.mock.calls[0][1].content)
    .toBe('## Today\n- [ ] Done.\n- [ ] Call\n\n## Tomorrow\n- [x] Done.\n- [x] Done.');
});

test('"+" on the last of three equal items opens one input and adds below that item', async () => {
  api.patch.mockReturnValueOnce(new Promise(() => {}));
  render(<TodoPage />);
  await screen.findByText('Call');
  const plusOf = (box) => box.parentElement.querySelector('button[aria-label="Add an item below"]');
  fireEvent.click(plusOf(doneBoxes()[2]));
  expect(screen.getAllByPlaceholderText('New item…')).toHaveLength(1);
  const input = screen.getByPlaceholderText('New item…');
  fireEvent.change(input, { target: { value: 'Sleep' } });
  fireEvent.keyDown(input, { key: 'Enter' });

  await waitFor(() => expect(api.patch).toHaveBeenCalledTimes(1));
  expect(api.patch.mock.calls[0][1].content).toBe(`${LIST}\n- [ ] Sleep`);
});
