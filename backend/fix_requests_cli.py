"""CLI: the builder's and the owner's side of "What you asked for"
(FIX_REQUESTS_V1; docs/FIX-COPIES.md, "The commands").

    flask fix-requests list [--all]
        every open request: its issue, where it stands, whose it is
    flask fix-requests answers [--all] [--retry]
        what people said about the version offered now (with --all, about
        every version). They sent these words to the people who build Loore.
        --retry writes the fixed sentences GitHub refused. "unclear" is one
        that may stand there: look under the pull request.
    flask fix-requests building --issue N
        somebody works on it
    flask fix-requests offer --issue N --commit SHA --reviewed SHA
            --changed "Two sentences." --look-at "..." [--pull N]
            [--seed sample|own|empty] [--why "..."] [--path /...]
            [--microphone]
        has the version built, and when a copy of it can be made, tells
        everybody who asked. Refused unless the second review passed
        exactly this commit.
    flask fix-requests withdraw --issue N
        takes the offered version back (a mistake was found)
    flask fix-requests same-as --issue N --as M
        the person who filed N asked for the same thing as M: they follow
        M, and hear at once when M is live or not being built
    flask fix-requests close --issue N --reason "..."
        it is not being built; the reason is read by the person
    flask fix-requests accepted
        for the owner: what the people who asked say works, on which commit,
        and whether the pull request has changed since
    flask fix-requests import-old --issue N [--issue M ...]
        issues filed before the setting was on; each is tied to its account
        when the person who filed it next opens Loore

--json prints lines for a program. No command reads or prints anything a
person wrote in Loore, but the answers they sent.
"""
import json
import time
from datetime import datetime

import click
import requests
from flask import current_app
from flask.cli import with_appcontext

from backend.extensions import db
from backend.models import FixAnswer, FixRequest, FixVersion
from backend.utils import fix_copies, fix_requests
from backend.utils.fix_copies import COMMIT_RE, CopiesError

BUILD_WAIT_SECONDS = 20 * 60

issue_option = click.option("--issue", type=int, required=True,
                            help="the issue's number on GitHub")
json_option = click.option("--json", "as_json", is_flag=True)


@click.group("fix-requests")
def fix_requests_command():
    """What people asked for: versions to try, and what they said."""


def _on():
    if not fix_requests.enabled():
        raise click.ClickException("FIX_REQUESTS_V1 is off on this server.")


def _rows(issue):
    rows = FixRequest.query.filter_by(issue_number=issue).order_by(
        FixRequest.id).all()
    if not rows:
        raise click.ClickException(
            f"No request for issue {issue}. One filed before the setting "
            "was on: flask fix-requests import-old --issue "
            f"{issue}")
    return rows


def _day(when):
    return when.strftime("%Y-%m-%d %H:%M") if when else None


def _print(items, as_json, line, none):
    if as_json:
        for item in items:
            click.echo(json.dumps(item, ensure_ascii=False))
    elif not items:
        click.echo(none)
    else:
        for item in items:
            click.echo(line(item))


@fix_requests_command.command("list")
@click.option("--all", "everything", is_flag=True,
              help="also what is live or not being built")
@json_option
@with_appcontext
def list_command(everything, as_json):
    _on()
    q = FixRequest.query
    if not everything:
        q = q.filter(FixRequest.state.notin_(("live", "declined")))
    items = []
    for row in q.order_by(FixRequest.issue_number, FixRequest.id):
        version = fix_requests.current_version(row)
        items.append({
            "issue": row.issue_number, "title": row.title,
            "state": row.state, "since": _day(row.state_at),
            "asked": _day(row.asked_at),
            "by": fix_requests.username_of(row),
            "version": version.number if version else None,
            "commit": version.commit if version else None,
            "on_github": row.on_github,
            "refused": fix_requests.alarms_of(version) if version else {}})
    _print(items, as_json, lambda i: (
        f"#{i['issue']}  {i['state']:<9} since {i['since']}  "
        f"{i['by'] or '(not tied yet)'}  {i['title']}"
        + (f"\n        version {i['version']}, commit {i['commit'][:12]}"
           if i["version"] else "")
        + _on_github(i) + _refused(i, "        ")), "Nothing is open.")


def _on_github(item):
    """The issue ended there in a way that says nothing to the person;
    what they should hear is the builder's to say."""
    n = item["issue"]
    close = (f"flask fix-requests close --issue {n} --reason \"...\", or "
             "offer a version as usual")
    return {
        None: "",
        "duplicate": "\n        CLOSED ON GITHUB AS A DUPLICATE. Which issue "
                     "it repeats, the person hears with: flask fix-requests "
                     f"same-as --issue {n} --as M",
        "deleted": f"\n        DELETED ON GITHUB. Tell the person: {close}",
        "moved": f"\n        MOVED TO ANOTHER REPOSITORY. Tell the person: "
                 f"{close}",
    }[item["on_github"]]


