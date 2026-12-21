// Step 04 of the vision page has an address of its own,
// /vision#find-your-people (Peter, 2026-12-18: the pricing page's
// Supporter card links there). The router scrolls to no hash by itself,
// so the page does, on a fresh load and on a navigation inside the app;
// without a hash nothing scrolls.
jest.mock('../api', () => ({
  __esModule: true,
  default: { get: () => new Promise(() => {}) },
}));

import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { Link, MemoryRouter, Route, Routes } from 'react-router-dom';
import VisionPage, { FIND_YOUR_PEOPLE_ID } from './VisionPage';
import { VISION_PATH } from '../utils/pricing';

let scrolled;

beforeAll(() => {
  window.IntersectionObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
});

beforeEach(() => {
  scrolled = [];
  Element.prototype.scrollIntoView = function scrollIntoView(options) {
    scrolled.push({ el: this, options });
  };
});

afterEach(() => {
  delete Element.prototype.scrollIntoView;
});

const at = (entry) => render(
  <MemoryRouter initialEntries={[entry]}>
    <Routes>
      <Route path="/vision" element={<VisionPage />} />
      <Route path="/pricing" element={<Link to={VISION_PATH}>larger vision</Link>} />
    </Routes>
  </MemoryRouter>,
);

test('step 04 carries the id, below the fixed bar when scrolled to', () => {
  at('/vision');
  const step = document.getElementById(FIND_YOUR_PEOPLE_ID);
  expect(FIND_YOUR_PEOPLE_ID).toBe('find-your-people');
  expect(step).not.toBeNull();
  expect(step).toHaveTextContent('04');
  expect(step).toHaveTextContent('Find your people.');
  expect(step.style.scrollMarginTop).toBe('72px');
  // The pricing page links to this step.
  expect(VISION_PATH).toBe(`/vision#${FIND_YOUR_PEOPLE_ID}`);
});

test('a fresh load of /vision#find-your-people scrolls to step 04 once it is drawn', async () => {
  at('/vision#find-your-people');
  await waitFor(() => expect(scrolled).toHaveLength(1));
  expect(scrolled[0].el.id).toBe('find-your-people');
  expect(scrolled[0].options).toEqual({ block: 'start' });
});

test('/vision without a hash scrolls nowhere', async () => {
  at('/vision');
  await act(async () => { await new Promise((r) => setTimeout(r, 50)); });
  expect(scrolled).toHaveLength(0);
});

test('a link inside the app to the step scrolls to it too', async () => {
  at('/pricing');
  fireEvent.click(screen.getByRole('link', { name: 'larger vision' }));
  await waitFor(() => expect(scrolled).toHaveLength(1));
  expect(scrolled[0].el.id).toBe('find-your-people');
});

test('a hash that names nothing on the page scrolls nowhere', async () => {
  at('/vision#nowhere');
  await act(async () => { await new Promise((r) => setTimeout(r, 50)); });
  expect(scrolled).toHaveLength(0);
});
