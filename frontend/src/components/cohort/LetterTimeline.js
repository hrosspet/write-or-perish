import React, { useEffect, useState } from 'react';
import api from '../../api';
import ActivityStrip from '../ActivityStrip';
import { formatDateTime, parseTimestamp } from '../../utils/date';

// Admin -> Cohorts: how an invitation's letter was read (first letters'
// reading record; docs/experiments/FIRST-LETTERS.md, "The reading
// record"). A line on each invitation (opened, how far, how long, the
// sign-in, the choice at the end, the reflection's turns), and on demand
// its timeline: each visit with its device, the site it came from, its
// visible time and how far it got, what happened in it, the private
// reflection's turns and signals, and the days the person used Loore
// after it, in the Activity tab's own terms, with the way to their line
// there. States, times and counts: nothing anyone wrote.

export const PART_LABELS = {
  opening: 'the opening',
  quotes: 'the testimonials',
  opening_after: 'the rest of the opening',
  personal: 'the part for them',
  cover: 'the covered private part',
  private: 'the private part',
  choices: 'the choices at the end',
};

const MODE = { voice: 'by voice', text: 'in text' };
const VERB = { reflect: 'Reflect', continue: 'Continue', try_again: 'Try again' };

export function duration(seconds) {
  const s = Math.max(0, Math.round(seconds || 0));
  if (s < 60) return `${s} s`;
  const m = Math.round(s / 60);
  if (m < 60) return `${m} min`;
  return `${Math.floor(m / 60)} h ${m % 60} min`;
}

