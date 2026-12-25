// What an entry's page says of the look for something to give
// (SHARE_SUGGEST_V1, docs/SHARE-SUGGESTIONS.md). The words of its own pages
// are in utils/shareSuggestions.js and come with them.
export const ENTRY_LABEL = 'Is there something in this to give?';

export const errorOf = (err, fallback = 'This did not work. Please try again.') =>
  err?.response?.data?.error || fallback;
