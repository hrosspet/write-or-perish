import React, { useCallback, useEffect, useId, useRef, useState } from 'react';
import { Link, Navigate, useLocation, useNavigate, useParams } from 'react-router-dom';
import api from '../api';
import useSubmitShortcut from '../hooks/useSubmitShortcut';
import { formatDateTime } from '../utils/date';
import '../year.css';

/**
 * Your year (YEAR_V1, A.232; docs/YOUR-YEAR.md): one text about the
 * person's year, with their own words in it. What stands here is what the
 * server says may be shown at this moment: it looks at every entry the text
 * was written from again at each request, so the page asks again when it
 * comes back to the front. The page starts nothing by itself; a finished look back may be
 * there already, because Loore made it in advance.
 */
const POLL_MS = 4000;
// While a part of a long year is with the provider as a batch, for hours.
const BATCH_POLL_MS = 60000;
const STEPS = [
  ['reading', 'Reading what you wrote'],
  ['writing', 'Writing'],
  ['checking', 'Checking it against your entries'],
];

/** "10 October" for the server's local date "2026-10-10". */
export function dayOf(iso) {
  const [y, m, d] = iso.split('-').map(Number);
  return new Date(y, m - 1, d).toLocaleDateString('en-GB', { day: 'numeric', month: 'long' });
}

function errorText(err) {
  if (!err || !err.response) return 'Loore did not answer. Try again in a moment.';
  const data = err.response.data;
  return (data && (data.message || data.error)) || 'That did not work. Try again.';
}

/** "Saturday, 10 October 2026, 21:35" for the server's local time
 * "2026-10-10T21:35". */
export function momentOf(iso) {
  const [day, time] = iso.split('T');
  const [y, m, d] = day.split('-').map(Number);
  return `${new Date(y, m - 1, d).toLocaleDateString('en-GB', {
    weekday: 'long', day: 'numeric', month: 'long', year: 'numeric',
  })}, ${time}`;
}

/** A press and its answer: until the answer is there a second press does
 * nothing (*busy* switches the buttons off), and when it did not work, or
 * no answer came, *problem* says so. */
function usePress() {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');
  const waits = useRef(false);
  const press = async (request) => {
    if (waits.current) return;
    waits.current = true;
    setBusy(true);
    setProblem('');
    try {
      await request();
    } catch (err) {
      setProblem(errorText(err));
    } finally {
      waits.current = false;
      setBusy(false);
    }
  };
  return { busy, problem, press };
}

// Of a long entry this many characters are shown on each side of the quote.
const AROUND = 400;

/** Where what is shown of *text* begins and ends: whole words around the
 * quoted ones (*from*, *to*), or all of it when little would be missing. */
export function around(text, from, to) {
  if (text.length <= to - from + 3 * AROUND) return [0, text.length];
  const first = from > AROUND ? text.slice(0, from - AROUND).search(/\S*$/) : 0;
  const rest = text.slice(to + AROUND).search(/\s/);
  return [first, rest < 0 ? text.length : to + AROUND + rest];
}

/** The entry a quote comes from, asked for when it is opened, and shown
 * below the quote: when, and what stands around the quoted words, which are
 * set off; all of it on request. *id* names it for the quote it belongs
 * to. */
