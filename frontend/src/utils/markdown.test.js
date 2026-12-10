import {
  checklistLines, checklistRefs, hasCheckboxItem, insertEdit, insertItemAfter, stripInlineMarkdown, tickEdit,
  toggleCheckbox,
} from './markdown';

// The Todo page parses raw source lines itself, so its item labels keep their
// inline markdown. The helpers match lines by stripped plain text; keying on
// the stripped label is what makes a link-bearing item toggleable.
const content = [
  '## Financial investments',
  '- [ ] Monitor markets',
  '- [ ] CC artifact with my [financials](https://claude.ai/code/artifact/abc?via=x)',
].join('\n');
const rawLabel = 'CC artifact with my [financials](https://claude.ai/code/artifact/abc?via=x)';

test('stripInlineMarkdown reduces a link to its text', () => {
  expect(stripInlineMarkdown(rawLabel)).toBe('CC artifact with my financials');
});

test('a link-bearing item toggles when keyed by its stripped label', () => {
  const out = toggleCheckbox(content, stripInlineMarkdown(rawLabel).trim(), false);
  expect(out.split('\n')[2]).toBe(`- [x] ${rawLabel}`);
  // The raw label does not match, which is why the Todo page must strip first.
  expect(toggleCheckbox(content, rawLabel, false)).toBe(content);
});

test('inserting after a link-bearing item lands below it', () => {
  const out = insertItemAfter(content, stripInlineMarkdown(rawLabel).trim(), 'New task');
  expect(out.split('\n')[3]).toBe('- [ ] New task');
});

test('hasCheckboxItem matches the same lines toggleCheckbox changes', () => {
  expect(hasCheckboxItem(content, stripInlineMarkdown(rawLabel).trim())).toBe(true);
  expect(hasCheckboxItem(content, 'Monitor markets')).toBe(true);
  // A heading or a reworded item is not a match.
  expect(hasCheckboxItem(content, 'Financial investments')).toBe(false);
  expect(hasCheckboxItem(content, 'Monitor the markets')).toBe(false);
});

