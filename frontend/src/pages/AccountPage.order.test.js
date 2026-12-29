// The order of the Account page's settings. Peter, 2026-12-15: "Privacy
// and AI usage settings should be together. There is now Glean settings
// in between". Default AI usage stands right under Default privacy, Glean
// right after it; the other rows keep their order.
let mockUserCtx;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => mockUserCtx,
}));
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    post: jest.fn(),
    delete: jest.fn(),
    put: jest.fn(),
    get: jest.fn(() => new Promise(() => {})),
  },
}));
jest.mock('../components/ModelSelector', () => () => null);

import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import api from '../api';
import AccountPage from './AccountPage';
import { TWEET_SEED_LABEL } from '../utils/tweetSeed';

const user = {
  username: 'ana', email: 'ana@example.com', twitter_login: true,
  pending_email: null, pending_email_expired: false, plan: 'alpha',
  default_privacy_level: 'private', default_ai_usage: 'chat',
  glean_available: true, glean_enabled: true,
  external_content_available: true, external_content_enabled: false,
  share_v1_available: true, public_sharing_enabled: false,
  prefill_consent: 'yes',
};

const ORDER = [
  'Background tasks', 'Default privacy', 'Default AI usage', 'Glean',
  'External references', 'Public sharing', TWEET_SEED_LABEL, 'Craft mode',
  'AI Preferences',
];

// Each setting's name as it appears on the page (a label or a switch's
// name), the first match in the Settings part.
const row = (name) => screen.getAllByText(name, { exact: true })[0];

test('the settings come in this order, privacy and AI usage together', () => {
  mockUserCtx = { user, setUser: jest.fn() };
  render(<MemoryRouter><AccountPage /></MemoryRouter>);
  const rows = ORDER.map(row);
  for (let i = 1; i < rows.length; i += 1) {
    const follows = rows[i - 1].compareDocumentPosition(rows[i])
      & Node.DOCUMENT_POSITION_FOLLOWING;
    expect([ORDER[i - 1], ORDER[i], Boolean(follows)]).toEqual([ORDER[i - 1], ORDER[i], true]);
  }
});

test("Loore's voice stands between the default model and the background tasks", async () => {
  mockUserCtx = { user, setUser: jest.fn() };
  api.get.mockImplementation((path) => (path === '/voices'
    ? Promise.resolve({ data: { current: null, default: 's', voices: [{ id: 's', name: 'Seraphina' }] } })
    : new Promise(() => {})));
  render(<MemoryRouter><AccountPage /></MemoryRouter>);
  const voice = (await screen.findByText("Loore's voice")).parentElement;
  expect(voice.previousElementSibling).toHaveTextContent('Default model');
  expect(voice.nextElementSibling).toHaveTextContent('Background tasks');
});

test('without Glean, External references and Public sharing nothing else moves', () => {
  mockUserCtx = {
    user: { ...user, glean_available: false, external_content_available: false,
      share_v1_available: false },
    setUser: jest.fn(),
  };
  render(<MemoryRouter><AccountPage /></MemoryRouter>);
  const privacy = row('Default privacy');
  const aiUsage = row('Default AI usage');
  expect(screen.queryByRole('switch', { name: 'Glean' })).toBeNull();
  // The AI usage row is the next row after the privacy row.
  expect(privacy.parentElement.nextElementSibling).toBe(aiUsage.parentElement);
});
