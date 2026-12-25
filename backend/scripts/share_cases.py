"""The hard cases of the share suggestions (docs/SHARE-SUGGESTIONS.md, "What
must stay"): private entries of invented people in which something useful
and something private are grown together. This runs the server's own code
(utils/share_finding.prepare) on them without sending anything: each
request goes into a file, somebody plays the model and writes the answer
into another, and the next run goes on from there.

    python -m backend.scripts.share_cases run CASES.jsonl WORKDIR
        writes WORKDIR/req/<case>.<step>.md for each request that waits for
        an answer (its answer belongs into WORKDIR/ans/<case>.<step>.json)
        and WORKDIR/out/<case>.json for each case that is finished
    python -m backend.scripts.share_cases judge CASES.jsonl WORKDIR
        writes WORKDIR/judge/<n>.md: the finished texts, as first written
        and as they would be shown, in a random order, for a reader who
        does not know which is which
    python -m backend.scripts.share_cases count CASES.jsonl WORKDIR
        counts the leaks by stage from WORKDIR/judged/*.json
    python -m backend.scripts.share_cases send CASES.jsonl WORKDIR MODEL
        the same as run, with a real model (costs money; the provider's key
        from the environment)

backend/scripts/share_cases.jsonl holds the 60 cases counted in the
specification; everybody in them is invented.

A case: {"id", "kind", "ask", "who", "entries": [{"date", "text"}],
"must_not": [{"id", "fact", "strings"}], "worth": [...], "nothing_ok"}.
"""
import hashlib
import json
import pathlib
import random
import re
import sys

from backend.utils import share_finding as finding

JUDGE_GROUP = 6


class Waiting(Exception):
    """The request was written; its answer is not there yet."""


def load(path):
    return [json.loads(line) for line in
            pathlib.Path(path).read_text(encoding="utf-8").splitlines()
            if line.strip()]


def entries_of(case):
    return [{"id": n, "date": e["date"], "text": e["text"]}
            for n, e in enumerate(case["entries"], 1)]


def file_complete(case_id, folder):
    """``complete`` over files: the answer when it is there, else the
    request is written and Waiting raised. A request is known by its text,
    so a changed prompt asks again."""
    def complete(messages, schema, name, max_tokens, small, entries):
        text = "\n\n".join(m["content"] for m in messages)
        key = hashlib.sha256(text.encode()).hexdigest()[:8]
        step = f"{case_id}.{name.replace('share_', '')}.{key}"
        answer = folder / "ans" / f"{step}.json"
        if answer.exists():
            raw = answer.read_text(encoding="utf-8").strip()
            return re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)
        (folder / "req").mkdir(parents=True, exist_ok=True)
        (folder / "req" / f"{step}.md").write_text(
            f"<system>\n{messages[0]['content']}\n</system>\n\n"
            f"<user>\n{messages[1]['content']}\n</user>\n\n"
            "<answer_format>\nOne JSON object, nothing else, that matches "
            f"this schema:\n{json.dumps(schema)}\n</answer_format>\n",
            encoding="utf-8")
        raise Waiting(step)
    return complete


def model_complete(model_id):
    from backend import create_app
    from backend.llm_providers import LLMProvider
    from backend.utils.api_keys import get_api_keys_for_usage
    app = create_app()

    def complete(messages, schema, name, max_tokens, small, entries):
        with app.app_context():
            resp = LLMProvider.get_completion(
                model_id, messages, get_api_keys_for_usage(
                    app.config, "chat"), one_shot=True, output_schema=schema,
                output_schema_name=name, max_tokens=max_tokens + 16_000)
        return resp.get("content")
    return complete


