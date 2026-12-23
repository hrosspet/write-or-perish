import React, { useEffect, useState } from 'react';
import { Link, Navigate } from 'react-router-dom';
import { useUser } from '../contexts/UserContext';
import { LinkPreviews } from '../components/cohort/LinkPreviews';
import { LEVEL_CHANGES_TEXT, LEVEL_NAMES } from '../utils/subscription';
import {
  LOAD_FAILED, MODELS_ITEM, MONTHLY_LIMIT_TEXT, PAGE_TITLE, PAYING_HEADING,
  PRICES_MAY_CHANGE_TEXT, PRICE_PER_MONTH, REDUCED_ITEMS, REDUCED_LINE,
  REDUCED_NAME, formatCardPrice, TAX_NOTE, VISION_PATH, fetchPricing, freeDaysItem, itemText, levelCard,
  ownFreeDays, payingText, readPricing,
} from '../utils/pricing';

// /pricing: the prices as a public page (Peter, 2026-12-11: "only the
// public pricing page is needed and the link on the dialog"), for anyone,
// signed in or not, under the navigation bar as /terms is (App renders it
// before any gate, so the free period's dialog and the subscribe page
// never take its place). The amounts are the server's settings
// (GET /api/pricing), never written here. While payments are off the
// server has no such route, and the page goes where an unknown address
// goes ("/"). The free period's dialog links here (web only), and the
// navigation bar's About menu.
//
// The levels are cards side by side on a wide screen and one under the
// other on a narrow one (Peter, 2026-12-18: "I was expecting a side by
// side … that's how it's usually done"); the layout is in index.css
// (.loore-pricing-levels). The text under the cards keeps the reading
// column's width. The free days are Standard's first item; what else the
// page says of them opens from it in a card, as a note on the invitation
// letter does (Peter, 2026-12-18), and there is no Free days section.

// The column: as wide as the cards need side by side (the Reduced card
// counts); the text under them keeps TEXT_WIDTH. More than three cards
// would stack (index.css).
const TEXT_WIDTH = 620;
const COLUMN_WIDTHS = { 1: TEXT_WIDTH, 2: 880, 3: 1100 };

function columnWidth(count) {
  return COLUMN_WIDTHS[Math.min(Math.max(count, 1), 3)];
}

const pageStyle = {
  minHeight: '100vh', background: 'var(--bg-deep)', color: 'var(--text-primary)',
  padding: '0 0 4rem', fontFamily: 'var(--sans)', fontWeight: 300,
};

// The bar at the top, as the navigation bar on the home page: full width,
// the logo and the name at its left edge (Peter, 2026-12-18).
const barStyle = {
  position: 'sticky', top: 0, zIndex: 10, height: '56px',
  display: 'flex', alignItems: 'center',
  padding: '0 clamp(14px, 4vw, 24px)',
  backgroundColor: 'var(--bg-surface)', borderBottom: '1px solid var(--border)',
};

const bodyStyle = { padding: '1rem 1.25rem 0' };

// The logo and the name, as the navigation bar shows them (Peter,
// 2026-12-18).
const brandStyle = {
  fontFamily: 'var(--serif)', fontSize: '1.15rem', fontWeight: 300,
  color: 'var(--text-secondary)', textDecoration: 'none',
  textTransform: 'uppercase', letterSpacing: '0.3em',
  display: 'inline-flex', alignItems: 'center', gap: '10px',
  whiteSpace: 'nowrap',
};

const titleStyle = {
  fontFamily: 'var(--serif)', fontWeight: 300,
  fontSize: 'clamp(1.9rem, 6vw, 2.4rem)', lineHeight: 1.2,
  margin: '1.5rem 0 2rem',
};

const cardStyle = {
  boxSizing: 'border-box', minWidth: 0,
  background: 'var(--bg-surface)', border: '1px solid var(--border)',
  borderRadius: '12px', padding: 'clamp(1.35rem, 4vw, 1.75rem)',
};

// Supporter glows slightly, with the glow of the Home page's cards
// (Peter, 2026-12-21): always on, since this card has no hover action.
const supporterCardStyle = {
  ...cardStyle, borderColor: 'var(--accent-glow)',
  boxShadow: '0 0 40px var(--accent-glow)',
};

const levelNameStyle = {
  fontFamily: 'var(--serif)', fontWeight: 400, fontSize: '1.75rem',
  lineHeight: 1.2, margin: '0 0 0.4rem', color: 'var(--text-primary)',
};

const lineStyle = {
  fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.95rem',
  lineHeight: 1.6, color: 'var(--text-secondary)', margin: '0 0 1.4rem',
};

const priceStyle = {
  fontFamily: 'var(--sans)', fontWeight: 300, lineHeight: 1.1,
  color: 'var(--text-secondary)', margin: 0,
};

const amountStyle = {
  fontSize: '2.25rem', fontWeight: 300, color: 'var(--text-primary)',
  letterSpacing: '-0.01em',
};

