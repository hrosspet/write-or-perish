import React, { useState } from 'react';
import { SectionLink } from './AlchemyPair';
import { minutesInWords, refusalText } from './alchemy';

/**
 * What they are trying, as they will read it just before: what it is, how
 * long, when to stop, and where in the book it comes from. Newest first;
 * the newest is large, and what is still open from before stands smaller
 * below it. Nothing at all when nothing is being tried.
 */
export default function AlchemyTrying({ trying, onSetAside }) {
  const [busyId, setBusyId] = useState(null);
  const [error, setError] = useState('');
  if (trying.length === 0) return null;

  const setAside = async (one) => {
    if (busyId !== null) return;
    setBusyId(one.step_id);
    setError('');
    try {
      await onSetAside(one);
    } catch (err) {
      setError(refusalText(err, 'This was not set aside. Try again.'));
    }
    setBusyId(null);
  };
  const [newest, ...before] = trying;
  const parts = (one) => {
    const minutes = minutesInWords(one.minutes);
    return (
      <>
        <p className="alchemy-trying-text">{one.text}</p>
        {minutes && <p className="alchemy-text">Take {minutes}.</p>}
        {one.stop_when && (
          <p className="alchemy-text alchemy-stop">When to stop: {one.stop_when}</p>
        )}
        <div className="alchemy-pair-foot">
          <SectionLink title={one.section_title} link={one.link} prefix="From " />
          <button
            type="button" className="alchemy-quiet" onClick={() => setAside(one)}
            disabled={busyId !== null}
          >
            Set it aside
          </button>
        </div>
      </>
    );
  };

  return (
    <section className="alchemy-trying" aria-labelledby="alchemy-trying-heading">
      <h2 id="alchemy-trying-heading">What you are trying</h2>
      {parts(newest)}
      {before.length > 0 && (
        <ul className="alchemy-trying-before">
          {before.map((one) => <li key={one.step_id}>{parts(one)}</li>)}
        </ul>
      )}
      {error && <p role="alert" className="alchemy-text alchemy-problem">{error}</p>}
    </section>
  );
}