function Entry({ id, review, quote, onClose }) {
  const [entry, setEntry] = useState(null);
  const [problem, setProblem] = useState('');
  const [whole, setWhole] = useState(false);
  const text = useRef(null);
  const mark = useRef(null);
  // Asked again whenever the page was (*review* is what it got then): the
  // entry can have been changed or closed in another tab.
  useEffect(() => {
    let current = true;
    api.get(`/year/reviews/${review.id}/entries/${quote.node_id}`)
      .then((res) => { if (current) { setEntry(res.data); setProblem(''); } })
      .catch((err) => { if (current) { setEntry(null); setProblem(errorText(err)); } });
    return () => { current = false; };
  }, [review, quote.node_id]);
  // The whole of a long entry scrolls in its box, to the quoted words.
  const said = entry && entry.text;
  useEffect(() => {
    if (said && mark.current) {
      text.current.scrollTop = mark.current.offsetTop - text.current.offsetTop - 60;
    }
  }, [said, whole]);
  // The words come with every run of white space as one space.
  const found = entry && new RegExp(quote.words.split(' ').map(
    (w) => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('\\s+')).exec(entry.text);
  const [from, to] = found ? [found.index, found.index + found[0].length] : [0, 0];
  const [first, last] = entry ? (whole ? [0, entry.text.length] : around(entry.text, from, to)) : [];
  return (
    <span className="year-entry" id={id}>
      <span className="year-entry-head">
        <span>{entry ? momentOf(entry.at) : ''}</span>
        <span>
          <Link to={`/node/${quote.node_id}`}>Open the entry</Link>
          <button type="button" className="year-link" onClick={onClose}>Close</button>
        </span>
      </span>
      {problem && <span role="alert">{problem}</span>}
      {!entry && !problem && <span role="status">Loading the entry…</span>}
      {entry && (
        <span className="year-entry-text" ref={text}>
          {first > 0 && '… '}
          {entry.text.slice(first, from)}
          {found && <mark ref={mark}>{found[0]}</mark>}
          {entry.text.slice(to, last)}
          {last < entry.text.length && ' …'}
        </span>
      )}
      {entry && last - first < entry.text.length && (
        <button type="button" className="year-link" onClick={() => setWhole(true)}>Show the whole entry</button>
      )}
    </span>
  );
}

/** The person's own words inside a sentence. A press opens their entry below
 * them, after *close*: the quotation mark and what punctuation follows. */
function Quote({ quote, close, review }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const link = useRef(null);
  const press = (e) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey) return;   // a new tab, as any link
    e.preventDefault();
    setOpen(!open);
  };
  return (
    <>
      “<a href={`/node/${quote.node_id}`} className="year-own-words" role="button" ref={link}
          aria-expanded={open} aria-controls={open ? id : undefined} onClick={press}
          onKeyDown={(e) => { if (e.key === ' ') press(e); }}>{quote.words}</a>”{close}
      {open && (
        <Entry id={id} review={review} quote={quote}
               onClose={() => { setOpen(false); link.current.focus({ preventScroll: true }); }} />
      )}
    </>
  );
}

const GONE = 'What stood here is gone, because an entry it was written from was deleted, changed or set to AI usage None.';

/** One paragraph: its pieces, each a list of text and quotes, or null where
 * something is gone. */
function Paragraph({ pieces, review }) {
  const parts = pieces.flatMap((piece, i) => [
    ...(i ? [' '] : []), ...(piece || [null])]);
  return (
    <p>
      {parts.map((part, i) => {
        const key = `${i}`;
        if (part === null) return <span key={key} className="year-gone" title={GONE}>[…]</span>;
        const before = parts[i - 1];
        const cut = before && before.words && typeof part === 'string' ? /^[.,:;!?)]*/.exec(part)[0].length : 0;
        if (typeof part === 'string') return <React.Fragment key={key}>{part.slice(cut)}</React.Fragment>;
        const next = parts[i + 1];
        const close = typeof next === 'string' ? /^[.,:;!?)]*/.exec(next)[0] : '';
        return <Quote key={`${key} ${part.node_id} ${part.words}`} quote={part} close={close} review={review} />;
      })}
    </p>
  );
}

/** "That's not how it was": the person writes how it was, or takes the
 * section out. While a field is open the page keeps the version it stands
 * in (*edit.onWriting*), so what they write stays under what it is about. */
