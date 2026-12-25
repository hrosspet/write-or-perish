import React, { useEffect, useRef, useState } from 'react';
import { useTheme } from '../contexts/ThemeContext';
import {
  currentLook, frameDocument, loadFonts, loadProgram, newNonce, SANDBOX,
} from './frameDoc';
import { setOwnHomePolicy } from '../utils/framePolicy';

// How long the frame may take until Loore's own program in it answers.
const OPENING_MS = 15000;
const MAX_HEIGHT = 40000;

// Somebody can see it: the browser tab is in front, and Loore doesn't hide
// it (on a narrow screen one of two pages is shown).
const onScreen = (box) => !document.hidden && !!box && box.getClientRects().length > 0;

/**
 * The frame a person's Home page runs in (docs/OWN-HOME.md, "The frame").
 *
 * *page*: {css, js}. *answer*: the bridge (bridge.js): (name, args, typed)
 * => {ok, value|why}. *onStopped(kind, line)*: the page no longer runs;
 * the caller takes the frame away. *onOpen*: it begins to open. *onSeen*: it
 * has drawn something.
 * *onSlip(line)*: something the person pressed ended in an error, the page
 * still stands.
 *
 * A page is opened when it is on the screen. What happens to it while
 * nobody sees it (another browser tab, the other of two pages on a phone)
 * decides nothing and is not reported: it is opened again when somebody
 * comes back to it. Otherwise a good page could be called broken, and sent
 * for a repair that costs, behind the person's back.
 */
export default function OwnHomeFrame({
  page, answer, onStopped, onOpen = () => {}, onSeen = () => {},
  onSlip = () => {}, title,
}) {
  const { theme } = useTheme();
  const boxRef = useRef(null);
  const frameRef = useRef(null);
  const portRef = useRef(null);
  const loadsRef = useRef(0);
  const [doc, setDoc] = useState(null);
  const [height, setHeight] = useState(0);
  const latest = useRef({});
  latest.current = {
    answer, onStopped, onOpen, onSeen, onSlip, theme, page,
  };
  const overRef = useRef(false);
  const waitsRef = useRef(false); // until it is on the screen
  const [opening, setOpening] = useState(0);

  const stop = (kind, line = 0) => {
    if (overRef.current) return;
    overRef.current = true;
    portRef.current?.close();
    setDoc(null);
    // A page that tried to lead the frame elsewhere is not opened again.
    if (kind !== 'left' && !onScreen(boxRef.current)) {
      waitsRef.current = true;
      return;
    }
    latest.current.onStopped(kind, line);
  };
  const stopRef = useRef(stop);
  stopRef.current = stop;

  useEffect(() => {
    if (!onScreen(boxRef.current)) {
      waitsRef.current = true;
      return undefined;
    }
    let here = true;
    overRef.current = false;
    loadsRef.current = 0;
    latest.current.onOpen();
    const timer = setTimeout(() => {
      if (here && !portRef.current?.ready) stopRef.current('load');
    }, OPENING_MS);
    // Before there is a frame.
    setOwnHomePolicy();
    loadProgram().then(
      (program) => { if (here) setDoc(frameDocument(program, newNonce())); },
      () => { if (here) stopRef.current('load'); },
    );
    return () => {
      here = false;
      clearTimeout(timer);
      portRef.current?.close();
      portRef.current = null;
    };
  }, [opening]);

  useEffect(() => {
    const look = () => {
      if (!waitsRef.current || !onScreen(boxRef.current)) return;
      waitsRef.current = false;
      setOpening((n) => n + 1);
    };
    document.addEventListener('visibilitychange', look);
    const sizes = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(look);
    sizes?.observe(boxRef.current);
    return () => {
      document.removeEventListener('visibilitychange', look);
      sizes?.disconnect();
    };
  }, []);

  // Colors and the height a person sees, whenever they change.
  useEffect(() => {
    const send = () => {
      if (portRef.current?.ready) {
        portRef.current.postMessage({ t: 'look', ...currentLook(theme) });
      }
    };
    // After the page around the frame has taken the new theme.
    const timer = setTimeout(send, 0);
    window.addEventListener('resize', send);
    return () => { clearTimeout(timer); window.removeEventListener('resize', send); };
  }, [theme]);

  const heard = async (port, d) => {
    if (!d || typeof d !== 'object' || overRef.current) return;
    if (d.t === 'ready') {
      port.ready = true;
      port.postMessage({
        t: 'start',
        css: latest.current.page.css,
        js: latest.current.page.js,
        now: Date.now(),
        ...currentLook(latest.current.theme),
      });
      const fonts = await loadFonts();
      if (!overRef.current) port.postMessage({ t: 'fonts', fonts });
    } else if (d.t === 'height') {
      const h = Number(d.height);
      if (h >= 0) setHeight(Math.min(MAX_HEIGHT, h));
    } else if (d.t === 'seen') {
      latest.current.onSeen();
    } else if (d.t === 'slip') {
      latest.current.onSlip(Number(d.line) || 0);
    } else if (d.t === 'stopped') {
      stopRef.current(String(d.kind), Number(d.line) || 0);
    } else if (d.t === 'ask') {
      const said = await latest.current.answer(d.name, d.args, d.typed);
      if (!overRef.current) port.postMessage({ t: 'answer', id: d.id, ...said });
    }
  };
  const heardRef = useRef(heard);
  heardRef.current = heard;

  const loaded = () => {
    // The document given to it loads once. A second load is another
    // document: something in the frame tried to go elsewhere. It could
    // not (sandbox, and Loore's own frame-src), and the frame is gone.
    loadsRef.current += 1;
    if (loadsRef.current > 1) { stop('left'); return; }
    const channel = new MessageChannel();
    portRef.current = channel.port1;
    channel.port1.onmessage = (e) => heardRef.current(channel.port1, e.data);
    frameRef.current.contentWindow.postMessage('port', '*', [channel.port2]);
  };

  return (
    <div ref={boxRef}>
      {doc && (
        <iframe
          ref={frameRef}
          title={title}
          className="own-home-frame"
          sandbox={SANDBOX}
          srcDoc={doc}
          referrerPolicy="no-referrer"
          scrolling="no"
          onLoad={loaded}
          style={{ height: `${height}px` }}
        />
      )}
    </div>
  );
}
