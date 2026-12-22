import React, {
  useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState,
} from 'react';
import { Link, useParams } from 'react-router-dom';
import { useUser } from '../contexts/UserContext';
import { useIntroductions } from '../hooks/useIntroductions';
import {
  ARCHIVE_URL, INTENTIONS_PATH, INTRODUCTIONS_PATH, OFF_CODE, OWN, TEXT, searchRuns,
} from '../utils/introductions';
import { prefersReducedMotion } from '../utils/cohort';
import { formatLongDate } from '../utils/date';
import PeopleField from '../components/introductions/PeopleField';
import FoundLights, { LEAVE_MS, TRAVEL_MS } from '../components/introductions/FoundLights';
import Card from '../components/introductions/Card';
import Introduction, { SetAsideList, TheyLeft } from '../components/introductions/Introduction';
import { Intention } from '../components/introductions/Match';
import Request, { Requests } from '../components/introductions/Request';
import useAct from '../components/introductions/useAct';
import MatchingSwitch from '../components/intentions/MatchingSwitch';
import '../components/introductions/introductions.css';

// /introductions (docs/INTRODUCTIONS.md): from the published intentions,
// through the search, to at most three introductions, and what others asked
// the person. /introductions/<id>: one introduction, for either of its two
// people; the notices lead there. The state is the server's
// (useIntroductions): a reload, on any device, shows the same place.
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
  const { busy, error, act } = useAct();
  return (
    <section className="intro-column intro-search">
      <p className="intro-statement" role="alert">{TEXT.searchFailed}</p>
      {closed ? <p className="intro-text">{closed}</p> : (
        <button type="button" className="intro-btn intro-btn-main" disabled={busy}
          onClick={() => act(onLook, OWN.searchNotStarted)}>
          {TEXT.lookAgain}
        </button>
      )}
      {error && <p className="intro-error" role="alert">{error}</p>}
    </section>
  );
}

/** Before the first search: what this is. */
function Opening({ people }) {
  return (
    <header className="intro-column">
      <h1 className="intro-name">{TEXT.title}</h1>
      <p className="intro-statement">{TEXT.lead}</p>
      <p className="intro-text">{people.total ? TEXT.about(people.total) : TEXT.nobodyYet}</p>
      {people.archive && (
        <p className="intro-note">
          {TEXT.archiveBefore}
          <a className="intro-link" href={ARCHIVE_URL} target="_blank" rel="noopener noreferrer">{TEXT.archiveName}</a>
          {TEXT.archiveAfter}
        </p>
      )}
    </header>
  );
}

/**
 * The person's published intentions, which are all that is compared, and
 * the start of a search; or why none can start. The switch stands here
 * while it is off: without it nothing on the page does anything.
 */
function Compared({ data, closed, onLook, failed }) {
  const { busy, error, act } = useAct();
  const off = data.refusal && data.refusal.code === OFF_CODE;
  return (
    <section className="intro-section" aria-labelledby="intro-compared">
      <h2 id="intro-compared" className="intro-name">{TEXT.compared}</h2>
      <p className="intro-text">{TEXT.comparedText}</p>
      {data.own.length > 0 ? (
        <>
          <ul className="intro-own">
            {data.own.map((i) => <li key={i.id}><Intention intention={i} /></li>)}
          </ul>
          <p><Link className="intro-link intro-note" to={INTENTIONS_PATH}>{TEXT.publishMore}</Link></p>
        </>
      ) : (
        <>
          <p className="intro-text">{TEXT.nothingPublished}</p>
          <p><Link className={off ? 'intro-btn' : 'intro-btn intro-btn-main'} to={INTENTIONS_PATH}>{TEXT.toIntentions}</Link></p>
        </>
      )}
      {off && <MatchingSwitch />}
      {!off && closed && <p className="intro-text">{closed}</p>}
      {data.can_search && !failed && (
        <button type="button" className="intro-btn intro-btn-main" disabled={busy}
          onClick={() => act(onLook, OWN.searchNotStarted)}>
          {TEXT.look}
        </button>
      )}
      {error && <p className="intro-error" role="alert">{error}</p>}
    </section>
  );
}