// Several checklist lines with the same text (Peter, 2026-12-08: ticking one
// of four "- [ ] Done." under different headings ticked all four, and
// unticking one unticked all). A tick names its line by key, which of the
// lines with that key it is (occurrence) and how many there are (count).
describe('equal checklist labels', () => {
  const day = [
    '## Morning',
    '- [ ] Stretch',
    '- [ ] Done.',
    '## Work',
    '- [ ] Done.',
    '## Evening',
    '- [ ] Read',
    '- [ ] Done.',
    '## Night',
    '- [ ] Done.',
  ].join('\n');
  const changedLines = (before, after) => {
    const a = before.split('\n');
    const b = after.split('\n');
    expect(b).toHaveLength(a.length);
    return a.map((line, i) => (line === b[i] ? null : i)).filter((i) => i !== null);
  };

  test('checklistLines numbers the lines with the same key and counts them', () => {
    const done = checklistLines(day).filter((l) => l.key === 'Done.');
    expect(done.map((l) => [l.index, l.occurrence, l.count])).toEqual([
      [2, 0, 4], [4, 1, 4], [7, 2, 4], [9, 3, 4],
    ]);
    const stretch = checklistLines(day).find((l) => l.key === 'Stretch');
    expect([stretch.occurrence, stretch.count]).toEqual([0, 1]);
  });

  test('ticking the 2nd of four equal lines ticks only that line', () => {
    const out = toggleCheckbox(day, 'Done.', false, 1, 4);
    expect(changedLines(day, out)).toEqual([4]);
    expect(out.split('\n')[4]).toBe('- [x] Done.');
  });

  test('unticking the 3rd when all are ticked unticks only that line', () => {
    const allTicked = day.replace(/- \[ \] Done\./g, '- [x] Done.');
    const out = toggleCheckbox(allTicked, 'Done.', true, 2, 4);
    expect(changedLines(allTicked, out)).toEqual([7]);
    expect(out.split('\n')[7]).toBe('- [ ] Done.');
    expect(out.split('\n').filter((l) => l === '- [x] Done.')).toHaveLength(3);
  });

  test('the clicked line gets the opposite of what it showed; the others keep theirs', () => {
    // Morning's is ticked, the rest are not.
    const mixed = day.replace('- [ ] Done.', '- [x] Done.');
    const tickWork = toggleCheckbox(mixed, 'Done.', false, 1, 4);
    expect(changedLines(mixed, tickWork)).toEqual([4]);
    expect(tickWork.split('\n')[2]).toBe('- [x] Done.');
    expect(tickWork.split('\n')[4]).toBe('- [x] Done.');
    const untickMorning = toggleCheckbox(mixed, 'Done.', true, 0, 4);
    expect(changedLines(mixed, untickMorning)).toEqual([2]);
    expect(untickMorning).toBe(day);
    // Already in the state the click asked for (ticked elsewhere): no change.
    expect(toggleCheckbox(mixed, 'Done.', false, 0, 4)).toBe(mixed);
  });

  test('equal labels at different indents and under different headings', () => {
    const nested = [
      '## A',
      '- [ ] Parent',
      '  - [ ] Done.',
      '- [ ] Done.',
      '## B',
      '- [ ] Other',
      '    - [x] Done.',
    ].join('\n');
    expect(checklistLines(nested).filter((l) => l.key === 'Done.').map((l) => l.index)).toEqual([2, 3, 6]);
    expect(changedLines(nested, toggleCheckbox(nested, 'Done.', false, 0, 3))).toEqual([2]);
    expect(toggleCheckbox(nested, 'Done.', false, 0, 3).split('\n')[2]).toBe('  - [x] Done.');
    const untick = toggleCheckbox(nested, 'Done.', true, 2, 3);
    expect(changedLines(nested, untick)).toEqual([6]);
    expect(untick.split('\n')[6]).toBe('    - [ ] Done.');
  });

  test('labels that differ only in inline markdown share a key and are told apart', () => {
    const styled = '- [ ] **Done.**\n- [ ] Done.\n- [ ] [Done.](https://example.com/x)';
    expect(checklistLines(styled).map((l) => [l.key, l.occurrence, l.count])).toEqual([
      ['Done.', 0, 3], ['Done.', 1, 3], ['Done.', 2, 3],
    ]);
    expect(toggleCheckbox(styled, 'Done.', false, 2, 3))
      .toBe('- [ ] **Done.**\n- [ ] Done.\n- [x] [Done.](https://example.com/x)');
    expect(toggleCheckbox(styled, 'Done.', false, 0, 3))
      .toBe('- [x] **Done.**\n- [ ] Done.\n- [ ] [Done.](https://example.com/x)');
  });

  test('a line with other text added above between render and save: the same line is ticked', () => {
    // The page counted Work's "Done." as the 2nd of 4; the text then got a
    // new line above it (another of this page's own edits, saved first).
    const newer = day.replace('## Work', '## Work\n- [ ] Call the bank');
    const out = toggleCheckbox(newer, 'Done.', false, 1, 4);
    expect(changedLines(newer, out)).toEqual([5]);
    expect(out.split('\n')[4]).toBe('- [ ] Call the bank');
    expect(out.split('\n')[5]).toBe('- [x] Done.');
  });

  test('a line with the same text added above between render and save: nothing is ticked', () => {
    // With the new line, occurrence 1 would be Morning's old line, not the
    // clicked one. The count differs (5, not 4), so nothing changes.
    const newer = day.replace('## Morning', '## Morning\n- [ ] Done.');
    expect(toggleCheckbox(newer, 'Done.', false, 1, 4)).toBe(newer);
    expect(hasCheckboxItem(newer, 'Done.', 1, 4)).toBe(false);
    // A line with that text removed: the same.
    const fewer = day.replace('## Night\n- [ ] Done.', '## Night');
    expect(toggleCheckbox(fewer, 'Done.', false, 1, 4)).toBe(fewer);
  });

  test('an occurrence the text does not have, or a label that is gone, changes nothing', () => {
    expect(toggleCheckbox(day, 'Done.', false, 4)).toBe(day);
    expect(toggleCheckbox(day, 'Done!', false, 0)).toBe(day);
    expect(hasCheckboxItem(day, 'Done.', 3, 4)).toBe(true);
    expect(hasCheckboxItem(day, 'Done.', 4)).toBe(false);
    expect(hasCheckboxItem(day, 'Done!', 0)).toBe(false);
  });

  test('without an occurrence every line with the label changes (the old rule, for callers without one)', () => {
    const out = toggleCheckbox(day, 'Done.', false);
    expect(changedLines(day, out)).toEqual([2, 4, 7, 9]);
  });

  test('a "- [ ]" line inside a code fence is counted but never changed by a tick on another line', () => {
    const fenced = [
      'How to write a checklist:',
      '```',
      '- [ ] Done.',
      '```',
      '- [ ] Done.',
    ].join('\n');
    // Counted on both sides with the same rule: the real line is the 2nd.
    expect(checklistLines(fenced).map((l) => [l.index, l.occurrence, l.count])).toEqual([[2, 0, 2], [4, 1, 2]]);
    const out = toggleCheckbox(fenced, 'Done.', false, 1, 2);
    expect(changedLines(fenced, out)).toEqual([4]);
    expect(out.split('\n')[2]).toBe('- [ ] Done.');
    // The old rule also rewrote the line in the code block.
    expect(changedLines(fenced, toggleCheckbox(fenced, 'Done.', false))).toEqual([2, 4]);
  });

  test('"+" under one of several equal rows adds below that row and its subtree', () => {
    const rows = '- [ ] Done.\n- [ ] Done.\n  - [ ] child\n- [ ] Done.';
    expect(insertItemAfter(rows, 'Done.', 'Next', 1, 3))
      .toBe('- [ ] Done.\n- [ ] Done.\n  - [ ] child\n- [ ] Next\n- [ ] Done.');
    expect(insertItemAfter(rows, 'Done.', 'Next', 2, 3))
      .toBe('- [ ] Done.\n- [ ] Done.\n  - [ ] child\n- [ ] Done.\n- [ ] Next');
    // Same rules as a tick: a different number of equal rows, or no such row.
    expect(insertItemAfter(rows, 'Done.', 'Next', 1, 2)).toBe(rows);
    expect(insertItemAfter(rows, 'Done.', 'Next', 3)).toBe(rows);
    // Without an occurrence (proposal rows): after the first.
    expect(insertItemAfter(rows, 'Done.', 'Next'))
      .toBe('- [ ] Done.\n- [ ] Next\n- [ ] Done.\n  - [ ] child\n- [ ] Done.');
  });

  test('tickEdit and insertEdit pass the line on', () => {
    expect(changedLines(day, tickEdit('Done.', false, 3, 4)(day))).toEqual([9]);
    expect(insertEdit('Done.', 'Sleep', 3, 4)(day).split('\n').slice(-2)).toEqual(['- [ ] Done.', '- [ ] Sleep']);
  });
});

