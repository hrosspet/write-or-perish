// Bubble's footer pulls in react-router + the user context, and
// MarkdownBody pulls in react-markdown (ESM, untransformed by CRA jest).
// None of that matters for the title/body logic under test.
jest.mock('./MarkdownBody', () => () => null);
jest.mock('./NodeFooter', () => () => null);
jest.mock('./BubbleKebabMenu', () => () => null);

import React from 'react';
import { render, screen } from '@testing-library/react';
import Bubble, { splitPreview, withoutMarks } from './Bubble';

// The viewer the card is drawn for (null: signed out, as the other tests).
let mockViewer = null;
jest.mock('../contexts/UserContext', () => ({ useUser: () => mockViewer }));

const card = (overrides) => ({
  id: 1,
  preview: '# 2026-09-05 12:12:01 Voice note\nFirst line of the transcript.',
  created_at: '2026-09-05T12:12:01Z',
  username: 'v',
  child_count: 0,
  ...overrides,
});

test('splitPreview strips the heading marker and separates body', () => {
  expect(splitPreview('# Title\nBody line')).toEqual({ title: 'Title', body: 'Body line', isHeading: true });
  expect(splitPreview('Just one line')).toEqual({ title: 'Just one line', body: '', isHeading: false });
  expect(splitPreview('')).toEqual({ title: '', body: '', isHeading: false });
});

test('the lines under the title are plain: no marks of headings, quotes and bold', () => {
  expect(withoutMarks('One line.\n\n## What @ana read\n\n**Somebody who** left'))
    .toBe('One line.\n\nWhat @ana read\n\nSomebody who left');
  expect(withoutMarks('> **Saturday**\n>\n> Today')).toBe('Saturday\n\nToday');
  expect(withoutMarks('Cut off in **the midd...')).toBe('Cut off in the midd...');
  expect(withoutMarks('#tag 2 ** 3 = 8, 5 > 3, - a point')).toBe('#tag 2 ** 3 = 8, 5 > 3, - a point');
  expect(withoutMarks('')).toBe('');
  render(<Bubble node={card({ preview: '# Title\n## Part\nWords' })} />);
  expect(screen.getByText(/^Part\s+Words$/)).toBeInTheDocument();
});

test('code under the title stays as it is written', () => {
  const same = (text) => expect(withoutMarks(text)).toBe(text);
  same('```sh\n# install it\nnpm i\n```');
  same('Do this:\n\n```\n# cut off\n> by the **end** of');
  same('~~~\n**a**\n~~~');
  same('Call `f(*a, **kw)` and `**x**`');
  same('Cut off in `f(*a, **kw');
  same('    # four spaces are code');
  same('> ```\n> # in a quote\n> ```');
  // Around it the marks go as before.
  expect(withoutMarks('## Part\n```\n# a\n```\n## Next **one**, `**b**` **c**'))
    .toBe('Part\n```\n# a\n```\nNext one, `**b**` c');
  expect(withoutMarks('**run `npm i` first**')).toBe('run `npm i` first');
  expect(withoutMarks('A lone ` and\n## a part')).toBe('A lone ` and\na part');
});

test('without a thread name the first line is the title', () => {
  render(<Bubble node={card()} />);
  expect(screen.getByText('2026-09-05 12:12:01 Voice note')).toBeInTheDocument();
  expect(screen.getByText('First line of the transcript.')).toBeInTheDocument();
});

test('a thread name replaces a markdown heading; the rest stays as the body', () => {
  render(<Bubble node={card({ thread_name: 'Teplárna plan' })} />);
  expect(screen.getByText('Teplárna plan')).toBeInTheDocument();
  expect(screen.queryByText('2026-09-05 12:12:01 Voice note')).not.toBeInTheDocument();
  expect(screen.getByText('First line of the transcript.')).toBeInTheDocument();
});

