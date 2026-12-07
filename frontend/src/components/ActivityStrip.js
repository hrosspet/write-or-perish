import React from 'react';

// The Admin Activity tab's day strip (backend utils/activity: a "write" is
// a node the person wrote, text or voice; an "ask" an AI reply they asked
// for; an active day has one or the other; UTC days). One cell per day,
// oldest first: ● wrote or asked, ◉ the same with a recorded write, ○
// neither, a grey · before activation (`pre`) or a day still to come
// (`later`). Also the invitation timeline's fourteen days after the first
// reflection (Admin -> Cohorts), so both read the same.

export function stripCellTitle(d) {
  if (d.later) return `${d.d}: not yet`;
  return `${d.d}: ${d.w} writes, ${d.a} asks${d.v ? `, ${d.v} voice` : ''}${d.pre ? ' (before activation)' : ''}`;
}

export function stripCellGlyph(d) {
  if (d.pre || d.later) return '·';
  if (d.w + d.a > 0) return d.v ? '◉' : '●';
  return '○';
}

export default function ActivityStrip({ strip, style }) {
  return (
    <span style={{ fontFamily: 'monospace', fontSize: '1.25em', letterSpacing: '2px', lineHeight: 1, ...style }}>
      {(strip || []).map((d) => {
        const active = !d.pre && !d.later && d.w + d.a > 0;
        return (
          <span
            key={d.d}
            title={stripCellTitle(d)}
            style={{
              color: d.pre || d.later ? 'var(--border)' : active ? 'var(--accent)' : 'var(--text-muted)',
            }}
          >
            {stripCellGlyph(d)}
          </span>
        );
      })}
    </span>
  );
}