# The kinds of refusals that say what the version did.
_KINDS = {"none": "tries to send words of an entry marked AI usage None "
                  "to a model"}


def _refused(item, indent):
    """What the doors of the copies refused this version; "" for nothing.
    A door counts to ten: ten means ten or more."""
    if not item["refused"]:
        return ""
    return f"\n{indent}REFUSED IN ITS COPIES: " + "; ".join(
        f"{n}{' or more' if n >= 10 else ''} {_KINDS.get(kind, kind)}"
        for kind, n in sorted(item["refused"].items()))


def _answer_item(a):
    return {"id": a.id, "issue": a.request.issue_number,
            "version": a.version.number, "commit": a.version.commit,
            "pull": a.version.pull_number, "answer": a.answer,
            "at": _day(a.created_at), "text": a.get_content(),
            "on_github": a.public_state,
            "refused": fix_requests.alarms_of(a.version)}


def _answer_line(i):
    text = i["text"] or "(no words)"
    return (f"#{i['issue']}  version {i['version']} "
            f"({i['commit'][:12]})  "
            f"{'WORKS' if i['answer'] == 'works' else 'NOT YET'}  {i['at']}"
            f"  GitHub: {i['on_github']}\n"
            + "\n".join("    " + part for part in text.splitlines())
            + _refused(i, "    "))


@fix_requests_command.command("answers")
@click.option("--all", "everything", is_flag=True,
              help="about every version, not only the newest")
@click.option("--retry", is_flag=True,
              help="write the sentences GitHub refused")
@json_option
@with_appcontext
def answers_command(everything, retry, as_json):
    _on()
    if retry:
        fix_requests.post_missing()
        db.session.expire_all()
    answers = FixAnswer.query.order_by(FixAnswer.id).all()
    if not everything:
        # The newest version people know of: one that is being built, or
        # couldn't be, has no answers and hides none.
        newest = {n: fix_requests.newest_offered(n) for n in
                  {a.request.issue_number for a in answers}}
        answers = [
            a for a in answers
            if a.request.state in ("building", "accepted")
            and newest[a.request.issue_number] is not None
            and a.version_id == newest[a.request.issue_number].id]
    _print([_answer_item(a) for a in answers], as_json, _answer_line,
           "No answers waiting.")


@fix_requests_command.command("building")
@issue_option
@with_appcontext
def building_command(issue):
    _on()
    for row in _rows(issue):
        fix_requests.set_state(row, "building")
        fix_requests.unsay(row)
    db.session.commit()
    click.echo(f"#{issue}: being built.")


def _build(version, echo):
    """Have the service build the version; raises ClickException when it
    can't."""
    try:
        said = fix_copies.build_version(version.commit,
                                        version.reviewed_commit)
        end = time.monotonic() + BUILD_WAIT_SECONDS
        last = None
        while said.get("state") not in ("ready", "failed"):
            if said.get("state") != last:
                last = said.get("state")
                echo(f"  {last}")
            if time.monotonic() > end:
                raise click.ClickException(
                    "The version was not built within "
                    f"{BUILD_WAIT_SECONDS // 60} minutes. Nobody was told.")
            time.sleep(2)
            said = fix_copies.version_state(version.commit)
    except CopiesError as e:
        raise click.ClickException(
            f"The service of the copies: {e.code} {e}. Nobody was told.")
    if said["state"] == "failed":
        raise click.ClickException(
            f"The version could not be built: {said.get('reason')}\n"
            "Nobody was told.")


@fix_requests_command.command("offer")
@issue_option
@click.option("--commit", required=True)
@click.option("--reviewed", required=True,
              help="the commit the second review passed; must be the same")
@click.option("--changed", required=True,
              help="what was changed, for the person, in two sentences")
@click.option("--look-at", required=True,
              help="where to go in the copy and what to look at")
@click.option("--pull", type=int, help="the pull request's number")
@click.option("--seed", type=click.Choice(["sample", "own", "empty"]),
              default="sample", show_default=True,
              help="the start that suits this fix, chosen beforehand")
@click.option("--why", help="one sentence why this start suits it")
@click.option("--path", default="/", show_default=True,
              help="the page the copy opens at")
@click.option("--microphone", is_flag=True,
              help="the copy may use the microphone, and speech")
