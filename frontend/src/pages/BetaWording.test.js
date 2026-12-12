// The Beta's wording (BETA_WORDING; Peter, 2026-11-24: "yes, this should
// all change with the Beta launch"). Off, the landing, Why Loore, Vision and
// Welcome pages read exactly as before; on, they say Beta, the landing and
// Why Loore say in one line what the Beta is (no price, no date, no link to
// the prices), and Why Loore names who builds Loore and his X account. The
// public pages ask GET /api/public/status; the Welcome page reads the
// signed-in user's `beta_wording`.
let mockAnswer = null;
const mockGets = [];
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (path) => {
      mockGets.push(path);
      return mockAnswer ? mockAnswer() : new Promise(() => {});
    },
  },
}));
let mockUser = null;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser, setUser: () => {} }),
}));
// The Welcome page's import line and X card have their own tests.
jest.mock('../components/ImportData', () => () => null);
jest.mock('../components/PrefillConsentCard', () => () => null);

import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import LandingPage from '../components/LandingPage';
import WhyLoorePage from './WhyLoorePage';
import VisionPage from './VisionPage';
import WelcomePage from './WelcomePage';
import { forgetBetaWording } from '../hooks/useBetaWording';

const NOTE = 'Loore is in Beta. It is a paid product, with a free period to try it first.';
const FOUNDER = 'Loore is built by Peter Hrosso. You can write to him on X: @hrosspet.';
const ALPHA_WELCOME = "You're one of the first people here. This is an alpha — things are raw, evolving, alive. Your experience and your feedback shape what Loore becomes.";
const BETA_WELCOME = "You're one of the first people here. Loore is in Beta — still changing. Your experience and your feedback shape what Loore becomes.";

const ok = (data) => () => Promise.resolve({ data });

beforeAll(() => {
  window.IntersectionObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
});

beforeEach(() => {
  forgetBetaWording();
  mockAnswer = null;
  mockGets.length = 0;
  mockUser = null;
});

const show = (Page) => render(<MemoryRouter><Page /></MemoryRouter>);
const buttons = (label) => screen.queryAllByRole('link', { name: `${label} →` });
const notes = () => screen.queryAllByText(NOTE);

// Nothing about prices on any of these pages, in either state (Peter,
// 2026-12-11: "there should be no prices mentioned").
const saysNoPrice = (container) => {
  expect(container).not.toHaveTextContent(/\$|USD|€|price|pricing|a month|per month/i);
  expect(container.querySelector('a[href*="pricing"]')).toBeNull();
};

describe('landing page', () => {
  test('off: "Join the Alpha" and no note', async () => {
    mockAnswer = ok({ beta_wording: false });
    const { container } = show(LandingPage);
    await waitFor(() => expect(mockGets).toEqual(['/public/status']));
    expect(buttons('Join the Alpha')).toHaveLength(1);
    expect(buttons('Begin your lore')).toHaveLength(1);
    expect(buttons('Join the Beta')).toHaveLength(0);
    expect(notes()).toHaveLength(0);
    expect(container).not.toHaveTextContent(/Beta/);
    saysNoPrice(container);
  });

  test('while the answer has not arrived: the old wording', () => {
    const { container } = show(LandingPage);
    expect(buttons('Join the Alpha')).toHaveLength(1);
    expect(container).not.toHaveTextContent(/Beta/);
  });

  test('on: "Join the Beta", and the note under each of the two sign-in buttons', async () => {
    mockAnswer = ok({ beta_wording: true });
    const { container } = show(LandingPage);
    await waitFor(() => expect(buttons('Join the Beta')).toHaveLength(1));
    expect(buttons('Join the Alpha')).toHaveLength(0);
    expect(notes()).toHaveLength(2);
    // Each note follows its button, inside the same block.
    for (const label of ['Join the Beta', 'Begin your lore']) {
      const [button] = buttons(label);
      expect(button).toHaveAttribute('href', '/login?returnUrl=%2F');
      const next = button.nextElementSibling;
      expect(next.tagName).toBe('P');
      expect(next).toHaveTextContent(NOTE);
    }
    expect(container).not.toHaveTextContent(/Alpha/);
    saysNoPrice(container);
  });
});

