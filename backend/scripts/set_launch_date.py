#!/usr/bin/env python3
"""The Beta's launch day, in every place it is written.

Usage, from the repo root:
  python3 backend/scripts/set_launch_date.py              # show what each place
                                                          # says; exit 1 if they
                                                          # disagree
  python3 backend/scripts/set_launch_date.py YYYY-MM-DD   # write that day in all
                                                          # of them

The places are texts (the announcement, the Terms, the Privacy Policy, the
runbook's commands) and the apps' copies of the Terms, so no setting could
serve them all. Run it before the Beta's branch is merged: the merge deploys,
and the announcement and both documents show that day from then on. The apps
carry their own copy of the Terms, so they show the new day from their next
build.

backend/tests/test_launch_date.py fails when the places disagree. Only the
Terms and the Privacy Policy of the versions that open the Beta carry the
launch day: once a document has a new version, its date is its own and this
script leaves it alone.
"""
import importlib.util
import json
import pathlib
import re
import sys
from datetime import date

ROOT = pathlib.Path(__file__).resolve().parents[2]
MONTHS = ("January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December")


def _iso(day):
    return day.isoformat()


def _words(day):
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


def _parse_words(text):
    number, month, year = text.split()
    return date(int(year), MONTHS.index(month) + 1, int(number))


_WORDS = r"\d{1,2} [A-Z][a-z]+ \d{4}"
_ISO = r"\d{4}-\d{2}-\d{2}"

# (file, what it is, pattern with the date as its second group, format, parse)
PLACES = (
    ("backend/user_changelog.md", "the announcement in What's new",
     r"(<!-- id: beta-opens -->\n## )(" + _ISO + r")( )",
     _iso, date.fromisoformat),
    ("frontend/src/legal/terms.json", "Terms 3.0, \"Last updated\"",
     r"(Terms version 3\.0\. Last updated: )(" + _WORDS + r")(\.)",
     _words, _parse_words),
    ("frontend/src/legal/privacy.json",
     "Privacy Policy 1.0, \"Last updated\"",
     r"(Privacy Policy, version 1\.0\. Last updated: )(" + _WORDS + r")(\.)",
     _words, _parse_words),
    ("docs/RUNBOOKS.md", "the alpha month's commands",
     r"(flask alpha-free-month --start )(" + _ISO + r")()",
     _iso, date.fromisoformat),
)

# The apps' copies of the Terms, each made by its own script from terms.json.
GENERATED = (
    ("ios/scripts/check_terms_text.py",
     "ios/Loore/Features/Onboarding/TermsText.swift",
     "the iPhone app's Terms"),
    ("android/scripts/check_terms_text.py",
     "android/core/src/main/kotlin/org/loore/core/text/TermsText.kt",
     "the Android app's Terms"),
)

TERMS_PLACE = PLACES[1]

# A document with another version number is no longer the launch's.
_ANY_VERSION = {
    "frontend/src/legal/terms.json": (r"Terms version ([\d.]+)\.", "3.0"),
    "frontend/src/legal/privacy.json":
        (r"Privacy Policy, version ([\d.]+)\.", "1.0"),
}


def _superseded(path, text):
    if path not in _ANY_VERSION:
        return False
    pattern, launch_version = _ANY_VERSION[path]
    found = re.search(pattern, text)
    return bool(found) and found.group(1) != launch_version


def _read(root, path):
    return (root / path).read_text(encoding="utf-8")


def read_dates(root=ROOT):
    """[(path, what it is, day)] for every date in every place. Raises
    ValueError when a place is not where it was."""
    found = []
    terms_superseded = _superseded(TERMS_PLACE[0], _read(root, TERMS_PLACE[0]))
    for path, what, pattern, _format, parse in PLACES:
        text = _read(root, path)
        if _superseded(path, text):
            continue
        dates = [m.group(2) for m in re.finditer(pattern, text)]
        if not dates:
            raise ValueError(f"{path}: {what} was not found")
        found += [(path, what, parse(d)) for d in dates]
    if not terms_superseded:
        for _script, path, what in GENERATED:
            dates = re.findall(TERMS_PLACE[2], _read(root, path))
            if not dates:
                raise ValueError(f"{path}: {what} was not found")
            found += [(path, what, _parse_words(m[1])) for m in dates]
    return found


def _generator(root, script):
    spec = importlib.util.spec_from_file_location(
        "_terms_" + script.split("/")[0], root / script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.generate


def set_date(day, root=ROOT):
    """Write *day* in every place. Returns the lines saying what changed.
    Nothing is written unless every place was found."""
    read_dates(root)
    new = {}
    for path, _what, pattern, fmt, _parse in PLACES:
        text = _read(root, path)
        if _superseded(path, text):
            continue
        new[path] = re.sub(
            pattern, lambda m: m.group(1) + fmt(day) + m.group(3), text)
    terms_path = TERMS_PLACE[0]
    if terms_path in new:
        doc = json.loads(new[terms_path])
        for script, path, _what in GENERATED:
            new[path] = _generator(root, script)(doc)

    whats = {p[0]: p[1] for p in PLACES}
    whats.update({g[1]: g[2] for g in GENERATED})
    changed = []
    for path, text in new.items():
        if text != _read(root, path):
            (root / path).write_text(text, encoding="utf-8")
            changed.append(f"  changed  {path}: {whats[path]}")
    return changed


def main(argv, root=ROOT):
    if len(argv) > 1 or (argv and not re.fullmatch(_ISO, argv[0])):
        print(__doc__)
        return 2
    try:
        if argv:
            day = date.fromisoformat(argv[0])
            changed = set_date(day, root)
            if not changed:
                print(f"Every place already says {_words(day)}.")
                return 0
            print(f"The launch day is now {_words(day)}.")
            print("\n".join(changed))
            print("Commit these files. The phone apps show the Terms' new "
                  "date from their next build.")
            return 0
        dates = read_dates(root)
    except ValueError as e:
        print(f"Nothing changed: {e}")
        return 1
    for path, what, day in dates:
        print(f"  {day.isoformat()}  {path}: {what}")
    if len({day for _path, _what, day in dates}) > 1:
        print("These places disagree.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
