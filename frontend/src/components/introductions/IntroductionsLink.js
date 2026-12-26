import React from 'react';
import { Link } from 'react-router-dom';
import { useUser } from '../../contexts/UserContext';
import { ELSEWHERE as TEXT, INTRODUCTIONS_PATH } from '../../utils/introductionsPlace';

/** At the end of the Intentions page, for an account that has Introductions. */
export default function IntroductionsLink() {
  const { user } = useUser() || {};
  if (!user || !user.introductions_available) return null;
  return (
    <p style={{ margin: '0 0 1rem', fontFamily: 'var(--sans)', fontSize: '1rem', fontWeight: 300 }}>
      <Link to={INTRODUCTIONS_PATH} style={{
        color: 'var(--text-primary)', textDecoration: 'underline', textUnderlineOffset: '0.25em',
        textDecorationColor: 'var(--accent)', textDecorationThickness: '1px',
      }}>
        {TEXT.fromIntentions}
      </Link>
    </p>
  );
}