function Answer({ section, edit }) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState('');
  const { busy, problem, press } = usePress();
  const field = useRef(null);

  const { onWriting } = edit;
  useEffect(() => {
    if (!open) return undefined;
    onWriting(1);
    return () => onWriting(-1);
  }, [open, onWriting]);

  const change = (body) => press(async () => {
    await edit.onChange(section.id, body);
    setOpen(false);
  });
  const save = () => change({ own: text });
  useSubmitShortcut(field, save, open && !!text.trim() && !busy);
  useEffect(() => { if (open && field.current) field.current.focus(); }, [open]);

  if (!open) {
    return (
      <div className="year-answer">
        <button type="button" className="year-link" onClick={() => { setText(section.own || ''); setOpen(true); }}>
          {section.own ? 'Change what you wrote' : "That's not how it was"}
        </button>
        {section.own && section.paragraphs.length > 0 && (
          <button type="button" className="year-link" disabled={busy} onClick={() => change({ own: '' })}>
            Show Loore's words again
          </button>
        )}
        {problem && <p role="alert">{problem}</p>}
      </div>
    );
  }
  const id = `year-own-${section.id}`;
  return (
    <div className="year-correct">
      <label htmlFor={id}>How was it?</label>
      <textarea id={id} ref={field} value={text} maxLength={5000} onChange={(e) => setText(e.target.value)} />
      <div className="year-buttons">
        <button type="button" className="year-button" disabled={busy || !text.trim()} onClick={save}>Save</button>
        <button type="button" className="year-button year-button-quiet" disabled={busy} onClick={() => change({ out: true })}>
          Take this out
        </button>
        <button type="button" className="year-link" disabled={busy} onClick={() => setOpen(false)}>Cancel</button>
      </div>
      {edit.newer && (
        <p className="year-small year-newer" role="status">
          A new version of your year is there. It is shown once you have saved this or closed it.
        </p>
      )}
      {problem && <p role="alert">{problem}</p>}
    </div>
  );
}

function Section({ section, review, edit }) {
  return (
    <section>
      {section.kind !== 'opening' && <h2>{section.heading || '[…]'}</h2>}
      {section.own ? (
        <>
          <p className="year-small">In your words</p>
          <p className="year-own">{section.own}</p>
        </>
      ) : section.paragraphs.map((pieces, i) => (
        <Paragraph key={`${i}`} pieces={pieces} review={review} />
      ))}
      {edit && <Answer section={section} edit={edit} />}
    </section>
  );
}

function Running({ run, long }) {
  const at = STEPS.findIndex(([key]) => key === run.step);
  let takes = 'This takes a few minutes.';
  if (long && run.in_advance) {
    takes = 'This is a long year. Loore began it in advance, and that can take until tomorrow.';
  } else if (long) {
    takes = 'This is a long year and is read in several parts, so it can take half an hour.';
  }
  return (
    <div role="status">
      <ul className="year-steps">
        {STEPS.map(([key, label], i) => (
          <li key={key} aria-current={i === at ? 'step' : undefined}>{label}</li>
        ))}
      </ul>
      <p className="year-start">
        {at === -1 ? 'It begins in a moment. ' : ''}{takes} You can leave this page and come back.
      </p>
    </div>
  );
}

/** Imported files that are not read, and why; '' when there are none. */
const filesLeftOut = ({ files_left_out: files }) => (files
  ? `Loore does not read ${files} of your imported files: too many carry the same day, so it is the day of the export and not the day you wrote them.`
  : '');

function Start({ page, onStart, busy }) {
  if (page.kind === 'nothing') {
    return (
      <p>
        There is not enough of your writing from {page.year} here to look back
        on. {filesLeftOut(page)} Once there is more, this page can do it.
      </p>
    );
  }
  if (page.ai_off) {
    return (
      <p>
        AI usage is set to None for your account, so no model reads your entries, and Loore does
        not look back. You can change it in <Link to="/account">Account</Link>.
      </p>
    );
  }
  return (
    <>
      {page.kind === 'part' && page.since && (
        <p>
          Your writing here begins on {dayOf(page.since)}, so this is not a look back on a whole
          year, only on the time since then.
        </p>
      )}
      <p>
        Loore reads what you wrote and said in {page.year}, your imported posts, notes and
        documents among it, and writes a text about your year: its main topics from beginning to
        end, with your own words in it. It does not read entries whose AI usage is None, or what
        others wrote. {filesLeftOut(page)}
      </p>
      <p className="year-small">
        {page.model
          ? `${page.model}, the model ${page.model_chosen ? 'you chose' : 'Loore answers you with'}, does it.`
          : 'The model Loore answers you with does it.'}{' '}
        {page.long
          ? 'This is a long year. It is read in several parts, so it takes longer, up to half an hour, and counts more toward your usage than a short one.'
          : 'It takes a few minutes and counts toward your usage.'}{' '}
        What it writes is private, and you can correct each section or take it out.
      </p>
      <div className="year-start">
        <button type="button" className="year-button" disabled={busy} onClick={onStart}>
          Look back on {page.year}
        </button>
      </div>
    </>
  );
}

