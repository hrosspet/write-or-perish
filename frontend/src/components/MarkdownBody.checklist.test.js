// Which line a click on a rendered checkbox names (Peter, 2026-12-08: of
// four "- [ ] Done." under different headings, a tick on one ticked all).
// These tests render through the real react-markdown + remark-gfm, so the
// list items' source positions are the parser's own: loose and nested lists,
// code fences and quote blocks are parsed as they are in the app.
import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import MarkdownBody from './MarkdownBody';
import QuotedContent from './QuotedContent';
import { tickEdit, insertEdit } from '../utils/markdown';

jest.mock('react-router-dom', () => ({
  useInRouterContext: () => false,
  useNavigate: () => () => {},
}));
// A quote bubble stands in as a marker; what it shows is not under test.
jest.mock('./InlineQuoteBubble', () => () => <div>(quoted entry)</div>);
jest.mock('./ExternalQuoteBubble', () => () => null);
jest.mock('./InlineArtifactSection', () => () => null);

const DAY = [
  '## Morning',
  '',
  '- [ ] Stretch',
  '- [ ] Done.',
  '',
  '## Work',
  '',
  '- [ ] Done.',
  '',
  '## Evening',
  '',
  '- [ ] Read',
  '- [ ] Done.',
  '',
  '## Night',
  '',
  '- [ ] Done.',
].join('\n');

const boxes = () => screen.getAllByRole('checkbox');
// The checkboxes whose row says `label` (the row's text without the tick
// mark and the "+").
const boxesOf = (label) => boxes().filter((b) => b.closest('li').textContent.replace(/[+✓]/g, '').trim() === label);

// Renders `text`, clicks the `n`-th checkbox labelled `label`, and returns
// what the click reported and the text after the edit the page would save.
function clickNth(text, label, n, renderer = (props) => <MarkdownBody {...props}>{text}</MarkdownBody>) {
  const onToggle = jest.fn();
  const view = render(renderer({ onCheckboxToggle: onToggle, onAddTask: () => {} }));
  fireEvent.click(boxesOf(label)[n]);
  expect(onToggle).toHaveBeenCalledTimes(1);
  const args = onToggle.mock.calls[0];
  view.unmount();
  return { args, after: tickEdit(...args)(text) };
}

const changedLines = (before, after) => {
  const a = before.split('\n');
  const b = after.split('\n');
  return a.map((line, i) => (line === b[i] ? null : i)).filter((i) => i !== null);
};

test('the n-th of four equal items reports occurrence n of 4, and only its line changes', () => {
  const lines = DAY.split('\n');
  const doneLines = lines.map((l, i) => (l === '- [ ] Done.' ? i : null)).filter((i) => i !== null);
  for (let n = 0; n < 4; n += 1) {
    const { args, after } = clickNth(DAY, 'Done.', n);
    expect(args).toEqual(['Done.', false, n, 4]);
    expect(changedLines(DAY, after)).toEqual([doneLines[n]]);
  }
});

test('unticking one of several ticked items reports it as checked and unticks only it', () => {
  const ticked = DAY.replace(/- \[ \] Done\./g, '- [x] Done.');
  const { args, after } = clickNth(ticked, 'Done.', 2);
  expect(args).toEqual(['Done.', true, 2, 4]);
  expect(after.split('\n').filter((l) => l === '- [x] Done.')).toHaveLength(3);
  expect(after.split('\n')[12]).toBe('- [ ] Done.');
});

test('a loose list (blank lines between items)', () => {
  const loose = '- [ ] Done.\n\n- [ ] Other\n\n- [ ] Done.\n\n- [ ] Done.';
  const { args, after } = clickNth(loose, 'Done.', 1);
  expect(args).toEqual(['Done.', false, 1, 3]);
  expect(changedLines(loose, after)).toEqual([4]);
});

test('nested lists: equal items at different depths', () => {
  const nested = [
    '- [ ] Trip',
    '  - [ ] Done.',
    '  - [ ] Pack',
    '    - [ ] Done.',
    '- [ ] Done.',
  ].join('\n');
  expect(clickNth(nested, 'Done.', 0).args).toEqual(['Done.', false, 0, 3]);
  const { args, after } = clickNth(nested, 'Done.', 1);
  expect(args).toEqual(['Done.', false, 1, 3]);
  expect(changedLines(nested, after)).toEqual([3]);
  expect(after.split('\n')[3]).toBe('    - [x] Done.');
  expect(clickNth(nested, 'Done.', 2).args).toEqual(['Done.', false, 2, 3]);
});

