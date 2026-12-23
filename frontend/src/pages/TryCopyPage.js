import React, {
  useCallback, useEffect, useLayoutEffect, useRef, useState,
} from 'react';
import { useParams } from 'react-router-dom';
import api from '../api';
import AnswerPanel from '../components/fixRequests/AnswerPanel';
import { bringToCopy, browserFits } from '../utils/bringToCopy';
import { skipUpdatesOnce } from '../hooks/useSessionUpdates';
import { ERASED_BECAUSE, OWN_NEEDS, errorCode, errorText, formatEnd } from '../utils/fixRequests';
import '../components/fixRequests/requests.css';

/**
 * The page a private copy is tried on (docs/FIX-COPIES.md): Loore's own
 * strip, and the copy in a frame inside an amber line.
 *
 * The copy runs a version of Loore that is not released, in front of what
 * may be the person's own writing. Three things here keep it inside:
 *   - the frame's sandbox (no windows of its own, no leaving the frame);
 *   - this document's policy, set before the frame exists: a frame may show
 *     only a copy, so the version can't carry anything out by going to
 *     another address. A policy holds for one document, so this page is
 *     entered and left by loading it (openTryPage, `leave`);
 *   - nothing here listens to the frame.
 */
const SANDBOX = 'allow-scripts allow-same-origin allow-forms allow-modals';
/** A copy that is gone, asked for once more, unseen: its address answers
 * that the browser may forget everything it kept for it. */
export function Forget({ address }) {
  if (!address) return null;
  return (
    <iframe src={address} title="Empties what this browser kept" sandbox="allow-same-origin"
      referrerPolicy="no-referrer" hidden data-testid="forget" />
  );
}

const LOOK_EVERY_MS = 2000;
const CHECK_EVERY_MS = 30000;

const STEPS = {
  waiting: 'It is next in line.',
  building: 'This version is being put together. That takes a few minutes, once.',
  starting: 'It starts.',
  filling: 'It gets its entries.',
};
const ENDED = {
  erased: 'It was erased, with everything in it.',
  expired: 'Its two days are over. It was erased, with everything in it.',
  lost: 'The computer it ran on was restarted. Nothing of it is left.',
};
const SENT = {
  not_yet: ['Sent', 'Loore tells you when there is a new version.'],
  works: ['Noted', 'It goes into Loore with one of the next updates, if Peter, who '
    + 'makes Loore, agrees. If you find something wrong after all, say so here.'],
};

export function setFramePolicy(source) {
  if (document.querySelector('meta[data-copy-policy]')) return;
  const meta = document.createElement('meta');
  meta.httpEquiv = 'Content-Security-Policy';
  meta.content = `frame-src ${source}`;
  meta.setAttribute('data-copy-policy', '');
  document.head.appendChild(meta);
}

function Waiting({ title, children, bar, actions }) {
  return (
    <div className="try-wait" role="status">
      <h1>{title}</h1>
      {children}
      {bar !== undefined && (
        <div className={`try-bar${bar === null ? ' is-open' : ''}`} aria-hidden="true">
          <i style={bar === null ? undefined : { width: `${bar}%` }} />
        </div>
      )}
      {actions && <div className="asked-row">{actions}</div>}
    </div>
  );
}

