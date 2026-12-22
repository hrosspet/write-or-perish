// Invented people for the tests of Introductions, in the shape of
// GET /introductions (docs/INTRODUCTIONS.md, "Server interface").
export const LINES = [
  { side: 'after', from: 'Build the rain organ', on: true, text: 'Every valve you tried sticks after the first frost.' },
  { side: 'has', from: '', on: true, text: 'You have eleven years of sound from closed workshops.' },
];

export function introduction(id = 1, rest = {}) {
  return {
    id, search_id: 7, position: id, state: 'new', created_at: '2026-12-20T09:00:00Z',
    title: `Title ${id}`, yours: `Yours ${id}`, theirs: `Theirs ${id}`, event: `Event ${id}`,
    first: `First ${id}`, gives_you: `For you ${id}`, gives_them: `For them ${id}`, weak: `Weak ${id}`,
    line: { text: LINES[0].text, from: LINES[0].from },
    person: { handle: `person_${id}`, name: `Person ${id}`, url: `https://x.com/person_${id}` },
    posts: [{ text: `Post ${id}`, date: '2026-11-05', url: `https://x.com/person_${id}/status/1` }],
    message: { state: 'none', message: '', for_them: '', error: null },
    page: null, answer: null, ...rest,
  };
}

export function search(state, rest = {}) {
  return {
    id: 7, state, people_total: 1228, people_read: 0, written_total: 0, written: 0, found: 0,
    error: null, started_at: '2026-12-20T08:50:00Z', finished_at: null, ...rest,
  };
}

export function overview(rest = {}) {
  return {
    pool: { people: 1228 },
    lines: { state: 'none', error: null, lines: [] },
    search: null, can_search: true, next_search_at: null, refusal: null,
    introductions: [], sender: { name: 'marek_o', username: 'marek_o', handle: 'marek_records' }, ...rest,
  };
}

export const WITH_LINES = { lines: { state: 'ready', error: null, lines: LINES } };
export const DONE = {
  ...WITH_LINES,
  search: search('done', { people_read: 1228, written_total: 24, written: 24, found: 2 }),
  can_search: false, next_search_at: '2026-12-27T08:50:00Z',
  introductions: [introduction(1), introduction(2)],
};

export function refused(status, error, code = 'refused') {
  return Object.assign(new Error(String(status)), { response: { status, data: { error, code } } });
}
