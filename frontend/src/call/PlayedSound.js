import React, {
  useEffect, useMemo, useRef, useState,
} from 'react';
import CallLine from './CallLine';
import { createPlayedWave, lookAt } from './playedWave';
import './call.css';

// INTRODUCED HEURISTICS.
const ASKS_MS = 50; // so often the player is asked
const LONGEST_S = 15 * 60; // of one file: a look holds all of its sound at once
// So long the line may rest while a piece sounds that isn't looked at yet: a
// reply's first one, and a later one.
export const RESTS_FIRST_MS = 700;
export const RESTS_LATER_MS = 3000;
const STANDS_MS = 200; // a time that doesn't change for so long: nothing sounds
// After the last word: until its sound has left the line.
export const RESTS_MS = 3000;

// The line of what *audio* plays (call/playedWave.js), or null when the page
// shows its pulse and bars: Loore speaks and the line would stand still, or the
// last word is over.
function usePlayedWave(audio, isOn) {
  const files = useRef(new Map()); // url: its points; false: not to be had
  const [, setSeen] = useState(0);
  const [late, setLate] = useState(null); // the piece that has sounded too long without
  const [isOver, setIsOver] = useState(false);
  const player = useRef(audio);
  player.current = audio;

  // The sound comes first: a look never takes the connection, or a file, from
  // the player. Only the piece that plays is looked at, once the player has all
  // of it, and nothing ahead: Chrome keeps a player waiting for a file that the
  // page is loading at that moment until the page has all of it. A look that
  // still goes on when the player needs the connection again, for this piece or
  // the next, is broken off. Only the points are kept: a long reply has many
  // pieces.
  useEffect(() => {
    if (!isOn) return undefined;
    let look = null; // {url, breaksOff}: the one that goes on
    const breakOff = () => {
      if (look) look.breaksOff.abort();
      look = null;
    };
    const begin = async (url, seconds) => {
      const mine = { url, breaksOff: new AbortController() };
      look = mine;
      const points = seconds > LONGEST_S ? false
        : await lookAt(url, mine.breaksOff.signal).catch(() => false);
      if (look !== mine) return;
      look = null;
      files.current.set(url, points);
      setSeen((n) => n + 1);
    };
    // How long the piece has sounded without its points.
    let unseen = {
      url: null, ms: 0, time: 0, still: 0,
    };
    const wait = ({
      urls, url, time, isSounding,
    }) => {
      if (url !== unseen.url) {
        unseen = {
          url, ms: 0, time, still: STANDS_MS,
        };
        setLate(null);
      }
      unseen.still = time === unseen.time ? unseen.still + ASKS_MS : 0;
      unseen.time = time;
      if (!isSounding || unseen.still >= STANDS_MS || files.current.has(url)) return;
      unseen.ms += ASKS_MS;
      // Whether nothing of this reply was looked at yet.
      const isFirst = !urls.some((one) => files.current.get(one));
      if (unseen.ms >= (isFirst ? RESTS_FIRST_MS : RESTS_LATER_MS)) setLate(url);
    };
    const ask = () => {
      const now = player.current.whatPlays();
      if (look && (look.url !== now.url || !now.isLoaded)) breakOff();
      if (now.url && now.isLoaded && !look && !files.current.has(now.url)) {
        begin(now.url, (player.current.chunkDurations || [])[now.index] || 0);
      }
      wait(now);
    };
    const timer = setInterval(ask, ASKS_MS);
    ask();
    return () => {
      clearInterval(timer);
      breakOff();
    };
  }, [isOn]);

  const {
    isPlaying, waitingForChunks, cumulativeTime, totalDuration,
  } = audio;
  const { url = null, hasEnded } = isOn ? audio.whatPlays() : {};
  const points = files.current.get(url);
  const isUnseen = isPlaying && !points && late !== null && late === url;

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
  if (!isOn || points === false || isUnseen || (isAtEnd && isOver)) return null;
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
