import React from 'react';
import { formatLongDate } from '../utils/date';
import { Folded } from './AlchemyPair';

/**
 * The few parts of the book with a lock, folded: which there are, why, and
 * what opened one or what opens it. A lock opens in a conversation, so
 * nothing here can be pressed. `stopped`: on a stopped walk, where there
 * are no meetings, without the line that sends them to one.
 */
export default function AlchemyLocks({ locks, url, stopped = false }) {
  if (locks.length === 0) return null;
  return (
    <Folded title="What is locked, and why">
      {!stopped && (
        <p className="alchemy-text">
          A few parts of this book can hurt somebody who meets them at a bad time. Talk about it
          in a session: the lock opens as soon as it is not needed.{' '}
          {url ? (
            <a href={url} target="_blank" rel="noopener noreferrer" className="alchemy-link">
              The book itself
              <span className="sr-only"> (opens in a new tab)</span>
            </a>
          ) : 'The book itself'}{' '}
          is always open to you.
        </p>
      )}
      <ul className="alchemy-list alchemy-locks">
        {locks.map((lock) => (
          <li key={lock.name}>
            <h3>{lock.title}</h3>
            <p className="alchemy-text">{lock.why}</p>
            <p className="alchemy-text alchemy-lock-state">
              {lock.open ? (
                <>
                  {lock.since ? `Open since ${formatLongDate(lock.since)}.` : 'Open.'}
                  {lock.because && ` ${lock.because}`}
                </>
              ) : `Opens when: ${lock.opens_when}`}
            </p>
          </li>
        ))}
      </ul>
    </Folded>
  );
}
