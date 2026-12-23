// Invented people for the tests of Introductions, in the shape of
// GET /introductions (docs/INTRODUCTIONS.md, "Server interface").
const texts = (id, whose = '') => ({
  title: `${whose}Title ${id}`, why: `${whose}Why ${id}`, together: `${whose}Together ${id}`,
  you_get: `${whose}You get ${id}`, they_get: `${whose}They get ${id}`, weak: `${whose}Weak ${id}`,
});
export const OWN_INTENTION = {
  id: 90, text: 'Build the rain organ.\n\nEvery valve sticks after the first frost.', url: '/@marek_o/build-the-rain-organ',
};
export const CARD = {
  name: 'Marek Oduya', about: '39, builds instruments', contact: '@marek_records on X',
  username: 'marek_o', suggested_contact: '@marek_records on X', saved: true, contact_used: true,
};
export const ASKED = {
  at: '2026-12-22T09:00:00Z', contact: CARD.contact, ended_by_you: false,
};
export const UNTIL = '2027-01-05T09:00:00Z';

const account = (id) => ({
  kind: 'loore', name: `Person ${id}`, username: `person_${id}`, about: `About ${id}`, url: `/@person_${id}`,
});

/** With somebody on Loore, for the person who searched. */
export function introduction(id = 1, rest = {}) {
  return {
    id, search_id: 7, position: id, state: 'new', created_at: '2026-12-20T09:00:00Z', ...texts(id),
    own: OWN_INTENTION, person: account(id),
    intention: { id: 100 + id, text: `Intention ${id}`, url: `/@person_${id}/intention` },
    asked: null, taken_back: false, contact: null, thread: null, in_thread: false,
    their_side: texts(id, 'Their '), ...rest,
  };
}

/** The same once it did not come about: nothing of the other person is left. */
export function over(id = 1) {
  return introduction(id, {
    state: 'over', asked: ASKED, title: null, why: undefined, together: undefined, you_get: undefined,
    they_get: undefined, weak: undefined, person: null, intention: null, their_side: null,
  });
}

/** With somebody of the Community Archive. */
export function archived(id = 1, rest = {}) {
  return {
    id, search_id: 7, position: id, state: 'new', created_at: '2026-12-20T09:00:00Z', ...texts(id),
    own: OWN_INTENTION, guess: `Guess ${id}`,
    person: { kind: 'archive', handle: `person_${id}`, name: `Person ${id}`, url: `https://x.com/person_${id}` },
    posts: [{ text: `Post ${id}`, date: '2026-11-05', url: `https://x.com/person_${id}/status/1` }],
    message: { state: 'none', message: '', for_them: '', error: null },
    page: null, answer: null, ...rest,
  };
}

/** What somebody else asked, for the person they asked. */
export function request(id = 1, rest = {}) {
  return {
    id, state: 'open', ...texts(id), person: account(id),
    intention: { id: 100 + id, text: `Intention ${id}`, url: `/@person_${id}/intention` },
    own: OWN_INTENTION, asked: { at: ASKED.at, until: UNTIL, contact: null }, contact: null, thread: null, in_thread: false,
    their_side: null, ...rest,
  };
}

export function search(state, rest = {}) {
  return {
    id: 7, state, intentions: 1, people_total: 1228, people_read: 0, written_total: 0, written: 0, found: 0,
    error: null, started_at: '2026-12-20T08:50:00Z', finished_at: null, ...rest,
  };
}

export const SENDER = { name: 'marek_o', username: 'marek_o', handle: 'marek_records' };

export function overview(rest = {}) {
  return {
    people: { total: 1228, archive: true }, own: [OWN_INTENTION], card: CARD,
    search: null, can_search: true, next_search_at: null, refusal: null,
    introductions: [], requests: [], sender: SENDER, ...rest,
  };
}

export const DONE = {
  search: search('done', { people_read: 1228, written_total: 24, written: 24, found: 2 }),
  can_search: false, next_search_at: '2026-12-27T08:50:00Z',
  introductions: [introduction(1), introduction(2)],
};

export function refused(status, error, code = 'refused') {
  return Object.assign(new Error(String(status)), { response: { status, data: { error, code } } });
}
