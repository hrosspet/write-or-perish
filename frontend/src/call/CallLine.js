import React, { useEffect, useRef } from 'react';
import { POINT_MS } from './wave';

// INTRODUCED HEURISTICS, chosen by looking.
const SPEED = 0.18; // pixels a millisecond: a phone shows 2 s, a desk 7 s
const DELAY_MS = 80; // the newest points are drawn when they are all there
const STILL_HEIGHT = 14; // the line's most with reduced motion, in pixels
const LEFT_EDGE = 0.2; // the share of the width where old sound sinks back
const RIGHT_EDGE = 0.04;

// A loud voice nearly fills the height, a quiet one is still seen.
const height = (value) => Math.sign(value) * (1 - Math.exp(-2.6 * Math.abs(value)));

const smooth = (x) => {
  const t = Math.max(0, Math.min(1, x));
  return t * t * (3 - 2 * t);
};

const reduced = () => !!(window.matchMedia
  && window.matchMedia('(prefers-reduced-motion: reduce)').matches);

/**
 * One line across the page: the sound of whoever speaks (*wave*, see
 * wave.js), the person's in the accent colour, Loore's in the text's, flat
 * in silence. It moves to the left as time passes; with reduced motion it
 * stands still and only its height follows the voice. The page says in
 * words what it shows, so it is hidden from screen readers.
 */
export default function CallLine({ wave }) {
  const canvasRef = useRef(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    const pen = canvas && canvas.getContext ? canvas.getContext('2d') : null;
    if (!pen) return undefined;
    let frame = 0;
    let colours = null;
    let coloursAt = 0;
    let level = 0;
    let levelWho = null;

    const paint = (time) => {
      frame = wave ? requestAnimationFrame(paint) : 0;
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
          you: colour('--accent'), loore: colour('--text-primary'), none: colour('--border-hover'),
        };
        coloursAt = time;
      }
      pen.setTransform(ratio, 0, 0, ratio, 0, 0);
      pen.clearRect(0, 0, width, tall);
      pen.lineJoin = 'round';
      pen.lineCap = 'round';
      const middle = tall / 2;
      const now = wave ? wave.look() : 0;

      if (reduced()) {
        let loudest = 0;
        let who = null;
        for (let i = 0; wave && i < 10; i += 1) {
          const point = wave.at(now - i);
          if (point.who && Math.abs(point.value) >= loudest) {
            loudest = Math.abs(point.value);
            who = point.who;
          }
        }
        level += (Math.abs(height(loudest)) - level) * 0.15;
        if (who) levelWho = who;
        if (level < 0.02) levelWho = null;
        const thick = Math.max(1.5, level * STILL_HEIGHT);
        pen.fillStyle = colours[levelWho || 'none'];
        pen.fillRect(0, middle - thick / 2, width, thick);
        return;
      }

      // Between two points the line moves on evenly.
      const exact = wave ? (wave.clock() - DELAY_MS) / POINT_MS : 0;
      const step = SPEED * POINT_MS;
      const newest = Math.floor(exact);
      const count = Math.ceil(width / step) + 2;
      const place = (i) => {
        const x = width - (exact - (newest - i)) * step;
        const point = wave ? wave.at(newest - i) : { who: null, value: 0 };
        const edge = smooth(x / (width * LEFT_EDGE)) * smooth((width - x) / (width * RIGHT_EDGE));
        return { x, y: middle - height(point.value) * edge * middle * 0.94, who: point.who };
      };
      let last = place(count);
      let run = last.who;
      const begin = () => {
        pen.beginPath();
        pen.strokeStyle = colours[run || 'none'];
        pen.lineWidth = 1.5;
        pen.moveTo(last.x, last.y);
      };
      begin();
      for (let i = count - 1; i >= -1; i -= 1) {
        const point = i >= 0 ? place(i) : { x: width, y: middle, who: run };
        if (point.who !== run) {
          pen.stroke();
          run = point.who;
          begin();
        }
        pen.lineTo(point.x, point.y);
        last = point;
      }
      pen.stroke();
    };

    paint(0);
    // Without a call nothing moves: painted again when the page changes.
    const again = () => { if (!wave) { colours = null; paint(0); } };
    window.addEventListener('resize', again);
    const themes = new MutationObserver(again);
    themes.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener('resize', again);
      themes.disconnect();
    };
  }, [wave]);

  return <canvas ref={canvasRef} className="call-line" aria-hidden="true" />;
}
