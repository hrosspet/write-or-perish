import React, { useEffect, useState } from 'react';
import { Link, Navigate } from 'react-router-dom';
import { useUser } from '../contexts/UserContext';
import {
  LEVELS_INCLUDE_TEXT, LEVEL_CHANGES_TEXT, LEVEL_NAMES, LEVEL_NOTES, LOWER_PRICE_AFTER,
  LOWER_PRICE_BEFORE, formatPrice,
} from '../utils/subscription';
import {
  BEFORE_THEY_END_TEXT, EVERY_LEVEL_HEADING, EVERY_LEVEL_ITEMS, FREE_DAYS_HEADING, LOAD_FAILED, MONTHLY_LIMIT_TEXT,
  PAGE_TITLE, PAYING_HEADING, PRICE_AFTER, fetchPricing, payingText,
  freeDaysParagraphs, ownFreeDays, ownFreeDaysText, readPricing,
} from '../utils/pricing';

// /pricing: the prices as a public page (Peter, 2026-12-11: "only the
// public pricing page is needed and the link on the dialog"), for anyone,
// signed in or not, outside the app's frame as /terms is (App renders it
// before any gate, so the free period's dialog and the subscribe page
// never take its place). The amounts are the server's settings
// (GET /api/pricing), never written here. While payments are off the
// server has no such route, and the page goes where an unknown address
// goes ("/"). The free period's dialog links here (web only); no other
// page does.

const pageStyle = {
  minHeight: '100vh', background: 'var(--bg-deep)', color: 'var(--text-primary)',
  padding: '2rem 1.25rem 4rem', fontFamily: 'var(--sans)', fontWeight: 300,
};

const columnStyle = { maxWidth: 620, margin: '0 auto' };

const brandStyle = {
  fontFamily: 'var(--serif)', fontSize: '1.4rem', fontWeight: 300,
  color: 'var(--accent)', textDecoration: 'none',
};

const titleStyle = {
  fontFamily: 'var(--serif)', fontWeight: 300,
  fontSize: 'clamp(1.9rem, 6vw, 2.4rem)', lineHeight: 1.2,
  margin: '1.5rem 0 2rem',
};

const levelsStyle = { borderBottom: '1px solid var(--border)' };

const levelStyle = {
  borderTop: '1px solid var(--border)', padding: '1.5rem 0 1.4rem',
};

const levelNameStyle = {
  fontFamily: 'var(--serif)', fontWeight: 400, fontSize: '1.6rem',
  lineHeight: 1.2, margin: '0 0 0.35rem', color: 'var(--text-primary)',
};

const priceStyle = {
  fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.95rem',
  lineHeight: 1.6, color: 'var(--text-secondary)', margin: '0 0 0.6rem',
};

const amountStyle = {
  fontWeight: 400, fontSize: '1.15rem', color: 'var(--accent)',
};

const noteStyle = {
  fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.95rem',
  lineHeight: 1.7, color: 'var(--text-secondary)', margin: 0,
};

const lowerStyle = {
  fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.92rem',
  lineHeight: 1.7, color: 'var(--text-secondary)', margin: '1.25rem 0 0',
};

const sectionHeadingStyle = {
  fontFamily: 'var(--serif)', fontWeight: 300, fontSize: '1.5rem',
  lineHeight: 1.3, margin: '2.75rem 0 0.8rem', color: 'var(--text-primary)',
};

const textStyle = {
  fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.98rem',
  lineHeight: 1.75, color: 'var(--text-secondary)', margin: '0 0 0.9rem',
};

const includesHeadingStyle = {
  fontFamily: 'var(--serif)', fontWeight: 400, fontSize: '1.2rem',
  lineHeight: 1.3, margin: '0 0 0.6rem', color: 'var(--text-primary)',
};

const includesListStyle = {
  fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.98rem',
  lineHeight: 1.75, color: 'var(--text-secondary)', margin: '0 0 2rem',
  paddingLeft: '1.2rem',
};

const linkStyle = {
  color: 'var(--accent)', textDecoration: 'underline',
  textUnderlineOffset: '3px', textDecorationThickness: '1px',
};