describe('Why Loore', () => {
  const OLD_LINE = "And this is just the Alpha. There's so much more to come.";

  test('off: the Alpha line and "Join the Alpha", nobody named', async () => {
    mockAnswer = ok({ beta_wording: false });
    const { container } = show(WhyLoorePage);
    await waitFor(() => expect(mockGets).toEqual(['/public/status']));
    expect(screen.getByText(OLD_LINE)).toBeInTheDocument();
    expect(buttons('Join the Alpha')).toHaveLength(1);
    expect(container).not.toHaveTextContent(/Beta/);
    expect(container).not.toHaveTextContent(/Hrosso|hrosspet/);
    expect(container.querySelector('a[href*="x.com"]')).toBeNull();
    saysNoPrice(container);
  });

  test('on: the Beta line, "Join the Beta", and who builds Loore with his X account', async () => {
    mockAnswer = ok({ beta_wording: true });
    const { container } = show(WhyLoorePage);
    await waitFor(() => expect(buttons('Join the Beta')).toHaveLength(1));
    expect(screen.queryByText(OLD_LINE)).toBeNull();
    expect(screen.getByText(NOTE)).toBeInTheDocument();
    expect(buttons('Join the Alpha')).toHaveLength(0);
    const [button] = buttons('Join the Beta');
    const founder = button.nextElementSibling;
    expect(founder.tagName).toBe('P');
    expect(founder.textContent).toBe(FOUNDER);
    const x = screen.getByRole('link', { name: '@hrosspet' });
    expect(founder).toContainElement(x);
    expect(x).toHaveAttribute('href', 'https://x.com/hrosspet');
    expect(x).toHaveAttribute('target', '_blank');
    expect(x.getAttribute('rel')).toContain('noopener');
    // The vision link stays, after the founder's line.
    expect(founder.nextElementSibling).toHaveTextContent('Read the full vision');
    expect(container).not.toHaveTextContent(/Alpha/);
    saysNoPrice(container);
  });
});

describe('Vision', () => {
  test('off: "Join the Alpha"', async () => {
    mockAnswer = ok({ beta_wording: false });
    const { container } = show(VisionPage);
    await waitFor(() => expect(mockGets).toEqual(['/public/status']));
    expect(buttons('Join the Alpha')).toHaveLength(1);
    expect(container).not.toHaveTextContent(/Beta/);
  });

  test('on: "Join the Beta" and nothing else changes', async () => {
    mockAnswer = ok({ beta_wording: false });
    const off = show(VisionPage);
    await waitFor(() => expect(mockGets).toHaveLength(1));
    const before = off.container.textContent;
    off.unmount();
    forgetBetaWording();
    mockAnswer = ok({ beta_wording: true });
    const { container } = show(VisionPage);
    await waitFor(() => expect(buttons('Join the Beta')).toHaveLength(1));
    expect(buttons('Join the Alpha')).toHaveLength(0);
    expect(container.textContent).toBe(before.replace('Join the Alpha', 'Join the Beta'));
    expect(notes()).toHaveLength(0);
    // The "Coming soon" badges stay.
    expect(screen.getAllByText('Coming soon').length).toBeGreaterThan(0);
    saysNoPrice(container);
  });
});

describe('Welcome', () => {
  test('off: the alpha sentence', () => {
    mockUser = { id: 1, approved: true, beta_wording: false };
    const { container } = show(WelcomePage);
    expect(screen.getByText(ALPHA_WELCOME)).toBeInTheDocument();
    expect(container).not.toHaveTextContent(/Beta/);
    // Signed in, the page reads the user, not the public status.
    expect(mockGets).toEqual([]);
  });

  test('a user from a server without the field: the alpha sentence', () => {
    mockUser = { id: 1, approved: true };
    show(WelcomePage);
    expect(screen.getByText(ALPHA_WELCOME)).toBeInTheDocument();
  });

  test('on: the Beta sentence', () => {
    mockUser = { id: 1, approved: true, beta_wording: true };
    const { container } = show(WelcomePage);
    expect(screen.getByText(BETA_WELCOME)).toBeInTheDocument();
    expect(container).not.toHaveTextContent(/alpha/i);
    saysNoPrice(container);
    expect(mockGets).toEqual([]);
  });
});
