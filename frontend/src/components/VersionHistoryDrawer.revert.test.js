import { render, screen, fireEvent } from '@testing-library/react';
import VersionHistoryDrawer from './VersionHistoryDrawer';
import useEscapeKey from '../hooks/useEscapeKey';

const versions = [
  { id: 30, version_number: 3, created_at: '2026-12-10T09:00:00', generated_by: 'user' },
  { id: 20, version_number: 2, created_at: '2026-12-03T09:00:00', generated_by: 'user' },
  { id: 10, version_number: 1, created_at: '2026-11-01T09:00:00', generated_by: 'user' },
];

const show = (props = {}) => {
  const onRevert = jest.fn();
  const onClose = jest.fn();
  render(
    <VersionHistoryDrawer
      isOpen onClose={onClose} versions={versions} selectedVersionId={20}
      onSelectVersion={() => {}} versionContent="old" previousVersionContent="older"
      onRevert={onRevert} documentName="todo list" title="Todo History" {...props}
    />
  );
  fireEvent.click(screen.getByText('Revert to this version'));
  return { onRevert, onClose };
};

test('nothing is replaced before the person says yes', () => {
  const { onRevert } = show();
  expect(screen.getByRole('dialog')).toHaveTextContent(
    'Revert to v2 from Dec 3, 2026?It replaces your current todo list. '
    + 'The current text stays in the Todo History.');
  expect(onRevert).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Revert' }));
  expect(onRevert).toHaveBeenCalledWith(20);
  expect(screen.queryByRole('dialog')).toBeNull();
});

test('Cancel and Escape close the question and keep the history open', () => {
  const { onRevert, onClose } = show();
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(screen.queryByRole('dialog')).toBeNull();
  fireEvent.click(screen.getByText('Revert to this version'));
  fireEvent.keyDown(window, { key: 'Escape' });
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(onRevert).not.toHaveBeenCalled();
  expect(onClose).not.toHaveBeenCalled();
});

test("Escape on the question leaves the page's open edit alone", () => {
  // Todo, Profile and Artifacts close their editor on Escape, and what was
  // typed is gone: their listener is on the document, under the question.
  const cancelEdit = jest.fn();
  const Page = () => { useEscapeKey(cancelEdit); return null; };
  render(<Page />);
  show();
  fireEvent.keyDown(screen.getByRole('button', { name: 'Cancel' }), { key: 'Escape' });
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(cancelEdit).not.toHaveBeenCalled();
  // With the question closed, Escape is the page's again.
  fireEvent.keyDown(document.body, { key: 'Escape' });
  expect(cancelEdit).toHaveBeenCalledTimes(1);
});

test("Loore's default text has no date to name", () => {
  show({
    documentName: 'prompt',
    selectedVersionId: 'default',
    versions: [versions[0], {
      id: 'default', version_number: 0, created_at: null, generated_by: 'default',
    }],
  });
  expect(screen.getByRole('dialog')).toHaveTextContent("Revert to Loore's default text?");
});