function Prices({ pricing, ownDays }) {
  return (
    <>
      <section aria-labelledby="pricing-includes">
        <h2 id="pricing-includes" style={includesHeadingStyle}>{EVERY_LEVEL_HEADING}</h2>
        <ul style={includesListStyle} data-testid="pricing-includes">
          {EVERY_LEVEL_ITEMS.map((item) => (
            <li key={item} style={{ margin: '0 0 0.35rem' }}>{item}</li>
          ))}
        </ul>
      </section>
      <div style={levelsStyle}>
        {pricing.levels.map((l) => (
          <section key={l.level} style={levelStyle} aria-labelledby={`pricing-${l.level}`}>
            <h2 id={`pricing-${l.level}`} style={levelNameStyle}>
              {LEVEL_NAMES[l.level] || l.level}
            </h2>
            <p style={priceStyle}>
              <span style={amountStyle}>{formatPrice(l.amount_cents, pricing.currency)}</span>
              {PRICE_AFTER}
            </p>
            {LEVEL_NOTES[l.level] && <p style={noteStyle}>{LEVEL_NOTES[l.level]}</p>}
          </section>
        ))}
      </div>
      {/* Under the levels: what every level includes, then that each has
          a monthly limit (no amounts). */}
      <p style={lowerStyle} data-testid="pricing-levels-include">{LEVELS_INCLUDE_TEXT}</p>
      <p style={lowerStyle} data-testid="pricing-monthly-limit">{MONTHLY_LIMIT_TEXT}</p>
      {pricing.contact && (
        <p style={lowerStyle}>
          {LOWER_PRICE_BEFORE}
          <a href={`mailto:${pricing.contact}`} style={linkStyle}>{pricing.contact}</a>
          {LOWER_PRICE_AFTER}
        </p>
      )}
      {(ownDays || pricing.freeDays) ? (
        <section aria-labelledby="pricing-free-days">
          <h2 id="pricing-free-days" style={sectionHeadingStyle}>{FREE_DAYS_HEADING}</h2>
          {ownDays ? (
            <p style={textStyle}>{`${ownFreeDaysText(ownDays)} ${BEFORE_THEY_END_TEXT}`}</p>
          ) : (
            freeDaysParagraphs(pricing).map((sentences) => (
              <p key={sentences[0]} style={textStyle}>{sentences.join(' ')}</p>
            ))
          )}
        </section>
      ) : null}
      <section aria-labelledby="pricing-paying">
        <h2 id="pricing-paying" style={sectionHeadingStyle}>{PAYING_HEADING}</h2>
        <p style={textStyle}>{payingText(pricing)}</p>
        <p style={textStyle}>{LEVEL_CHANGES_TEXT}</p>
      </section>
    </>
  );
}

export default function PricingPage() {
  const { user, loading: userLoading } = useUser();
  // 'loading', 'ready', 'failed' (said in one sentence), or 'absent'
  // (payments off: the server has no such route).
  const [answer, setAnswer] = useState({ state: 'loading', pricing: null });

  useEffect(() => {
    let cancelled = false;
    fetchPricing()
      .then((res) => {
        if (cancelled) return;
        const pricing = readPricing(res && res.data);
        setAnswer(pricing ? { state: 'ready', pricing } : { state: 'failed', pricing: null });
      })
      .catch((e) => {
        if (cancelled) return;
        const status = e && e.response && e.response.status;
        setAnswer({ state: status === 404 ? 'absent' : 'failed', pricing: null });
      });
    return () => { cancelled = true; };
  }, []);

  const shown = answer.state === 'ready' || answer.state === 'failed';
  useEffect(() => {
    if (!shown) return undefined;
    const before = document.title;
    document.title = `${PAGE_TITLE} — Loore`;
    return () => { document.title = before; };
  }, [shown]);

  if (answer.state === 'absent') return <Navigate to="/" replace />;
  // Nothing until the answer (and who is reading) is known: with payments
  // off the page never shows.
  if (!shown || userLoading) return null;

  return (
    <div className="loore-pricing" style={pageStyle}>
      <div style={columnStyle}>
        <Link to={user ? '/' : '/landing'} style={brandStyle}>Loore</Link>
        <h1 style={titleStyle}>{PAGE_TITLE}</h1>
        {answer.state === 'failed' ? (
          <p role="alert" style={textStyle}>{LOAD_FAILED}</p>
        ) : (
          <Prices pricing={answer.pricing} ownDays={ownFreeDays(user)} />
        )}
      </div>
    </div>
  );
}
