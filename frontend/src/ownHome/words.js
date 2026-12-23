// Every sentence of a person's own Home (OWN_HOME_V1) that Loore says.

// What the page reads, as the end of "Your page reads ...".
const READS = {
  intentions: 'your intentions',
  entries: 'the first lines of your last entries',
  texts: 'your entries in full',
  todo: 'your to-do list',
};

export function readsLine(reads) {
  const names = reads.filter((r) => r !== 'entries' || !reads.includes('texts'))
    .map((r) => READS[r]);
  if (!names.length) return '';
  const last = names.pop();
  return names.length ? `${names.join(', ')} and ${last}` : last;
}

// Why Loore's Home stands where the person's page was. The line of the
// script goes to the model that repairs it: nobody else has the script.
export function stoppedLine(kind) {
  switch (kind) {
    case 'error': return "Your page stopped with an error, so this is Loore's own Home.";
    case 'hang': return "Your page stopped answering, so this is Loore's own Home.";
    case 'empty': return "Your page drew nothing, so this is Loore's own Home.";
    case 'busy': return "Your page worked without a pause and slowed Loore down, so this is Loore's own Home.";
    case 'big': return "Your page drew more than a page can hold, so this is Loore's own Home.";
    case 'left': return "Your page tried to open something else in its place and was stopped, so this is Loore's own Home.";
    case 'read': return "Loore couldn't read what your page needs just now, so this is Loore's own Home.";
    case 'froze': return "Your page didn't finish opening the last time, so this is Loore's own Home.";
    default: return "Your page couldn't be opened just now, so this is Loore's own Home.";
  }
}

// The same for a page they are looking at and have not kept.
export function doesNotRunLine(kind) {
  return stoppedLine(kind)
    .replace("Your page didn't finish opening the last time", "The page doesn't finish opening")
    .replace(/^Your page/, 'The page')
    .replace('what your page needs', 'what the page needs')
    .replace(/, so this is Loore's own Home\.$/, '.');
}

export const SLIP = 'Something you pressed on your page ended in an error. The page itself still runs.';

// Loore itself could not do what the page asked for (bridge.js). The page
// has made no mistake.
export const READS_OF = ['intentions', 'entries', 'entry', 'todo'];
export function couldNotLine(name) {
  if (READS_OF.includes(name)) {
    return "Loore couldn't read everything your page shows just now.";
  }
  switch (name) {
    case 'play': return "Loore couldn't play this recording just now.";
    case 'remember': return "Loore couldn't keep what you set just now.";
    default: return "Loore couldn't do this just now.";
  }
}

export const NOT_KEPT = 'Your page wanted to keep words from one of your entries. '
  + "Loore didn't keep them, because they would stay there after you delete the entry.";

// The page can be repaired by its writer; the rest has other causes.
export const REPAIRABLE = ['error', 'hang', 'empty', 'busy', 'big'];

// Why there is no page, for a person who sees Home as it was or, with
// *still*, the page they looked at before.
export function failureLine({ failure }, model, still = false) {
  const asItWas = still ? '' : ' Your Home is as it was.';
  switch (failure) {
    case 'too_long':
      return 'The page became longer than a page can be. Ask for less on it.';
    case 'provider':
      return `${model} didn't answer.${asItWas}`;
    case 'declined':
      return `${model} declined to write this page.${asItWas}`;
    case 'interrupted':
      return `The writing was interrupted.${asItWas}`;
    case 'usage':
      return "Your account can't use a model right now, so no page was written.";
    default:
      return `${model} didn't answer with a page that Loore can show.${asItWas}`;
  }
}

export const STILL = 'This is the page as it was before.';
export const REPAIRED = 'The page is repaired.';

// What a press would do, said on a page not kept yet.
export function wouldLine(name, { question, place }) {
  const under = question ? ` with “${question}” above it` : '';
  switch (name) {
    case 'record': return `This opens Voice${under} and starts recording.`;
    case 'write': return `This opens the text form${under}.`;
    case 'open': return 'This opens the entry.';
    case 'play': return 'This plays your recording.';
    default: return `This opens ${PLACE_NAMES[place] || 'another page of Loore'}.`;
  }
}

const PLACE_NAMES = {
  voice: 'Voice',
  text: 'Text mode',
  log: 'your Log',
  intentions: 'your intentions',
  todo: 'your to-do list',
  profile: 'your profile',
  artifacts: 'your artifacts',
  references: 'your references',
  share: 'Share',
  account: 'your Account page',
};

export const QUESTION_NOT_PASSED = "The question on the button isn't written in your page's code, "
  + "so Loore didn't pass it on.";