/** The question the text ends with, and the session that goes on from it.
 * Somebody who asked Loore not to end with questions has none. */
function Question({ review, year, canVoice, aiOff }) {
  const navigate = useNavigate();
  const { busy, problem, press } = usePress();
  const goOn = !!review.session;

  const open = (mode) => press(async () => {
    const res = await api.post(`/year/reviews/${review.id}/session`, { mode });
    navigate(res.data.open[mode]);
  });

  return (
    <section className="year-question">
      {review.question && <p className="year-asked">{review.question}</p>}
      {aiOff ? (
        <p className="year-small">AI usage is set to None for your account, so Loore can't answer in a session.</p>
      ) : (
        <>
          <p className="year-small">
            {goOn ? (
              <>You have begun a session about this. What you save from it is in your{' '}
                <Link to="/artifacts/intentions">Intentions</Link>.</>
            ) : (
              <>{review.question ? 'Your answer opens a session.' : `You can talk with Loore about what you want in ${year + 1}.`}{' '}
                If you like, Loore saves what you want into your Intentions, in your words.</>
            )}
          </p>
          <div className="year-buttons">
            {canVoice && (
              <button type="button" className="year-button" disabled={busy} onClick={() => open('voice')}>
                {goOn ? 'Go on by voice' : `${review.question ? 'Answer' : 'Begin'} by voice`}
              </button>
            )}
            <button type="button" className={`year-button${canVoice ? ' year-button-quiet' : ''}`}
                    disabled={busy} onClick={() => open('text')}>
              {goOn ? 'Go on in text' : `${review.question ? 'Answer' : 'Begin'} in text`}
            </button>
          </div>
        </>
      )}
      {problem && <p role="alert">{problem}</p>}
    </section>
  );
}

function Foot({ page, review, onStart, onDelete, busy, running }) {
  const [asks, setAsks] = useState(false);
  const older = page.versions.filter((v) => v.id !== review.id);
  return (
    <section className="year-foot">
      <p className="year-small">
        {review.model || 'Loore'} wrote this on {formatDateTime(review.made_at)}, from what you
        wrote and said in {page.year}, your imported posts, notes and documents among it. It did not
        read entries whose AI usage is None, or what others wrote. {filesLeftOut(page)}
        {review.in_advance && ' It was made in advance and counts toward your usage.'}
      </p>
      <p className="year-small">
        No other user can read it. Whenever you open this page, Loore looks at the entries it was
        written from again: what it wrote from one that you deleted, changed or closed to AI is no
        longer shown.
      </p>
      {review.in_part && (
        <p className="year-small">
          Your year is long. It was read in several parts, and this was written from notes on all of
          them and from a choice of the entries, so something can be missing here.
        </p>
      )}
      {review.unread && (
        <p className="year-small">
          The model gave no answer about a part of the year, so nothing from it is here.
        </p>
      )}
      {review.left_out && (
        <p className="year-small">
          The year is longer than Loore can read for this. The longest texts were not read, or not
          to their end.
        </p>
      )}
      {page.added > 0 && review.latest && !page.ai_off && !running && (
        <p className="year-small">
          {page.added === 1 ? 'One entry' : `${page.added.toLocaleString('en-US')} entries`} from {page.year}{' '}
          {page.added === 1 ? 'was' : 'were'} added, or opened to AI, after this was made.{' '}
          <button type="button" className="year-link" disabled={busy} onClick={onStart}>Look back again</button>{' '}
          What you corrected or took out stays as it is. This counts toward your usage.
        </p>
      )}
      {older.length > 0 && (
        <details>
          <summary>Other versions</summary>
          <ul className="year-outs">
            {older.map((v) => (
              <li key={v.id}>
                <Link to={`/year/${page.year}?version=${v.id}`}>{formatDateTime(v.made_at)}</Link>
              </li>
            ))}
          </ul>
        </details>
      )}
      <details onToggle={(e) => { if (!e.currentTarget.open) setAsks(false); }}>
        <summary>Delete this look back</summary>
        <p className="year-small">
          All its versions and your corrections in them are deleted for good. Your entries stay, and
          so does a session you began from here.
        </p>
        <div className="year-buttons">
          {!asks ? (
            <button type="button" className="year-button year-button-quiet" disabled={busy}
                    onClick={() => setAsks(true)}>Delete</button>
          ) : (
            <button type="button" className="year-button" disabled={busy} onClick={onDelete}>
              Delete it for good
            </button>
          )}
        </div>
      </details>
    </section>
  );
}

