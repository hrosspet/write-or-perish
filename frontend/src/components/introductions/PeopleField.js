import React, {
  forwardRef, useEffect, useImperativeHandle, useMemo, useRef,
} from 'react';
import { useTheme } from '../../contexts/ThemeContext';
import { prefersReducedMotion } from '../../utils/cohort';
import { makeField, pickLights, towards } from '../../utils/peopleField';

// The field: one light for every person of the pool, on a dark plain seen
// from above. It is the search's progress, and every number in it is the
// server's: `people` lights, `read` of them read, `chosen` of them written
// about, `written` of those done, `found` found.
//
// phase:
//   'still'     before a search: all faint, almost still
//   'reading'   one after another brightens and settles back, nearly dark
//   'writing'   only the chosen stay, amber; the written ones burn
//               steadily, the others wait
//   'choosing'  the chosen hold still
//   'leaving'   all but the found go out
//   'gone'      nothing (the found ones have left for their headings)
//   'nobody'    all faint and even
//
// A number that grows is followed one light at a time, spread over the
// time to the next answer, and never passed. A page opened in the middle
// of a search shows the state it finds, without playing it again.
//
// The canvas says nothing to a screen reader; the page says it in words.

// INTRODUCED NUMBERS (heuristics, 2026-12-22): how long a growing number is
// spread over (the poll's 2 s and a little), and how bright what is.
const SPREAD_MS = 2300;
const FAINT = 0.5;
const READ = 0.13;
const EVEN = 0.3;
const REST = 0.07;
const FLASH_RISE_MS = 220;
const FLASH_FALL_MS = 1500;
const STILL_FRAME_MS = 110;

const PALETTE = {
  dark: {
    cold: [176, 170, 160], warm: [214, 178, 132], read: [255, 232, 196], amber: [246, 178, 98],
    glow: [246, 178, 98], halo: 0.5,
  },
  light: {
    cold: [122, 110, 94], warm: [150, 108, 66], read: [62, 38, 16], amber: [166, 92, 26],
    glow: [226, 134, 36], halo: 0.5,
  },
};

// Small pictures: a large one drawn at two pixels turns into a square.
const DOT = 10;
const HALO = 64;

function sprite(size, paint) {
  const c = document.createElement('canvas');
  c.width = size;
  c.height = size;
  const ctx = c.getContext('2d');
  if (ctx) paint(ctx, size / 2);
  return c;
}

function dot(rgb) {
  return sprite(DOT, (ctx, r) => {
    const g = ctx.createRadialGradient(r, r, 0, r, r, r);
    g.addColorStop(0, `rgb(${rgb.join(',')})`);
    g.addColorStop(0.5, `rgb(${rgb.join(',')})`);
    g.addColorStop(1, `rgba(${rgb.join(',')},0)`);
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, DOT, DOT);
  });
}

function halo(rgb) {
  return sprite(HALO, (ctx, r) => {
    const g = ctx.createRadialGradient(r, r, 0, r, r, r);
    g.addColorStop(0, `rgba(${rgb.join(',')},0.7)`);
    g.addColorStop(0.18, `rgba(${rgb.join(',')},0.32)`);
    g.addColorStop(0.45, `rgba(${rgb.join(',')},0.09)`);
    g.addColorStop(1, `rgba(${rgb.join(',')},0)`);
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, HALO, HALO);
  });
}

function mix(a, b, t) {
  return a.map((v, i) => Math.round(v + (b[i] - v) * t));
}

function sprites(theme) {
  const p = PALETTE[theme === 'light' ? 'light' : 'dark'];
  return {
    warmths: [0, 0.33, 0.66, 1].map((t) => dot(mix(p.cold, p.warm, t))),
    read: dot(p.read),
    amber: dot(p.amber),
    readHalo: halo(p.read),
    amberHalo: halo(p.glow),
    halo: p.halo,
  };
}

const ease = (dt, tau) => 1 - Math.exp(-dt / tau);

