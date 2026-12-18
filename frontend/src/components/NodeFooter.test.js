// The author label under a node. The Beta walk of 2026-12-12: a first
// reflection's first message, which Loore prepared and no model wrote,
// was labelled with a model's name. The server marks it `by_loore`; the
// label is "Loore". A reply a model wrote keeps the model's name.
jest.mock('../contexts/UserContext', () => ({ useUser: () => ({ user: { username: 'mara' } }) }));

import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import NodeFooter from './NodeFooter';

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