/** A section the person took out, and the way back. */
function TakenOut({ section, onChange }) {
  const { busy, problem, press } = usePress();
  const name = section.heading || (section.kind === 'opening' ? 'The opening' : 'A section of which something is gone');
  return (
    <li>
      {name}{' '}
      <button type="button" className="year-link" disabled={busy}
              onClick={() => press(() => onChange(section.id, { out: false }))}>
        Put it back
      </button>
      {problem && <p role="alert">{problem}</p>}
    </li>
  );
}

function Review({ page, review, edit }) {
  const change = review.latest ? edit : null;
  const stays = review.sections.filter((s) => !s.out);
  const out = review.sections.filter((s) => s.out);
  return (
    <>
      {!review.latest && (
        <p className="year-small" role="note">
          This is an earlier version, of {formatDateTime(review.made_at)}.{' '}
          <Link to={`/year/${page.year}`}>Open the newest one</Link>
        </p>
      )}
      {review.something_gone && (
        <p className="year-small" role="note">
          Something that stood here is gone, because an entry it was written from was deleted,
          changed or set to AI usage None. Inside a section […] stands in its place.
        </p>
      )}
      <article className="year-text">
        {stays.map((s) => (
          <Section key={`${review.id} ${s.id}`} section={s} review={review} edit={change} />
        ))}
      </article>
      {out.length > 0 && change && (
        <details>
          <summary>What you took out</summary>
          <ul className="year-outs">
            {out.map((s) => <TakenOut key={`${review.id} ${s.id}`} section={s} onChange={change.onChange} />)}
          </ul>
        </details>
      )}
    </>
  );
}

/** *page* after a change: with the version it was written under, which
 * stays open to changes, and a word when a newer one is there. */
const withSaved = (page, { latest, ...review }) => (
  { ...page, review: { ...review, latest: true }, newer: !latest });

/** /year: this year's page, or the last one's before December. */
export function YearRedirect() {
  const [year, setYear] = useState(null);
  const [missing, setMissing] = useState(false);
  useEffect(() => {
    let current = true;
    api.get('/year').then((res) => { if (current) setYear(res.data.year); })
      .catch(() => { if (current) setMissing(true); });
    return () => { current = false; };
  }, []);
  if (missing) return <Navigate to="/" replace />;
  return year ? <Navigate to={`/year/${year}`} replace /> : null;
}

