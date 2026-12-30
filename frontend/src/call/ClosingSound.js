import React, {
  useEffect, useMemo, useRef, useState,
} from 'react';
import EcgAnimation from '../components/EcgAnimation';
import CallLine from './CallLine';
import { createPlayedWave, lookAt } from './playedWave';
import './call.css';

// INTRODUCED HEURISTICS.
const ASKS_MS = 50; // so often the player is asked for its files
const SURELY_LOADED_S = 1; // a browser that doesn't say what it has loaded
// Until the first file was looked at, the page waits so long with its pulse.
const LOOKS_WITHIN_MS = 700;
// After the last word: until its sound has left the line.
export const RESTS_MS = 3000;

// How the player's sound is drawn while it plays Loore's closing words, or
// null: as for any other reply, because nothing plays yet, or not any more, or
// the file can't be looked at. A line that stands still while Loore speaks is
// never shown.
function usePlayedLine(audio, isOn) {
  const files = useRef(new Map()); // url: its points; null: not yet; false: not to be had
  const [, setSeen] = useState(0);
  const [isShown, setIsShown] = useState(false);
  const [isLate, setIsLate] = useState(false);
  const player = useRef(audio);
  player.current = audio;

  const {
    isPlaying, waitingForChunks, cumulativeTime, totalDuration,
  } = audio;

  // Each piece of the speech when it is there, one after the other, and never
  // while the player still loads: the sound comes first on a slow line. The
  // piece that plays first is loaded twice for this, because Chrome doesn't give
  // a page what its player has loaded; those after it once, and the player has
  // them from the cache (measured on 30 December 2026).
  useEffect(() => {
    if (!isOn) return undefined;
    let isBusy = false;
    const next = async () => {
      const { urls, isLoaded, time } = player.current.whatPlays();
      const url = urls.find((one) => !files.current.has(one));
      if (isBusy || !url || !(isLoaded || time > SURELY_LOADED_S)) return;
      isBusy = true;
      files.current.set(url, null);
      files.current.set(url, await lookAt(url).catch(() => false));
      isBusy = false;
      setSeen((n) => n + 1);
    };
    const timer = setInterval(next, ASKS_MS);
    next();
    return () => clearInterval(timer);
  }, [isOn]);

  const { url: now, hasEnded } = isOn ? audio.whatPlays() : {};
  const points = isOn ? files.current.get(now) : false;
  // Also when the player was moved there.
  const isAtEnd = !isPlaying && !waitingForChunks
    && (hasEnded || (totalDuration > 0 && cumulativeTime >= totalDuration - 0.1));

  useEffect(() => {
    if (!isOn || (isPlaying && !points)) setIsShown(false);
    else if (isPlaying) setIsShown(true);
    else if (isAtEnd) {
      const timer = setTimeout(() => setIsShown(false), RESTS_MS);
      return () => clearTimeout(timer);
    }
    return undefined;
  }, [isOn, isPlaying, points, isAtEnd]);

  const isLooking = isOn && isPlaying && points !== false && !points;
  useEffect(() => {
    setIsLate(false);
    if (!isLooking) return undefined;
    const timer = setTimeout(() => setIsLate(true), LOOKS_WITHIN_MS);
    return () => clearTimeout(timer);
  }, [isLooking]);

  const wave = useMemo(() => createPlayedWave({
    whatPlays: () => player.current.whatPlays(),
    pointsFor: (url) => files.current.get(url),
  }), []);
  // Said in the render that knows it, not in the one after it.
  if (isOn && (isPlaying ? !!points : isShown)) return { wave };
  return isLooking && !isLate ? { wave: null } : null;
}

/**
 * What the Voice page shows of a reply's sound. For Loore's closing words after
 * a live conversation (*isClosing*): the conversation's own line, drawn by the
 * sound of these words, in the same place (docs/LIVE-CALL.md, "The closing
 * turn"). Else, and wherever that can't be: *children*, the page's pulse and
 * bars.
 *   audio   the player (contexts/AudioContext.js)
 */
export default function ClosingSound({ audio, isClosing, children }) {
  const line = usePlayedLine(audio, isClosing && !!audio.whatPlays);
  if (!line) return children;
  return (
    <div className="call-closing-sound">
      {line.wave ? <CallLine wave={line.wave} state="speaking" />
        : <EcgAnimation active={false} dim showScanline={false} />}
    </div>
  );
}
