"""Build the pool of public people for introductions, away from the web
server (utils/public_people.py).

    python -m backend.scripts.public_people build \
        --snapshot DIR --handles handles.txt --out people.jsonl \
        [--model gpt-6-luna] [--workers 12] [--max-usd 2]
        [--leave-out exclusions.jsonl] [--topics topics.jsonl]

--topics names what is known about people already, one line per person
({"handle", "topics": [sentences]}). The sentences only decide which of a
busy person's posts are read; no model sees them.

``build`` reads each person's posts from the archive's export, asks the
small model for facts and appends one line per person to --out; people
already in the file are not asked again, so a stopped run goes on where
it was. It stops before the spending limit. The server's import is
``flask introductions-pool import people.jsonl``.
"""
import argparse
import concurrent.futures
import json
import os
import threading
import time
from datetime import datetime, timedelta


def load_posts(snapshot, handles, months):
    """{account_id: (handle, display name, [(id, day, text)])}, one scan
    of the export for everyone."""
    import duckdb
    tweets = os.path.join(snapshot, "tweets.parquet")
    profiles = os.path.join(snapshot, "profiles.parquet")
    con = duckdb.connect()
    con.execute("SET memory_limit='4GB'")
    con.execute("SET threads=6")
    people = {str(a): (u, n, []) for a, u, n in con.execute(
        "select account_id, username, display_name from read_parquet(?) "
        "where lower(username) in (select unnest(?::VARCHAR[]))",
        [profiles, [h.lower() for h in handles]]).fetchall()}
    since = (datetime.utcnow() - timedelta(days=months * 30.5)).date()
    cur = con.execute(
        "select account_id, tweet_id, strftime(created_at at time zone "
        "'UTC', '%Y-%m-%d'), full_text from read_parquet(?) "
        "where account_id in (select unnest(?::VARCHAR[])) "
        "and created_at >= ?::DATE and not starts_with(full_text, 'RT @')",
        [tweets, list(people), str(since)])
    while True:
        rows = cur.fetchmany(20000)
        if not rows:
            return people
        for account_id, tweet_id, day, text in rows:
            people[str(account_id)][2].append((tweet_id, day, text))


def build(args):
    from backend import create_app
    from backend.utils import public_people as pp
    with open(args.handles) as f:
        handles = [h.strip().lstrip("@") for h in f if h.strip()]
    left_out = set()
    if args.leave_out:
        with open(args.leave_out) as f:
            for line in f:
                row = json.loads(line)
                left_out |= {str(row.get(k) or "").lower().lstrip("@")
                             for k in ("handle", "account_id", "x_id")}
        left_out.discard("")
    topics = {}
    if args.topics:
        with open(args.topics) as f:
            topics = {row["handle"].lower(): row["topics"]
                      for row in map(json.loads, f)}
    done = set()
    if os.path.exists(args.out):
        with open(args.out) as f:
            done = {json.loads(line)["account_id"] for line in f}
    t0 = time.time()
    people = load_posts(args.snapshot, handles, pp.MONTHS_READ)
    todo = [(a, *v) for a, v in people.items() if a not in done
            and a not in left_out and v[0].lower() not in left_out]
    print(f"{len(people)} of {len(handles)} handles in the export, "
          f"{len(todo)} to read ({time.time() - t0:.0f} s)", flush=True)
    app = create_app()
    lock, spent, counts = threading.Lock(), [0.0], {}

    def one(item):
        account_id, handle, name, rows = item
        with app.app_context():
            from backend.llm_providers import LLMProvider
            from backend.utils.api_keys import get_api_keys_for_usage
            from backend.utils.cost import llm_cost_log_fields
            keys = get_api_keys_for_usage(app.config, "chat")
            with lock:
                if spent[0] >= args.max_usd:
                    return

            def complete(messages, schema, max_tokens):
                resp = LLMProvider.get_completion(
                    args.model, messages, keys, max_tokens=max_tokens,
                    output_schema=schema, output_schema_name="person_facts",
                    one_shot=True, effort="low")
                cost = llm_cost_log_fields(args.model, resp)
                with lock:
                    spent[0] += cost["cost_microdollars"] / 1e6
                return resp.get("content")
            try:
                entry = pp.read_person(rows, complete,
                                       topics.get(handle.lower(), ()))
            except Exception as e:  # noqa: BLE001 - the next run asks again
                with lock:
                    counts["failed"] = counts.get("failed", 0) + 1
                print(f"failed: {type(e).__name__}", flush=True)
                return
        with lock:
            why = entry.get("skip") or "read"
            counts[why] = counts.get(why, 0) + 1
            with open(args.out, "a") as f:
                f.write(json.dumps({
                    "account_id": account_id, "handle": handle,
                    "display_name": name, "model": args.model, **entry},
                    ensure_ascii=False) + "\n")
            n = sum(counts.values())
            if n % 25 == 0:
                print(f"{n}/{len(todo)} ${spent[0]:.2f}", flush=True)

    with concurrent.futures.ThreadPoolExecutor(args.workers) as pool:
        list(pool.map(one, todo))
    print(f"done: {counts}, ${spent[0]:.3f}, {time.time() - t0:.0f} s")
    if spent[0] >= args.max_usd:
        print("Stopped at the spending limit; run again to go on.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    b = sub.add_parser("build")
    b.add_argument("--snapshot", required=True)
    b.add_argument("--handles", required=True)
    b.add_argument("--out", required=True)
    b.add_argument("--model", default="gpt-6-luna")
    b.add_argument("--workers", type=int, default=12)
    b.add_argument("--max-usd", type=float, default=2.0)
    b.add_argument("--leave-out")
    b.add_argument("--topics")
    build(parser.parse_args())


if __name__ == "__main__":
    main()
