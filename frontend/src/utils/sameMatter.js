// After an entry was deleted or set to AI usage None: which other entries seem
// to be about the same (A.243, SPEAKS_OF_IT_V1; backend/utils/same_matter).
// The server compares what search already keeps; it can be wrong and it can
// miss some, so the words say "seem", and nothing found is never announced.

export const SAME_MATTER_PATH = '/about-the-same';

const many = (n, one, more) => `${n} ${n === 1 ? one : more}`;

// "3 other entries seem to be about the same."
// *found*: { ids, replies: how many of them Loore wrote, more }.
export function sameMatterLine(found) {
  const count = found.ids.length;
  if (found.more) return `More than ${count} others seem to be about the same.`;
  const entries = count - found.replies;
  const parts = [];
  if (entries) parts.push(many(entries, 'other entry', 'other entries'));
  if (found.replies) parts.push(`${found.replies} of Loore's replies`);
  return `${parts.join(' and ')} seem${count === 1 ? 's' : ''} to be about the same.`;
}