export default function YearPage() {
  const { year } = useParams();
  const { search } = useLocation();
  const version = new URLSearchParams(search).get('version');
  const [page, setPage] = useState(null);
  const [missing, setMissing] = useState(false);
  const { busy, problem, press } = usePress();
  const [offline, setOffline] = useState(false);
  // Only the newest request's answer is shown: one asked for before a
  // press may arrive after it.
  const asked = useRef(0);
  // How many fields are open in which they write how it was. Until the
  // last is closed the version they belong to stays, and ``newer`` says
  // that another one is there.
  const [writing, setWriting] = useState(0);
  const open = useRef(0);
  const onWriting = useCallback((n) => {
    open.current += n;
    setWriting(open.current);
  }, []);

  /** The page as it is now. After a change: with the version the change was
   * saved in (*saved*, its id), also when a newer one is there. */
  const load = useCallback((saved) => {
    const mine = ++asked.current;
    const wanted = saved || version;
    return api.get(`/year/${year}`, wanted ? { params: { version: wanted } } : undefined).then((res) => {
      if (mine !== asked.current) return;
      if (saved) setPage(withSaved(res.data, res.data.review));
      else setPage((p) => (open.current && p && p.review && res.data.review && p.review.id !== res.data.review.id
        ? { ...res.data, review: p.review, newer: true } : res.data));
      setOffline(false);
    }).catch((err) => {
      if (mine !== asked.current) return;
      if (err.response && err.response.status === 404) setMissing(true);
      else setOffline(true);
    });
  }, [year, version]);

  // The view on the screen now. An answer to a press made in another one is
  // not put into it: it is loaded again.
  const here = useRef(load);
  useEffect(() => {
    here.current = load;
    setPage(null);
    setMissing(false);
    load();
    window.scrollTo(0, 0);
  }, [load]);
  useEffect(() => {
    document.title = `Your ${year} — Loore`;
    return () => { document.title = 'Loore'; };
  }, [year]);

  const run = page && page.run;
  const running = !!run && run.state !== 'failed';
  const batched = !!run && run.state === 'batched';
  useEffect(() => {
    if (!running && !offline) return undefined;
    const timer = setInterval(() => load(), batched ? BATCH_POLL_MS : POLL_MS);
    return () => clearInterval(timer);
  }, [running, batched, offline, load]);
  const newer = !!page && !!page.newer;
  useEffect(() => { if (newer && !writing) load(); }, [newer, writing, load]);
  // An entry may have been deleted or closed in another tab meanwhile.
  useEffect(() => {
    const again = () => { if (document.visibilityState === 'visible') load(); };
    document.addEventListener('visibilitychange', again);
    return () => document.removeEventListener('visibilitychange', again);
  }, [load]);

  const act = (request) => press(async () => {
    const res = await request();
    if (here.current !== load) return here.current();
    asked.current += 1;
    setPage(res.data);
    window.scrollTo(0, 0);
    return undefined;
  });
  const onStart = () => act(() => api.post(`/year/${year}/start`));
  const onDelete = () => act(() => api.delete(`/year/${year}`));
  const changes = useRef({ begun: 0, over: 0 });
  const onChange = async (id, body) => {
    const from = page.review.id;
    const count = changes.current;
    const alone = count.begun === count.over;
    const mine = ++count.begun;
    let res;
    try {
      res = await api.put(`/year/reviews/${from}/sections/${id}`, body);
    } finally {
      count.over += 1;
    }
    if (here.current !== load) return here.current();
    // Two changes at once: neither answer may know of the other, whichever
    // comes first.
    if (!alone || mine !== count.begun) return load(from);
    asked.current += 1;
    setPage((p) => withSaved(p, res.data.review));
    return undefined;
  };
  const onClose = () => act(() => api.delete(`/year/${year}/failed`));

  if (missing || !/^\d{4}$/.test(year)) {
    return <Navigate to="/" replace />;
  }
  const review = page && page.review;
  return (
    <main className="year-page">
      <h1>Your {year}</h1>
      {(problem || offline) && (
        <p className="year-failed" role="alert">
          {problem || 'The page could not be loaded. Loore tries again every few seconds.'}
        </p>
      )}
      {page && (
        <>
          {running && <Running run={run} long={page.long || run.long} />}
          {run && run.state === 'failed' && (
            <p className="year-failed" role="alert">
              {run.message}{' '}
              <button type="button" className="year-link" disabled={busy} onClick={onClose}>Close</button>
            </p>
          )}
          {!review && !running && <Start page={page} onStart={onStart} busy={busy} />}
          {review && (
            <>
              <Review page={page} review={review} edit={{ onChange, onWriting, newer }} />
              {review.latest && (
                <Question review={review} year={page.year} canVoice={page.can_voice} aiOff={page.ai_off} />
              )}
              <Foot page={page} review={review} onStart={onStart} onDelete={onDelete}
                    busy={busy} running={running} />
            </>
          )}
        </>
      )}
    </main>
  );
}
