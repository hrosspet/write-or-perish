// Admin -> Cohorts: the line on each invitation and its timeline (visits,
// what happened in them, the reflection's turns, the days after it in the
// Activity tab's terms, with the way to that tab).
const mockGet = jest.fn();
jest.mock('../../api', () => ({
  __esModule: true,
  default: { get: (...a) => mockGet(...a) },
}));

import React from 'react';
import { render, screen, act, fireEvent } from '@testing-library/react';
import { LetterTimeline, eventLine, summaryLine } from './LetterTimeline';
import { stripCellGlyph, stripCellTitle } from '../ActivityStrip';

const SUMMARY = {
  opened: 3,
  opened_by: { signed_out: 2, invited: 1, other: 0 },
  last_opened_at: '2026-12-07T10:00:00Z',
  read_to: { part: 'private', pct: 100 },
  seconds: { signed_out: 120, invited: 200, other: 0 },
  sign_in: { started: 1, invited: true, other: 1 },
  chose: 'voice',
  previews: 2,
  clicks: 1,
  quotes: { seen: 4, of: 6 },
  writes: 3,
  voice: 2,
};

test('the line says how it went, in a few words', () => {
  expect(summaryLine(SUMMARY, 'mara')).toBe(
    'Opened 3× · read to the private part (100% of the page) · 5 min · signed in as @mara'
    + ' · 1 other account signed in · chose voice · 3 turns (2 by voice)',
  );
  expect(summaryLine({ ...SUMMARY, opened: 0 }, 'mara')).toBe('Not opened yet.');
  expect(summaryLine({
    ...SUMMARY, read_to: null, seconds: { signed_out: 40, invited: 0, other: 0 },
    sign_in: { started: 1, invited: false, other: 0 }, chose: null, writes: null,
  }, 'mara')).toBe('Opened 3× · 40 s · pressed Sign in, not back');
  expect(summaryLine({ ...SUMMARY, chose: 'decline' }, 'mara')).toContain('chose Not for me ·');
  const reopened = summaryLine({ ...SUMMARY, chose: null, reopened: true }, 'mara');
  expect(reopened).toContain('Not for me, then reopened by you');
  expect(reopened).not.toContain('chose');
});

// The Beta walk of 2026-12-12: "6 turns" beside a limit of 5. The line
// shows the turns the limit counts, against the setting while it applies.
test('the turns are the limit\'s own count, against the setting while it applies', () => {
  const walk = { ...SUMMARY, writes: 6, voice: 0, turns: 5, turn_limit: 5 };
  expect(summaryLine(walk, 'mara')).toMatch(/ · 5 of 5 turns$/);
  expect(summaryLine({ ...walk, turn_limit: null }, 'mara')).toMatch(/ · 5 turns$/);
  expect(summaryLine({ ...walk, turns: 1, turn_limit: null }, 'mara')).toMatch(/ · 1 turn$/);
  expect(summaryLine({ ...walk, turns: 0, turn_limit: 5 }, 'mara')).toMatch(/ · 0 of 5 turns$/);
});

test('each event is a sentence', () => {
  expect(eventLine({ kind: 'signed_in', reader: 'invited' }, 'mara')).toBe('Back from X, signed in as @mara');
  expect(eventLine({ kind: 'signed_in', reader: 'other' }, 'mara')).toBe('Someone else signed in with X from this link');
  expect(eventLine({ kind: 'reopened', reader: 'founder' })).toBe('You reopened the invitation');
  expect(eventLine({ kind: 'choice', detail: { button: 'text', verb: 'try_again' } })).toBe('Pressed Try again in text');
  expect(eventLine({ kind: 'reflection_start', detail: { mode: 'voice', how: 'new' } })).toBe('Began the reflection by voice');
  expect(eventLine({ kind: 'link_clicked', detail: { link: 'x.com/a/status/1', where: 'quote' } }))
    .toBe('Clicked x.com/a/status/1 (in a testimonial)');
});

