import React, {
  useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState,
} from 'react';
import { useUser } from '../contexts/UserContext';
import { useIntroductions } from '../hooks/useIntroductions';
import { OWN, TEXT, failText, searchRuns } from '../utils/introductions';
import { prefersReducedMotion } from '../utils/cohort';
import { formatLongDate } from '../utils/date';
import PeopleField from '../components/introductions/PeopleField';
import FoundLights, { LEAVE_MS, TRAVEL_MS } from '../components/introductions/FoundLights';
import LinesEditor from '../components/introductions/LinesEditor';
import Introduction, { SetAsideList, TheyLeft } from '../components/introductions/Introduction';
import '../components/introductions/introductions.css';

// /introductions (docs/INTRODUCTIONS.md): from the lines, through the
// search, to at most three introductions and the message to one of them.
// The state is the server's (useIntroductions): a reload, on any device,
// shows the same place.
//
// The field (PeopleField) stands at the top while there is a search to
// come or to follow. When a search this page was watching finds somebody,
// their lights leave the field for the titles (FoundLights) while the
// field closes; otherwise the introductions are simply there.

// Nobody is read at first: the field waits, as before the search.
function runningPhase({ state, people_read: read }) {
  return state === 'queued' || (state === 'reading' && !read) ? 'still' : state;
}

function fieldPhase(search, leaving) {
  if (leaving) return leaving;
  if (searchRuns(search)) return runningPhase(search);
  if (search && search.state === 'done' && !search.found) return 'nobody';
  return 'still';
}

/** What the search is doing, in words; only the sentence is announced. */
function SearchWords({ search }) {
  const { state } = search;
  const sentence = {
    queued: TEXT.queued,
    reading: search.people_read > 0 ? TEXT.reading(search.people_total) : TEXT.turning,
    writing: TEXT.writing(search.written_total),
    choosing: TEXT.choosing,
  }[state];
  const done = { reading: search.people_read, writing: search.written }[state];
  const under = state === 'choosing' ? TEXT.choosingRest : (done > 0 && TEXT.soFar(done));
  return (
    <>
      <p className="intro-statement intro-searching">
        <span role="status" aria-live="polite">{sentence}</span>
        {under && <> <span className="intro-so-far">{under}</span></>}
      </p>
      <p className="intro-text">{TEXT.leave}</p>
    </>
  );
}

/** The search stopped: look again, unless no search can start now. */
function SearchFailed({ closed, onLook }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const look = async () => {
    setBusy(true);
    setError('');
    try {
      await onLook();
    } catch (err) {
      setError(failText(err, OWN.searchNotStarted));
      setBusy(false);
    }
  };
  return (
    <section className="intro-column intro-search">
      <p className="intro-statement" role="alert">{TEXT.searchFailed}</p>
      {closed ? <p className="intro-text">{closed}</p> : (
        <button type="button" className="intro-btn intro-btn-main" onClick={look} disabled={busy}>{TEXT.lookAgain}</button>
      )}
      {error && <p className="intro-error" role="alert">{error}</p>}
    </section>
  );
}

/** Before the first lines: what this is, and its one button. */
function Opening({ data, onDraft }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const draft = async () => {
    setBusy(true);
    setError('');
    try {
      await onDraft();
    } catch (err) {
      setError(failText(err, OWN.linesNotStarted));
    }
    setBusy(false);
  };
  const { state } = data.lines;
  const refusal = data.refusal && data.refusal.text;
  return (
    <header className="intro-column">
      <h1 className="intro-name">{TEXT.title}</h1>
      <p className="intro-statement">{TEXT.lead}</p>
      <p className="intro-text">{TEXT.about(data.pool.people)}</p>
      <p className="intro-text">{TEXT.aboutLines}</p>
      <div className="intro-first-act">
        {state === 'drafting' && <p className="intro-wait" role="status">{TEXT.drafting}</p>}
        {state === 'failed' && <p className="intro-text" role="alert">{TEXT.draftFailed}</p>}
        {refusal && state !== 'drafting' && <p className="intro-text">{refusal}</p>}
        {!refusal && state !== 'drafting' && (
          <button type="button" className="intro-btn intro-btn-main" onClick={draft} disabled={busy}>
            {state === 'failed' ? TEXT.tryAgain : TEXT.writeLines}
          </button>
        )}
        {error && <p className="intro-error" role="alert">{error}</p>}
      </div>
      <p className="intro-note">
        {TEXT.archiveBefore}
        <a className="intro-link" href={TEXT.archiveUrl} target="_blank" rel="noopener noreferrer">{TEXT.archiveName}</a>
        {TEXT.archiveAfter}
      </p>
    </header>
  );
}

