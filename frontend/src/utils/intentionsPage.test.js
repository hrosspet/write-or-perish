import {
  WORDS, itemsOf, sectionsWithOwn, traceOf,
} from './intentionsPage';

const LIST = [
  '# Endorsed', '## Sail', '*active*', 'One trip.', '',
  '# Inferred', '## Teach', '*inferred*', 'Again.', '',
  '## Teach', '*inferred*', 'By the sea.', '', '## Build', '*inferred*', 'Boats.',
].join('\n');
const own = (key, name, kind = 'inferred') => ({ key, name, kind });
const ALL = [own('s', 'Sail', 'endorsed'), own('t1', 'Teach'), own('t2', 'Teach'), own('b', 'Build')];
const keys = (sections) => sections.map((s) => s.entries.map((e) => (e.own ? e.own.key : null)));

test('each entry gets what the server knows about it, two of one name in their order', () => {
  expect(keys(sectionsWithOwn(LIST, ALL))).toEqual([['s'], ['t1', 't2', 'b']]);
});

test('where the two readings differ, only a name both have once gets its buttons', () => {
  expect(keys(sectionsWithOwn(LIST, ALL.slice(0, 2).concat(ALL[3])))).toEqual([['s'], [null, null, 'b']]);
  expect(keys(sectionsWithOwn(LIST, null))).toEqual([[null], [null, null, null]]);
});

const inferred = (entries) => ({
  title: 'Inferred', entries: entries.map((key) => ({ name: key, own: own(key, key) })),
});
const order = (section, traces) => itemsOf(section, traces).map((i) => (i.trace ? `(${i.key})` : i.key));

test('a line stands where its entry was, also beside other lines', () => {
  let section = inferred(['a', 'b', 'c']);
  const traces = [];
  const take = (key) => {
    traces.push(traceOf(itemsOf(section, traces), 'Inferred', key, { text: key }));
    section = inferred(section.entries.map((e) => e.own.key).filter((k) => k !== key));
  };
  take('b');
  expect(order(section, traces)).toEqual(['a', '(b)', 'c']);
  take('c');
  expect(order(section, traces)).toEqual(['a', '(b)', '(c)']);
  take('a');
  expect(order(section, traces)).toEqual(['(a)', '(b)', '(c)']);
  // b is back: the line of c stays under it.
  expect(order(inferred(['b']), traces.filter((t) => t.key !== 'b'))).toEqual(['(a)', 'b', '(c)']);
  // Another section shows none of them.
  expect(order({ title: 'Endorsed', entries: [] }, traces)).toEqual([]);
});

test('no exclamation in what the page says', () => {
  const said = Object.values(WORDS).map((w) => (typeof w === 'function' ? w('x') : w));
  expect(said.filter((w) => w.includes('!'))).toEqual([]);
});
