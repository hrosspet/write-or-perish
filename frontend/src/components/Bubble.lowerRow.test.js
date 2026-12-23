// The card opens wherever the hand is shown, its lower row included; the
// links and buttons on it keep their own action (A.241).
jest.mock('./MarkdownBody', () => () => null);
jest.mock('./BubbleKebabMenu', () => () => null);
jest.mock('react-router-dom', () => ({
  Link: ({ children, to }) => <a href={to} onClick={(e) => e.preventDefault()}>{children}</a>,
}), { virtual: true });
jest.mock('../contexts/UserContext', () => ({ useUser: () => ({ user: { username: 'mara' } }) }));

import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import Bubble from './Bubble';

const card = {
  id: 7, preview: 'One line.', created_at: '2026-12-20T10:00:00Z',
  username: 'ines', child_count: 2,
};

test('the lower row opens the card; its link and reply button do not', () => {
  const onClick = jest.fn();
  const reply = jest.fn();
  render(<Bubble node={card} onClick={onClick}
    actions={[{ kind: 'reply', label: 'Reply', action: reply }]} />);

  fireEvent.click(screen.getByText('2'));
  expect(reply).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByText('ines'));
  expect(onClick).not.toHaveBeenCalled();

  fireEvent.click(screen.getByText('ines').parentElement);
  expect(onClick).toHaveBeenCalledTimes(1);
});

test('the number of replies opens the card where it is not a button', () => {
  const onClick = jest.fn();
  render(<Bubble node={card} onClick={onClick} />);
  fireEvent.click(screen.getByText('2'));
  expect(onClick).toHaveBeenCalledWith(7, expect.anything());
});
