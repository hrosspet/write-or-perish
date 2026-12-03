jest.mock('../api', () => ({ post: jest.fn() }));
jest.mock('../contexts/ToastContext', () => ({ useToast: () => ({ addToast: jest.fn() }) }));

import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import api from '../api';
import {
  ReadWindowLine, ReadReplyTail, NewsWindowLine, WorldRisksWindowLine,
} from './ReadReply';

beforeEach(() => {
  api.post.mockReset();
});

test('the window line says which day was read and what was left out', () => {
  render(<ReadWindowLine window={{
    window_start: '2026-09-18T07:02:00Z', window_end: '2026-09-19T07:02:00Z',
    tweets: 4812, accounts: 410, excluded: 37,
  }} />);
  const line = screen.getByText(/Tweets from/);
  expect(line.textContent).toMatch(/^Tweets from 2026\/09\/1[89] \d\d:\d\d to 2026\/09\/(19|20) \d\d:\d\d \(your time\): 4,812 by 410 accounts\. 37 you had already read were left out\.$/);
});

test('nothing left out, nothing said about it; no window, no line', () => {
  const { container, rerender } = render(<ReadWindowLine window={{
    window_start: '2026-09-18T07:02:00Z', window_end: '2026-09-19T07:02:00Z',
    tweets: 12, accounts: 3, excluded: 0,
  }} />);
  expect(container.textContent).not.toMatch(/left out/);
  rerender(<ReadWindowLine window={null} />);
  expect(container.textContent).toBe('');
});

test('a read of a stale archive says how old its newest tweets are (#688)', () => {
  const { container, rerender } = render(<ReadWindowLine window={{
    window_start: '2026-11-02T12:00:00Z', window_end: '2026-11-03T12:00:00Z',
    tweets: 900, accounts: 120, excluded: 0, export_stale: true,
  }} />);
  expect(container.textContent).toMatch(/ The newest tweets available are from 3 November; the archive's daily export has not updated since\.$/);
  rerender(<ReadWindowLine window={{
    window_start: '2026-11-02T12:00:00Z', window_end: '2026-11-03T12:00:00Z',
    tweets: 900, accounts: 120, excluded: 0, export_stale: false,
  }} />);
  expect(container.textContent).not.toMatch(/newest tweets available/);
});

test('a read of part of a stale day names the archive\'s newest tweet, not its own (#717)', () => {
  const { container } = render(<ReadWindowLine window={{
    window_start: '2026-11-01T20:00:00Z', window_end: '2026-11-02T06:00:00Z',
    newest_at: '2026-11-03T12:00:00Z',
    tweets: 6000, accounts: 900, excluded: 0, export_stale: true,
  }} />);
  expect(container.textContent).toMatch(/: 6,000 by 900 accounts\. The newest tweets available are from 3 November;/);
});

test('the tail marks the whole list read and reports back', async () => {
  api.post.mockResolvedValue({ data: { read_at: { 5: '2026-09-19T08:00:00Z', 6: '2026-09-19T08:00:00Z' } } });
  const onMarkedAll = jest.fn();
  render(<ReadReplyTail nodeId={77} unread={2} total={6} onMarkedAll={onMarkedAll} />);
  expect(screen.getByText('2 of 6 unread')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Mark all as read' }));
  expect(api.post).toHaveBeenCalledWith('/nodes/77/feed-picks/read');
  await waitFor(() => expect(onMarkedAll).toHaveBeenCalledWith({ 5: '2026-09-19T08:00:00Z', 6: '2026-09-19T08:00:00Z' }));
});

test('an all-read list says so; the tail carries no other action', () => {
  render(<ReadReplyTail nodeId={77} unread={0} total={6} />);
  expect(screen.getByText('All read.')).toBeInTheDocument();
  expect(screen.queryByRole('button')).toBeNull();
});

test('before the quotes load the state is silent', () => {
  const { container } = render(<ReadReplyTail nodeId={77} unread={0} total={3} loaded={false} />);
  expect(container.textContent).toBe('');
});

test('a news glean says what it read, and what was left out for length', () => {
  render(<NewsWindowLine window={{
    articles: 633, steps: 2, step1: 'score', shortlisted: 88, sent: 76,
    with_text: 61, description_only: 15, cut: 12, failed_batches: 1,
  }} />);
  expect(screen.getByText(/articles of the last day/).textContent).toBe(
    '633 articles of the last day. 88 kept after they were scored; 61 read in '
    + 'full, 15 from their description only. 12 left out for length (still to '
    + 'read next time). 1 scoring batches failed.');
});

test('a one-step news glean says only how many it read; none, no line', () => {
  const { container, rerender } = render(
    <NewsWindowLine window={{ articles: 450, steps: 1 }} />);
  expect(container.textContent).toBe('450 articles of the last day.');
  rerender(<NewsWindowLine window={null} />);
  expect(container.textContent).toBe('');
});

test('a World risks reply says what it read of the digest, via Sentinel, linked', () => {
  const { container, rerender } = render(<WorldRisksWindowLine window={{
    articles: 410, shortlisted: 90, sent: 88, step1: 'score', failed_batches: 1,
    digest_date: '2026-12-02', via: 'Sentinel', site: 'https://monitor.sentinel-team.org',
  }} />);
  expect(container.textContent).toBe(
    '410 items of the digest of 2026-12-02. 90 kept after they were scored; '
    + "88 read with Sentinel's summary. 1 scoring batches failed. via Sentinel",
  );
  const link = screen.getByRole('link', { name: 'via Sentinel' });
  expect(link).toHaveAttribute('href', 'https://monitor.sentinel-team.org');
  expect(link).toHaveAttribute('target', '_blank');
  expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  rerender(<WorldRisksWindowLine window={null} />);
  expect(container.textContent).toBe('');
});