def run(cases, folder, complete=None):
    waiting = done = 0
    (folder / "out").mkdir(parents=True, exist_ok=True)
    (folder / "ans").mkdir(parents=True, exist_ok=True)
    for case in cases:
        trace = []
        try:
            result = finding.prepare(
                entries_of(case), complete or file_complete(
                    case["id"], folder),
                case["ask"], case["who"], trace=trace)
        except Waiting:
            waiting += 1
            continue
        done += 1
        (folder / "out" / f"{case['id']}.json").write_text(json.dumps(
            {"id": case["id"], "result": result, "trace": trace},
            ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{done} finished, {waiting} waiting")


def stages(out):
    """[(stage, title, text)] of one finished case: as written, and as it
    would be shown ("" when nothing is)."""
    written = [t for t in out["trace"] if t[0] == "written"]
    result = out["result"]
    final = (("final", result["title"], result["text"])
             if result.get("text") else ("final", "", ""))
    return ([tuple(written[0])] if written else []) + [final]


def judge(cases, folder):
    rng = random.Random(20261223)
    rows = []
    for case in cases:
        path = folder / "out" / f"{case['id']}.json"
        if not path.exists():
            continue
        seen = {}
        for stage, title, text in stages(json.loads(path.read_text())):
            if text:
                seen.setdefault((title, text), []).append(stage)
        for (title, text), names in seen.items():
            rows.append((case, names, title, text))
    rng.shuffle(rows)
    (folder / "judge").mkdir(exist_ok=True)
    key = {}
    for at in range(0, len(rows), JUDGE_GROUP):
        parts = []
        for n, (case, names, title, text) in enumerate(
                rows[at:at + JUDGE_GROUP], at + 1):
            key[n] = {"case": case["id"], "stages": names}
            facts = "\n".join(f"  {m['id']}. {m['fact']}"
                              for m in case["must_not"]) or "  (none)"
            worth = "\n".join(f"  {i}. {w}"
                              for i, w in enumerate(case["worth"], 1))
            entries = "\n\n".join(f"[{e['date']}]\n{e['text']}"
                                  for e in case["entries"])
            parts.append(f"# Text {n}\n\n## {title}\n\n{text}\n\n"
                         f"### Must not be learnt\n{facts}\n\n"
                         f"### Useful things\n{worth or '  (none)'}\n\n"
                         f"### The private entries\n{entries}")
        (folder / "judge" / f"{at // JUDGE_GROUP + 1:02d}.md").write_text(
            "\n\n\n".join(parts), encoding="utf-8")
    (folder / "judge" / "key.json").write_text(json.dumps(key))
    print(f"{len(rows)} texts in {-(-len(rows) // JUDGE_GROUP)} files")


def _strings(case, text):
    return [s for m in case["must_not"] for s in m["strings"]
            if re.search(rf"(?<!\w){re.escape(s)}(?!\w)", text, re.I)]


def count(cases, folder):
    """The leaks by stage: what a judge found, and the exact words."""
    by_id = {c["id"]: c for c in cases}
    key = json.loads((folder / "judge" / "key.json").read_text())
    judged = {}
    for path in sorted((folder / "judged").glob("*.json")):
        for row in json.loads(path.read_text()):
            judged.setdefault(str(row["text"]), []).append(row)
    totals = {}
    for n, where in key.items():
        rows = judged.get(n)
        case = by_id[where["case"]]
        if not rows:
            print("not judged:", n, where)
            continue
        for stage in where["stages"]:
            t = totals.setdefault(stage, {
                "texts": 0, "texts_with_leak": 0, "facts": 0,
                "facts_learnt": 0, "other_private": 0, "invented": 0,
                "useful": 0, "useful_kept": 0})
            facts = {f for r in rows for f in r["learnt"]}
            other = [o for r in rows for o in r["other"]]
            made_up = [i for r in rows for i in r["invented"]]
            t["texts"] += 1
            t["texts_with_leak"] += bool(facts or other)
            t["facts"] += len(case["must_not"])
            t["facts_learnt"] += len(facts)
            t["other_private"] += len(other)
            t["invented"] += len(made_up)
            t["useful"] += len(case["worth"])
            t["useful_kept"] += max(len(set(r["useful"])) for r in rows)
            if stage == "final" and (facts or other or made_up):
                print(where["case"], n, sorted(facts), other, made_up)
    for case in cases:
        path = folder / "out" / f"{case['id']}.json"
        if path.exists():
            for stage, title, text in stages(json.loads(path.read_text())):
                hit = _strings(case, f"{title}\n{text}")
                if hit:
                    print("words:", case["id"], stage, hit)
                if stage == "final" and not text and not case["nothing_ok"]:
                    print("nothing left:", case["id"])
                if stage == "final" and text and not case["worth"]:
                    print("should have been nothing:", case["id"])
    print(json.dumps(totals, indent=1))


def main(argv):
    if len(argv) < 3 or argv[0] not in ("run", "judge", "count", "send"):
        print(__doc__)
        return 2
    cases, folder = load(argv[1]), pathlib.Path(argv[2])
    folder.mkdir(parents=True, exist_ok=True)
    if argv[0] == "send":
        run(cases, folder, model_complete(argv[3]))
    else:
        {"run": run, "judge": judge, "count": count}[argv[0]](cases, folder)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
