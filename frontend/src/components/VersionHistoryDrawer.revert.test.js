import { render, screen, fireEvent } from '@testing-library/react';
import VersionHistoryDrawer from './VersionHistoryDrawer';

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
      onRevert={onRevert} documentName="todo list" {...props}
    />
  );
  fireEvent.click(screen.getByText('Revert to this version'));
  return { onRevert, onClose };
};

test('nothing is replaced before the person says yes', () => {
  const { onRevert } = show();
  expect(screen.getByRole('dialog')).toHaveTextContent('your current todo list');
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
