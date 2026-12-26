// The plain on/off settings on the Account page are switches, not
// dropdowns: the name on the left, the switch on the right. Each saves
// the same field and value the dropdown did and is disabled while saving.
let mockUserCtx;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => mockUserCtx,
}));
const mockPut = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    post: jest.fn(),
    delete: jest.fn(),
    put: (...args) => mockPut(...args),
    get: jest.fn(() => new Promise(() => {})),
  },
}));
jest.mock('../components/ModelSelector', () => () => null);

import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import AccountPage from './AccountPage';

const baseUser = {
  username: 'ana', email: 'ana@example.com', twitter_login: false,
  pending_email: null, pending_email_expired: false, plan: 'alpha',
  glean_available: true, external_content_available: true,
  share_v1_available: true,
};

const renderPage = (user) => {
  mockUserCtx = { user: { ...baseUser, ...user }, setUser: jest.fn() };
  return render(<MemoryRouter><AccountPage /></MemoryRouter>);
};

beforeEach(() => {
  mockPut.mockReset();
});

const SETTINGS = [
  ['Glean', 'glean_enabled'],
  ['External references', 'external_content_enabled'],
  ['Public sharing', 'public_sharing_enabled'],
  ['Craft mode', 'craft_mode'],
];

describe('Looking for people (Introductions)', () => {
  const NAME = 'Look for people whose intentions meet mine';

  test('has its switch only where Introductions is available', async () => {
    const { unmount } = renderPage({ introductions_available: true, intention_matching: true });
    expect(await screen.findByRole('switch', { name: NAME })).toBeChecked();
    unmount();
    renderPage({ introductions_available: false });
    expect(screen.queryByRole('switch', { name: NAME })).toBeNull();
  });

  test('saves like the others', async () => {
    mockPut.mockReturnValue(new Promise(() => {}));
    renderPage({ introductions_available: true, intention_matching: true });
    fireEvent.click(await screen.findByRole('switch', { name: NAME }));
    expect(mockPut).toHaveBeenCalledWith('/dashboard/user', { intention_matching: false });
    expect(screen.getByRole('switch', { name: NAME })).toBeDisabled();
  });
});

describe.each(SETTINGS)('%s', (name, field) => {
  test('is a switch showing its state', () => {
    renderPage({ [field]: false });
    expect(screen.getByRole('switch', { name })).not.toBeChecked();
    expect(screen.queryByRole('combobox', { name })).toBeNull();
  });

  test('shows on when the setting is on', () => {
    renderPage({ [field]: true });
    expect(screen.getByRole('switch', { name })).toBeChecked();
  });

  test('turning it on saves true in the same field', () => {
    mockPut.mockReturnValue(new Promise(() => {}));
    renderPage({ [field]: false });
    fireEvent.click(screen.getByRole('switch', { name }));
    expect(mockPut).toHaveBeenCalledWith('/dashboard/user', { [field]: true });
  });

  test('turning it off saves false in the same field', () => {
    mockPut.mockReturnValue(new Promise(() => {}));
    renderPage({ [field]: true });
    fireEvent.click(screen.getByRole('switch', { name }));
    expect(mockPut).toHaveBeenCalledWith('/dashboard/user', { [field]: false });
  });

  test('is disabled while saving', () => {
    mockPut.mockReturnValue(new Promise(() => {}));
    renderPage({ [field]: false });
    const sw = screen.getByRole('switch', { name });
    fireEvent.click(sw);
    expect(sw).toBeDisabled();
  });
});

test('settings outside their rollout gates show no switch', () => {
  renderPage({ glean_available: false, external_content_available: false,
    share_v1_available: false });
  expect(screen.queryByRole('switch', { name: 'Glean' })).toBeNull();
  expect(screen.queryByRole('switch', { name: 'External references' })).toBeNull();
  expect(screen.queryByRole('switch', { name: 'Public sharing' })).toBeNull();
  expect(screen.getByRole('switch', { name: 'Craft mode' })).toBeInTheDocument();
});

test('External references\' helper says what off means', () => {
  const { container } = renderPage({ external_content_enabled: false });
  const helper = container.querySelector('#references').textContent
    .replace(/\s+/g, ' ');
  expect(helper).toContain('When it is off, the Chrome clipper does not save '
    + 'pages, and Loore does not index your saved references or read them '
    + 'for its nightly digest; they stay on your References page.');
});

test('External references\' helper, whole, with no "Experimental"', () => {
  // Peter, 2026-12-11: "It's no longer experimental, I've been using it for
  // months".
  const { container } = renderPage({ external_content_enabled: true });
  const helper = container.querySelector('#references div').textContent
    .replace(/\s+/g, ' ').trim();
  expect(helper).toBe('Let Loore also search your saved external references '
    + '(imported tweets, bookmarks and clipped web pages) during '
    + 'conversations, and quote what it finds. Your own archive is always '
    + 'searchable; this switch only adds references. When it is off, the '
    + 'Chrome clipper does not save pages, and Loore does not index your '
    + 'saved references or read them for its nightly digest; they stay on '
    + 'your References page. Add bookmarks or set up the Chrome clipper on '
    + 'the References page.');
});

test('the deep-link anchors stay on the rows', () => {
  const { container } = renderPage({});
  ['glean', 'references', 'craft'].forEach((id) => {
    expect(container.querySelector(`#${id}`)).not.toBeNull();
  });
});
