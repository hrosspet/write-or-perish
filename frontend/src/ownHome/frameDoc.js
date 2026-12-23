// The document of the frame a person's Home page runs in (OWN_HOME_V1,
// docs/OWN-HOME.md, "The frame"). Loore's own program inside it is
// public/own-home/frame.js, put in as text: the frame loads nothing.

// The frame may run scripts and nothing else: no origin (so no cookies,
// no storage, no reading of Loore's page), no popups, no forms, no
// navigation of the window, no downloads.
export const SANDBOX = 'allow-scripts';

// Everything is forbidden that isn't named. A script runs only with the
// number of this one frame; blob: is the worker and the page's code in it.
export function policy(nonce) {
  return [
    "default-src 'none'",
    `script-src 'nonce-${nonce}' blob:`,
    'worker-src blob:',
    "style-src 'unsafe-inline'",
    'img-src data:',
    "base-uri 'none'",
    "form-action 'none'",
  ].join('; ');
}

// Loore's colors and fonts, read from the page around the frame.
export const VARIABLES = [
  '--bg-deep', '--bg-surface', '--bg-card', '--bg-card-hover', '--bg-input',
  '--text-primary', '--text-secondary', '--text-muted', '--accent',
  '--accent-hover', '--accent-glow', '--accent-subtle', '--border',
  '--border-hover', '--error', '--serif', '--sans',
];

const BASE_CSS = `
*,*::before,*::after{margin:0;padding:0;box-sizing:border-box}
html,body{background:transparent;color:var(--text-primary);
font-family:var(--sans);font-weight:300;font-size:16px;line-height:1.5;
-webkit-font-smoothing:antialiased;-moz-osx-font-smoothing:grayscale;
-webkit-text-size-adjust:100%}
body{overflow-x:auto;overflow-y:hidden}
#page{overflow-wrap:break-word;display:flow-root}
button,input,textarea,select{font:inherit;color:inherit;background:none;
border:0;letter-spacing:inherit}
button,summary,[data-do]{cursor:pointer}
input[data-do],textarea{cursor:auto}
input,textarea,select{color-scheme:dark}
[data-theme=light] input,[data-theme=light] textarea,
[data-theme=light] select{color-scheme:light}
input[type=checkbox],input[type=radio],input[type=range]{accent-color:var(--accent)}
:focus-visible{outline:2px solid var(--accent);outline-offset:3px}
ul,ol{list-style:none}
[hidden]{display:none!important}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{
animation-duration:.01ms!important;animation-iteration-count:1!important;
transition-duration:.01ms!important}}
`;

export function newNonce() {
  const bytes = new Uint8Array(18);
  window.crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
}

// *program*: the text of public/own-home/frame.js. Nothing of the person's
// or of their page is in here: both go in as messages, never as HTML.
export function frameDocument(program, nonce) {
  return '<!doctype html><html lang="en"><head>'
    + `<meta http-equiv="Content-Security-Policy" content="${policy(nonce)}">`
    + '<meta charset="utf-8">'
    + '<meta name="viewport" content="width=device-width, initial-scale=1">'
    + `<style>${BASE_CSS}</style></head><body><div id="page"></div>`
    + `<script nonce="${nonce}">${program}</script></body></html>`;
}

let programPromise = null;

// Changes with every change of frame.js, so that a browser never pairs the
// app with an older copy.
export const PROGRAM_VERSION = 1;

export function loadProgram() {
  if (!programPromise) {
    programPromise = fetch(
      `${process.env.PUBLIC_URL || ''}/own-home/frame.js?v=${PROGRAM_VERSION}`,
    ).then((res) => {
      if (!res.ok) throw new Error('frame.js');
      return res.text();
    }).then((text) => {
      // A server that answers every address with the app's own page.
      if (!text.startsWith("/* Loore's own program inside the frame")
        || /<\/script/i.test(text)) throw new Error('frame.js');
      return text;
    }).catch((error) => {
      programPromise = null;
      throw error;
    });
  }
  return programPromise;
}

export function currentLook(theme) {
  const computed = window.getComputedStyle(document.documentElement);
  const vars = {};
  VARIABLES.forEach((name) => {
    vars[name] = computed.getPropertyValue(name).trim();
  });
  vars['--page-height'] = `${Math.max(320, window.innerHeight - 120)}px`;
  return { theme, vars };
}

// ── Fonts ───────────────────────────────────────────────────────────────
// The frame can't load a font. Loore's page has them, so it hands over the
// bytes: the two families, upright 300 to 500 and the serif's italic, for
// the scripts that the texts of the person need (latin first).

const FACE = /@font-face\s*\{([^}]*)\}/g;
let fontsPromise = null;

function facesOf(css) {
  const faces = [];
  let m;
  FACE.lastIndex = 0;
  while ((m = FACE.exec(css)) !== null) {
    const body = m[1];
    const get = (name) => (new RegExp(`${name}:\\s*([^;]+);`).exec(body)
      || [])[1]?.trim();
    const family = (get('font-family') || '').replace(/['"]/g, '');
    const file = (/url\(([^)]+)\)/.exec(body) || [])[1];
    const weight = get('font-weight');
    const style = get('font-style');
    const wanted = file && ['300', '400', '500'].includes(weight)
      && /-latin(-ext)?-/.test(file)
      && (family === 'Outfit' || family === 'Cormorant Garamond')
      && (style === 'normal' || weight !== '500');
    if (wanted) {
      faces.push({
        family,
        file,
        how: { weight, style, unicodeRange: get('unicode-range') || 'U+0-10FFFF' },
      });
    }
  }
  return faces;
}

export function loadFonts() {
  if (!fontsPromise) {
    const base = `${process.env.PUBLIC_URL || ''}/fonts/`;
    fontsPromise = fetch(`${base}fonts.css`).then((r) => r.text())
      .then((css) => Promise.all(facesOf(css).map(async (face) => {
        const res = await fetch(base + face.file);
        if (!res.ok) return null;
        return { family: face.family, how: face.how, data: await res.arrayBuffer() };
      })))
      .then((fonts) => fonts.filter(Boolean))
      // Without them the page stands in the browser's own serif and sans.
      .catch(() => { fontsPromise = null; return []; });
  }
  return fontsPromise;
}
