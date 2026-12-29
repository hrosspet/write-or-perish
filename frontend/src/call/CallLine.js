import React, { useLayoutEffect, useRef } from 'react';
import { ECG_PULSE } from '../components/EcgAnimation';
import { POINT_MS } from './wave';

// INTRODUCED HEURISTICS, chosen by looking. Sizes are in pixels.
const SPEED = 0.14; // a millisecond: the line shows the last 3 s
const DELAY_MS = 80; // the newest points are drawn when they are all there
const PEN_FROM_RIGHT = 14; // where the line is written: the dot at its right end
const PEN_EASE = 30; // the sound rises to its height within this from the dot
const LEFT_EDGE = 0.3; // the share of the width where old sound sinks back
const HOLD = 14; // points a voice keeps its colour in the gaps between words
const REST_AT = 81.6 / 168; // the height of the pulse's flat ends in its box
const DOT = 4; // the radius of the Voice page's dot
const BREATH_MS = 1500; // and its pace while Loore thinks
const STILL_HEIGHT = 30; // the line's most with reduced motion
// The pulse's glow: the line, and wider and fainter ones under it. (A blur of
// the canvas would be drawn anew in each frame, and Safari has none.)
const GLOW = [16, 13, 10.5, 8, 6];
const FAINT = 0.035;
const LINE = 2.25;
const PULSE_LINE = 3; // the drawn pulse's own

// Whose turn it is, seen in the dot also when nobody speaks.
const TURN = { listening: 'you', thinking: 'loore', speaking: 'loore' };

// A loud voice nearly fills the height, a quiet one is still seen.
const height = (value) => Math.sign(value) * (1 - Math.exp(-3 * Math.abs(value)));

const smooth = (x) => {
  const t = Math.max(0, Math.min(1, x));
  return t * t * (3 - 2 * t);
};

const reduced = () => !!(window.matchMedia
  && window.matchMedia('(prefers-reduced-motion: reduce)').matches);

/**
 * The Voice page's pulse come alive: the same line in the same place, written
 * by the sound of whoever speaks (*wave*, see wave.js), the person's in the
 * accent colour, Loore's in the text's, flat in silence. It is written at the
 * dot and moves to the left; the drawn pulse goes ahead of it when the call
 * begins. The dot has the colour of whose turn it is (*state*, the call's), it
 * breathes while Loore thinks, and is hollow when it is nobody's. With
 * reduced motion nothing moves: the line gets thicker with the voice. The page
 * says all of this in words, so the line is hidden from screen readers.
 */