test('a checklist after a code fence holding a line like "- [ ] Done."', () => {
  const fenced = [
    'An example:',
    '',
    '```',
    '- [ ] Done.',
    '```',
    '',
    '- [ ] Done.',
    '- [ ] Done.',
  ].join('\n');
  const onToggle = jest.fn();
  render(<MarkdownBody onCheckboxToggle={onToggle}>{fenced}</MarkdownBody>);
  // The fenced line is code, not a checkbox.
  expect(boxes()).toHaveLength(2);
  fireEvent.click(boxes()[0]);
  // Counted with the fenced line, as toggleCheckbox counts.
  expect(onToggle).toHaveBeenCalledWith('Done.', false, 1, 3);
  const after = tickEdit(...onToggle.mock.calls[0])(fenced);
  expect(changedLines(fenced, after)).toEqual([6]);
  expect(after.split('\n')[3]).toBe('- [ ] Done.');
});

test('a label with inline markdown is named by its stripped text', () => {
  const styled = '- [ ] **Done.**\n- [ ] [Done.](https://example.com/x)';
  const { args, after } = clickNth(styled, 'Done.', 1);
  expect(args).toEqual(['Done.', false, 1, 2]);
  expect(after).toBe('- [ ] **Done.**\n- [x] [Done.](https://example.com/x)');
});

test('an item that is not a "- [ ]" line is not tickable, so no other line is ticked for it', () => {
  const other = '- [ ] Done.\n\n* [ ] Done.\n\n> - [ ] Done.';
  const onToggle = jest.fn();
  const { container } = render(<MarkdownBody onCheckboxToggle={onToggle}>{other}</MarkdownBody>);
  // Three rows show a circle; only the "- [ ]" line's is a checkbox.
  expect(container.querySelectorAll('li.task-list-item')).toHaveLength(3);
  expect(boxes()).toHaveLength(1);
  fireEvent.click(boxes()[0]);
  expect(onToggle).toHaveBeenCalledWith('Done.', false, 0, 1);
});

test('"+" under the 2nd of equal rows opens one input and adds below that row', () => {
  const rows = '- [ ] Done.\n- [ ] Done.\n- [ ] Done.';
  const onAdd = jest.fn();
  render(<MarkdownBody onCheckboxToggle={() => {}} onAddTask={onAdd}>{rows}</MarkdownBody>);
  fireEvent.click(screen.getAllByRole('button', { name: 'Add an item below' })[1]);
  expect(screen.getAllByPlaceholderText('New item…')).toHaveLength(1);
  const input = screen.getByPlaceholderText('New item…');
  // The input sits under the 2nd row.
  expect(input.closest('li')).toBe(boxes()[1].closest('li'));
  fireEvent.change(input, { target: { value: 'Next' } });
  fireEvent.keyDown(input, { key: 'Enter' });
  expect(onAdd).toHaveBeenCalledWith('Done.', 'Next', 1, 3);
  expect(insertEdit(...onAdd.mock.calls[0])(rows)).toBe('- [ ] Done.\n- [ ] Done.\n- [ ] Next\n- [ ] Done.');
});

test('a clipped image link repaired for display does not shift which line is named', () => {
  const stored = '[\n\n![a](https://example.com/a.png)\n\n](https://example.com)\n\n- [ ] Done.\n- [ ] Done.';
  const { args, after } = clickNth(stored, 'Done.', 1);
  expect(args).toEqual(['Done.', false, 1, 2]);
  expect(changedLines(stored, after)).toEqual([7]);
});

describe('in an entry with quotes (QuotedContent renders the text between them as pieces)', () => {
  const quoted = [
    '- [ ] Done.',
    '{quote:7}',
    '- [ ] Done.',
    '- [ ] Done. {quote:8}',
    '- [ ] Done.',
  ].join('\n');
  const quotes = { 7: { id: 7 }, 8: { id: 8 } };
  const asEntry = (props) => <QuotedContent content={quoted} quotes={quotes} {...props} />;

  test('an item after a quote counts the lines above the quote', () => {
    const { args, after } = clickNth(quoted, 'Done.', 1, asEntry);
    expect(args).toEqual(['Done.', false, 1, 3]);
    expect(changedLines(quoted, after)).toEqual([2]);
  });

  test('an item followed by a quote on its line is named by its whole line', () => {
    // Rendered with the label "Done." (the quote shows after it), stored as
    // "- [ ] Done. {quote:8}".
    const onToggle = jest.fn();
    render(asEntry({ onCheckboxToggle: onToggle }));
    expect(boxes()).toHaveLength(4);
    fireEvent.click(boxes()[2]);
    expect(onToggle).toHaveBeenCalledWith('Done. {quote:8}', false, 0, 1);
    expect(changedLines(quoted, tickEdit(...onToggle.mock.calls[0])(quoted))).toEqual([3]);
  });

  test('the last item, in the piece after the second quote', () => {
    const onToggle = jest.fn();
    render(asEntry({ onCheckboxToggle: onToggle }));
    fireEvent.click(boxes()[3]);
    expect(onToggle).toHaveBeenCalledWith('Done.', false, 2, 3);
    expect(changedLines(quoted, tickEdit(...onToggle.mock.calls[0])(quoted))).toEqual([4]);
  });
});