const PeopleField = forwardRef(function PeopleField({
  people, phase = 'still', read = 0, chosen = 0, written = 0, found = 0, seed = 1, className,
}, ref) {
  const { theme } = useTheme();
  const canvasRef = useRef(null);
  const field = useMemo(() => makeField(people), [people]);
  const picks = useMemo(() => {
    const among = field.order.slice(0, Math.max(read, 0) || field.order.length);
    return pickLights(field.lights, among, chosen, seed);
    // `read` only bounds the draw: by the time anybody is chosen it is final.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [field, chosen, seed]);
  const foundPicks = useMemo(
    () => pickLights(field.lights, picks.length ? picks : field.order, found, seed + 1)
      .sort((a, b) => field.lights[a].x - field.lights[b].x),
    [field, picks, found, seed]);

  // What is drawn now; the props are where it is going.
  const live = useRef(null);
  if (!live.current || live.current.field !== field) {
    const n = field.lights.length;
    live.current = {
      field, fresh: true,
      bright: new Float32Array(n), amber: new Float32Array(n), glow: new Float32Array(n),
      readAt: new Float64Array(n).fill(-1),
      read: 0, readRate: 0, written: 0, writtenRate: 0, seed,
    };
  }
  const goal = useRef({});
  goal.current = { phase, read, written, picks, foundPicks, seed };
  const wake = useRef(() => {});

  useImperativeHandle(ref, () => ({
    // Where the found lights stand in the window, in the headings' order.
    foundPoints() {
      const canvas = canvasRef.current;
      if (!canvas) return [];
      const box = canvas.getBoundingClientRect();
      return foundPicks.map((i) => ({
        x: box.left + field.lights[i].x * box.width,
        y: box.top + field.lights[i].y * box.height,
      }));
    },
  }), [field, foundPicks]);

  // A growing number is spread over the time until the next one.
  useEffect(() => {
    const s = live.current;
    if (s.fresh) {
      s.read = read;
      s.written = written;
    } else {
      s.readRate = Math.max(0, read - s.read) / SPREAD_MS;
      s.writtenRate = Math.max(0, written - s.written) / SPREAD_MS;
    }
  }, [read, written, field]);

  useEffect(() => { wake.current(); }, [phase, read, written, chosen, found]);

  useEffect(() => {
    const canvas = canvasRef.current;
    const ctx = canvas && canvas.getContext && canvas.getContext('2d');
    if (!ctx) return undefined;
    const art = sprites(theme);
    const calm = prefersReducedMotion();
    const s = live.current;
    const { lights, order } = field;
    let width = 0;
    let height = 0;
    let scale = 1;
    let wide = 26;
    let frame = 0;
    let last = 0;
    let drawn = 0;
    let quietAt = 0;
    let seen = true;
    const quietCanvas = document.createElement('canvas');
    const quiet = quietCanvas.getContext('2d');

    const fit = () => {
      const box = canvas.getBoundingClientRect();
      const ratio = Math.min(2, window.devicePixelRatio || 1);
      width = box.width;
      height = box.height;
      [canvas, quietCanvas].forEach((c) => {
        c.width = Math.max(1, Math.round(width * ratio));
        c.height = Math.max(1, Math.round(height * ratio));
        c.getContext('2d').setTransform(ratio, 0, 0, ratio, 0, 0);
      });
      quietAt = 0;
      // Many people: smaller lights, so the plain stays a plain.
      scale = Math.max(0.55, Math.min(1.35, Math.sqrt((width * height) / (lights.length || 1)) / 34));
      // The amber light's glow, smaller on a phone.
      wide = Math.max(15, Math.min(26, width / 26));
    };

    // Brightness each light goes to, and whether anything still changes.
    const step = (now, dt) => {
      const g = goal.current;
      if (s.seed !== g.seed) {
        // Another search: nobody is read yet.
        s.seed = g.seed;
        s.readAt.fill(-1);
        s.read = s.fresh ? s.read : 0;
      }
      const before = Math.floor(s.read);
      s.read = calm ? g.read : towards(s.read, g.read, s.readRate, dt);
      s.written = calm ? g.written : towards(s.written, g.written, s.writtenRate, dt);
      if (g.phase === 'reading') {
        for (let k = before; k < Math.floor(s.read); k += 1) {
          s.readAt[order[k]] = s.fresh || calm ? -2 : now;
        }
        if (s.fresh) for (let k = 0; k < before; k += 1) s.readAt[order[k]] = -2;
      }
      const picked = new Map(g.picks.map((i, k) => [i, k]));
      const foundOnes = new Set(g.foundPicks);
      const beyond = ['writing', 'choosing'].includes(g.phase);
      // The found lights that leave are drawn by FoundLights from now on.
      const t = s.fresh || g.phase === 'gone' ? 1 : ease(dt, 520);
      let moving = s.read < g.read || s.written < g.written;
      for (let i = 0; i < lights.length; i += 1) {
        let bright = FAINT;
        let amber = 0;
        let glow = 0;
        if (g.phase === 'reading' && s.readAt[i] !== -1) bright = READ;
        if (g.phase === 'nobody') bright = EVEN;
        if (g.phase === 'gone') bright = 0;
        if (beyond || g.phase === 'leaving') {
          bright = g.phase === 'leaving' ? 0 : REST;
          if (g.phase === 'leaving' ? foundOnes.has(i) : picked.has(i)) {
            amber = 1;
            if (g.phase !== 'writing' || picked.get(i) < Math.floor(s.written + 0.001)) {
              bright = 1;
              glow = g.phase === 'choosing' ? 0.8 : 1;
            } else {
              const breath = calm ? 0 : Math.sin(now / 900 + lights[i].beat * 6.28);
              bright = 0.5 + 0.1 * breath;
              glow = 0.12;
            }
          }
        }
        if (Math.abs(bright - s.bright[i]) > 0.01 || Math.abs(glow - s.glow[i]) > 0.01) moving = true;
        s.bright[i] += (bright - s.bright[i]) * t;
        s.amber[i] += (amber - s.amber[i]) * t;
        s.glow[i] += (glow - s.glow[i]) * t;
      }
      s.fresh = false;
      return moving || (g.phase === 'writing' && !calm);
    };

    const flashOf = (i, now) => {
      const since = now - s.readAt[i];
      if (s.readAt[i] < 0 || since < 0 || since > FLASH_FALL_MS * 4) return 0;
      return since < FLASH_RISE_MS ? since / FLASH_RISE_MS
        : Math.exp(-(since - FLASH_RISE_MS) / FLASH_FALL_MS);
    };

    const put = (to, picture, x, y, r, alpha) => {
      to.globalAlpha = Math.min(1, alpha);
      to.drawImage(picture, x - r, y - r, r * 2, r * 2);
    };

    // The lights that are only there: thousands, slow. They are drawn on a
    // canvas of their own a few times a second, and copied each frame.
    const drawResting = (now) => {
      const { phase: at } = goal.current;
      const alive = !calm && (at === 'still' || at === 'reading');
      quiet.clearRect(0, 0, width, height);
      for (let i = 0; i < lights.length; i += 1) {
        const l = lights[i];
        const breath = alive ? 1 + 0.2 * Math.sin((now / 1000) * (0.35 + l.beat * 0.4) + l.beat * 40) : 1;
        const bright = s.bright[i] * (0.72 + l.size * 0.5) * breath * (1 - s.amber[i]);
        if (bright > 0.005) {
          put(quiet, art.warmths[Math.min(3, Math.floor(l.warmth * 4))],
            l.x * width, l.y * height, (1.35 + l.size * 1.25) * scale, bright);
        }
      }
      quietAt = now;
    };

    // One frame; true while a light is still settling.
    const draw = (now, moving) => {
      if (!quietAt || now - quietAt >= (moving ? 45 : STILL_FRAME_MS)) drawResting(now);
      ctx.clearRect(0, 0, width, height);
      ctx.globalAlpha = 1;
      ctx.drawImage(quietCanvas, 0, 0, width, height);
      let flashing = false;
      for (let i = 0; i < lights.length; i += 1) {
        const flash = flashOf(i, now);
        const lit = s.amber[i] > 0.02;
        if (flash > 0.03 || lit) {
          const x = lights[i].x * width;
          const y = lights[i].y * height;
          const r = (1.35 + lights[i].size * 1.25) * scale;
          if (flash > 0.03) {
            flashing = true;
            put(ctx, art.readHalo, x, y, 20 * scale, flash * art.halo * Math.min(1, scale));
            put(ctx, art.read, x, y, r * (1 + 0.5 * flash), flash);
          }
          if (lit) {
            if (s.glow[i] > 0.02) put(ctx, art.amberHalo, x, y, wide, s.glow[i] * art.halo);
            put(ctx, art.amber, x, y, Math.max(r, 2.2) + 1.4 * s.glow[i], s.bright[i] * s.amber[i]);
          }
        }
      }
      ctx.globalAlpha = 1;
      return flashing;
    };

    const tick = (now) => {
      frame = 0;
      if (!seen) return;
      const dt = last ? Math.min(100, now - last) : 16;
      last = now;
      const moving = step(now, dt);
      let flashing = true;
      if (moving || now - drawn >= STILL_FRAME_MS || !drawn) {
        flashing = draw(now, moving);
        drawn = now;
      }
      const rests = calm || ['choosing', 'nobody', 'gone', 'leaving'].includes(goal.current.phase);
      if (moving || flashing || !rests) frame = window.requestAnimationFrame(tick);
      else last = 0;
    };
    const start = () => {
      if (!frame) frame = window.requestAnimationFrame(tick);
    };
    wake.current = start;

    fit();
    start();
    const resized = typeof ResizeObserver === 'function'
      ? new ResizeObserver(() => {
        // A resized canvas is empty: drawn again before it is shown.
        fit();
        draw(performance.now(), true);
        start();
      }) : null;
    if (resized) resized.observe(canvas);
    // Nothing is drawn while the field is scrolled away.
    const watched = typeof IntersectionObserver === 'function'
      ? new IntersectionObserver(([entry]) => {
        seen = entry.isIntersecting;
        last = 0;
        if (seen) start();
      }) : null;
    if (watched) watched.observe(canvas);
    return () => {
      if (frame) window.cancelAnimationFrame(frame);
      if (resized) resized.disconnect();
      if (watched) watched.disconnect();
      wake.current = () => {};
    };
  }, [field, theme]);

  return <canvas ref={canvasRef} aria-hidden="true" className={className} data-phase={phase} />;
});

export default PeopleField;