/** The lines once there are any: being written again, not written, or here to edit. */
function Lines({ data, closed, actions, saveFirst }) {
  const { lines } = data;
  const [error, setError] = useState('');
  if (lines.state === 'drafting') {
    return <p className="intro-wait" role="status">{TEXT.drafting}</p>;
  }
  if (lines.state === 'failed') {
    const again = async () => {
      setError('');
      try { await actions.draftLines(); } catch (err) { setError(failText(err, OWN.linesNotStarted)); }
    };
    return (
      <div className="intro-first-act">
        <p className="intro-text" role="alert">{TEXT.draftFailed}</p>
        <button type="button" className="intro-btn intro-btn-main" onClick={again}>{TEXT.tryAgain}</button>
        {error && <p className="intro-error" role="alert">{error}</p>}
      </div>
    );
  }
  return (
    <LinesEditor lines={lines.lines} closed={closed} saveFirst={saveFirst}
      onSave={actions.saveLines} onSearch={actions.search} onDraft={actions.draftLines} />
  );
}

// Why no search can start now, in words, or null: the week, or something
// about the account.
function closedText({ can_search: canSearch, next_search_at: next, refusal }) {
  if (canSearch) return null;
  if (refusal && refusal.text) return refusal.text;
  return next ? TEXT.next(next) : null;
}

// The introductions of one search under their heading: how many there are
// for the latest one, its day for those before it. Somebody who asked to
// be left out keeps a place (state 'left_out', no other field) but does
// not count.
function groupsOf(introductions, search) {
  const groups = [];
  [...introductions]
    .sort((a, b) => b.search_id - a.search_id || a.position - b.position)
    .forEach((i) => {
      const last = groups[groups.length - 1];
      if (last && last.id === i.search_id) last.all.push(i);
      else groups.push({ id: i.search_id, all: [i] });
    });
  return groups.map((g) => {
    const there = g.all.filter((i) => i.state !== 'left_out').length;
    const latest = search && search.state === 'done' && g.id === search.id;
    return {
      ...g,
      title: (latest && TEXT.found[Math.min(3, there)]) || formatLongDate(g.all[0].created_at),
    };
  });
}