test("an errand's headings (A.240) are no raw marks on a card of Loore's", () => {
  const { rerender } = render(<Bubble node={card({ llm_model: 'm', preview: 'So it fits.\n\n### Errand\nI could find out.' })} />);
  expect(screen.getByText('I could find out.')).toBeInTheDocument();
  rerender(<Bubble node={card({ llm_model: 'm', preview: '### What came back\n\nThe signer is liable.' })} />);
  expect(screen.getByText('What came back')).toBeInTheDocument();
  // Nor on a card of the person's own: every card is plain text (A.111).
  rerender(<Bubble node={card({ preview: 'Mine\n### Errand\nmy own words' })} />);
  expect(screen.getByText(/my own words/)).toHaveTextContent('Errand my own words');
  expect(screen.queryByText(/###/)).not.toBeInTheDocument();
});

test('a thread name on plain text keeps every line as the body', () => {
  render(<Bubble node={card({ preview: 'Quick thought about X\nand a second line.', thread_name: 'Thoughts on X' })} />);
  expect(screen.getByText('Thoughts on X')).toBeInTheDocument();
  // Both lines stay: the first one was not a heading, so nothing is skipped.
  expect(screen.getByText(/Quick thought about X/)).toBeInTheDocument();
  expect(screen.getByText(/and a second line\./)).toBeInTheDocument();
});

test('a thread name on a one-line plain entry keeps that line as the body', () => {
  render(<Bubble node={card({ preview: 'Quick thought about X', thread_name: 'Thoughts on X' })} />);
  expect(screen.getByText('Thoughts on X')).toBeInTheDocument();
  expect(screen.getByText('Quick thought about X')).toBeInTheDocument();
});

test('a thread name on a heading-only entry shows just the name', () => {
  render(<Bubble node={card({ preview: '# 2026-09-05 12:12:01 Voice note', thread_name: 'Named' })} />);
  expect(screen.getByText('Named')).toBeInTheDocument();
  expect(screen.queryByText(/Voice note/)).not.toBeInTheDocument();
});

test('a blank thread name falls back to the title', () => {
  render(<Bubble node={card({ thread_name: '   ' })} />);
  expect(screen.getByText('2026-09-05 12:12:01 Voice note')).toBeInTheDocument();
});

test("a reply's quote markers are left out of its card (#435: a gleaning above a Glean again)", () => {
  render(<Bubble node={card({
    preview: undefined,
    content: 'Two tweets today.\n\nWhy this one. {quote_ext:12}\n\nAnd {quote:7} this one.',
  })} />);
  expect(screen.getByText('Two tweets today.')).toBeInTheDocument();
  const body = screen.getByText(/Why this one\./);
  expect(body.textContent).not.toMatch(/\{quote/);
  expect(body.textContent).toMatch(/And this one\./);
});

test('a glean prompt wears the iPhone tags: Glean, Glean: News, Glean: World risks', () => {
  const tag = (prompt_key) => {
    const { unmount } = render(<Bubble node={card({ is_system_prompt: true, prompt_key })} />);
    const found = ['Glean', 'Glean: News', 'Glean: World risks', 'Read news', 'Read world risks']
      .filter((t) => screen.queryByText(t));
    unmount();
    return found;
  };
  expect(tag('read')).toEqual(['Glean']);
  expect(tag('read_thread')).toEqual(['Glean']);
  expect(tag('read_news')).toEqual(['Glean: News']);
  expect(tag('read_world_risks')).toEqual(['Glean: World risks']);
});


test('the People glean is tagged "Glean: People" for a viewer with several sources', () => {
  const several = { user: { glean_enabled: true, glean_sources: [
    { key: 'people', name: 'People' }, { key: 'news', name: 'News' }] } };
  const one = { user: { glean_enabled: true } };
  const show = (value) => {
    mockViewer = value;
    const { unmount } = render(
      <Bubble node={card({ is_system_prompt: true, prompt_key: 'read' })} />);
    const found = ['Glean', 'Glean: People'].filter((t) => screen.queryByText(t));
    unmount();
    mockViewer = null;
    return found;
  };
  expect(show(several)).toEqual(['Glean: People']);
  expect(show(one)).toEqual(['Glean']);
});