// Where each rendered checklist line sits in the text a tick edits.
describe('checklistRefs', () => {
  test('a whole text: by the offset of each line\'s "-"', () => {
    const text = '# H\n- [ ] Done.\n  - [x] Done.';
    expect([...checklistRefs(text).entries()]).toEqual([
      [4, { key: 'Done.', occurrence: 0, count: 2 }],
      [18, { key: 'Done.', occurrence: 1, count: 2 }],
    ]);
  });

  test('pieces between quotes count the lines of the whole text', () => {
    const whole = '- [ ] Done.\n{quote:1}\n- [ ] Done.\n- [ ] Done. {quote:2} more\n{quote:3}- [ ] Done.';
    const parts = whole.split(/(\{quote:\d+\})/);
    const startOf = (i) => parts.slice(0, i).join('').length;
    // parts: [0] the first line, [2] "\n- [ ] Done.\n- [ ] Done. ",
    // [4] " more\n", [6] "- [ ] Done."
    expect([...checklistRefs(parts[0], parts[0], whole, 0).values()]).toEqual([
      { key: 'Done.', occurrence: 0, count: 2 },
    ]);
    expect([...checklistRefs(parts[2], parts[2], whole, startOf(2)).values()]).toEqual([
      { key: 'Done.', occurrence: 1, count: 2 },
      // Cut by a quote: named by its whole line.
      { key: 'Done. {quote:2} more', occurrence: 0, count: 1 },
    ]);
    // A piece that starts after a quote on the same line: that line is not
    // a checklist line of the whole text, so it is left out.
    expect(checklistRefs(parts[6], parts[6], whole, startOf(6)).size).toBe(0);
  });

  test('the trimmed text above a proposal card counts over the whole entry', () => {
    const whole = '\n  - [ ] Done.\n- [ ] Done.\n\n:::share\n- [ ] Done.\n:::\n\n- [ ] Done.';
    const above = '- [ ] Done.\n- [ ] Done.';
    const refs = checklistRefs(above, above, whole, whole.indexOf(above));
    // The first line lost its indent to the trim and is still named.
    expect([...refs.entries()]).toEqual([
      [0, { key: 'Done.', occurrence: 0, count: 4 }],
      [12, { key: 'Done.', occurrence: 1, count: 4 }],
    ]);
    expect(toggleCheckbox(whole, 'Done.', false, 0, 4)).toBe(whole.replace('  - [ ] Done.', '  - [x] Done.'));
  });

  test('a repaired image link: positions in the repaired text, lines of the stored one', () => {
    const stored = '[\n\n![a](https://example.com/a.png)\n\n](https://example.com)\n- [ ] Done.\n- [ ] Done.';
    const repaired = '[![a](https://example.com/a.png)](https://example.com)\n- [ ] Done.\n- [ ] Done.';
    expect([...checklistRefs(repaired, stored).entries()]).toEqual([
      [repaired.indexOf('- [ ] Done.'), { key: 'Done.', occurrence: 0, count: 2 }],
      [repaired.lastIndexOf('- [ ] Done.'), { key: 'Done.', occurrence: 1, count: 2 }],
    ]);
    // When the repair changed the checklist lines themselves, nothing is named.
    expect(checklistRefs('- [ ] Done.', '- [ ] Done [').size).toBe(0);
  });
});