@with_appcontext
def offer_command(issue, commit, reviewed, changed, look_at, pull, seed, why,
                  path, microphone):
    _on()
    commit, reviewed = commit.strip().lower(), reviewed.strip().lower()
    if not COMMIT_RE.fullmatch(commit):
        raise click.ClickException("--commit takes all 40 characters.")
    if commit != reviewed:
        raise click.ClickException(
            "The second review passed another commit. Have this one "
            "reviewed first. Nobody was told.")
    if not changed.strip() or not look_at.strip():
        raise click.ClickException("--changed and --look-at are what the "
                                   "person reads; neither may be empty.")
    if not path.startswith("/") or path.startswith("//"):
        raise click.ClickException("--path is a path in Loore, like /todo.")
    rows = [r for r in _rows(issue) if r.state in fix_requests.OPEN_STATES]
    if not rows:
        raise click.ClickException(f"#{issue} is not open any more.")
    # A version that was not offered (the service was away, the build
    # failed) leaves its number to the next one.
    FixVersion.query.filter(
        FixVersion.issue_number == issue,
        FixVersion.state.in_(("checking", "failed"))).delete(
        synchronize_session=False)
    version = FixVersion(
        issue_number=issue, number=fix_requests.next_number(issue),
        commit=commit, reviewed_commit=reviewed, pull_number=pull,
        changed=changed.strip(), look_at=look_at.strip(),
        suggested_seed=seed, suggested_why=(why or "").strip() or None,
        path=path, needs_microphone=microphone)
    db.session.add(version)
    db.session.commit()
    if seed == "own" and not fix_requests.own_entries_on():
        click.echo("Own entries are switched off (FIX_COPIES_OWN_ENTRIES): "
                   "the page starts with the sample person and says why.")
    click.echo(f"#{issue}, version {version.number}: building the copy")
    try:
        _build(version, click.echo)
    except click.ClickException:
        version.state = "failed"
        db.session.commit()
        raise
    told = fix_requests.announce(version)
    click.echo(f"#{issue}, version {version.number}: offered. "
               f"{told} {'person' if told == 1 else 'people'} told.")
    if told < len(rows):
        click.echo("Not tied to an account yet: the person is told when "
                   "they next open Loore.")


@fix_requests_command.command("withdraw")
@issue_option
@with_appcontext
def withdraw_command(issue):
    _on()
    rows = _rows(issue)
    version = fix_requests.current_version(rows[0])
    if version is None:
        raise click.ClickException(f"No version of #{issue} is offered.")
    version.state = "withdrawn"
    for row in rows:
        if row.state in ("ready", "accepted"):
            fix_requests.set_state(row, "building")
        fix_requests.unsay(row)
    db.session.commit()
    click.echo(f"#{issue}: version {version.number} withdrawn.")


@fix_requests_command.command("same-as")
@issue_option
@click.option("--as", "other", type=int, required=True)
@with_appcontext
def same_as_command(issue, other):
    _on()
    if issue == other:
        raise click.ClickException("--issue and --as are the same number.")
    rows = _rows(issue)
    there = FixRequest.query.filter_by(issue_number=other).order_by(
        FixRequest.id).all()
    if not there:
        _follow_unasked(rows, issue, other)
        return
    target = there[0]
    for row in rows:
        row.issue_number = other
        fix_requests.set_state(row, target.state, target.reason)
        # As it is for the one who asked first: since when, and where.
        row.state_at, row.on_github = target.state_at, target.on_github
        if row.state in ("released", "live"):
            row.platform = target.platform
        if row.state == "accepted":     # their own word, not the other's
            row.state = "ready"
    if any(r.shows_name for r in there + rows):
        # Nobody's answer is written under an issue with a name on it: it
        # would be read as that person's. Kept with every request, so that
        # it holds also when the named account is deleted.
        for row in there + rows:
            row.shows_name = True
    db.session.commit()
    tell = {"ready": fix_requests.tell_ready,
            "live": fix_requests.tell_live,
            "declined": fix_requests.tell_declined}.get(rows[0].state)
    for row in rows:
        if tell:
            tell(row)
    click.echo(f"#{issue} follows #{other} ({rows[0].state}).")


def _follow_unasked(rows, issue, other):
    """#other is an issue that nobody filed from Loore: its requests are
    the first to follow it, and keep their state."""
    res = _issue_on_github(other)
    if not res.ok:
        raise click.ClickException(
            f"#{other}: GitHub answered {res.status_code}. Nothing changed.")
    there = res.json()
    if any(label["name"].startswith("loore:")
           for label in there.get("labels") or []):
        raise click.ClickException(
            f"#{other} was filed from Loore before the setting was on. "
            f"First: flask fix-requests import-old --issue {other}")
    if there.get("state") != "open":
        raise click.ClickException(
            f"#{other} is closed already, so nothing would be heard of it. "
            f"Offer a version for #{issue}, or close it with --reason.")
    for row in rows:
        row.issue_number, row.on_github = other, None
    db.session.commit()
    click.echo(f"#{issue} follows #{other} ({rows[0].state}).")


