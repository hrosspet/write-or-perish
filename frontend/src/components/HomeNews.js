import React from 'react';
import { useUser } from '../contexts/UserContext';
import { useHomeLine } from '../utils/homeLine';
import HomeThreadLine from './HomeThreadLine';
import HomeRequestLine from './introductions/HomeRequestLine';
import YearLine from './YearLine';

const HERE = { margin: 0, textAlign: 'left' };

// Home's one line in one place, for a Home that is the person's own page:
// above it, outside of the frame, so that no page can hide or change it.
// Loore's own Home puts the lines at their usual places (pages/HomePage).
export default function HomeNews() {
  const { user } = useUser();
  const { onThread, requestTurn, onRequest, ownTurn } = useHomeLine(user);
  return (
    <div className="own-home-news">
      <HomeThreadLine onLine={onThread} style={HERE} />
      {requestTurn && <HomeRequestLine onLine={onRequest} style={HERE} />}
      {ownTurn && <YearLine />}
    </div>
  );
}
