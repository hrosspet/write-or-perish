jest.mock('./MarkdownBody', () => () => null);
jest.mock('./NodeFooter', () => () => null);
jest.mock('../contexts/UserContext', () => ({ useUser: () => null }));

import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import Bubble from './Bubble';

// A hovered card has a transform (its own stacking context), so it must be
// raised above later sibling cards while its menu is open.
test('the card is raised while its menu is open and released when it closes', () => {
  const node = { id: 1, preview: 'Title\nBody', created_at: '2026-09-05T12:12:01Z', username: 'v', child_count: 0 };
  const { container } = render(
    <Bubble node={node} actions={[{ label: 'Edit', action: () => {} }]} />
  );
  const card = container.firstChild;
  expect(card.style.zIndex).toBe('');
  fireEvent.click(screen.getByLabelText('More actions'));
  expect(card.style.zIndex).toBe('10');
  fireEvent.click(screen.getByLabelText('More actions'));
  expect(card.style.zIndex).toBe('');
});
