import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import NodeFooter from './NodeFooter';

jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: { id: 1, username: 'anna' } }),
}));
jest.mock('./CircleReaders', () => () => null);

const renderFooter = (props) => render(
  <MemoryRouter>
    <NodeFooter username="claude-fable-5.2" createdAt="2026-11-11T10:00:00Z"
      childrenCount={0} {...props} />
  </MemoryRouter>,
);

test('an AI reply in a shared thread shows the label in place of the model id', () => {
  renderFooter({
    llmModel: 'claude-fable-5.2',
    llmLabel: 'Claude Fable 5.2 via @ben',
    humanOwnerUsername: 'ben',
  });
  const link = screen.getByRole('link', { name: 'Claude Fable 5.2 via @ben' });
  expect(link).toHaveAttribute('href', '/dashboard/ben');
  expect(screen.queryByText('claude-fable-5.2')).toBeNull();
});

test('the label of my own AI reply links to my own page', () => {
  renderFooter({
    llmModel: 'claude-fable-5.2',
    llmLabel: 'Claude Fable 5.2 via @anna',
    humanOwnerUsername: 'anna',
  });
  expect(screen.getByRole('link', { name: 'Claude Fable 5.2 via @anna' }))
    .toHaveAttribute('href', '/dashboard');
});

test('without a label an AI reply shows its model, as before', () => {
  renderFooter({ llmModel: 'claude-fable-5.2', humanOwnerUsername: 'anna' });
  expect(screen.getByRole('link', { name: 'claude-fable-5.2' })).toBeInTheDocument();
});

// The Beta walk of 2026-12-12: a first reflection's first message, which
// Loore prepared and no model wrote, was labelled with a model's name. The
// server marks it `by_loore`; the label is "Loore". A reply a model wrote
// keeps the model's name.
const footer = (props) => render(
  <MemoryRouter>
    <NodeFooter username="gpt-6-luna" createdAt="2026-12-11T21:15:00Z" childrenCount={1}
      humanOwnerUsername="mara" {...props} />
  </MemoryRouter>,
);

test('a message Loore prepared is labelled Loore, not by its stored model', () => {
  footer({ llmModel: 'gpt-6-luna', byLoore: true });
  expect(screen.getByRole('link', { name: 'Loore' })).toBeInTheDocument();
  expect(screen.queryByText('gpt-6-luna')).toBeNull();
});

test('a reply a model wrote keeps the model name', () => {
  footer({ llmModel: 'gpt-6-luna' });
  expect(screen.getByRole('link', { name: 'gpt-6-luna' })).toBeInTheDocument();
});

test('on a public page it is attributed to its human as a model reply is', () => {
  footer({ llmModel: 'gpt-6-luna', byLoore: true, publicPage: true });
  expect(screen.getByRole('link', { name: 'Loore · via mara' })).toBeInTheDocument();
});