const perMonthStyle = { fontSize: '0.95rem' };

const taxStyle = {
  fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.82rem',
  lineHeight: 1.5, color: 'var(--text-secondary)', margin: '0.35rem 0 1.4rem',
  paddingBottom: '1.4rem', borderBottom: '1px solid var(--border)',
};

const leadStyle = {
  fontFamily: 'var(--sans)', fontWeight: 400, fontSize: '0.95rem',
  lineHeight: 1.55, color: 'var(--text-primary)', margin: '0 0 0.8rem',
};

const listStyle = { listStyle: 'none', margin: 0, padding: 0 };

const itemStyle = {
  display: 'flex', alignItems: 'flex-start', gap: '0.65rem',
  fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.95rem',
  lineHeight: 1.55, color: 'var(--text-primary)', margin: '0 0 0.7rem',
};

// The check mark sits on the middle of an item's first line.
const checkStyle = {
  flex: '0 0 auto', color: 'var(--accent)', marginTop: 'calc((1.55em - 14px) / 2)',
};

const textColumnStyle = { maxWidth: TEXT_WIDTH };

// The Reduced card is paler than the others (Peter, 2026-12-21): no filled
// surface, a dashed border, muted text, no accent.
const reducedCardStyle = {
  ...cardStyle, background: 'transparent', border: '1px dashed var(--border)',
};

const reducedNameStyle = { ...levelNameStyle, color: 'var(--text-secondary)' };

// The amount, the tax note and the items in muted tones.
const reducedAmountStyle = { ...amountStyle, color: 'var(--text-secondary)' };
const reducedItemStyle = { ...itemStyle, color: 'var(--text-secondary)' };

const reducedLinkStyle = { ...linkStyleBase(), color: 'var(--text-secondary)' };

