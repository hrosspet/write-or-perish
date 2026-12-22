import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { useToast } from '../contexts/ToastContext';
import AlchemyDialog from '../alchemy/AlchemyDialog';
import AlchemyLocks from '../alchemy/AlchemyLocks';
import AlchemyMeet from '../alchemy/AlchemyMeet';
import AlchemyPair, { SetAside } from '../alchemy/AlchemyPair';
import AlchemyTrying from '../alchemy/AlchemyTrying';
import EarlierMeetings from '../alchemy/EarlierMeetings';
import KeptText from '../alchemy/KeptText';
import OwnMaterial from '../alchemy/OwnMaterial';
import StoppedWalks, { DeleteWalkDialog, StoppedWalkPage } from '../alchemy/StoppedWalks';
import {
  BeginForm, BookTitle, ChooseSource, Warnings, WhatHappens,
} from '../alchemy/AlchemyStart';
import {
  canTakeUp, changePath, changeStep, fetchAlchemy, openWalks, otherBooks, otherWalks,
  readySources, setPathState, sourceOfPath, startPath, stoppedWalks,
} from '../alchemy/alchemy';

const NOT_LOADED = 'This page did not load. Check your connection and try again.';

/**
 * Alchemical Mode (docs/ALCHEMICAL-MODE.md, A.230): one person, one book,
 * one passage at a time. Before the start: the book, what will happen, what
 * its author warns of, and one question that may stay empty. After it: what
 * they are trying, the way to a meeting, and the pairs, the book's words
 * beside their own. No order of chapters and nothing counted, anywhere.
 */
