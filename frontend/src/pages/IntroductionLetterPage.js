import React, { useCallback, useEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import api from '../api';
import Letter, { LetterSentence } from '../components/introductions/Letter';
import { OWN, TEXT, nameOf } from '../utils/introductions';
import '../components/introductions/introductions.css';

// /introduction/<token> (docs/INTRODUCTIONS.md): the page a Loore user made
// for the person they write to. Public for whoever has the link, with
// nothing of the app around it: no navigation, no sign-in, no dialogs. It
// asks the server for the letter and for nothing else, and sends only an
// answer. Loore does not tell the sender whether it was opened.

// The page is about a person: not for search engines (the server also
// sends X-Robots-Tag), and its address, which is the key to it, is not
// passed on by the links in it.
function usePrivateHead(title) {
  useEffect(() => {
    const metas = [['robots', 'noindex, nofollow'], ['referrer', 'no-referrer']].map(([name, content]) => {
      const meta = document.createElement('meta');
      meta.setAttribute('name', name);
      meta.setAttribute('content', content);
      document.head.appendChild(meta);
      return meta;
    });
    return () => metas.forEach((m) => m.remove());
  }, []);
  useEffect(() => {
    if (!title) return undefined;
    const before = document.title;
    document.title = title;
    return () => { document.title = before; };
  }, [title]);
}

export default function IntroductionLetterPage() {
  const { token } = useParams();
  // GET /introductions/page/<token> | { gone: true } | { failed: true }
  const [letter, setLetter] = useState(null);
  const at = `/introductions/page/${encodeURIComponent(token)}`;

  useEffect(() => {
    let alive = true;
    setLetter(null);
    api.get(at).then(
      (res) => { if (alive) setLetter(res.data); },
      (err) => {
        if (alive) setLetter(err.response && err.response.status === 404 ? { gone: true } : { failed: true });
      });
    return () => { alive = false; };
  }, [at]);

  const answer = useCallback(async (kind, note) => {
    try {
      await api.post(`${at}/answer`, { kind, note });
    } catch (err) {
      const status = err.response && err.response.status;
      if (status === 404) {
        // Taken down since it was opened.
        setLetter({ gone: true });
        return;
      }
      if (status !== 409 && status !== 403) throw err;
      // Answered in another tab, or this is the sender's own page after
      // all: the server says what is there now.
      const now = await api.get(at).catch(() => { throw err; });
      if (!now.data.answered && !now.data.own) throw err;
      setLetter(now.data);
      return;
    }
    setLetter((was) => ({ ...was, answered: kind }));
  }, [at]);

  const there = letter && !letter.gone && !letter.failed;
  const leftOut = there && letter.answered === 'leave_out';
  usePrivateHead(there && !leftOut ? TEXT.wrote(nameOf(letter.sender)) : null);

  let body = null;
  if (letter && !there) {
    body = <LetterSentence>{letter.gone ? TEXT.gone : OWN.loadFailed}</LetterSentence>;
  } else if (leftOut) {
    // Nothing kept about them is shown any more either.
    body = <LetterSentence role="status">{TEXT.leftOut}</LetterSentence>;
  } else if (there) {
    body = <Letter letter={letter} onAnswer={answer} titleId="intro-letter-title" />;
  }
  return (
    <main className="intro intro-letter-page" aria-busy={!letter}>
      {there && !leftOut ? body : <div className="intro-letter">{body}</div>}
    </main>
  );
}
