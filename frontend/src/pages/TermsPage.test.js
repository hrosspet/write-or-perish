// /terms and /privacy: the terms as a public page, the same text as the
// sign-in dialog (components/TermsText).
import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import TermsPage from './TermsPage';
import TermsModal from '../components/TermsModal';
import TermsText from '../components/TermsText';

jest.mock('../api', () => ({ __esModule: true, default: { post: jest.fn() } }));
jest.mock('../contexts/UserContext', () => ({ useUser: () => ({ user: null }) }));

const page = (path) => render(
  <MemoryRouter initialEntries={[path]}><TermsPage /></MemoryRouter>);

beforeEach(() => {
  window.HTMLElement.prototype.scrollIntoView = jest.fn();
  window.scrollTo = jest.fn();
});

test('signed out, /terms shows the terms with no accept button', () => {
  page('/terms');
  expect(screen.getByRole('heading', { name: 'Terms & Conditions' })).toBeTruthy();
  expect(screen.getByText(/Terms Version: 2.0/)).toBeTruthy();
  expect(screen.queryByText('I Agree')).toBeNull();
  expect(document.title).toBe('Terms & Conditions — Loore');
});

test('the page and the dialog render the same text; only the dialog has the sentence about its button', () => {
  const { container: shared } = render(<TermsText agreeSentence={false} />);
  const { container: onPage } = page('/terms');
  const { container: inDialog } = render(<TermsModal onAccepted={() => {}} />);
  expect(onPage.textContent).toContain(shared.textContent);
  expect(inDialog.textContent).toContain(shared.textContent);
  expect(inDialog.textContent).toContain('By clicking "I Agree"');
  expect(onPage.textContent).not.toContain('By clicking');
});

test('/privacy opens the same page at the privacy section', () => {
  const { container } = page('/privacy');
  const section = container.querySelector('#privacy');
  expect(section.textContent).toBe('4. Privacy & How Your Data Is Handled');
  expect(window.HTMLElement.prototype.scrollIntoView).toHaveBeenCalled();
  expect(document.title).toBe('Privacy — Loore');
  // Its own heading (the Beta walk of 2026-12-12: it was "Terms &
  // Conditions").
  expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('Privacy');
  expect(screen.queryByRole('heading', { level: 1, name: 'Terms & Conditions' })).toBeNull();
});