export default function AlchemyPage() {
  const [data, setData] = useState(null);
  const [failed, setFailed] = useState(false);
  // The book whose first page is open, before a walk with it starts.
  const [chosenId, setChosenId] = useState(null);

  const { addToast } = useToast();
  // The walk on the page, by its id, so that it stays the one shown.
  const shownWalk = useRef(null);
  // The walk they were on when they opened a stopped one, for "Back".
  const cameFrom = useRef(null);
  const loaded = useRef(false);
  const load = useCallback((asked = shownWalk.current) => {
    setFailed(false);
    return fetchAlchemy(asked).then((next) => {
      // A stopped walk is shown only where they asked to look at it.
      const path = next.path && (next.path.state !== 'ended' || next.path.id === asked)
        ? next.path : null;
      shownWalk.current = path ? path.id : null;
      loaded.current = true;
      setData({ ...next, path, sources: next.sources || [] });
    }).catch(() => {
      setFailed(true);
      // What was on the page stays; the press did nothing, and says so.
      if (loaded.current) addToast(NOT_LOADED, 8000);
    });
  }, [addToast]);
  useEffect(() => { load(); }, [load]);

  useEffect(() => {
    document.title = 'Alchemy — Loore';
    return () => { document.title = 'Loore'; };
  }, []);

  // A new view starts at its top, with the focus on its heading; the
  // first one leaves both where the browser put them.
  const headingRef = useRef(null);
  const path = data && data.path;
  const stopped = !!path && path.state === 'ended';
  const view = !data ? 'loading'
    : chosenId !== null ? `start-${chosenId}`
    : path ? `${stopped ? 'stopped' : 'walk'}-${path.id}` : 'begin';
  const lastView = useRef(null);
  useEffect(() => {
    if (lastView.current && lastView.current !== 'loading' && lastView.current !== view) {
      window.scrollTo(0, 0);
      if (headingRef.current) headingRef.current.focus({ preventScroll: true });
    }
    lastView.current = view;
  }, [view]);

  const sourceChanged = useCallback((next) => setData((was) => {
    if (!was) return was;
    const known = was.sources.some((s) => s.id === next.id);
    return {
      ...was,
      sources: known
        ? was.sources.map((s) => (s.id === next.id ? { ...s, ...next } : s))
        : [...was.sources, next],
    };
  }), []);
  // A walk with it goes with it: read again.
  const sourceDeleted = useCallback((id) => {
    setChosenId((was) => (was === id ? null : was));
    setData((was) => was && { ...was, sources: was.sources.filter((s) => s.id !== id) });
    load();
  }, [load]);
  const pathChanged = useCallback((change) => setData((was) => (
    was && was.path ? { ...was, path: { ...was.path, ...change(was.path) } } : was)), []);

  if (!data) {
    return (
      <div className="alchemy">
        {failed ? (
          <div className="alchemy-narrow">
            <p role="alert" className="alchemy-text alchemy-problem">
              {NOT_LOADED}
            </p>
            <button type="button" className="alchemy-button" onClick={() => load()}>Try again</button>
          </div>
        ) : <p role="status" className="alchemy-text alchemy-loading">Loading…</p>}
      </div>
    );
  }

  const ready = readySources(data.sources);
  const walking = sourceOfPath(data);

  // The walk just begun, read whole from the server.
  const begun = async (res) => {
    const next = (res && res.data && res.data.path) || {};
    await load(next.id);
    setChosenId(null);
  };
  const openWalk = (id) => {
    if (!stopped) cameFrom.current = path ? path.id : null;
    return load(id);
  };
  // From a walk that was stopped or deleted, to the one before it, or to
  // the one the server names.
  const leaveWalk = () => {
    load(stopped ? cameFrom.current : null);
  };

  const ownMaterial = (
    <OwnMaterial
      sources={data.sources}
      books={otherBooks(data)}
      walking={!!path && !stopped}
      walks={openWalks(data)}
      currentId={path ? path.id : null}
      onOpenWalk={openWalk}
      onChanged={sourceChanged}
      onDeleted={sourceDeleted}
      onBegin={(source) => setChosenId(source.id)}
      startsOpen={ready.length === 0}
    />
  );
  const stoppedPart = (
    <StoppedWalks walks={stoppedWalks(data)} onOpen={openWalk} onDeleted={() => load()} />
  );

  // Before the start: the one book there is, or the one they chose.
  const chosen = data.sources.find((s) => s.id === chosenId)
    || (!path && ready.length === 1 ? ready[0] : null);
  if (chosen) {
    const back = () => setChosenId(null);
    return (
      <div className="alchemy">
        <div className="alchemy-narrow">
          <div ref={headingRef} tabIndex={-1} className="alchemy-title-focus">
            <BookTitle source={chosen} />
          </div>
          <WhatHappens own={chosen.kind === 'own'} />
          <Warnings source={chosen} />
          <BeginForm
            key={chosen.id}
            onSubmit={(aboutMe) => startPath(chosen.id, aboutMe)}
            onBegun={begun}
            onCancel={chosenId !== null ? back : null}
          />
          {chosenId === null && ownMaterial}
          {chosenId === null && stoppedPart}
        </div>
      </div>
    );
  }

  if (!path) {
    return (
      <div className="alchemy">
        {ready.length > 0
          ? <ChooseSource sources={ready} onChoose={(s) => setChosenId(s.id)} headingRef={headingRef} />
          : (
            <div className="alchemy-narrow">
              <h1 ref={headingRef} tabIndex={-1} className="alchemy-heading">There is no book here yet</h1>
              <p className="alchemy-text">
                You can bring something of your own, and Loore walks through it with you.
              </p>
            </div>
          )}
        <div className="alchemy-narrow">
          {ownMaterial}
          {stoppedPart}
        </div>
      </div>
    );
  }

  if (stopped) {
    return (
      <StoppedWalkPage
        key={path.id}
        path={path}
        source={walking}
        canTakeUp={canTakeUp(data, path)}
        headingRef={headingRef}
        onTakenUp={openWalk}
        onDeleted={leaveWalk}
        onBack={leaveWalk}
      />
    );
  }

  return (
    <Walk
      key={path.id}
      data={data}
      path={path}
      source={walking}
      headingRef={headingRef}
      onPathChanged={pathChanged}
      onOpenWalk={openWalk}
      onLeft={leaveWalk}
      ownMaterial={ownMaterial}
      stoppedPart={stoppedPart}
    />
  );
}

