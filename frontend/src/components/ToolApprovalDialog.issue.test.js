// Approving "File the proposed GitHub issue" files a public issue: the
// dialog says so beside the draft.
import { render, screen } from '@testing-library/react';
import ToolApprovalDialog from './ToolApprovalDialog';

jest.mock('./MarkdownBody', () => ({ children }) => <div>{children}</div>);

const notice = /public on GitHub and will show your Loore username/;
const issueItem = {
  id: 1, tool: 'apply_github_issue', kinds: ['other_user'], stale: false,
  title: 'File the proposed GitHub issue: Crash on save',
  proposal_text: '### Issue Title\nCrash on save',
};
const todoItem = {
  id: 2, tool: 'apply_todo_changes', kinds: ['other_user'], stale: false,
  title: 'Apply the proposed changes to your todo list',
  proposal_text: '### New Tasks\n- [ ] Walk',
};

const show = (items) => render(
  <ToolApprovalDialog open items={items} onDecide={() => {}} onClose={() => {}} />,
);

test('an issue item says the issue will be public', () => {
  show([issueItem]);
  expect(screen.getByText(notice)).toBeInTheDocument();
});

test('other items do not carry the notice', () => {
  show([todoItem]);
  expect(screen.queryByText(notice)).not.toBeInTheDocument();
});

test('a stale issue item has nothing to file, so no notice', () => {
  show([{ ...issueItem, stale: true }]);
  expect(screen.queryByText(notice)).not.toBeInTheDocument();
});