@fix_requests_command.command("close")
@issue_option
@click.option("--reason", required=True, help="the person reads it")
@with_appcontext
def close_command(issue, reason):
    _on()
    if not reason.strip():
        raise click.ClickException("The person is told why: --reason.")
    rows = _rows(issue)
    for row in rows:
        fix_requests.set_state(row, "declined", reason.strip())
    db.session.commit()
    for row in rows:
        fix_requests.tell_declined(row)
    click.echo(f"#{issue}: not being built.")


def _issue_on_github(number):
    config = current_app.config
    return requests.get(
        f"https://api.github.com/repos/{config.get('GITHUB_REPO')}"
        f"/issues/{number}",
        headers={"Authorization": f"token {config.get('GITHUB_TOKEN')}"},
        timeout=10)


def _head_of(pull):
    """The commit the pull request ends at now, or None when GitHub does
    not say."""
    config = current_app.config
    repo, token = config.get("GITHUB_REPO"), config.get("GITHUB_TOKEN")
    if not (pull and repo and token):
        return None
    try:
        res = requests.get(
            f"https://api.github.com/repos/{repo}/pulls/{int(pull)}",
            headers={"Authorization": f"token {token}"}, timeout=10)
        return res.json()["head"]["sha"] if res.ok else None
    except (requests.RequestException, KeyError, ValueError, TypeError):
        return None


@fix_requests_command.command("accepted")
@json_option
@with_appcontext
def accepted_command(as_json):
    _on()
    items = []
    rows = FixRequest.query.filter_by(state="accepted").order_by(
        FixRequest.issue_number, FixRequest.id).all()
    for issue in sorted({r.issue_number for r in rows}):
        mine = [r for r in rows if r.issue_number == issue]
        version = fix_requests.current_version(mine[0])
        if version is None:
            continue
        head = _head_of(version.pull_number)
        everybody = FixRequest.query.filter_by(issue_number=issue).all()
        said = [a for r in everybody for a in r.answers
                if a.version_id == version.id]
        items.append({
            "issue": issue, "title": mine[0].title,
            "pull": version.pull_number, "version": version.number,
            "commit": version.commit, "changed": version.changed,
            "pull_ends_at": head,
            "same_as_tried": None if head is None
            else head == version.commit,
            "say_it_works": len(mine), "asked": len(everybody),
            "refused": fix_requests.alarms_of(version),
            "said": [{"answer": a.answer, "text": a.get_content(),
                      "at": _day(a.created_at)}
                     for a in sorted(said, key=lambda a: a.id)]})

    def line(i):
        moved = {
            None: "GitHub did not say whether the pull request has changed "
                  "since.",
            True: "The pull request ends at the commit that was tried.",
            False: "THE PULL REQUEST HAS CHANGED SINCE: it ends at "
                   f"{(i['pull_ends_at'] or '')[:12]}.",
        }[i["same_as_tried"]]
        out = [f"#{i['issue']}  {i['title']}",
               f"    pull request {i['pull'] or '(none named)'}, version "
               f"{i['version']}, commit {i['commit'][:12]}",
               f"    {moved}",
               f"    {i['say_it_works']} of {i['asked']} who asked say it "
               "works.",
               f"    What changed: {i['changed']}"]
        for s in i["said"]:
            word = "works" if s["answer"] == "works" else "not yet"
            out.append(f"    {s['at']}, {word}: {s['text'] or '(no words)'}")
        return "\n".join(out) + _refused(i, "    ")

    _print(items, as_json, line, "Nothing waits for you.")


@fix_requests_command.command("import-old")
@click.option("--issue", "issues", type=int, multiple=True, required=True)
@with_appcontext
def import_old_command(issues):
    _on()
    for number in issues:
        if FixRequest.query.filter_by(filed_issue_number=number).first():
            click.echo(f"#{number}: already here.")
            continue
        res = _issue_on_github(number)
        if not res.ok:
            click.echo(f"#{number}: GitHub answered {res.status_code}.")
            continue
        issue = res.json()
        labels = {label["name"] for label in issue.get("labels") or []}
        if "loore" not in labels:
            click.echo(f"#{number}: not filed from Loore.")
            continue
        if issue.get("state") != "open":
            click.echo(f"#{number}: closed already.")
            continue
        db.session.add(FixRequest(
            issue_number=number, filed_issue_number=number,
            title=issue["title"],
            asked_at=datetime.strptime(issue["created_at"],
                                       "%Y-%m-%dT%H:%M:%SZ"),
            shows_name=any(n.startswith("loore:") for n in labels)))
        db.session.commit()
        click.echo(f"#{number}: on the list. It is tied to its account when "
                   "the person who filed it next opens Loore.")
