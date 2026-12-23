// The words around deleting and around "Apply to replies too?" (A.243): what
// the person wrote is an entry, what Loore wrote a reply, and other people
// are named only where they can read along.
import React from 'react';
import { render, screen } from '@testing-library/react';
import DeleteConfirmDialog from './DeleteConfirmDialog';
import ApplyToRepliesDialog from './ApplyToRepliesDialog';
import { deletedNote, isLooreReply, othersMayReply } from '../utils/deleteWords';

const words = (ui) => {
  const { container } = render(ui);
  return container.textContent.replace(/\s+/g, ' ');
};
const del = (props) => words(
  <DeleteConfirmDialog open onClose={() => {}} onConfirm={() => {}} {...props} />);
const apply = (props) => words(
  <ApplyToRepliesDialog open aiUsageChanged onClose={() => {}} onChoice={() => {}} {...props} />);

test.each([
  ['an entry', {}, 'Delete this entry?The text is deleted, with its earlier versions.DeleteCancel'],
  ["Loore's reply", { isReply: true },
    'Delete this reply?The text is deleted, with its earlier versions.DeleteCancel'],
  ['an entry with replies', { hasChildren: true },
    'Delete this entry?There are replies below it.'
    + 'Delete only this entryThe replies stay, and they may repeat what it said. The entry shows as deleted.'
    + "Delete it and the replies below itYours and Loore's.Cancel"],
  ["Loore's reply with replies, others can read it",
    { hasChildren: true, isReply: true, othersReply: true },
    'Delete this reply?There are replies below it.'
    + 'Delete only this replyThe replies stay, and they may repeat what it said. The reply shows as deleted.'
    + "Delete it and the replies below itYours and Loore's. What other people wrote stays.Cancel"],
  ['a private thread', { mode: 'thread' },
    "Delete the whole thread?Everything you wrote in it is deleted, and so are Loore's replies."
    + 'Delete threadCancel'],
  ['a thread others can read', { mode: 'thread', othersReply: true },
    "Delete the whole thread?Everything you wrote in it is deleted, and so are Loore's replies."
    + ' What other people wrote stays, and above it your entries show as deleted.Delete threadCancel'],
  ["a reply pinned in somebody else's thread", { mode: 'pinned' },
    "Delete this reply?This reply and everything below it is deleted, yours and Loore's."
    + ' What other people wrote stays.DeleteCancel'],
  ['an artifact', { mode: 'artifact', itemTitle: 'Recipes' },
    'Delete artifact?Recipes is deleted, with its earlier versions. Loore no longer reads it.DeleteCancel'],
])('deleting %s', (_name, props, expected) => {
  expect(del(props)).toBe(expected);
});

test('only the instructions would be left', () => {
  expect(del({ mode: 'prompt' })).toContain(
    'Nothing else is left in this session. If you keep the system prompt, your Log shows the session by its text.');
  expect(del({ mode: 'prompt', promptName: 'your instructions' })).toContain(
    'Nothing else is left in this session. If you keep your instructions, your Log shows the session by their text.');
});

test('a changed setting with replies below', () => {
  expect(apply({})).toBe(
    'Apply to replies too?You changed the AI usage of an entry that has replies.'
    + 'Only this entryReplies keep their current settings.'
    + "This entry and the replies below itYours and Loore's.Cancel");
  expect(apply({ isReply: true, othersReply: true })).toBe(
    'Apply to replies too?You changed the AI usage of a reply that has replies.'
    + 'Only this replyReplies keep their current settings.'
    + "This reply and the replies below itYours and Loore's. Other people's replies don't change.Cancel");
});

test('the note says what else went', () => {
  expect(deletedNote(0)).toBe('Deleted.');
  expect(deletedNote(0, false)).toBe('Deleted.');
  expect(deletedNote(1)).toBe('Deleted, with 1 reply.');
  expect(deletedNote(3)).toBe('Deleted, with 3 replies.');
  expect(deletedNote(3, "Loore's instructions for the session")).toBe(
    "Deleted, with 3 replies and Loore's instructions for the session.");
});

test('others are named where they can read, or have replied', () => {
  const me = { id: 1 };
  const mine = { user_id: 1, node_type: 'user', privacy_level: 'private' };
  const loores = { user_id: 90, node_type: 'llm', llm_model: 'm', privacy_level: 'private' };
  expect(isLooreReply(loores)).toBe(true);
  expect(isLooreReply(mine)).toBe(false);
  expect(isLooreReply(null)).toBe(false);
  expect(othersMayReply(mine, me)).toBe(false);
  expect(othersMayReply({ ...mine, children: [{ ...loores, children: [mine] }] }, me)).toBe(false);
  expect(othersMayReply({ ...mine, privacy_level: 'circles' }, me)).toBe(true);
  expect(othersMayReply({ ...mine, privacy_level: 'public' }, me)).toBe(true);
  // It was public once, and somebody answered.
  expect(othersMayReply(
    { ...mine, children: [{ ...loores, children: [{ ...mine, user_id: 2 }] }] }, me)).toBe(true);
  // Under a private entry a reply of mine is public: others can answer it,
  // also where the page holds it as the way here.
  const open = { ...mine, privacy_level: 'public' };
  expect(othersMayReply({ ...mine, children: [{ ...loores, children: [open] }] }, me)).toBe(true);
  expect(othersMayReply(mine, me, [loores, open])).toBe(true);
  expect(othersMayReply(mine, me, [loores, mine])).toBe(false);
  expect(othersMayReply(null, me)).toBe(false);
});
