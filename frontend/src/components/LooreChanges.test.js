// What Loore changed by itself, under the reply that announces it (A.242).
const mockGet = jest.fn();
const mockPost = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: { get: (...args) => mockGet(...args), post: (...args) => mockPost(...args) },
}));

import React from 'react';
import { render, screen, fireEvent, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import LooreChanges, { withoutMarks } from './LooreChanges';

const added = {
  version_id: 77, number: 0, kind: 'intentions', title: 'Intentions', private: true,
  type: 'added', state: 'stands', old_lines: [],
  lines: ['  - **2026-12-28**: Ola asked for the van again'],
};
const show = async (...changes) => {
  mockGet.mockResolvedValue({ data: { changes } });
  render(<MemoryRouter><LooreChanges nodeId={5} /></MemoryRouter>);
  await act(async () => {});
};
const press = (name) => act(async () => {
  fireEvent.click(screen.getByRole('button', { name }));
});
const label = () => screen.getAllByTestId('loore-change')[0].firstChild.textContent;

beforeEach(() => { mockGet.mockReset(); mockPost.mockReset(); });

test('the marks of a list, a box and bold are left out of the shown line', () => {
  expect(withoutMarks('  - [ ] **2026-12-28**: Ola')).toBe('2026-12-28: Ola');
  expect(withoutMarks('## Noticed')).toBe('Noticed');
  expect(withoutMarks('3 hives')).toBe('3 hives');
});

test('the line, where it stands, and who can read it', async () => {
  await show(added);
  expect(mockGet).toHaveBeenCalledWith('/loore-changes/5');
  expect(label()).toBe('Added to Intentions, which no other user can read');
  expect(screen.getByRole('link', { name: 'Intentions' })).toHaveAttribute('href', '/artifacts/intentions');
  expect(screen.getByText('2026-12-28: Ola asked for the van again')).toBeInTheDocument();
});

test('take it out, and undo', async () => {
  await show(added);
  const heard = jest.fn();
  window.addEventListener('loore_artifacts_changed', heard);
  mockPost.mockResolvedValueOnce({ data: { changes: [{ ...added, state: 'taken_out', can_undo: true }] } });
  await press('Take it out');
  expect(mockPost).toHaveBeenCalledWith('/loore-changes/5/77/0', { action: 'take_out' });
  expect(label()).toBe("Taken out of Intentions. The page's history still has it.");
  expect(screen.queryByText(/asked for the van/)).toBeNull();
  expect(heard).toHaveBeenCalled();
  mockPost.mockResolvedValueOnce({ data: { changes: [added] } });
  await press('Undo');
  expect(mockPost).toHaveBeenLastCalledWith('/loore-changes/5/77/0', { action: 'undo' });
  expect(screen.getByText(/asked for the van/)).toBeInTheDocument();
  window.removeEventListener('loore_artifacts_changed', heard);
});

test('change: the words alone are edited, the list mark stays', async () => {
  await show(added);
  await press('Change');
  const field = screen.getByRole('textbox', { name: 'Change this in Intentions' });
  expect(field.value).toBe('**2026-12-28**: Ola asked for the van again');
  fireEvent.change(field, { target: { value: '  ' } });
  expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
  fireEvent.change(field, { target: { value: 'Somebody asked\nfor the van' } });
  const mine = { ...added, state: 'changed', can_undo: true, lines: ['  - Somebody asked for the van'] };
  mockPost.mockResolvedValueOnce({ data: { changes: [mine] } });
  await press('Save');
  expect(mockPost).toHaveBeenCalledWith('/loore-changes/5/77/0', {
    action: 'change', text: '  - Somebody asked for the van',
  });
  expect(label()).toBe('Changed by you in Intentions, which no other user can read');
  expect(screen.getByText('Somebody asked for the van')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Change' })).toBeNull();
});

test('change: paragraphs are edited as they stand, and sent as they were written', async () => {
  await show({ ...added, lines: ['First.', '', 'Second.'] });
  await press('Change');
  const field = screen.getByRole('textbox');
  expect(field.value).toBe('First.\n\nSecond.');
  fireEvent.change(field, { target: { value: 'First.\n\nMine.' } });
  mockPost.mockResolvedValueOnce({ data: { changes: [
    { ...added, state: 'changed', can_undo: true, lines: ['Mine.', '', 'And more.'] },
  ] } });
  await press('Save');
  expect(mockPost).toHaveBeenCalledWith('/loore-changes/5/77/0', {
    action: 'change', text: 'First.\n\nMine.',
  });
  expect(screen.getByRole('button', { name: 'Mine.' })).toBeInTheDocument();
});

test('the page has changed there: it says so and leads to the page', async () => {
  await show(added);
  mockPost.mockRejectedValueOnce({ response: { status: 409, data: {
    error: 'Nothing was changed now.', code: 'content_changed', changes: [{ ...added, state: 'gone' }],
  } } });
  await press('Take it out');
  expect(label()).toBe('Loore changed Intentions here. It has changed again since.');
  expect(screen.getByRole('alert')).toHaveTextContent('Nothing was changed now.');
  expect(screen.getByRole('link', { name: 'Intentions' })).toBeInTheDocument();
  expect(screen.queryByRole('button')).toBeNull();
});

test('a save that failed says so and keeps the words', async () => {
  await show(added);
  await press('Change');
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Mine' } });
  mockPost.mockRejectedValueOnce(new Error('offline'));
  await press('Save');
  expect(screen.getByRole('alert')).toHaveTextContent("Couldn't save this. Nothing was changed.");
  expect(screen.getByRole('textbox').value).toBe('Mine');
});

test('of several the first, and how many more', async () => {
  const other = (number, extra) => ({ ...added, number, lines: [`- line ${number}`], ...extra });
  await show(added, other(1), other(2, { kind: 'memory', title: 'Memory' }));
  expect(screen.getAllByTestId('loore-change')).toHaveLength(1);
  await press('2 more');
  expect(screen.getAllByTestId('loore-change')).toHaveLength(3);
  expect(screen.queryByRole('button', { name: /more/ })).toBeNull();
});

test('what still stands comes first, a page that has changed since once', async () => {
  const gone = (number, extra) => ({ ...added, number, state: 'gone', ...extra });
  await show(gone(0), gone(1), { ...added, number: 2 }, gone(0, { version_id: 78, kind: 'memory', title: 'Memory' }));
  expect(label()).toBe('Added to Intentions, which no other user can read');
  await press('2 more');
  expect(screen.getAllByTestId('loore-change').map((el) => el.textContent).slice(1)).toEqual([
    'Loore changed Intentions here. It has changed again since.',
    'Loore changed Memory here. It has changed again since.',
  ]);
});

test('a new page is shown by its first line, not by its name', async () => {
  await show({ ...added, title: 'Carlisle', lines: ['## The drives', '- To Larkhall and back', '- To Hamilton'] });
  fireEvent.click(screen.getByRole('button', { name: 'To Larkhall and back' }));
  expect(screen.getByText('The drives')).toBeInTheDocument();
});

test('a longer change is closed and opens to all of it', async () => {
  await show({ ...added, lines: ['- one', '- two', '', '- three'] });
  expect(screen.queryByText('two')).toBeNull();
  const line = screen.getByRole('button', { name: 'one' });
  expect(line).toHaveAttribute('aria-expanded', 'false');
  fireEvent.click(line);
  expect(screen.getByText('two')).toBeInTheDocument();
  expect(screen.getByText('three')).toBeInTheDocument();
});

test('words added to a line: the new words; open, the old line and the new one', async () => {
  await show({
    ...added, type: 'replaced', title: 'Memory', kind: 'memory',
    old_lines: ['- Drinks tea'], lines: ['- Drinks tea without sugar'],
  });
  expect(label()).toBe('Changed in Memory, which no other user can read');
  expect(screen.getByRole('button', { name: 'Put the old words back' })).toBeInTheDocument();
  const line = screen.getByRole('button', { name: '… without sugar' });
  await act(async () => { fireEvent.click(line); });
  expect(document.querySelector('[data-diff="del"]')).toHaveTextContent('- Drinks tea');
  expect(document.querySelector('[data-diff="add"]')).toHaveTextContent('- Drinks tea without sugar');
});

test('a line Loore removed can be put back', async () => {
  await show({ ...added, type: 'removed', private: false, lines: [], old_lines: ['- Likes rain'] });
  expect(label()).toBe('Removed from Intentions');
  expect(screen.getByText('Likes rain')).toHaveStyle('text-decoration: line-through');
  expect(screen.queryByRole('button', { name: 'Change' })).toBeNull();
  mockPost.mockResolvedValueOnce({ data: { changes: [
    { ...added, type: 'removed', state: 'taken_out', can_undo: false, lines: [], old_lines: ['- Likes rain'] },
  ] } });
  await press('Put it back');
  expect(label()).toBe('Put back in Intentions.');
  expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull();
});

test('nothing where nothing came, and nothing asked before the card is near', async () => {
  const seen = [];
  window.IntersectionObserver = class {
    constructor(callback) { seen.push(callback); }
    observe() {}
    disconnect() {}
  };
  try {
    await show(added);
    expect(mockGet).not.toHaveBeenCalled();
    await act(async () => { seen[0]([{ isIntersecting: true }]); });
    expect(screen.getByTestId('loore-change')).toBeInTheDocument();
  } finally {
    delete window.IntersectionObserver;
  }
});
