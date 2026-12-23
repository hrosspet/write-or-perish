// Errands (ERRANDS_V1, A.240; docs/ERRANDS.md). An offer is the line under
// a "### Errand" heading in a reply of Loore's; the server marks the reply
// with a propose_errand entry where errands are on. What came back carries
// an _errand entry with the errand's id.

const OFFER = /^#{2,4}[ \t]*Errand[ \t]*$\s*(\S.*)$/im;

/** {rest, line}: the reply without its offer, and the offer's sentence. */
export function splitErrandOffer(text) {
  const match = (text || '').match(OFFER);
  if (!match || match[1].startsWith('#')) return { rest: text || '', line: '' };
  const after = text.slice(match.index + match[0].length);
  return {
    rest: (text.slice(0, match.index) + after).trimEnd(),
    line: match[1].trim(),
  };
}

const entryOf = (meta, name) => (Array.isArray(meta)
  ? meta.find((entry) => entry && entry.name === name) : null) || null;

/** The offer's entry in a reply's record, or null. */
export const errandOffer = (meta) => entryOf(meta, 'propose_errand');

/** The id of the errand this entry came back from (the result, or Loore's
 * words below it), or null. */
export const errandOfResult = (meta) => {
  const entry = entryOf(meta, '_errand');
  return (entry && entry.errand_id) || null;
};

export function errandProblem(err) {
  if (!err || !err.response) return 'Loore did not answer. Try again in a moment.';
  const data = err.response.data;
  return (data && data.error) || 'That did not work. Try again.';
}
