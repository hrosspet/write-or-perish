import React from 'react';
import { Link } from 'react-router-dom';
import {
  INTENTION_CHARS, POST_CHARS, TEXT, nameOf, shortPost,
} from '../../utils/introductions';
import { Passage, Posts } from './parts';

// What an introduction says, the same for both people: first what the two
// could do, and only then who the other one is. The headings go down one
// step (*nested*) where one person looks at the other's page.

/** Loore's six texts. `light` stands beside the title. */
export function Texts({ texts, name, titleId, light = null, level: Level = 'h2', nested = false }) {
  const head = nested ? 'h4' : 'h3';
  return (
    <>
      <Level id={titleId} className={nested ? 'intro-title intro-title-small' : 'intro-title'}>{light}{texts.title}</Level>
      <div className="intro-match">
        <p>{texts.why}</p>
        <p>{texts.together}</p>
      </div>
      <div className="intro-spread">
        <Passage level={head} title={TEXT.youGet}><p>{texts.you_get}</p></Passage>
        <Passage level={head} title={TEXT.theyGet(name)}><p>{texts.they_get}</p></Passage>
      </div>
      <Passage level={head} title={TEXT.weak}><p>{texts.weak}</p></Passage>
    </>
  );
}

/** A published intention, word for word, with the way to the whole of it. */
export function Intention({ intention, more = false }) {
  const shown = shortPost(intention.text, INTENTION_CHARS);
  const cut = shown.join('').endsWith(' …');
  return (
    <>
      <blockquote className="intro-words" cite={intention.url || undefined}>
        {shown.map((paragraph, i) => <p key={i}>{paragraph}</p>)}
      </blockquote>
      {intention.url && (more || cut) && (
        <Link className="intro-link intro-note" to={intention.url}>{TEXT.wholeText}</Link>
      )}
    </>
  );
}

/**
 * Who the other person is: their name and what they say of themselves, and
 * beside it their published intention. Of somebody who is not on Loore
 * their public posts, and Loore's guess, which is called one.
 */
export function Person({ person, intention, guess, posts, nested = false }) {
  const archive = person.kind === 'archive';
  const name = nameOf(person);
  const Name = nested ? 'h4' : 'h3';
  return (
    <section className="intro-person" aria-label={name}>
      <div>
        <Name className="intro-person-name">{name}</Name>
        {person.about && <p>{person.about}</p>}
        <p className="intro-note">
          {archive ? (
            <a className="intro-link" href={person.url} target="_blank" rel="noopener noreferrer">
              {`@${person.handle}`}
              <span className="sr-only"> on X</span>
            </a>
          ) : <Link className="intro-link" to={person.url}>{TEXT.onLoore(person.username)}</Link>}
        </p>
        {archive && <p className="intro-note">{TEXT.notOnLoore}</p>}
      </div>
      <div>
        {archive ? (
          <>
            <p className="intro-label">{TEXT.guess}</p>
            <p className="intro-guess">{guess}</p>
            <p className="intro-label">{TEXT.theirPosts}</p>
            <Posts posts={posts} most={POST_CHARS} />
          </>
        ) : (
          <>
            <p className="intro-label">{TEXT.theirIntention(name)}</p>
            {intention && <Intention intention={intention} />}
          </>
        )}
      </div>
    </section>
  );
}