export default function TryCopyPage() {
  const { id } = useParams();
  const [request, setRequest] = useState(null);
  const [copy, setCopy] = useState(null);
  const [frame, setFrame] = useState('');
  // The copy's entries on their way from this browser: {done, total}.
  const [bringing, setBringing] = useState(null);
  const [left, setLeft] = useState(0);
  // What stands in the copy's place: {title, text}.
  const [stop, setStop] = useState(null);
  const [panel, setPanel] = useState('look');
  const [texts, setTexts] = useState({ works: '', not_yet: '' });
  const [sent, setSent] = useState('');
  const [menu, setMenu] = useState(false);
  const [forget, setForget] = useState('');
  const address = useRef('');
  const opened = useRef(false);
  // They were in it: what they found can be said after the copy is gone.
  const [tried, setTried] = useState(false);
  const erasing = useRef(false);

  const back = `/requests/${id}`;
  const leave = useCallback(() => {
    // The page after this one is the same visit.
    skipUpdatesOnce();
    window.location.assign(back);
  }, [back]);

  useEffect(() => {
    document.title = 'Your copy — Loore';
    api.get(`/fix-requests/${id}`)
      .then((res) => setRequest(res.data.request))
      .catch(() => leave());
    return () => { document.title = 'Loore'; };
  }, [id, leave]);

  // The page's own colour reaches the edges, whatever the copy shows.
  useLayoutEffect(() => {
    const { overflow } = document.body.style;
    document.body.style.overflow = 'hidden';
    return () => { document.body.style.overflow = overflow; };
  }, []);

  // Text not sent yet is not lost to a reload without a question.
  const unsent = !!(texts.works.trim() || texts.not_yet.trim());
  useEffect(() => {
    if (!unsent) return undefined;
    const ask = (e) => { e.preventDefault(); e.returnValue = ''; };
    window.addEventListener('beforeunload', ask);
    return () => window.removeEventListener('beforeunload', ask);
  }, [unsent]);

  const enter = useCallback(async () => {
    try {
      const res = await api.post(`/fix-requests/${id}/copy/ticket`, { for: 'enter' });
      setFrame(res.data.url);
      setTried(true);
      return true;
    } catch (err) {
      const why = ERASED_BECAUSE[err.response && err.response.data
        && err.response.data.erased_because];
      if (why) setStop({ title: 'This copy is gone', text: why });
      else if (errorCode(err) === 'gone') setStop({ title: 'This copy is gone', text: ENDED.erased });
      else {
        setStop({
          title: "The copy can't be opened",
          text: errorText(err, 'Loore could not reach it. Load this page again.'),
        });
      }
      return false;
    }
  }, [id]);

  const bring = useCallback(async () => {
    setBringing({ done: 0, total: 0 });
    try {
      const ticket = await api.post(`/fix-requests/${id}/copy/ticket`, { for: 'bring' });
      const result = await bringToCopy({
        ticketUrl: ticket.data.url,
        onProgress: ({ done, total }) => setBringing({ done, total }),
      });
      setLeft(result.left_behind || 0);
    } catch (err) {
      // Did a setting end the copy meanwhile?
      const now = await api.get(`/fix-requests/${id}/copy`, { params: { room: 0 } })
        .catch(() => null);
      const why = now && ERASED_BECAUSE[now.data.erased_because];
      if (why) {
        setStop({ title: 'This copy is gone', text: why });
        return false;
      }
      // A part of them is not a copy to try anything in.
      api.delete(`/fix-requests/${id}/copy`).catch(() => {});
      erasing.current = true;
      setStop({
        title: 'Your entries did not arrive',
        text: `${BROKEN[err && err.code] || 'Something went wrong on the way.'} What had `
          + 'arrived in the copy is being erased. Your real Loore is unchanged.',
      });
      return false;
    } finally {
      setBringing(null);
    }
    return true;
  }, [id]);

  // Look at the copy until it can be opened, then now and then: it ends by
  // itself, and its model can be used up.
  useEffect(() => {
    if (stop) return undefined;
    let timer = null;
    let gone = false;
    let looking = false;
    const look = async () => {
      clearTimeout(timer);
      looking = true;
      let wait = CHECK_EVERY_MS;
      try {
        const { data } = await api.get(`/fix-requests/${id}/copy`, { params: { room: 0 } });
        if (gone || erasing.current) return;
        const now = data.copy;
        if (!data.possible) {
          // Not reachable for a moment: a copy already open goes on.
          if (!opened.current) wait = LOOK_EVERY_MS * 2;
        } else if (!now || ['gone', 'erasing', 'failed'].includes(now.state)) {
          setFrame('');
          if (!now || now.state === 'gone') setForget((now && now.address) || address.current);
          setStop(now && now.state === 'failed'
            ? { title: "The copy couldn't be made", text: 'Something went wrong while it was made. Try once more.' }
            : now
              ? { title: 'This copy is gone', text: ENDED[now.ended] || ENDED.erased }
              : ERASED_BECAUSE[data.erased_because]
                ? { title: 'This copy is gone', text: ERASED_BECAUSE[data.erased_because] }
                : { title: 'No copy is open', text: 'You can make one from your request.' });
          return;
        } else {
          setCopy(now);
          address.current = now.address || '';
          if (now.state === 'making') {
            wait = LOOK_EVERY_MS;
          } else if (!opened.current) {
            opened.current = true;
            setFramePolicy(data.frame_src);
            if (now.own === 'coming') {
              // This page was loaded again half way.
              api.delete(`/fix-requests/${id}/copy`).catch(() => {});
              setStop({
                title: 'Your entries did not arrive',
                text: 'This page was closed or loaded again while they were on their way. '
                  + 'What had arrived is being erased. Your real Loore is unchanged.',
              });
              return;
            }
            if (now.seed === 'own' && !browserFits()) {
              setStop({ title: "This browser can't open your copy", text: OWN_NEEDS });
              return;
            }
            if (now.own === 'waiting' && !(await bring())) return;
            if (!(await enter())) return;
          }
        }
      } catch (err) {
        // Loore did not answer for a moment. A copy already open goes on.
        if (!opened.current) wait = LOOK_EVERY_MS * 2;
      }
      looking = false;
      if (!gone) timer = setTimeout(look, wait);
    };
    // Back from another tab, where a setting may have ended the copy.
    const seen = () => {
      if (document.visibilityState === 'visible' && !looking && !gone) look();
    };
    look();
    document.addEventListener('visibilitychange', seen);
    return () => {
      gone = true;
      clearTimeout(timer);
      document.removeEventListener('visibilitychange', seen);
    };
  }, [id, stop, bring, enter]);

  const erase = () => {
    setMenu(false);
    erasing.current = true;
    api.delete(`/fix-requests/${id}/copy`)
      .then((res) => {
        setFrame('');
        setPanel('');
        if (res.data.erased) setForget(address.current);
        setStop(res.data.erased
          ? { title: 'Erased', text: 'The copy is gone, with everything in it.' }
          : { title: 'It is being erased', text: 'That can take a minute. It goes on when you leave this page.' });
      })
      .catch((err) => {
        erasing.current = false;
        setStop({ title: 'Not erased yet', text: errorText(err, "The copy couldn't be erased. Try again.") });
      });
  };

  const version = request && copy
    && request.versions.find((v) => v.id === copy.version_id);
  const toggle = (name) => () => {
    setSent('');
    setPanel((p) => (p === name && !sent ? '' : name));
  };
  const answerable = version && version.current && (tried || !stop);
  const title = request ? request.title : '';

  let inside;
  if (stop) {
    inside = (
      <Waiting
        title={stop.title}
        actions={<button type="button" className="btn-main" onClick={leave}>Back to your request</button>}
      >
        <p>{stop.text}</p>
      </Waiting>
    );
  } else if (bringing) {
    const { done, total } = bringing;
    inside = (
      <Waiting title="Your entries go into the copy" bar={total ? (100 * done) / total : null}>
        <p>
          {total ? `${done.toLocaleString('en-US')} of ${total.toLocaleString('en-US')}. ` : ''}
          Keep this page open: they go from this browser straight into your copy.
        </p>
      </Waiting>
    );
  } else if (frame && version) {
    inside = (
      <iframe
        src={frame}
        title="Your copy of Loore"
        sandbox={SANDBOX}
        allow={version && version.needs_microphone
          ? 'microphone; autoplay; clipboard-write' : 'autoplay; clipboard-write'}
        referrerPolicy="no-referrer"
      />
    );
  } else {
    inside = (
      <Waiting title="Your copy is being made" bar={null}>
        <p>{(copy && STEPS[copy.step]) || 'One moment.'}</p>
      </Waiting>
    );
  }

  return (
    <div className="try">
      <header className="try-strip">
        <div className="try-title" title={title}>
          <span>You are trying: </span>{title}
        </div>
        <div className="try-actions">
          {version && (
            <button type="button" className="try-look" aria-expanded={panel === 'look'} onClick={toggle('look')}>
              What to look at
            </button>
          )}
          {answerable && (
            <>
              <button type="button" aria-expanded={panel === 'not_yet'} onClick={toggle('not_yet')}>
                Not yet
              </button>
              <button type="button" aria-expanded={panel === 'works'} onClick={toggle('works')}>
                It works
              </button>
            </>
          )}
        </div>
        <div className="try-menu">
          <button type="button" aria-label="More" aria-expanded={menu} onClick={() => setMenu(!menu)}>
            <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
              <circle cx="5" cy="12" r="1.7" /><circle cx="12" cy="12" r="1.7" /><circle cx="19" cy="12" r="1.7" />
            </svg>
          </button>
          {menu && (
            <div className="try-menu-list">
              <button type="button" onClick={leave}>Back to your request</button>
              {copy && !stop && <button type="button" onClick={erase}>Erase it now</button>}
            </div>
          )}
        </div>
      </header>
      {copy && (!copy.uses_ai || copy.ai === 'limit_reached') && !stop && (
        <p className="try-note" role="status">
          {!copy.uses_ai
            ? "Your account's AI usage was None when you made this copy, so no model answers in it. "
            : 'The model has answered as often as it can in one copy, so nothing answers in it any more. '}
          Everything else in it works.
        </p>
      )}
      {left > 0 && !stop && (
        <p className="try-note" role="status">
          All of it was more than one copy can hold: the newest came along, and{' '}
          {left.toLocaleString('en-US')} older entries stayed out.{' '}
          <button type="button" className="btn-link" onClick={() => setLeft(0)}>Hide</button>
        </p>
      )}
      <div className="try-body">
        <div className={`try-copy${stop ? ' is-gone' : ''}`}>{inside}</div>
        <Forget address={forget} />
        {panel && version && (
          <aside className="try-side" aria-label={sent ? SENT[sent][0] : undefined}>
            {sent ? (
              <>
                <div className="try-side-head">
                  <h2>{SENT[sent][0]}</h2>
                  <button type="button" onClick={() => { setSent(''); setPanel(''); }}>Close</button>
                </div>
                <p>{SENT[sent][1]}</p>
                {!stop && (
                  <p>
                    Your copy stays open until {formatEnd(copy.until)}.{' '}
                    <button type="button" className="btn-link" onClick={erase}>Erase it now</button>
                  </p>
                )}
                <div className="asked-row">
                  <button type="button" className="btn-plain" onClick={leave}>Back to your request</button>
                </div>
              </>
            ) : panel === 'look' ? (
              <>
                <div className="try-side-head">
                  <h2>What to look at</h2>
                  <button type="button" onClick={() => setPanel('')}>Close</button>
                </div>
                <p>{version.look_at}</p>
                <div className="try-changed">
                  <h3>What was changed</h3>
                  <p>{version.changed}</p>
                </div>
                {!stop && (
                  <p className="try-small">
                    Everything inside the line is your copy, until {formatEnd(copy.until)}.
                    Nothing you do there changes your real Loore.
                  </p>
                )}
              </>
            ) : answerable && (
              <AnswerPanel
                key={panel}
                request={request}
                version={version}
                verdict={panel}
                open={!stop}
                text={texts[panel]}
                setText={(t) => setTexts((all) => ({ ...all, [panel]: t }))}
                onSent={(next, verdict) => {
                  setRequest(next);
                  setTexts((all) => ({ ...all, [verdict]: '' }));
                  setSent(verdict);
                }}
                onClose={() => setPanel('')}
              />
            )}
          </aside>
        )}
      </div>
    </div>
  );
}

// Why one's own entries did not arrive (bringToCopy's error codes).
const BROKEN = {
  too_big: 'One of them is larger than a copy can take.',
  network: 'The connection broke off.',
  loore: 'Loore could not read them out.',
  copy: 'The copy did not take them.',
  ticket: 'The way into the copy was no longer open.',
  browser: OWN_NEEDS,
};
