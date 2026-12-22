"""Alchemical Mode (A.230) in the account's deletions: "Delete all my
content" hides the walks and the person's own material at once, brings them
back on a restore and deletes them after its days; an erasure deletes them;
other people's walks and the chosen books stay. On the purge tests' own
world, where the database enforces foreign keys."""
from datetime import datetime

import backend.tests.test_user_purge as _base
from backend.models import (
    AlchemyPassage, AlchemyPath, AlchemySource, AlchemyStep,
)
from backend.tests.alchemy_garden import add_garden
from backend.tests.test_user_purge import _client, _db, _run_job, up
from backend.utils import alchemy as al

app = _base.app
stubs = _base.stubs
world = _base.world


def _walk(user, source, node_id):
    path = al.start_path(user, source)
    passage = AlchemyPassage.query.filter_by(
        source_id=source.id, key="s001.1").one()
    step = al.record_try(path, passage, node_id, 1, "Water.", None, None)
    _db.session.commit()
    return path.id, step.id


def _garden_world(world):
    alice, bob = world.alice, world.bob
    book, hers = add_garden(), add_garden(owner_id=alice.id)
    return {
        "book": book.id, "hers": hers.id,
        "a1": _walk(alice, book, world.ids["A1"]),
        "a2": _walk(alice, hers, world.ids["L1"]),
        "b": _walk(bob, book, world.ids["B1"])}


def test_an_erasure_takes_the_walks_and_own_material(world, stubs):
    ids = _garden_world(world)
    dry = up.purge_user_content(world.alice.id, dry_run=True)
    assert [dry[k] for k in ("alchemy_step", "alchemy_path",
                             "alchemy_passage", "alchemy_source")] == [
        2, 2, 8, 1]
    _, outcome = _run_job()
    assert outcome == "done"
    _db.session.expire_all()
    assert [s.id for s in AlchemySource.query] == [ids["book"]]
    assert AlchemyPassage.query.count() == 8
    assert [p.id for p in AlchemyPath.query] == [ids["b"][0]]
    assert [s.id for s in AlchemyStep.query] == [ids["b"][1]]


def test_delete_all_my_content_hides_restores_and_deletes(app, world, stubs,
                                                          monkeypatch):
    _base._stub_dispatch(monkeypatch, stubs)
    ids = _garden_world(world)
    alice = world.alice
    client = _client(app, alice)
    assert client.delete("/api/account/data",
                         json={"confirm": "alice"}).status_code == 202
    # A fresh start: no walk, none of their material.
    assert al.paths_of(alice.id) == []
    assert [s.id for s in AlchemySource.query] == [ids["book"]]
    new = al.start_path(alice, _db.session.get(AlchemySource, ids["book"]))
    _db.session.commit()

    assert client.post("/api/account/data/restore").status_code == 200
    assert {p.id for p in al.paths_of(alice.id)} == {
        ids["a1"][0], ids["a2"][0], new.id}

    # Asked for again, it is deleted once its days are over; what alice
    # began after that request stays.
    al.delete_path(new)
    for path in al.paths_of(alice.id):
        al.set_state(path, "ended")
    _db.session.commit()
    assert client.delete("/api/account/data",
                         json={"confirm": "alice"}).status_code == 202
    later = al.start_path(alice, _db.session.get(AlchemySource, ids["book"]))
    _db.session.commit()
    job = up.active_job(alice.id)
    job.scheduled_for = datetime(2026, 1, 1)
    _db.session.commit()
    tokens = []
    up.dispatch_due_jobs(lambda _j, t: tokens.append(t))
    assert up.run_purge_job(job.id, tokens[-1]) == "done"
    _db.session.expire_all()
    assert {p.id for p in AlchemyPath.query} == {ids["b"][0], later.id}
    assert AlchemyStep.query.count() == 1
    assert [s.id for s in AlchemySource.query] == [ids["book"]]