// Why no search can start now, in words, or null: the week, or something
// about the account.
function closedText({
  can_search: canSearch, next_search_at: next, refusal, own, people,
}) {
  if (canSearch) return null;
  if (refusal && refusal.text) return refusal.text;
  if (next) return TEXT.next(next);
  return own.length && !people.total ? TEXT.nobodyYet : null;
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

function IntroductionsView({ account, takesPart }) {
  const actions = useIntroductions();
  const { data, status, lost, reload } = actions;
  const search = data && data.search;
  const running = searchRuns(search);

  // The switch was turned on or off on this page: what can be done, and
  // what is shown, changes with it.
  const took = useRef(takesPart);
  useEffect(() => {
    if (took.current === takesPart) return;
    took.current = takesPart;
    reload().catch(() => {});
  }, [takesPart, reload]);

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
  const started = !!search || data.introductions.length > 0;
  const band = !finished || arriving;
  const groups = groupsOf(here, search);
  const foundNow = finished && groups.length > 0 && groups[0].id === search.id;
  // The first heading on the page is its h1.
  const headed = !started || nobody || foundNow;

  return (
    <main className="intro" ref={pageRef} data-arriving={arriving ? (travel ? 'travel' : 'leaving') : undefined}
      style={{ '--intro-travel': `${TRAVEL_MS}ms` }}>
      {data.requests.length > 0 && <div className="intro-column"><Requests requests={data.requests} /></div>}
      {band && (
        <div className="intro-band" ref={bandRef}
          data-low={(started || data.requests.length > 0) && !running && !arriving ? true : undefined}>
          <PeopleField ref={fieldRef} className="intro-canvas" people={data.people.total}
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

      {!started && <Opening people={data.people} />}
      {running && (
        <section className="intro-column intro-search">
          <SearchWords search={search} />
          {lost && <p className="intro-error" role="alert">{OWN.lost}</p>}
        </section>
      )}
      {failed && (
        <SearchFailed closed={closedText(data)} onLook={actions.search} />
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
              <Introduction key={i.id} introduction={i} card={data.card} sender={data.sender} account={account} actions={actions}
                waiting={arriving && g.id === search.id}
                lightRef={arriving && g.id === search.id ? (el) => {
                  if (el) lightRefs.current.set(i.id, el); else lightRefs.current.delete(i.id);
                } : undefined} />
            )))}
          </section>
        ))}
        <SetAsideList introductions={aside} actions={actions} />
      </div>

      {!running && (
        <div className="intro-column">
          <Compared data={data} closed={failed ? null : closedText(data)} failed={failed} onLook={actions.search} />
          <Card card={data.card} onSave={actions.saveCard} />
        </div>
      )}
      {travel && <FoundLights from={travel.from} to={travel.to} onArrived={onArrived} />}
    </main>
  );
}

function GroupHeading({ level: Level, id, children }) {
  return <Level id={id} className="intro-name">{children}</Level>;
}

/** One introduction, for whoever searched or for the person they asked. */
function OneIntroduction({ id, account }) {
  const actions = useIntroductions(id);
  const { data, status } = actions;
  if (status === 'loading') return <main className="intro" aria-busy="true" />;
  const [yours, theirs] = status === 'ready' && data ? [data.introductions[0], data.requests[0]] : [];
  let gone = null;
  if (status === 'failed') gone = OWN.loadFailed;
  else if (!yours && !theirs) gone = OWN.gone;
  return (
    <main className="intro">
      <div className="intro-column intro-single">
        <Link className="intro-quiet" to={INTRODUCTIONS_PATH}>{TEXT.all}</Link>
        {gone && <p className="intro-gone">{gone}</p>}
        {!gone && theirs && <Request request={theirs} card={data.card} actions={actions} />}
        {!gone && yours && (yours.state === 'left_out' ? <TheyLeft /> : (
          <Introduction introduction={yours} card={data.card} sender={data.sender} account={account} actions={actions}
            level="h1" />
        ))}
      </div>
    </main>
  );
}

export default function IntroductionsPage() {
  const { user } = useUser();
  const { id } = useParams();
  if (user && !user.introductions_available) {
    return (
      <main className="intro">
        <p className="intro-column intro-alone">{OWN.unavailable}</p>
      </main>
    );
  }
  const account = user ? user.id : null;
  if (id !== undefined) {
    return /^\d+$/.test(id) ? <OneIntroduction key={id} id={Number(id)} account={account} /> : (
      <main className="intro"><p className="intro-column intro-alone">{OWN.gone}</p></main>
    );
  }
  return <IntroductionsView account={account} takesPart={!!(user && user.intention_matching)} />;
}
