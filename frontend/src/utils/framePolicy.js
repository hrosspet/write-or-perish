// Which addresses a frame on a page of Loore may show, and be led to.
//
// A policy holds for one document and can only get narrower. So a page that
// has a frame for something Loore did not write sets its own rule, right
// before the frame exists, and public/index.html sets none: a rule there
// would hold for the page of a private copy too, and shut the copy out.
//   - A person's own Home page (src/ownHome): only the video player of the
//     Commons (components/YouTubeEmbed). Its frame can't be led to an
//     address, which could carry their writing out. Its document is part of
//     the app's page (srcdoc) and needs no entry.
//   - The page a copy is tried on (pages/TryCopyPage): only copies. It is a
//     document of its own.
export const OWN_HOME_FRAMES = 'frame-src https://www.youtube-nocookie.com';

const OWN_HOME = 'data-own-home-policy';

export function setPolicy(content, mark) {
  if (document.querySelector(`meta[${mark}]`)) return;
  const meta = document.createElement('meta');
  meta.httpEquiv = 'Content-Security-Policy';
  meta.content = content;
  meta.setAttribute(mark, '');
  document.head.appendChild(meta);
}

export const setOwnHomePolicy = () => setPolicy(OWN_HOME_FRAMES, OWN_HOME);

/** Whether a person's own Home page was open in this document: then no copy
 * comes into a frame of it any more. */
export const ownHomeWasHere = () => !!document.querySelector(`meta[${OWN_HOME}]`);
