// Write new entry from the Log's plus (Peter, 2026-12-11: "everyone, but
// what opens should depend on whether craft mode is on, or not. If yes,
// it's the same as now. If not, a simplified view without the privacy, ai
// usage, agentic reply, and auto-generate should be shown"). The form is
// App's NodeFormModal; here only its props are read. What the simplified
// form sends is tested in NodeForm.simplified.test.js.
import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import App from './App';

let mockUser;
jest.mock('./components/ProtectedRoute', () => ({ children }) => children);
jest.mock('./contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser, loading: false, setUser: jest.fn(), markHasOwnEntries: jest.fn() }),
}));
jest.mock('./contexts/AudioContext', () => ({
  AudioProvider: ({ children }) => children,
  useAudio: () => ({}),
}));
jest.mock('./hooks/useSessionUpdates', () => ({
  ...jest.requireActual('./hooks/useSessionUpdates'),
  useSessionUpdates: () => [null, () => {}],
}));
jest.mock('./hooks/useNodePrefetch', () => () => ({ pending: null, openNode: () => {}, cancel: () => {} }));
jest.mock('./api', () => ({
  __esModule: true,
  default: { get: jest.fn(() => Promise.resolve({ data: {} })), post: jest.fn() },
}));
jest.mock('./components/MarkdownBody', () => () => null);
jest.mock('./components/NavBar', () => () => null);
jest.mock('./components/SpendCapBanner', () => () => null);
jest.mock('./components/DataDeletionBanner', () => () => null);
jest.mock('./components/TermsModal', () => () => null);
jest.mock('./components/UpdatesModal', () => () => null);
jest.mock('./components/SearchModal', () => () => null);
jest.mock('./components/ProfileGenerationWatcher', () => () => null);
// The Log: only its plus, wired as App wires it.
jest.mock('./components/Log', () => ({ onNewEntryClick }) => (
  <button type="button" onClick={onNewEntryClick}>Write new entry</button>
));
jest.mock('./components/NodeFormModal', () => ({ title, nodeFormProps }) => (
  <div role="dialog" aria-label={title}>
    <span data-testid="hide-power">{String(!!nodeFormProps.hidePowerFeatures)}</span>
    <span data-testid="agentic-offered">{String(!!nodeFormProps.allowAgenticPrompt)}</span>
    <span data-testid="parent">{String(nodeFormProps.parentId)}</span>
  </div>
));

const openFromLog = () => {
  render(<MemoryRouter initialEntries={['/log']}><App /></MemoryRouter>);
  expect(screen.queryByRole('dialog', { name: 'Write New Entry' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Write new entry' }));
  return screen.getByRole('dialog', { name: 'Write New Entry' });
};

const base = { id: 1, approved: true, username: 'u', terms_up_to_date: true };

test('craft mode on: the plus opens Write new entry as the ⋮ item did, with every control', () => {
  mockUser = { ...base, craft_mode: true };
  openFromLog();
  expect(screen.getByTestId('hide-power')).toHaveTextContent('false');
  expect(screen.getByTestId('agentic-offered')).toHaveTextContent('true');
  expect(screen.getByTestId('parent')).toHaveTextContent('null');
});

test('craft mode off: the same form, without privacy, AI usage, Agentic Reply and Auto-generate', () => {
  mockUser = { ...base, craft_mode: false };
  openFromLog();
  expect(screen.getByTestId('hide-power')).toHaveTextContent('true');
  // Still the Write-new-entry form: its agentic path and its prefills
  expect(screen.getByTestId('agentic-offered')).toHaveTextContent('true');
  expect(screen.getByTestId('parent')).toHaveTextContent('null');
});