function clock(iso) {
  const d = parseTimestamp(iso);
  if (Number.isNaN(d.getTime())) return '';
  const pad = (n) => String(n).padStart(2, '0');
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

function who(reader, handle) {
  if (reader === 'invited') return handle ? `@${handle}` : 'the invited account';
  if (reader === 'other') return 'someone else, signed in';
  return 'signed out';
}

function readTo(r) {
  if (!r) return null;
  return `read to ${PART_LABELS[r.part] || r.part} (${r.pct}% of the page)`;
}

/** The invitation's line: "Opened 3× · read to … · 4 min · signed in … · chose … · 2 turns". */
export function summaryLine(s, handle) {
  if (!s) return '';
  if (!s.opened) return 'Not opened yet.';
  const bits = [`Opened ${s.opened}×`];
  const read = readTo(s.read_to);
  if (read) bits.push(read);
  const secs = (s.seconds && (s.seconds.signed_out + s.seconds.invited)) || 0;
  if (secs) bits.push(duration(secs));
  if (s.sign_in) {
    if (s.sign_in.invited) bits.push(`signed in as ${handle ? `@${handle}` : 'the invited account'}`);
    else if (s.sign_in.started) bits.push('pressed Sign in, not back');
    if (s.sign_in.other) bits.push(`${s.sign_in.other} other ${s.sign_in.other === 1 ? 'account' : 'accounts'} signed in`);
  }
  if (s.reopened) bits.push('Not for me, then reopened by you');
  else if (s.chose) bits.push(s.chose === 'decline' ? 'chose Not for me' : `chose ${s.chose}`);
  // The turns as the first reflection's limit counts them (the answer to
  // "are you ready?" is none), against the limit (the server's setting)
  // while it applies: "5 of 5 turns".
  const turns = s.turns !== null && s.turns !== undefined ? s.turns : s.writes;
  if (turns !== null && turns !== undefined) {
    const of = s.turn_limit ? ` of ${s.turn_limit}` : '';
    const word = turns === 1 && !of ? 'turn' : 'turns';
    bits.push(`${turns}${of} ${word}${s.voice ? ` (${s.voice} by voice)` : ''}`);
  }
  return bits.join(' · ');
}

/** One event of a visit, as a sentence. */
export function eventLine(e, handle, visits = []) {
  const d = e.detail || {};
  switch (e.kind) {
    case 'sign_in_started': return 'Pressed Sign in with X';
    case 'signed_in':
      return e.reader === 'invited'
        ? `Back from X, signed in as ${handle ? `@${handle}` : 'the invited account'}`
        : 'Someone else signed in with X from this link';
    case 'accepted': return 'Accepted the invitation: the private part opened';
    case 'declined': return 'Not for me';
    case 'reopened': return 'You reopened the invitation';
    case 'reflection_start':
      if (d.how === 'going') return `Continued the reflection ${MODE[d.mode] || ''}`.trim();
      if (d.how === 'retry') return `Asked again for Loore's message ${MODE[d.mode] || ''}`.trim();
      return `Began the reflection ${MODE[d.mode] || ''}`.trim();
    case 'preview_shown': return `Card shown: ${d.link}`;
    case 'note_opened': return `Note opened: ${d.note}`;
    case 'link_clicked':
      return `Clicked ${d.link}${d.where === 'quote' ? ' (in a testimonial)' : d.where === 'card' ? ' (in a card)' : ''}`;
    case 'quotes_more': {
      // How far: the testimonials seen by the end of that visit (the move
      // itself is recorded once, at its start).
      const visit = visits.find((v) => v.n === e.visit);
      const far = visit && visit.quotes ? `, reached ${visit.quotes.seen} of ${visit.quotes.of}` : '';
      return `Moved the testimonials (${d.via === 'arrow' ? 'arrow' : 'scrolled'})${far}`;
    }
    case 'choice':
      return d.button === 'decline'
        ? 'Pressed Not for me'
        : `Pressed ${VERB[d.verb] || 'Reflect'} ${MODE[d.button] || ''}`.trim();
    default: return e.kind;
  }
}

function visitLine(v, handle) {
  const bits = [`Visit ${v.n}`, formatDateTime(v.at), who(v.reader, handle)];
  if (v.device) bits.push(v.device);
  if (v.from) bits.push(`from ${v.from}`);
  if (v.seconds) bits.push(`${duration(v.seconds)} visible`);
  const read = readTo(v.read_to);
  if (read) bits.push(read);
  if (v.quotes) bits.push(`${v.quotes.seen} of ${v.quotes.of} testimonials seen`);
  if (v.state && v.state !== 'open') bits.push(`the link said: ${v.state}`);
  return bits.join(' · ');
}

// The reflection's signals, shown with the turn they came before, never
// with a time of their own (a time beside a turn's would tell how long
// the turn took to say or type).
const SIGNALS = {
  reply_heard: "heard Loore's reply to its end",
  recording_started: 'started recording',
  draft_started: 'started typing',
};

function signalsOf(kinds) {
  return (kinds || []).map((k) => SIGNALS[k] || k).join(', ');
}

/** One turn of the reflection, as a sentence. */
export function turnLine(t) {
  if (t.by === 'loore') return t.failed ? "Loore's reply did not come" : 'Loore replied';
  const said = `Their turn ${t.n}, ${t.voice ? 'recorded' : 'typed'}`;
  return t.signals && t.signals.length ? `${said} (before it: ${signalsOf(t.signals)})` : said;
}

const lineStyle = { margin: 0, fontSize: '0.82rem', lineHeight: 1.55, color: 'var(--text-secondary)' };
const headStyle = { ...lineStyle, color: 'var(--text-primary)', marginTop: '8px' };
const timeStyle = { display: 'inline-block', minWidth: '5.5em', color: 'var(--text-muted)' };
const smallButton = {
  minHeight: '30px', padding: '0 10px', borderRadius: '6px',
  border: '1px solid var(--border-hover)', background: 'transparent',
  color: 'var(--text-primary)', fontFamily: 'var(--sans)', fontWeight: 300,
  fontSize: '0.8rem', cursor: 'pointer',
};

/** The line under an invitation (its summary), or nothing before one. */
export function TrackingLine({ summary, handle }) {
  if (!summary) return null;
  return <div data-testid="tracking-line" style={{ ...lineStyle, color: 'var(--text-secondary)' }}>{summaryLine(summary, handle)}</div>;
}

/** {invitation id: summary} for a cohort's invitations, read again with them. */
export function useLetterSummaries(cohortId, invitations) {
  const [summaries, setSummaries] = useState({});
  useEffect(() => {
    let alive = true;
    if (!cohortId || !invitations || invitations.length === 0) {
      setSummaries({});
      return undefined;
    }
    Promise.resolve()
      .then(() => api.get(`/admin/cohorts/${cohortId}/letter-tracking`))
      .then((res) => { if (alive) setSummaries((res && res.data && res.data.summaries) || {}); })
      .catch(() => {});
    return () => { alive = false; };
  }, [cohortId, invitations]);
  return summaries;
}

export function LetterTimeline({ cohortId, invitation, onShowActivity }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let alive = true;
    setData(null);
    setError('');
    Promise.resolve()
      .then(() => api.get(`/admin/cohorts/${cohortId}/invitations/${invitation.id}/timeline`))
      .then((res) => { if (alive) setData(res.data); })
      .catch(() => { if (alive) setError('The timeline could not be loaded.'); });
    return () => { alive = false; };
  }, [cohortId, invitation.id]);

  const handle = invitation.x_handle;
  if (error) return <p role="alert" style={{ ...lineStyle, color: 'var(--error)' }}>{error}</p>;
  if (!data) return <p style={lineStyle}>Loading…</p>;

  // Visits and the events in them, in time order.
  const items = [
    ...data.visits.map((v) => ({ at: v.at, visit: v })),
    ...data.events.map((e) => ({ at: e.at, event: e })),
  ].sort((a, b) => (a.at < b.at ? -1 : a.at > b.at ? 1 : (a.visit ? -1 : 1)));

  const r = data.reflection;
  const after = data.after_reflection;

  return (
    <div data-testid="letter-timeline" style={{ display: 'flex', flexDirection: 'column', gap: '2px', padding: '8px 0' }}>
      <p style={{ ...lineStyle, color: 'var(--text-primary)' }}>{summaryLine(data.summary, handle)}</p>
      {data.full && (
        <p style={lineStyle}>The record is full ({data.cap} events): later reading is not recorded.</p>
      )}
      {items.length === 0 && <p style={lineStyle}>Nothing recorded yet.</p>}
      {items.map((item, i) => (item.visit ? (
        <p key={`v${item.visit.n}`} style={headStyle}>{visitLine(item.visit, handle)}</p>
      ) : (
        <p key={`e${i}`} style={{ ...lineStyle, paddingLeft: item.event.visit ? '12px' : 0 }}>
          <span style={timeStyle}>{item.event.visit ? clock(item.at) : formatDateTime(item.at)}</span>
          {eventLine(item.event, handle, data.visits)}
        </p>
      )))}

      {r && (
        <>
          <p style={headStyle}>
            Reflection begun {formatDateTime(r.started_at)}.{' '}
            {r.thread_gone
              ? 'Its thread is no longer there.'
              : `Their turns: ${r.writes} ${r.writes === 1 ? 'write' : 'writes'}${r.voice ? ` (${r.voice} recorded)` : ''}; Loore replied ${r.replies} ${r.replies === 1 ? 'time' : 'times'}${r.failed_replies ? `, ${r.failed_replies} not written` : ''}.`}
          </p>
          {r.turns.map((t, i) => (
            <p key={`r${i}`} style={{ ...lineStyle, paddingLeft: '12px' }}>
              <span style={timeStyle}>{formatDateTime(t.at)}</span>{turnLine(t)}
            </p>
          ))}
          {r.next_turn && (
            <p style={{ ...lineStyle, paddingLeft: '12px' }}>
              <span style={timeStyle} />
              Their turn {r.next_turn.n}, not sent: {signalsOf(r.next_turn.signals)}
            </p>
          )}
          <p style={{ ...lineStyle, paddingLeft: '12px' }}>Times to the minute.</p>
          {r.turns_cut && <p style={{ ...lineStyle, paddingLeft: '12px' }}>Only the first turns are listed.</p>}
        </>
      )}

      {after && (
        <>
          <p style={headStyle}>
            After the first reflection: active on {after.active_days} of {after.days} days
            {after.days_passed < after.days ? ` (${after.days_passed} so far)` : ''}
            {' '}· {after.writes} writes · {after.asks} asks{after.voice ? ` · ${after.voice} voice` : ''}
          </p>
          <div style={{ ...lineStyle, display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
            <ActivityStrip strip={after.strip} />
            {onShowActivity && after.username && (
              <button type="button" style={smallButton} onClick={() => onShowActivity(after.username)}>
                @{after.username} in the Activity tab
              </button>
            )}
          </div>
          <p style={lineStyle}>
            As in the Activity tab: a write is something they wrote (typed or recorded), an ask a
            reply from Loore they asked for, an active day one with either (UTC days).
          </p>
        </>
      )}
    </div>
  );
}
