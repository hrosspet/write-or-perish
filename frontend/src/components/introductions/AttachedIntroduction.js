import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import api from '../../api';
import { TEXT, introductionPath, nameOf } from '../../utils/introductions';
import { Person, Texts } from './Match';
import './introductions.css';

/**
 * Under the form of a new private entry ("Think about it in Loore"): the
 * introduction that goes with it as a reference, as its page shows it to
 * this person. Nothing is stored before the entry is. `gone`: the form
 * learned that it can't go with the entry any more, and says so.
 */
export default function AttachedIntroduction({ id, gone = false }) {
  // {yours} or {theirs} | {gone} | {failed}
  const [found, setFound] = useState(null);
  useEffect(() => {
    let alive = true;
    setFound(null);
    api.get(`/introductions/${id}`).then(
      (res) => { if (alive) setFound(res.data); },
      (err) => {
        if (alive) setFound(err.response && err.response.status === 404 ? { gone: true } : { failed: true });
      });
    return () => { alive = false; };
  }, [id]);

  if (gone) return null;
  const texts = found && (found.yours || found.theirs);
  const person = texts && texts.person;
  let instead = null;
  if (found && (found.gone || (texts && !person))) instead = TEXT.thinkGone;
  else if (found && found.failed) instead = TEXT.thinkLoadFailed;
  return (
    <div className="intro intro-attached" aria-busy={!found}>
      {instead && <p className="intro-text" role="status">{instead}</p>}
      {!instead && person && (
        <section className="intro-other-page" aria-label={TEXT.thinkAttached}>
          <Texts texts={texts} name={nameOf(person)} nested />
          <Person nested person={person} intention={texts.intention} guess={texts.guess} posts={texts.posts} />
        </section>
      )}
      <p><Link className="intro-quiet" to={introductionPath(id)}>{TEXT.thinkBack}</Link></p>
    </div>
  );
}