/** The walk, always in the same order. */
function Walk({
  data, path, source, headingRef, onPathChanged, onOpenWalk, onLeft, ownMaterial, stoppedPart,
}) {
  const [leaving, setLeaving] = useState(null); // 'stop' | 'delete'
  const instructions = path.instructions_kind ? `/artifacts/${path.instructions_kind}` : null;
  const pairs = path.pairs || [];
  const shown = pairs.filter((p) => p.state !== 'set_aside');
  const aside = pairs.filter((p) => p.state === 'set_aside');
  const meetings = path.meetings || [];
  const others = otherWalks(data);
  const trying = path.trying || [];

  // A passage set aside, or brought back, is not being tried any more.
  const stepChanged = (next) => onPathChanged((was) => ({
    pairs: (was.pairs || []).map((p) => (p.step_id === next.step_id ? { ...p, ...next } : p)),
    trying: (was.trying || []).filter((t) => (
      t.step_id !== next.step_id || next.state === 'trying')),
  }));
  // Where they have words of their own beside the passage, those stay in
  // their place and only the try goes.
  const tryAside = async (one) => {
    const pair = pairs.find((p) => p.step_id === one.step_id);
    const hasWords = !!(pair && (pair.my_words || '').trim());
    await changeStep(one.step_id, { state: hasWords ? 'met' : 'set_aside' });
    stepChanged({ step_id: one.step_id, state: hasWords ? 'mine' : 'set_aside' });
  };
  const keep = (field) => async (text) => {
    await changePath(path.id, { [field]: text });
    onPathChanged(() => ({ [field]: text }));
  };

  return (
    <div className="alchemy">
      <div ref={headingRef} tabIndex={-1} className="alchemy-title-focus">
        {source && <BookTitle source={source} small />}
      </div>
      {others.length > 0 && (
        <p className="alchemy-others">
          You also walk through{' '}
          {others.map((walk, i) => (
            <React.Fragment key={walk.id}>
              {i > 0 && (i === others.length - 1 ? ' and ' : ', ')}
              <button type="button" className="alchemy-quiet" onClick={() => onOpenWalk(walk.id)}>
                {walk.source.title}
              </button>
            </React.Fragment>
          ))}.
        </p>
      )}

      <div className="alchemy-now">
        <AlchemyTrying trying={trying} onSetAside={tryAside} />
        <AlchemyMeet path={path} />
        {/* The guide leaves it in a meeting; before the first one there is
            nothing to remember. */}
        {(path.note || meetings.length > 0) && (
          <KeptText
            title="What Loore will remember for next time"
            value={path.note}
            empty="Nothing at the moment."
            onSave={keep('note')}
          />
        )}
      </div>

      <section className="alchemy-pairs-part" aria-labelledby="alchemy-pairs-heading">
        <div className="alchemy-pairs-head">
          <h2 id="alchemy-pairs-heading">The book's words and yours</h2>
          {instructions && <Link to={instructions} className="alchemy-link">My instructions</Link>}
        </div>
        {shown.length > 0 ? (
          <ul className="alchemy-pairs">
            {shown.map((pair) => (
              <AlchemyPair key={pair.step_id} pair={pair} onChanged={stepChanged} />
            ))}
          </ul>
        ) : (
          <p className="alchemy-text alchemy-empty">
            {aside.length > 0
              ? 'Everything you met so far is set aside. The next passage comes in a session.'
              : 'A passage from your first session will stand here, with room beside it for your own words.'}
          </p>
        )}
      </section>

      <KeptText
        className="alchemy-about"
        title="What Loore should know"
        value={path.about_me}
        empty="You have written nothing here."
        onSave={keep('about_me')}
      />

      <AlchemyLocks locks={path.locks || []} url={source && source.url} />
      <SetAside pairs={aside} onChanged={stepChanged} />
      <EarlierMeetings meetings={meetings} />
      {ownMaterial}
      {stoppedPart}

      <footer className="alchemy-leave">
        <button type="button" className="alchemy-quiet" onClick={() => setLeaving('stop')}>
          Stop walking with this book
        </button>
        <button type="button" className="alchemy-quiet" onClick={() => setLeaving('delete')}>
          Delete this walk
        </button>
      </footer>

      {leaving === 'stop' && (
        <AlchemyDialog
          title="Stop walking with this book?"
          action="Stop walking"
          keep="Keep walking"
          failed="The walk did not stop. Try again."
          onConfirm={() => setPathState(path.id, 'ended').then(() => { setLeaving(null); onLeft(); })}
          onClose={() => setLeaving(null)}
        >
          <p>
            That is as good an outcome as any. My instructions and the threads of your sessions
            stay. This page stays too, under “Walks you stopped”: you can take it up again
            whenever you like.
          </p>
        </AlchemyDialog>
      )}
      {leaving === 'delete' && (
        <DeleteWalkDialog
          pathId={path.id}
          onDeleted={onLeft}
          onClose={() => setLeaving(null)}
        />
      )}
    </div>
  );
}
