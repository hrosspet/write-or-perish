import React, {
  useEffect, useMemo, useRef, useState,
} from 'react';
import CallLine from './CallLine';
import { createPlayedWave, lookAt } from './playedWave';
import './call.css';

// INTRODUCED HEURISTICS.
const ASKS_MS = 50; // so often the player is asked for its files
const AHEAD_S = 10; // so much the player has to have before a file is looked at
const SURELY_AHEAD_S = 1; // for a browser that doesn't say what it has
const LONGEST_S = 15 * 60; // of one file: a look holds all of its sound at once
// So long the line may rest while the first file plays and isn't looked at yet.
const LOOKS_WITHIN_MS = 700;
// After the last word: until its sound has left the line.
export const RESTS_MS = 3000;

// The line of what *audio* plays (call/playedWave.js), or null when the page
// shows its pulse and bars: Loore speaks, and the line would stand still, or the
// last word is over.
function usePlayedWave(audio, isOn) {
  const files = useRef(new Map()); // url: its points; null: not yet; false: not to be had
  const [, setSeen] = useState(0);
  const [isLate, setIsLate] = useState(false);
  const [isOver, setIsOver] = useState(false);
  const player = useRef(audio);
  player.current = audio;

  // The piece that plays, then the one after it, never two at once. Only their
  // points are kept: a long reply has many pieces. The sound comes first: nothing
  // is looked at while the player needs the line. The piece that plays first is
  // loaded twice for this, because Chrome doesn't give a page what its player has
  // loaded; the others once, and the player has them from the cache (measured on
  // 30 December 2026).
  useEffect(() => {
    if (!isOn) return undefined;
    let isBusy = false;
    const next = async () => {
      if (isBusy) return;
      const {
        urls, index, time, ahead, isLoaded,
      } = player.current.whatPlays();
      if (!(isLoaded || ahead >= AHEAD_S || (ahead === null && time > SURELY_AHEAD_S))) return;
      const url = urls.slice(index, index + 2).find((one) => !files.current.has(one));
      if (!url) return;
      isBusy = true;
      files.current.set(url, null);
      const seconds = (player.current.chunkDurations || [])[urls.indexOf(url)] || 0;
      const points = seconds > LONGEST_S ? false : await lookAt(url).catch(() => false);
      files.current.set(url, points);
      isBusy = false;
      setSeen((n) => n + 1);
    };
    const timer = setInterval(next, ASKS_MS);
    next();
    return () => clearInterval(timer);
  }, [isOn]);

  const {
    isPlaying, waitingForChunks, cumulativeTime, totalDuration,
  } = audio;
  const { urls = [], url = null, hasEnded } = isOn ? audio.whatPlays() : {};
  const points = files.current.get(url);
  // Nothing of this reply was looked at yet.
  const isFirstLook = isPlaying && points !== false && !urls.some((one) => files.current.get(one));
  useEffect(() => {
    setIsLate(false);
    if (!isFirstLook) return undefined;
    const timer = setTimeout(() => setIsLate(true), LOOKS_WITHIN_MS);
    return () => clearTimeout(timer);
  }, [isFirstLook]);

  // Also when the player was moved there.
  const isAtEnd = !isPlaying && !waitingForChunks
    && (!!hasEnded || (totalDuration > 0 && cumulativeTime >= totalDuration - 0.1));
  useEffect(() => {
    setIsOver(false);
    if (!isAtEnd) return undefined;
    const timer = setTimeout(() => setIsOver(true), RESTS_MS);
    return () => clearTimeout(timer);
  }, [isAtEnd]);

  const wave = useMemo(() => createPlayedWave({
    whatPlays: () => player.current.whatPlays(),
    pointsFor: (one) => files.current.get(one),
  }), []);
  if (!isOn || points === false || (isFirstLook && isLate) || (isAtEnd && isOver)) return null;
  return wave;
}

/**
 * What the Voice page shows of the sound of a reply that it plays: the live
 * conversation's own line, drawn by that sound, in the same place
 * (docs/LIVE-CALL.md, "Page"). It rests while nothing sounds.
 *   audio     the player (contexts/AudioContext.js)
 *   isLive    the account has the live conversation. Else, and wherever the line
 *             can't be true: *children*, the page's pulse and bars
 */
export default function PlayedSound({ audio, isLive, children }) {
  const wave = usePlayedWave(audio, isLive && !!audio.whatPlays);
  if (!wave) return children;
  return (
    <div className="call-played">
      <CallLine wave={wave} state="speaking" />
    </div>
  );
}