const footnoteStyle = {
  fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.8rem',
  lineHeight: 1.6, color: 'var(--text-secondary)', margin: '1.25rem 0 0',
  opacity: 0.85,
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

function linkStyleBase() {
  return {
    textDecoration: 'underline', textUnderlineOffset: '3px',
    textDecorationThickness: '1px',
  };
}

const linkStyle = { ...linkStyleBase(), color: 'var(--accent)' };

function Check({ muted = false }) {
  return (
    <svg width="14" height="14" viewBox="0 0 14 14"
      style={muted ? { ...checkStyle, color: 'var(--text-secondary)' } : checkStyle}
      aria-hidden="true" focusable="false">
      <path d="M2.5 7.4l3 3L11.5 3.8" fill="none" stroke="currentColor"
        strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

// The free days' item opens its note's card (FREE_DAYS_NOTE in the
// table Prices gives LinkPreviews) from a small "1" set as an upper index
// after its words, a button (Peter, 2026-12-18: underlining the whole row
// was too strong).
const FREE_DAYS_NOTE = 'freeDays';

function ItemWords({ item }) {
  if (typeof item === 'string') return item;
  if (item.text !== undefined) {
    if (!item.note) return item.text;
    return (
      <>
        {item.text}
        <sup className="loore-pricing-note-mark">
          <button
            type="button"
            className="loore-note loore-pricing-note"
            data-note={FREE_DAYS_NOTE}
            aria-label={`Note: ${item.text}`}
          >
            1
          </button>
        </sup>
      </>
    );
  }
  return (
    <>
      {item.before}
      <Link to={VISION_PATH} style={linkStyle}>{item.link}</Link>
      {item.after}
    </>
  );
}

function Item({ item }) {
  // The models' item keeps the test id of the sentence it was.
  let testId;
  if (item === MODELS_ITEM) testId = 'pricing-levels-include';
  else if (item && item.note !== undefined) testId = 'pricing-free-days';
  return (
    <li style={itemStyle} data-testid={testId}>
      <Check />
      <span><ItemWords item={item} /></span>
    </li>
  );
}

function LevelCard({ level, amountCents, currency, first }) {
  const { line, lead, items } = levelCard(level, first);
  // Standard's list is what every level includes (its first items the
  // free days and the subscribe page's sentence on the models).
  const testId = level === 'standard' ? 'pricing-includes' : `pricing-list-${level}`;
  return (
    <section className="loore-pricing-card"
      style={level === 'supporter' ? supporterCardStyle : cardStyle}
      aria-labelledby={`pricing-${level}`} data-testid={`pricing-card-${level}`}>
      <h2 id={`pricing-${level}`} className="loore-pricing-name" style={levelNameStyle}>
        {LEVEL_NAMES[level] || level}
      </h2>
      <p className="loore-pricing-line" style={lineStyle}>{line}</p>
      <p className="loore-pricing-price" style={priceStyle} data-testid={`pricing-price-${level}`}>
        <span style={amountStyle}>{formatCardPrice(amountCents, currency)}</span>
        <span style={perMonthStyle}>{PRICE_PER_MONTH}</span>
      </p>
      <p className="loore-pricing-tax" style={taxStyle}>{TAX_NOTE}</p>
      {lead && <p className="loore-pricing-lead" style={leadStyle}>{lead}</p>}
      {items.length > 0 && (
        <ul className={lead ? 'loore-pricing-list' : 'loore-pricing-list loore-pricing-list--from-lead'}
          style={listStyle} data-testid={testId}>
          {items.map((item) => (
            <Item key={itemText(item)} item={item} />
          ))}
        </ul>
      )}
    </section>
  );
}

// Reduced: the first card, built as the others and paler. No button; the
// contact address (the server's) opens a mail to ask for a code, plain
// words without it. Without an amount (an older server) no amount row.
function ReducedCard({ contact, amountCents, currency }) {
  const hasAmount = amountCents > 0;
  return (
    <section className="loore-pricing-card loore-pricing-card--reduced"
      style={reducedCardStyle} aria-labelledby="pricing-reduced"
      data-testid="pricing-reduced">
      <h2 id="pricing-reduced" className="loore-pricing-name" style={reducedNameStyle}>
        {REDUCED_NAME}
      </h2>
      <p className="loore-pricing-line" style={lineStyle}>{REDUCED_LINE}</p>
      {hasAmount && (
        <>
          <p className="loore-pricing-price" style={priceStyle}
            data-testid="pricing-price-reduced">
            <span style={reducedAmountStyle}>{formatCardPrice(amountCents, currency)}</span>
            <span style={perMonthStyle}>{PRICE_PER_MONTH}</span>
          </p>
          <p className="loore-pricing-tax" style={taxStyle}>{TAX_NOTE}</p>
        </>
      )}
      <ul className={hasAmount ? 'loore-pricing-list loore-pricing-list--from-lead'
        : 'loore-pricing-list loore-pricing-list--no-amount'}
      style={listStyle} data-testid="pricing-list-reduced">
        {REDUCED_ITEMS.map((item) => (
          <li key={typeof item === 'string' ? item : item.link} style={reducedItemStyle}>
            <Check muted />
            <span>
              {typeof item === 'string' ? item : (
                <>
                  {item.before}
                  {contact
                    ? <a href={`mailto:${contact}`} style={reducedLinkStyle}>{item.link}</a>
                    : item.link}
                  {item.after}
                </>
              )}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

function Prices({ pricing, ownDays }) {
  // The free days: Standard's first item, the rest of what is said of them
  // in its note (Peter, 2026-12-18); none without free days.
  const free = freeDaysItem(pricing, ownDays);
  const notes = free && free.note ? { [FREE_DAYS_NOTE]: { kind: 'note', text: free.note } } : {};
  return (
    <>
      <LinkPreviews scope=".loore-pricing-levels" notes={notes}>
        <div className="loore-pricing-levels" data-count={pricing.levels.length + 1}>
          <ReducedCard contact={pricing.contact} amountCents={pricing.reducedAmountCents}
            currency={pricing.currency} />
          {pricing.levels.map((l) => (
            <LevelCard key={l.level} level={l.level} amountCents={l.amount_cents}
              currency={pricing.currency} first={free} />
          ))}
        </div>
      </LinkPreviews>
      <div style={textColumnStyle}>
        <p style={footnoteStyle} data-testid="pricing-footnote">{PRICES_MAY_CHANGE_TEXT}</p>
        {/* That each level has a monthly limit (no amounts). */}
        <p style={lowerStyle} data-testid="pricing-monthly-limit">{MONTHLY_LIMIT_TEXT}</p>
        <section aria-labelledby="pricing-paying">
          <h2 id="pricing-paying" style={sectionHeadingStyle}>{PAYING_HEADING}</h2>
          <p style={textStyle}>{payingText(pricing)}</p>
          <p style={textStyle}>{LEVEL_CHANGES_TEXT}</p>
        </section>
      </div>
    </>
  );
}

// underNavBar: the app's navigation bar is over the page (App), so it needs
// no bar of its own.
export default function PricingPage({ underNavBar = false }) {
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

  const count = answer.pricing ? answer.pricing.levels.length + 1 : 1;
  return (
    <div className="loore-pricing" style={underNavBar ? { ...pageStyle, paddingTop: '60px' } : pageStyle}>
      {!underNavBar && (
      <header style={barStyle}>
        <Link to={user ? '/' : '/landing'} style={brandStyle}>
          <img src="/loore-logo-transparent.svg" alt=""
            style={{ height: '22px', width: 'auto', opacity: 0.7 }} />
          Loore
        </Link>
      </header>
      )}
      <div style={bodyStyle}>
      <div style={{ maxWidth: columnWidth(count), margin: '0 auto' }}>
        <h1 style={titleStyle}>{PAGE_TITLE}</h1>
        {answer.state === 'failed' ? (
          <p role="alert" style={textStyle}>{LOAD_FAILED}</p>
        ) : (
          <Prices pricing={answer.pricing} ownDays={ownFreeDays(user)} />
        )}
      </div>
      </div>
    </div>
  );
}
