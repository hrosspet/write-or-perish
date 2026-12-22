import React, { useLayoutEffect, useRef } from 'react';

// INTRODUCED NUMBERS (heuristics, 2026-12-22): how the found lights leave
// the field for the headings.
export const LEAVE_MS = 1500;
export const TRAVEL_MS = 2800;
const EACH_LATER_MS = 180;

/**
 * The found lights on their way from the field (`from`) to the small light
 * beside each title (`to`), both in the coordinates of the page's own box.
 * Calls *onArrived* once the last is there; at once where the browser has
 * no Web Animations.
 */
export default function FoundLights({ from, to, onArrived }) {
  const box = useRef(null);
  const arrived = useRef(onArrived);
  arrived.current = onArrived;
  useLayoutEffect(() => {
    const lights = [...box.current.children];
    if (!lights.length || typeof lights[0].animate !== 'function') {
      arrived.current();
      return undefined;
    }
    const at = (p) => `translate(${p.x}px, ${p.y}px)`;
    const moves = lights.map((el, i) => el.animate(
      [{ transform: at(from[i]) }, { transform: at(to[i]) }],
      {
        duration: TRAVEL_MS - EACH_LATER_MS * (lights.length - 1 - i),
        delay: 0, easing: 'cubic-bezier(0.5, 0, 0.15, 1)', fill: 'both',
      }));
    let live = true;
    Promise.all(moves.map((m) => m.finished))
      .then(() => { if (live) arrived.current(); }, () => {});
    return () => {
      live = false;
      moves.forEach((m) => m.cancel());
    };
  }, [from, to]);
  return (
    <div className="intro-travel" ref={box} aria-hidden="true">
      {to.map((_, i) => <span key={i} className="intro-light" />)}
    </div>
  );
}
