import React from 'react';
import { render, screen } from '@testing-library/react';
import whenOpened, { PAGE_NOT_LOADED, PART_NOT_LOADED, whenShown } from './whenOpened';

const Greeting = ({ name }) => <p>Hello {name}</p>;
const comes = () => Promise.resolve({ default: Greeting });
const fails = () => Promise.reject(new Error('Loading chunk 7 failed.'));

test('a page is fetched when it is shown, with a line until it is there', async () => {
  const load = jest.fn(comes);
  const Page = whenOpened(load);
  expect(load).not.toHaveBeenCalled();
  render(<Page name="Ines" />);
  expect(screen.getByText('Loading…')).toBeInTheDocument();
  expect(await screen.findByText('Hello Ines')).toBeInTheDocument();
  expect(screen.queryByText('Loading…')).toBeNull();
});

test('nothing stands in the place of a part of a page until it is there', async () => {
  const Part = whenShown(comes);
  const { container } = render(<Part name="Ines" />);
  expect(container).toBeEmptyDOMElement();
  expect(await screen.findByText('Hello Ines')).toBeInTheDocument();
});

test.each([
  ['page', whenOpened, PAGE_NOT_LOADED], ['part of a page', whenShown, PART_NOT_LOADED],
])('a %s whose file cannot be had says so', async (_, later, sentence) => {
  const Missing = later(fails);
  render(<Missing />);
  expect(await screen.findByRole('alert')).toHaveTextContent(sentence);
});
