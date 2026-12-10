import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import BubbleKebabMenu from './BubbleKebabMenu';

const items = [{ label: 'Edit', action: () => {} }];

// The wrapper is its own stacking context, so the open menu only stays above
// later positioned siblings (code blocks) if the wrapper itself is raised.
test('wrapper is raised above later positioned siblings while the menu is open', () => {
  render(<BubbleKebabMenu visible items={items} />);
  const wrapper = screen.getByLabelText('More actions').parentElement;
  expect(wrapper.style.zIndex).toBe('');
  fireEvent.click(screen.getByLabelText('More actions'));
  expect(wrapper.style.zIndex).toBe('10');
  fireEvent.click(screen.getByLabelText('More actions'));
  expect(wrapper.style.zIndex).toBe('');
});