function IntroductionsView() {
  const actions = useIntroductions();
  const { data, status, lost } = actions;
  const search = data && data.search;
  const running = searchRuns(search);

  // The lines' save, for a search started from another place on the page.
  const saveFirst = useRef(null);
  // The search this page saw running: only its end is played.
  const [watched, setWatched] = useState(null);
  useEffect(() => { if (running) setWatched(search.id); }, [running, search]);
  const [arrived, setArrived] = useState(null);
  const arriving = !!(search && search.state === 'done' && search.found
    && watched === search.id && arrived !== search.id && !prefersReducedMotion());
  const [travel, setTravel] = useState(null); // { from, to } in the page's box
  const pageRef = useRef(null);
  const fieldRef = useRef(null);
  const bandRef = useRef(null);
  const lightRefs = useRef(new Map());

  const arrivingAt = arriving ? search.id : null;
  useEffect(() => {
    if (arrivingAt == null) return undefined;
    // First the others go out, then the found ones leave.
    const timer = setTimeout(() => {
      const box = pageRef.current.getBoundingClientRect();
      const closes = bandRef.current ? bandRef.current.getBoundingClientRect().height : 0;
      const from = (fieldRef.current ? fieldRef.current.foundPoints() : [])
        .map((p) => ({ x: p.x - box.left, y: p.y - box.top }));
      // Where each title's light will be once the field has closed.
      const to = [...lightRefs.current.values()].filter(Boolean).map((el) => {
        const r = el.getBoundingClientRect();
        return { x: r.left + r.width / 2 - box.left, y: r.top + r.height / 2 - box.top - closes };
      });
      const n = Math.min(from.length, to.length);
      setTravel({ from: from.slice(0, n), to: to.slice(0, n) });
    }, LEAVE_MS);
    return () => clearTimeout(timer);
  }, [arrivingAt]);
  const onArrived = useCallback(() => {
    setArrived(arrivingAt);
    setTravel(null);
  }, [arrivingAt]);

  // Introductions seen on this visit stay in their place when set aside,
  // with Undo; the ones set aside earlier are in the folded list.
  const seen = useRef(new Set());
  useLayoutEffect(() => {
    if (data) data.introductions.forEach((i) => { if (i.state !== 'set_aside') seen.current.add(i.id); });
  }, [data]);
  const [here, aside] = useMemo(() => {
    const all = data ? data.introductions : [];
    const inPlace = (i) => i.state !== 'set_aside' || seen.current.has(i.id);
    return [all.filter(inPlace), all.filter((i) => !inPlace(i))];
  }, [data]);

  if (status === 'loading') return <main className="intro" aria-busy="true" />;
  if (status !== 'ready' || !data) {
    return (
      <main className="intro">
        <p className="intro-column intro-alone">{status === 'unavailable' ? OWN.unavailable : OWN.loadFailed}</p>
      </main>
    );
  }

  const nobody = !!(search && search.state === 'done' && !search.found);
  const failed = !!(search && search.state === 'failed');
  const finished = !!(search && search.state === 'done' && search.found);
  const started = search || data.introductions.length > 0 || data.lines.state === 'ready';
  const band = !finished || arriving;
  const groups = groupsOf(here, search);
  const foundNow = finished && groups.length > 0 && groups[0].id === search.id;
  // The first heading on the page is its h1.
  const headed = !started || nobody || foundNow;

  return (
    <main className="intro" ref={pageRef} data-arriving={arriving ? (travel ? 'travel' : 'leaving') : undefined}
      style={{ '--intro-travel': `${TRAVEL_MS}ms` }}>
      {band && (
        <div className="intro-band" ref={bandRef} data-low={started && !running && !arriving ? true : undefined}>
          <PeopleField ref={fieldRef} className="intro-canvas" people={data.pool.people}
            seed={search ? search.id : 1}
            phase={fieldPhase(search, arriving ? (travel ? 'gone' : 'leaving') : null)}
            read={search ? search.people_read : 0}
            chosen={search && ['writing', 'choosing', 'done'].includes(search.state) ? search.written_total : 0}
            written={search ? search.written : 0}
            found={finished ? search.found : 0} />
        </div>
      )}
      <p className="sr-only" role="status">
        {watched != null && search && watched === search.id
          ? (nobody && TEXT.nobody) || (foundNow && groups[0].title) : ''}
      </p>
      {!headed && <h1 className="sr-only">{TEXT.title}</h1>}

      {!started && <Opening data={data} onDraft={actions.draftLines} />}
      {running && (
        <section className="intro-column intro-search">
          <SearchWords search={search} />
          {lost && <p className="intro-error" role="alert">{OWN.lost}</p>}
        </section>
      )}
      {failed && (
        <SearchFailed closed={closedText(data)} onLook={async () => {
          if (saveFirst.current && !(await saveFirst.current())) throw new Error(OWN.saveFailed);
          await actions.search();
        }} />
      )}
      {nobody && (
        <section className="intro-column intro-search">
          <h1 className="intro-statement">{TEXT.nobody}</h1>
          <p className="intro-text">{TEXT.nobodyText(search.people_total)}</p>
        </section>
      )}

      <div className="intro-found">
        {groups.map((g, at) => (
          <section key={g.id} aria-labelledby={`intro-group-${g.id}`}>
            <GroupHeading level={at === 0 && foundNow ? 'h1' : 'h2'} id={`intro-group-${g.id}`}>{g.title}</GroupHeading>
            {g.all.map((i) => (i.state === 'left_out' ? <TheyLeft key={i.id} /> : (
              <Introduction key={i.id} introduction={i} sender={data.sender} actions={actions}
                waiting={arriving && g.id === search.id}
                lightRef={arriving && g.id === search.id ? (el) => {
                  if (el) lightRefs.current.set(i.id, el); else lightRefs.current.delete(i.id);
                } : undefined} />
            )))}
          </section>
        ))}
        <SetAsideList introductions={aside} actions={actions} />
      </div>

      {started && !running && (
        <div className="intro-column-wide">
          <Lines data={data} actions={actions} saveFirst={saveFirst}
            closed={failed ? '' : closedText(data)} />
        </div>
      )}
      {travel && <FoundLights from={travel.from} to={travel.to} onArrived={onArrived} />}
    </main>
  );
}

function GroupHeading({ level: Level, id, children }) {
  return <Level id={id} className="intro-name">{children}</Level>;
}

export default function IntroductionsPage() {
  const { user } = useUser();
  if (user && !user.introductions_available) {
    return (
      <main className="intro">
        <p className="intro-column intro-alone">{OWN.unavailable}</p>
      </main>
    );
  }
  return <IntroductionsView />;
}