export default function CallLine({ wave, state }) {
  const canvasRef = useRef(null);
  const stateRef = useRef(state);
  stateRef.current = state;

  // Before the browser paints: the line takes the drawn pulse's place at once.
  useLayoutEffect(() => {
    const canvas = canvasRef.current;
    const pen = canvas && canvas.getContext && wave ? canvas.getContext('2d') : null;
    if (!pen) return undefined;
    let frame = 0;
    let colours = null;
    let coloursAt = 0;
    let level = 0;
    let levelWho = null;
    let began = null;

    const line = (who, points, strength = 1, clear = LINE) => {
      pen.strokeStyle = colours[who];
      [...GLOW, clear].forEach((wide) => {
        pen.globalAlpha = strength * (wide === clear ? 1 : FAINT * colours.glow);
        pen.lineWidth = wide;
        pen.beginPath();
        pen.moveTo(points[0].x, points[0].y);
        points.forEach((p) => pen.lineTo(p.x, p.y));
        pen.stroke();
      });
      pen.globalAlpha = 1;
    };
    const rest = (from, to, y, strength = 1) => {
      if (to <= from) return;
      pen.globalAlpha = strength;
      pen.strokeStyle = colours.none;
      pen.lineWidth = 2;
      pen.beginPath();
      pen.moveTo(from, y);
      pen.lineTo(to, y);
      pen.stroke();
      pen.globalAlpha = 1;
    };
    const dot = (x, y, time, still) => {
      const turn = TURN[stateRef.current];
      pen.fillStyle = colours[turn || 'none'];
      pen.strokeStyle = colours.quiet;
      if (!turn) {
        pen.lineWidth = 1.5;
        pen.beginPath();
        pen.arc(x, y, DOT, 0, 2 * Math.PI);
        pen.stroke();
        return;
      }
      const breath = stateRef.current === 'thinking' && !still
        ? 0.65 + 0.35 * Math.cos((2 * Math.PI * time) / BREATH_MS) : 1;
      const round = GLOW.map((wide) => [
        DOT + (wide / 2) * (0.7 + level), 1.5 * FAINT * colours.glow]);
      [...round, [DOT, 1]].forEach(([radius, alpha]) => {
        pen.globalAlpha = alpha * breath;
        pen.beginPath();
        pen.arc(x, y, radius, 0, 2 * Math.PI);
        pen.fill();
      });
      pen.globalAlpha = 1;
    };

    const paint = (time) => {
      frame = requestAnimationFrame(paint);
      const width = canvas.clientWidth;
      const tall = canvas.clientHeight;
      const ratio = window.devicePixelRatio || 1;
      if (canvas.width !== Math.round(width * ratio) || canvas.height !== Math.round(tall * ratio)) {
        canvas.width = Math.round(width * ratio);
        canvas.height = Math.round(tall * ratio);
      }
      // The theme can change during a call.
      if (!colours || time - coloursAt > 500) {
        const style = getComputedStyle(canvas);
        const colour = (name) => style.getPropertyValue(name).trim();
        colours = {
          you: colour('--accent'),
          loore: colour('--text-primary'),
          none: colour('--border-hover'),
          quiet: colour('--text-muted'),
          glow: Number(colour('--call-glow')) || 1,
        };
        coloursAt = time;
      }
      pen.setTransform(ratio, 0, 0, ratio, 0, 0);
      pen.clearRect(0, 0, width, tall);
      pen.lineJoin = 'round';
      pen.lineCap = 'round';
      const y = tall * REST_AT;
      // The sound keeps to its box, which is lower than the pulse on small screens.
      const most = canvas.parentElement.clientHeight * REST_AT * 0.95;
      const now = wave.look();

      // How loud it is now, and who.
      let loudest = 0;
      let who = null;
      for (let i = 0; i < 10; i += 1) {
        const point = wave.at(now - i);
        if (point.who && Math.abs(point.value) >= loudest) {
          loudest = Math.abs(point.value);
          who = point.who;
        }
      }
      level += (Math.abs(height(loudest)) - level) * 0.15;
      if (who) levelWho = who;
      if (level < 0.02) levelWho = null;

      const end = width - PEN_FROM_RIGHT;

      if (reduced()) {
        const middle = end / 2;
        rest(0, end, y);
        if (levelWho) {
          const thick = level * STILL_HEIGHT;
          pen.fillStyle = colours[levelWho];
          pen.beginPath();
          pen.moveTo(0, y);
          pen.quadraticCurveTo(middle, y - thick, end, y);
          pen.quadraticCurveTo(middle, y + thick, 0, y);
          pen.fill();
        }
        dot(end, y, time, true);
        return;
      }

      // The drawn pulse, on its way out: *left* to *right*, as strong as *sign*.
      if (began === null) began = time;
      const gone = (time - began) * SPEED;
      const left = (width - ECG_PULSE.width) / 2 - gone;
      const right = left + ECG_PULSE.points[ECG_PULSE.points.length - 1][0];
      const sign = 1 - smooth(gone / (width * 0.55));

      // Between two points the line moves on evenly.
      const exact = (wave.clock() - DELAY_MS) / POINT_MS;
      const step = SPEED * POINT_MS;
      const newest = Math.floor(exact);
      const count = Math.ceil(end / step) + 2;
      const place = (i) => {
        const x = end - (exact - (newest - i)) * step;
        const point = wave.at(newest - i);
        const edge = smooth(x / (width * LEFT_EDGE)) * smooth((end - x) / PEN_EASE);
        return { x, y: y - height(point.value) * edge * most, who: point.who };
      };
      // Stretches of one voice, and the rest between them.
      const runs = [];
      let run = { who: null, points: [{ x: 0, y }] };
      let silent = 0;
      for (let i = count; i >= 0; i -= 1) {
        const point = place(i);
        silent = point.who ? 0 : silent + 1;
        const speaker = point.who || (silent <= HOLD ? run.who : null);
        if (speaker !== run.who) {
          const last = run.points[run.points.length - 1];
          runs.push(run);
          run = { who: speaker, points: [last] };
        }
        run.points.push(point);
      }
      run.points.push({ x: end, y });
      runs.push(run);
      runs.forEach(({ who: speaker, points }) => {
        const [first, last] = [points[0], points[points.length - 1]];
        if (speaker) line(speaker, points);
        else {
          rest(first.x, Math.min(last.x, right), y, 1 - sign);
          rest(Math.max(first.x, right), last.x, y);
        }
      });
      if (sign > 0) {
        line('you', ECG_PULSE.points.map(([px, py]) => ({
          x: left + px, y: (py * tall) / ECG_PULSE.height,
        })), sign, PULSE_LINE);
      }
      dot(end, y, time, false);
    };

    paint(performance.now());
    return () => cancelAnimationFrame(frame);
  }, [wave]);

  return <canvas ref={canvasRef} className="call-line" aria-hidden="true" />;
}
