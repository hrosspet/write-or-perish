// The field draws the server's numbers and nothing else. jsdom has no
// canvas, so the drawing goes to a stand-in that counts.
import React from 'react';
import { render, act } from '@testing-library/react';
import PeopleField from './PeopleField';

jest.mock('../../contexts/ThemeContext', () => ({ useTheme: () => ({ theme: 'dark' }) }));
let mockCalm = true;
jest.mock('../../utils/cohort', () => ({ prefersReducedMotion: () => mockCalm }));

// Every light is drawn as a small picture; the glow around one is larger.
let drawn;
let frames;
const context = () => ({
  setTransform: () => {}, fillRect: () => {}, clearRect: () => {},
  createRadialGradient: () => ({ addColorStop: () => {} }),
  drawImage(picture, x, y, width) { drawn.push({ width, alpha: this.globalAlpha }); },
});

beforeEach(() => {
  mockCalm = true;
  drawn = [];
  frames = [];
  jest.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(context);
  jest.spyOn(HTMLCanvasElement.prototype, 'getBoundingClientRect')
    .mockReturnValue({ left: 0, top: 0, width: 1000, height: 400 });
  jest.spyOn(window, 'requestAnimationFrame').mockImplementation((f) => frames.push(f));
  jest.spyOn(window, 'cancelAnimationFrame').mockImplementation(() => {});
});
afterEach(() => jest.restoreAllMocks());

let at = 1000;
const frame = () => {
  drawn = [];
  at += 200;
  act(() => { frames.splice(0).forEach((f) => f(at)); });
  // The copy of the resting lights is one picture as wide as the field.
  return drawn.filter((d) => d.width < 1000);
};

test('one light for each person of the pool; hidden from a screen reader', () => {
  const { container } = render(<PeopleField people={228} />);
  expect(frame()).toHaveLength(228);
  expect(container.querySelector('canvas')).toHaveAttribute('aria-hidden', 'true');
});

test('while people are read, as many are dimmed as the server says', () => {
  render(<PeopleField people={100} phase="reading" read={40} />);
  const lights = frame();
  const middle = (Math.min(...lights.map((d) => d.alpha)) + Math.max(...lights.map((d) => d.alpha))) / 2;
  expect(lights).toHaveLength(100);
  expect(lights.filter((d) => d.alpha < middle)).toHaveLength(40);
});

test('without motion, nothing moves once a state is drawn', () => {
  render(<PeopleField people={50} phase="reading" read={10} />);
  frame();
  for (let i = 0; i < 40 && frames.length; i += 1) frame();
  expect(frames).toHaveLength(0);
});

test('only the found stay when the others go out', () => {
  const ref = React.createRef();
  const { rerender } = render(<PeopleField ref={ref} people={50} phase="choosing" read={50} chosen={24} written={24} />);
  frame();
  rerender(<PeopleField ref={ref} people={50} phase="leaving" read={50} chosen={24} written={24} found={3} />);
  for (let i = 0; i < 60 && frames.length; i += 1) frame();
  expect(ref.current.foundPoints()).toHaveLength(3);
  expect(ref.current.foundPoints().every((p) => p.x > 0 && p.x < 1000)).toBe(true);
});
