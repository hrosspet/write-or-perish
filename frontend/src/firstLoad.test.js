// What the browser fetches before it shows anything: every file that is
// imported from index.js on, not those behind an `import()`. What belongs to
// a feature with a switch comes when its page, or its part of a page, is
// shown (utils/whenOpened): nobody waits for what they can't open.
import fs from 'fs';
import path from 'path';

const LATER = [
  'pages/CallPage.js', 'call/engine.js', 'call/call.css',
  'pages/CirclesPage.js', 'pages/SharedWithYouPage.js', 'components/CircleAudiencePicker.js',
  'pages/IntroductionsPage.js', 'pages/IntroductionLetterPage.js', 'utils/introductions.js',
  'components/introductions/introductions.css', 'components/intentions/YourIntentions.js',
  'pages/ShareSuggestionPage.js', 'components/ShareLook.js', 'components/WhoGetsIt.js',
  'pages/YearPage.js', 'year.css', 'ownHome/OwnHome.js',
  'pages/RequestsPage.js', 'pages/RequestPage.js', 'pages/TryCopyPage.js',
  'pages/ErrandPage.js', 'components/ErrandJudgement.js', 'errand.css',
];

const IMPORTED = /(?:^|\n)\s*(?:import|export)\s+(?:[^'";]*?\sfrom\s+)?['"](\.[^'"]+)['"]/g;
const isFile = (f) => fs.existsSync(f) && fs.statSync(f).isFile();

function firstLoad() {
  const files = new Set();
  const todo = [path.join(__dirname, 'index.js')];
  while (todo.length) {
    const file = todo.pop();
    if (files.has(file)) continue;
    files.add(file);
    if (!file.endsWith('.js')) continue;
    for (const [, name] of fs.readFileSync(file, 'utf8').matchAll(IMPORTED)) {
      const at = path.resolve(path.dirname(file), name);
      todo.push([at, `${at}.js`, `${at}/index.js`, `${at}.json`].find(isFile));
    }
  }
  return [...files].map((f) => path.relative(__dirname, f));
}

test('what has a switch is no part of the first load', () => {
  expect(LATER.filter((f) => !isFile(path.join(__dirname, f)))).toEqual([]);
  const files = firstLoad();
  expect(files).toEqual(expect.arrayContaining(['App.js', 'pages/HomePage.js', 'pages/VoicePage.js']));
  expect(files.filter((f) => LATER.includes(f))).toEqual([]);
});