test('the strip reads as the Activity tab\'s', () => {
  expect(stripCellGlyph({ d: '2026-12-02', w: 1, a: 0, v: 1 })).toBe('◉');
  expect(stripCellGlyph({ d: '2026-12-02', w: 0, a: 2, v: 0 })).toBe('●');
  expect(stripCellGlyph({ d: '2026-12-02', w: 0, a: 0, v: 0 })).toBe('○');
  expect(stripCellGlyph({ d: '2026-12-09', w: 0, a: 0, v: 0, later: true })).toBe('·');
  expect(stripCellTitle({ d: '2026-12-02', w: 1, a: 2, v: 1 })).toBe('2026-12-02: 1 writes, 2 asks, 1 voice');
});

test('the timeline: visits, the reflection, the days after it and the way to Activity', async () => {
  mockGet.mockResolvedValue({ data: {
    summary: SUMMARY,
    visits: [
      { n: 1, at: '2026-12-07T10:00:00Z', reader: 'signed_out', state: 'open', device: 'phone', from: 't.co', seconds: 120, read_to: { part: 'cover', pct: 90 }, quotes: { seen: 4, of: 6 } },
    ],
    events: [
      { at: '2026-12-07T10:01:00Z', kind: 'preview_shown', reader: 'signed_out', detail: { link: 'x.com/a/status/1' }, visit: 1 },
      { at: '2026-12-07T10:01:30Z', kind: 'quotes_more', reader: 'signed_out', detail: { via: 'arrow' }, visit: 1 },
      { at: '2026-12-07T10:02:00Z', kind: 'signed_in', reader: 'invited', detail: {}, visit: null },
    ],
    reflection: {
      started_at: '2026-12-07T10:05:00Z', thread_gone: false, writes: 1, voice: 1, replies: 1, failed_replies: 0,
      turns: [
        { at: '2026-12-07T10:05:00Z', by: 'loore', failed: false },
        { at: '2026-12-07T10:09:00Z', by: 'person', voice: true, n: 1, signals: ['reply_heard', 'recording_started'] },
      ],
      next_turn: { n: 2, signals: ['draft_started'] },
      turns_cut: false,
    },
    after_reflection: {
      from: '2026-12-08', days: 14, days_passed: 2, active_days: 1, writes: 2, asks: 3, voice: 1, username: 'mara',
      strip: [{ d: '2026-12-08', w: 2, a: 3, v: 1, later: false }, { d: '2026-12-09', w: 0, a: 0, v: 0, later: false }],
    },
    cap: 2000, full: false,
  } });
  const onShowActivity = jest.fn();
  await act(async () => {
    render(<LetterTimeline cohortId={1} invitation={{ id: 7, x_handle: 'mara' }} onShowActivity={onShowActivity} />);
  });
  expect(mockGet).toHaveBeenCalledWith('/admin/cohorts/1/invitations/7/timeline');
  expect(screen.getByText(/Visit 1 .* signed out · phone · from t\.co · 2 min visible · read to the covered private part \(90% of the page\) · 4 of 6 testimonials seen/)).toBeInTheDocument();
  expect(screen.getByText('Card shown: x.com/a/status/1')).toBeInTheDocument();
  // The move says how far it went: the testimonials seen in that visit.
  expect(screen.getByText('Moved the testimonials (arrow), reached 4 of 6')).toBeInTheDocument();
  expect(screen.getByText('Back from X, signed in as @mara')).toBeInTheDocument();
  expect(screen.getByText(/Their turns: 1 write \(1 recorded\); Loore replied 1 time\./)).toBeInTheDocument();
  expect(screen.getByText(
    "Their turn 1, recorded (before it: heard Loore's reply to its end, started recording)",
  )).toBeInTheDocument();
  expect(screen.getByText(/Their turn 2, not sent: started typing/)).toBeInTheDocument();
  expect(screen.getByText('Times to the minute.')).toBeInTheDocument();
  expect(screen.getByText(/active on 1 of 14 days \(2 so far\) · 2 writes · 3 asks · 1 voice/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '@mara in the Activity tab' }));
  expect(onShowActivity).toHaveBeenCalledWith('mara');
});

test('a timeline that cannot be loaded says so', async () => {
  mockGet.mockRejectedValue(new Error('down'));
  await act(async () => {
    render(<LetterTimeline cohortId={1} invitation={{ id: 7, x_handle: 'mara' }} />);
  });
  expect(screen.getByRole('alert')).toHaveTextContent('The timeline could not be loaded.');
});
