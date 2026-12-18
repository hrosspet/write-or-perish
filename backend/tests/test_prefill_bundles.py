"""Pre-fill bundles from the lab (#698): export on the lab, the bucket
layout, and the load on production (admin and automatic paths).

No network: storage is a local directory (LocalDirStorage), and a fake
key service stands in for KMS. Each "server" is its own sqlite file: the
lab (encryption off, as on the lab), and one or more production
databases (encryption on). Bundle parts hold 3 entries here (500 in
production), so every load spans several parts.
"""
import gzip
import json
import os
import socket
import sys
from datetime import datetime, timedelta
from unittest.mock import MagicMock

os.environ["ENCRYPTION_DISABLED"] = "true"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("TWITTER_API_KEY", "fake")
os.environ.setdefault("TWITTER_API_SECRET", "fake")
sys.modules.setdefault("celery", MagicMock())
sys.modules.setdefault("celery.utils", MagicMock())
sys.modules.setdefault("celery.utils.log", MagicMock())
sys.modules.setdefault("celery.result", MagicMock())

import pytest  # noqa: E402
from flask import Flask  # noqa: E402

for _mod in ["flask_login", "backend.models", "backend.extensions"]:
    if _mod in sys.modules and isinstance(sys.modules[_mod], MagicMock):
        del sys.modules[_mod]

import flask_login as _real_flask_login  # noqa: E402
from backend.extensions import db  # noqa: E402
import backend.models as _real_backend_models  # noqa: E402
from backend.models import (  # noqa: E402
    Node, PrefillBundleLoad, PrefillBundleNodeMap, User, UserArtifact,
    UserProfile, UserRecentContext,
)
from backend.utils import encryption  # noqa: E402
from backend.utils import prefill_bundles as pb  # noqa: E402
from backend.utils import prefill_bundle_load as pbl  # noqa: E402
from backend.utils import prefill_bundle_merge as pbm  # noqa: E402
from backend.utils.bundle_storage import (  # noqa: E402
    GCSStorage, LocalDirStorage, StorageError, storage_for,
)
from backend.scripts import load_user  # noqa: E402
from backend.scripts import prefill_bundles as cli  # noqa: E402

KMS_KEY = "projects/t/locations/l/keyRings/r/cryptoKeys/k"
# What the stand-in merge model answers: a final profile's three maps.
MERGED_PROFILE = ("# Surface Map\nmerged surface\n\n# Shadow Map\nmerged shadow"
                  "\n\n# Light Map\nmerged light\n")


# ── Servers ───────────────────────────────────────────────────────────────

def _make_app(db_path, location, enabled=True):
    from flask_login import LoginManager
    from backend.config import Config
    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{db_path}"
    app.config["SECRET_KEY"] = "test-secret"
    app.config["TESTING"] = True
    app.config["PREFILL_BUNDLE_LOCATION"] = str(location)
    app.config["PREFILL_BUNDLES_ENABLED"] = enabled
    # The profile models a normal build uses (the final merge after a load).
    app.config.update(
        DEFAULT_LLM_MODEL="claude-opus-5.5",
        SUPPORTED_MODELS=Config.SUPPORTED_MODELS,
        PROFILE_INDEPENDENT_VERSIONS=True,
        PROFILE_VERSION_MODEL_ANTHROPIC="claude-haiku-5.5",
        PROFILE_VERSION_MODEL_OPENAI="gpt-6-luna",
        PROFILE_MERGE_MODEL_ANTHROPIC="claude-opus-5.5",
        PROFILE_MERGE_MODEL_OPENAI="gpt-6.1-sol",
        PROFILE_MERGE_REASONING_EFFORT_OPENAI="",
        PROFILE_VERSION_MODEL_CROSS_PROVIDER="gpt-6-luna",
        PROFILE_MERGE_MODEL_CROSS_PROVIDER="claude-opus-5.5",
        PROFILE_MERGE_STRUCTURE="flat")
    db.init_app(app)
    login_manager = LoginManager(app)

    @login_manager.user_loader
    def _load(user_id):
        return db.session.get(User, int(user_id))

    from backend.routes.dashboard import dashboard_bp
    from backend.routes.prefill_bundles import prefill_bundles_bp
    app.register_blueprint(dashboard_bp, url_prefix="/api/dashboard")
    app.register_blueprint(prefill_bundles_bp,
                           url_prefix="/api/admin/prefill-bundles")
    with app.app_context():
        db.create_all()
    return app


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A lab app, a bucket (a directory) and a factory for production
    apps. Routes are imported fresh against the real flask_login."""
    _affected = lambda k: (  # noqa: E731
        k == "flask_login" or k.startswith("backend.routes")
        or k == "backend.models")
    saved = {k: sys.modules[k] for k in list(sys.modules) if _affected(k)}
    sys.modules["flask_login"] = _real_flask_login
    sys.modules["backend.models"] = _real_backend_models
    for k in [k for k in list(sys.modules) if k.startswith("backend.routes")]:
        del sys.modules[k]

    monkeypatch.setattr(encryption, "_wrap_dek", lambda dek: b"w:" + dek)
    monkeypatch.setattr(encryption, "_unwrap_dek", lambda w: w[2:])
    monkeypatch.setattr(pb, "MEMBER_LINES", 3)
    bucket = tmp_path / "bucket"
    bucket.mkdir()
    dispatched = []
    monkeypatch.setattr(pbl, "_dispatch",
                        lambda load_id, countdown=0: dispatched.append(load_id))
    merges = []
    monkeypatch.setattr(pbm, "_dispatch",
                        lambda load_id, countdown=0: merges.append(load_id))
    # The check before the question and the fetch of tweets (A.202):
    # recorded, run by the tests that want them (test_prefill_offer.py).
    from backend.utils import prefill_offer as po
    checks, fills = [], []
    monkeypatch.setattr(po, "_dispatch_check", checks.append)
    monkeypatch.setattr(po, "_dispatch_fill",
                        lambda offer_id, countdown=0: fills.append(offer_id))
    # Model calls: a stand-in that records each call and answers with a
    # profile; no test reaches a provider.
    import backend.llm_providers as lp
    import backend.utils.api_keys as api_keys
    calls = []

    def fake_completion(model_id, messages, api_keys_, **kw):
        calls.append({"model": model_id, "messages": messages, "kw": kw})
        if world_state.get("during"):
            world_state.pop("during")()
        if world_state.get("fail"):
            world_state["fail"] -= 1
            raise RuntimeError("provider down")
        reply = {"content": MERGED_PROFILE, "total_tokens": 5000,
                 "input_tokens": 1000, "output_tokens": 4000,
                 "model": model_id}
        reply.update(world_state.get("reply") or {})
        return reply
    world_state = {}
    monkeypatch.setattr(lp.LLMProvider, "get_completion",
                        staticmethod(fake_completion))
    monkeypatch.setattr(lp.LLMProvider, "count_tokens",
                        staticmethod(lambda model_id, messages, k: None))
    monkeypatch.setattr(api_keys, "get_api_keys_for_usage",
                        lambda *a, **k: {"anthropic": "k", "openai": "k"})

    class World:
        pass
    w = World()
    w.tmp = tmp_path
    w.bucket = bucket
    w.storage = LocalDirStorage(str(bucket))
    w.dispatched = dispatched
    w.merges = merges
    w.checks = checks
    w.fills = fills
    w.calls = calls
    w.state = world_state
    w.lab = _make_app(tmp_path / "lab.db", bucket)
    w.prod = lambda name="prod", enabled=True: _make_app(
        tmp_path / f"{name}.db", bucket, enabled)
    yield w
    for k in [k for k in list(sys.modules) if _affected(k)]:
        if k not in saved:
            del sys.modules[k]
    for k, mod in saved.items():
        sys.modules[k] = mod


def _lab_mode(monkeypatch):
    # The lab: encryption off and no key name, so nothing is decrypted.
    monkeypatch.setenv("ENCRYPTION_DISABLED", "true")
    monkeypatch.setenv("GCP_KMS_KEY_NAME", "")


def _prod_mode(monkeypatch):
    monkeypatch.setenv("ENCRYPTION_DISABLED", "false")
    monkeypatch.setenv("GCP_KMS_KEY_NAME", KMS_KEY)


T0 = datetime(2024, 1, 1, 12, 0, 0)


def _seed_lab_member(username="ca_alice", handle="alice", x_id="1001", n=7,
                     **user_kw):
    """A pre-filled lab account: n tweets (a reply chain, a continuation),
    a one-window profile set with its final merge, an intentions artifact
    and a recent context."""
    user = User(username=username, prefilled_handle=handle, twitter_id=x_id,
                approved=False, **user_kw)
    db.session.add(user)
    db.session.flush()
    nodes = []
    for i in range(n):
        node = Node(user_id=user.id, human_owner_id=user.id, node_type="user",
                    privacy_level="private", ai_usage="chat", origin="twitter",
                    provenance="prefill_ca", source_key=f"twitter:{x_id}{i:03d}",
                    token_count=5,
                    parent_id=nodes[i - 1].id if i in (2, 3) else None)
        node.set_content(f"tweet {i} by {handle}")
        node.created_at = T0 + timedelta(days=i)
        db.session.add(node)
        db.session.flush()
        nodes.append(node)
    if n > 4:
        nodes[1].continuation_node_id = nodes[4].id
    newest = T0 + timedelta(days=n - 1)
    window = UserProfile(
        user_id=user.id, generated_by="gpt-6-luna", generation_type="window",
        window_set="set-1", covers_start=None, source_data_cutoff=newest,
        source_rendered_at=newest + timedelta(hours=1), source_tokens_used=35,
        source_origin_stats={"twitter": {"nodes": n, "tokens": 35}})
    window.set_content(f"window profile of {handle}")
    window.created_at = newest + timedelta(hours=2)
    db.session.add(window)
    db.session.flush()
    final = UserProfile(
        user_id=user.id, generated_by="gpt-6.1-sol",
        generation_type="integration", window_set="set-1",
        parent_profile_id=window.id, source_data_cutoff=newest,
        source_tokens_used=35)
    final.set_content(f"final profile of {handle}")
    final.created_at = newest + timedelta(hours=3)
    db.session.add(final)
    db.session.flush()
    intentions = UserArtifact(user_id=user.id, kind="intentions",
                              title="Intentions", generated_by="gpt-6.1-sol",
                              tokens_used=100)
    intentions.set_content(f"intentions of {handle}")
    intentions.created_at = newest + timedelta(hours=4)
    db.session.add(intentions)
    rc = UserRecentContext(user_id=user.id, generated_by="gpt-6-luna",
                           profile_id=final.id)
    rc.set_content(f"recent context of {handle}")
    rc.created_at = newest + timedelta(hours=5)
    db.session.add(rc)
    db.session.commit()
    return user


SNAPSHOT = "ca-export-test-1"


def _export(world, monkeypatch, storage=None, **kw):
    _lab_mode(monkeypatch)
    if not kw.get("dry_run"):
        kw.setdefault("archive_snapshot", SNAPSHOT)
    with world.lab.app_context():
        return cli.run_export(storage or world.storage, out=lambda *_: None, **kw)


def _bundle(world, monkeypatch, **seed):
    with world.lab.app_context():
        _seed_lab_member(**seed)
    _export(world, monkeypatch)
    _prod_mode(monkeypatch)


def _entry(i, x_id="1001", **over):
    """One dumped tweet as dump_user writes it."""
    row = {"id": 100 + i, "author_username": "ca_hand", "owner_is_user": True,
           "parent_id": None, "continuation_node_id": None,
           "linked_node_id": None, "node_type": "user", "llm_model": None,
           "content": f"hand tweet {i}", "prompt": None, "prompt_key": None,
           "token_count": 4, "distributed_tokens": 0,
           "privacy_level": "private", "ai_usage": "chat",
           "source_key": f"twitter:{x_id}9{i:02d}", "origin": "twitter",
           "provenance": "prefill_ca", "tool_calls_meta": None,
           "created_at": (T0 + timedelta(days=i)).isoformat(),
           "updated_at": "2026-11-03T00:00:00", "embedding": None}
    row.update(over)
    return row


def _put_bundle(world, entries, x_id="1001", handle="hand", **header_over):
    """A bundle written by hand (members, manifest, handle index): what a
    lab-side bug or an edited file could put in the bucket."""
    header = {"format": 2, "user": {"username": "ca_hand"},
              "profiles": [{"id": 1, "content": "a drafted profile",
                            "generated_by": "gpt-6.1-sol",
                            "generation_type": "integration",
                            "created_at": "2024-02-01T00:00:00",
                            "privacy_level": "private", "ai_usage": "chat"}],
              "recent_contexts": [], "todos": [], "artifacts": []}
    header.update(header_over)
    lines = [json.dumps(header)] + [json.dumps(e) for e in entries]
    path = world.tmp / f"hand-{x_id}.jsonl.gz"
    obj = pb.write_members(iter(lines), str(path))
    world.storage.upload(pb.bundle_name(x_id), str(path))
    pb.write_manifest(world.storage, {
        "bundle_format": pb.BUNDLE_FORMAT, "dump_format": 2, "x_id": x_id,
        "handle": handle, "counts": {"nodes": len(entries)}, "object": obj})
    pb.write_handle_index(world.storage, handle, x_id)


class _Started:
    """A started load's ids (a run clears the session, so the test keeps
    no ORM rows across one)."""

    def __init__(self, load):
        self.id = load.id
        self.user_id = load.user_id
        self.origin = load.origin
        self.forced = load.forced


def _start(query, admin_id=None, **kw):
    """The admin's load; without the final merge unless a test asks."""
    kw.setdefault("merge", False)
    load, refusal = pbl.start_admin_load(query, admin_id=admin_id, **kw)
    return (_Started(load) if load is not None else None), refusal


def _run_until_done(load_id, max_runs=50, **kw):
    """Run a load to its end. Its runs clear the session (expunge_all), so
    rows the test held are detached afterwards: re-read them by id, and
    the signed-in user Flask-Login cached in ``g`` is dropped."""
    from flask import g
    try:
        for _ in range(max_runs):
            outcome = pbl.run_load(load_id, dispatch=lambda *a, **k: None, **kw)
            if outcome in ("continuing", "merging"):
                # A load waiting for its final merge: run the merge as its
                # task would (inline, once per round).
                load = db.session.get(PrefillBundleLoad, load_id)
                if load is not None and load.merge_status in ("due", "retry"):
                    pbm.run_merge(load_id, dispatch=lambda *a, **k: None)
                continue
            return outcome
        raise AssertionError("the load did not finish")
    finally:
        g.pop("_login_user", None)


def _login(client, user_id):
    from flask import g
    g.pop("_login_user", None)   # Flask-Login caches the user per app context
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True


def _snapshot(user_id):
    """The account's loaded material, independent of row ids."""
    nodes = Node.query.filter_by(human_owner_id=user_id).order_by(Node.created_at, Node.id).all()
    by_id = {n.id: n for n in nodes}

    def ref(nid):
        return by_id[nid].get_content() if nid in by_id else None
    out_nodes = sorted(
        (n.get_content(), n.source_key, n.provenance, n.origin, n.privacy_level,
         n.ai_usage, n.node_type, n.created_at, n.token_count,
         ref(n.parent_id), ref(n.continuation_node_id), n.user_id == user_id)
        for n in nodes)
    profiles = UserProfile.query.filter_by(user_id=user_id).order_by(UserProfile.id).all()
    pid = {p.id: p for p in profiles}
    out_profiles = [
        (p.get_content(), p.generated_by, p.generation_type, p.window_set,
         p.covers_start, p.source_rendered_at, p.source_data_cutoff,
         pid[p.parent_profile_id].get_content() if p.parent_profile_id in pid else None,
         p.created_at, p.privacy_level, p.ai_usage)
        for p in profiles]
    arts = [(a.kind, a.get_content(), a.generated_by, a.created_at, a.privacy_level)
            for a in UserArtifact.query.filter_by(user_id=user_id).order_by(UserArtifact.id)]
    rcs = [(r.get_content(), pid[r.profile_id].get_content() if r.profile_id in pid else None)
           for r in UserRecentContext.query.filter_by(user_id=user_id)]
    return out_nodes, out_profiles, arts, rcs


def _raw(node_id):
    return db.session.execute(db.text("SELECT content FROM node WHERE id=:i"),
                              {"i": node_id}).scalar()


def _x_user(**kw):
    """An account as an X sign-in makes it (twitter_handle is written
    only by an X sign-in or Connect X)."""
    fields = dict(username="alice", twitter_id="1001", twitter_handle="alice",
                  approved=False, last_seen_at=datetime.utcnow())
    fields.update(kw)
    user = User(**fields)
    db.session.add(user)
    db.session.commit()
    return user


def _yes(client):
    return client.put("/api/dashboard/user", json={"prefill_consent": "yes"})


# ── Storage ───────────────────────────────────────────────────────────────

def test_storage_for_reads_the_location():
    assert storage_for("") is None and storage_for(None) is None
    gcs = storage_for("gs://some-bucket/pre/fix/")
    assert isinstance(gcs, GCSStorage)
    assert gcs.bucket_name == "some-bucket" and gcs.prefix == "pre/fix"
    assert isinstance(storage_for("/tmp/x"), LocalDirStorage)
    assert isinstance(storage_for("file:///tmp/x"), LocalDirStorage)
    with pytest.raises(ValueError):
        storage_for("gs://")


def test_local_storage_round_trip_and_ranges(tmp_path):
    s = LocalDirStorage(str(tmp_path))
    assert s.read_bytes("a/b.json") is None and not s.exists("a/b.json")
    s.write_bytes("a/b.json", b"{}")
    src = tmp_path / "src.bin"
    src.write_bytes(b"0123456789")
    s.upload("a/c.gz", str(src))
    assert sorted(s.list("a")) == ["a/b.json", "a/c.gz"]
    assert s.read_range("a/c.gz", 3, 4) == b"3456"
    assert s.read_range("a/none", 0, 1) is None
    assert s.delete("a/b.json") is True and s.delete("a/b.json") is False
    with pytest.raises(ValueError):
        s.read_bytes("../escape")


class _NotFound(Exception):
    code = 404


class _FakeBlob:
    def __init__(self, store, name, calls):
        self.store, self.name, self.calls = store, name, calls

    def exists(self, **kw):
        self.calls.append(("exists", self.name, kw))
        return self.name in self.store

    def download_as_bytes(self, start=None, end=None, **kw):
        self.calls.append(("download_as_bytes", self.name, kw))
        if self.name not in self.store:
            raise _NotFound()
        data = self.store[self.name]
        return data if start is None else data[start:end + 1]

    def upload_from_filename(self, path, content_type=None, **kw):
        self.calls.append(("upload_from_filename", self.name, kw))
        with open(path, "rb") as f:
            self.store[self.name] = f.read()

    def upload_from_string(self, data, content_type=None, **kw):
        self.calls.append(("upload_from_string", self.name, kw))
        self.store[self.name] = data

    def delete(self, **kw):
        self.calls.append(("delete", self.name, kw))
        if self.name not in self.store:
            raise _NotFound()
        del self.store[self.name]


class _FakeClient:
    def __init__(self):
        self.store, self.calls = {}, []

    def bucket(self, name):
        client = self

        class _B:
            def blob(self, key):
                return _FakeBlob(client.store, key, client.calls)
        return _B()

    def list_blobs(self, bucket, prefix=None, **kw):
        self.calls.append(("list_blobs", prefix, kw))
        return [type("B", (), {"name": k})() for k in sorted(self.store)
                if prefix is None or k.startswith(prefix)]


def test_gcs_storage_reads_ranges_under_its_prefix_without_retries(tmp_path):
    """The bucket implementation, against a stand-in client: names live
    under the prefix, a part is read by its byte range, a missing object
    reads as None / False, and no call uses the library's own retry (its
    default waits up to two minutes)."""
    client = _FakeClient()
    s = GCSStorage("bkt", "pf", client=client)
    s.write_bytes("bundles/1/manifest.json", b"{}")
    assert "pf/bundles/1/manifest.json" in client.store
    src = tmp_path / "b.gz"
    src.write_bytes(b"0123456789")
    s.upload("bundles/1/bundle.jsonl.gz", str(src))
    assert list(s.list("bundles")) == ["bundles/1/bundle.jsonl.gz",
                                       "bundles/1/manifest.json"]
    assert s.read_range("bundles/1/bundle.jsonl.gz", 2, 3) == b"234"
    assert s.read_bytes("nope") is None and s.read_range("nope", 0, 1) is None
    assert s.delete("nope") is False and s.exists("nope") is False
    for name, _key, kw in client.calls:
        if name != "upload_from_filename":
            assert kw.get("retry", "unset") is None, name
            assert kw.get("timeout") <= 10, name


def test_gcs_storage_turns_every_failure_into_a_storage_error(monkeypatch):
    """Missing credentials (raised when the client is made) and timeouts
    are StorageError, so an admin route answers 502, not 500."""
    from google.auth.exceptions import DefaultCredentialsError
    import google.cloud.storage as gcs_lib

    def no_creds(*a, **k):
        raise DefaultCredentialsError("no credentials")
    monkeypatch.setattr(gcs_lib, "Client", no_creds)
    with pytest.raises(StorageError):
        GCSStorage("bkt").read_bytes("bundles/1/manifest.json")

    class Slow(_FakeClient):
        def bucket(self, name):
            raise TimeoutError("read timed out")
    with pytest.raises(StorageError):
        GCSStorage("bkt", client=Slow()).read_range("x", 0, 1)


# A stand-in service-account key file: the fields a real one has, no real
# key in it.
_KEY_INFO = {"type": "service_account", "project_id": "staging-project",
             "private_key_id": "0" * 40, "private_key": "not a key",
             "client_email": "bundles@staging-project.example",
             "client_id": "1",
             "token_uri": "https://oauth2.example.invalid/token"}


def _b64(data):
    import base64
    if not isinstance(data, bytes):
        data = json.dumps(data).encode()
    return base64.b64encode(data).decode()


@pytest.fixture
def client_factory(monkeypatch):
    """storage.Client stands in: ``made`` records how each client was
    made, by the machine's default credentials or from a key."""
    import google.cloud.storage as gcs_lib
    made, client = [], _FakeClient()
    client.store["pf/bundles/1/manifest.json"] = b"{}"

    class StubClient:
        def __new__(cls, *a, **k):
            made.append(("default", a, k))
            return client

        @classmethod
        def from_service_account_info(cls, info, *a, **k):
            made.append(("key", info, k))
            return client
    monkeypatch.setattr(gcs_lib, "Client", StubClient)
    return made


def test_gcs_storage_uses_the_key_when_one_is_set(client_factory):
    """PREFILL_BUNDLE_KEY_B64 set: the client is made from the key's info
    (its project the key's), never from the machine's credentials. A
    value wrapped over several lines, as `base64` wraps it, reads the
    same."""
    s = storage_for("gs://bkt/pf", key_b64=_b64(_KEY_INFO))
    assert s.read_bytes("bundles/1/manifest.json") == b"{}"
    assert s.exists("bundles/1/manifest.json") is True
    assert client_factory == [("key", _KEY_INFO, {})]

    client_factory.clear()
    wrapped = _b64(_KEY_INFO)
    wrapped = "\n".join(wrapped[i:i + 76] for i in range(0, len(wrapped), 76))
    GCSStorage("bkt", "pf", key_b64=f"  {wrapped}\n").read_bytes("x")
    assert client_factory == [("key", _KEY_INFO, {})]


def test_a_real_key_makes_a_client_of_the_keys_project():
    """With the real library and a key made for the test (no network:
    making a client calls nothing): the client signs in as the key's
    account, in the key's project."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()).decode()
    s = GCSStorage("bkt", key_b64=_b64(dict(_KEY_INFO, private_key=pem)))
    client = s._make_client()
    assert client.project == "staging-project"
    assert (client._credentials.service_account_email
            == "bundles@staging-project.example")


@pytest.mark.parametrize("key_b64", [None, "", "  \n"])
def test_gcs_storage_without_a_key_uses_the_machine_credentials(
        client_factory, key_b64):
    """Unset or empty: storage.Client() with no arguments, as before."""
    s = storage_for("gs://bkt/pf", key_b64=key_b64)
    assert s.read_bytes("bundles/1/manifest.json") == b"{}"
    assert client_factory == [("default", (), {})]


def test_every_way_of_making_the_storage_passes_the_key(client_factory):
    """The load, the admin's routes and the letters make their storage
    with configured_storage; the script with its own _storage. Both read
    PREFILL_BUNDLE_KEY_B64 beside the location."""
    key = _b64(_KEY_INFO)
    config = {"PREFILL_BUNDLE_LOCATION": "gs://bkt/pf",
              "PREFILL_BUNDLE_KEY_B64": key}
    pb.configured_storage(config).read_bytes("bundles/1/manifest.json")
    app = Flask("script")
    app.config.update(config)
    with app.app_context():
        cli._storage(None).read_bytes("bundles/1/manifest.json")
    assert client_factory == [("key", _KEY_INFO, {}), ("key", _KEY_INFO, {})]
    # A directory ignores the key.
    assert isinstance(storage_for("/tmp/x", key_b64=key), LocalDirStorage)


@pytest.mark.parametrize("key_b64", [
    "not base64 at all!",
    _b64(b"not json, the secret part"),
    _b64(["a", "list"]),
    # JSON, but not a key the library accepts (fields missing).
    _b64({"type": "service_account", "private_key": "the secret part"}),
    # Every field, but the private key is not one.
    _b64(_KEY_INFO),
])
def test_a_key_that_is_not_one_is_a_storage_error_naming_the_setting(
        key_b64):
    """The real library reads the value (no network): every bad value is
    the same StorageError, which names the setting and carries neither
    the value nor what it decodes to, in its message or in any exception
    it was raised from."""
    import traceback
    with pytest.raises(StorageError) as caught:
        GCSStorage("bkt", key_b64=key_b64).read_bytes("bundles/1/manifest.json")
    message = str(caught.value)
    assert "PREFILL_BUNDLE_KEY_B64" in message
    assert caught.value.__cause__ is None and caught.value.__context__ is None
    shown = "".join(traceback.format_exception(caught.value))
    for secret in (key_b64, "the secret part", "not a key"):
        assert secret not in shown


# ── Export on the lab ─────────────────────────────────────────────────────

def _seed_lab_population():
    alice = _seed_lab_member()
    _seed_lab_member("ca_bob", "bob", "1002", n=3)
    _seed_lab_member("ca_admin", "boss", "1003", n=2, is_admin=True)
    _seed_lab_member("ca_seen", "seen", "1004", n=2,
                     last_seen_at=datetime.utcnow())
    _seed_lab_member("ca_terms", "terms", "1005", n=2,
                     accepted_terms_at=datetime.utcnow())
    _seed_lab_member("ca_none", "none", "1006", n=2, default_ai_usage="none")
    _seed_lab_member("ca_no", "no", "1007", n=2, prefill_consent="no")
    _seed_lab_member("ca_noid", "noid", None, n=2)
    _seed_lab_member("ca_out", "out", "1009", n=2)
    noprof = User(username="ca_np", prefilled_handle="np", twitter_id="1010")
    db.session.add(noprof)
    db.session.add(User(username="organic"))
    db.session.commit()
    return alice


def test_export_dry_run_writes_nothing_and_counts_every_skip(world, monkeypatch):
    with world.lab.app_context():
        _seed_lab_population()
    pb.write_exclusion(world.storage, "1009", "protected")
    lines = []
    _lab_mode(monkeypatch)
    with world.lab.app_context():
        counts = cli.run_export(world.storage, dry_run=True, out=lines.append)
    assert counts["would_export"] == 2
    assert counts["would_export_nodes"] == 7 + 3
    for reason in ("admin", "signed_in", "ai_none", "declined", "no_x_id",
                   "excluded", "no_profile"):
        assert counts.get(f"skipped_{reason}") >= 1, reason
    assert counts["skipped_signed_in"] == 2      # a sign-in, the terms
    assert not list(world.storage.list("bundles"))
    # The summary says, per outcome, what it means and what would change it.
    assert "  skipped_no_x_id=1: no X id stored for this account; store its numeric X id " \
           "(User.twitter_id) before export: bundles are keyed by it" in lines


def test_an_address_is_no_sign_of_a_person(world, monkeypatch):
    """The lab's prepared accounts carry a placeholder address in the
    reserved ".invalid" domain; an address, placeholder or not, is no sign
    that a person used the account. Real signs are."""
    with world.lab.app_context():
        _seed_lab_member(email="alice@placeholder.invalid")
        _seed_lab_member("ca_bob", "bob", "1002", n=3, email="bob@example.com")
    counts = _export(world, monkeypatch)
    assert counts["exported"] == 2 and "skipped_signed_in" not in counts


@pytest.mark.parametrize("sign", [
    {"last_seen_at": datetime(2026, 11, 1)},
    {"accepted_terms_at": datetime(2026, 11, 1)},
    {"twitter_handle": "alice"},
    {"prefill_consent": "yes"},
    {"timezone": "Europe/Prague"},
    {"craft_mode": True},
    {"glean_enabled": False},
    {"pending_email": "alice@example.com"},
    "draft",
    "api_token",
])
def test_a_real_sign_of_a_person_keeps_the_account_on_the_lab(world, monkeypatch, sign):
    from backend.models import ApiToken, Draft
    with world.lab.app_context():
        user = _seed_lab_member(email="alice@placeholder.invalid",
                                **(sign if isinstance(sign, dict) else {}))
        if sign == "draft":
            db.session.add(Draft(user_id=user.id, content=""))
        elif sign == "api_token":
            db.session.add(ApiToken(user_id=user.id, token_hash="h" * 64,
                                    name="t", prefix="lt_"))
        db.session.commit()
    counts = _export(world, monkeypatch)
    assert counts.get("exported", 0) == 0 and counts["skipped_signed_in"] == 1


def test_external_references_on_is_no_sign_of_a_person(world, monkeypatch):
    """New accounts start with External references on while
    EXTERNAL_REFERENCES_DEFAULT_ON is on, and `flask external-references-on`
    switches it on for accounts nobody used: the switch says nothing about
    a person (Peter, 2026-12-11)."""
    with world.lab.app_context():
        _seed_lab_member(email="alice@placeholder.invalid",
                         external_content_enabled=True)
    counts = _export(world, monkeypatch)
    assert counts["exported"] == 1 and "skipped_signed_in" not in counts


def test_a_real_export_names_its_archive_snapshot(world, monkeypatch):
    """The manifest records the Community Archive export the operator
    names; a real run without one stops before writing anything."""
    with world.lab.app_context():
        _seed_lab_member()
    _lab_mode(monkeypatch)
    with world.lab.app_context(), pytest.raises(SystemExit):
        cli.run_export(world.storage, out=lambda *_: None)
    assert not list(world.storage.list("bundles"))
    _export(world, monkeypatch)
    m = json.loads(world.storage.read_bytes("bundles/1001/manifest.json"))
    assert m["archive_snapshot"] == SNAPSHOT


def test_export_writes_the_layout_with_a_contentless_manifest(world, monkeypatch):
    with world.lab.app_context():
        _seed_lab_member()
    counts = _export(world, monkeypatch)
    assert counts["exported"] == 1
    names = sorted(world.storage.list(""))
    assert names == ["bundles/1001/bundle.jsonl.gz", "bundles/1001/manifest.json",
                     "handles/alice.json"]
    raw_manifest = world.storage.read_bytes("bundles/1001/manifest.json")
    m = json.loads(raw_manifest)
    assert m["x_id"] == "1001" and m["handle"] == "alice"
    assert m["bundle_format"] == pb.BUNDLE_FORMAT and m["dump_format"] == 2
    assert m["counts"]["nodes"] == 7 and m["counts"]["profiles"] == 2
    assert m["counts"]["intentions"] == 1 and m["counts"]["recent_contexts"] == 1
    assert m["counts"]["embeddings"] == 0
    assert m["newest_entry_at"] == "2024-01-07T12:00:00Z"
    assert m["profile_generated_by"] == "gpt-6.1-sol"
    # Parts: the header alone, then 3 entries each (500 in production).
    assert [p["lines"] for p in m["object"]["members"]] == [1, 3, 3, 1]
    assert pb.manifest_problem(m, "1001") is None
    # No content in the manifest or the index.
    for text in (b"tweet", b"profile of", b"intentions of"):
        assert text not in raw_manifest
        assert text not in world.storage.read_bytes("handles/alice.json")
    local = world.tmp / "b.gz"
    local.write_bytes(world.storage.read_bytes("bundles/1001/bundle.jsonl.gz"))
    assert pb.sha256_file(str(local)) == m["object"]["sha256"]
    with gzip.open(local, "rt") as f:      # one gzip file to any reader
        lines = [json.loads(x) for x in f]
    assert len(lines) == m["object"]["lines"] == 8
    assert all(n["provenance"] == "prefill_ca" for n in lines[1:])
    assert lines[0]["profiles"][1]["window_set"] == "set-1"
    # Each part reads alone by its range.
    second = pb.read_member(world.storage, "1001", m["object"]["members"][2])
    assert [n["content"] for n in second] == ["tweet 3 by alice", "tweet 4 by alice",
                                              "tweet 5 by alice"]

    # Idempotent: a second run finds the fingerprint unchanged.
    again = _export(world, monkeypatch)
    assert again.get("exported", 0) == 0 and again["unchanged"] == 1
    # A change on the lab makes the account export again.
    with world.lab.app_context():
        u = User.query.filter_by(username="ca_alice").one()
        n = Node(user_id=u.id, human_owner_id=u.id, node_type="user",
                 privacy_level="private", ai_usage="chat", origin="twitter",
                 provenance="prefill_ca", source_key="twitter:1001999", token_count=1)
        n.set_content("a late tweet")
        db.session.add(n)
        db.session.commit()
    assert _export(world, monkeypatch, only="alice")["exported"] == 1


def test_export_reads_embeddings_with_their_entries(world, monkeypatch):
    """An account's vectors are read per batch of entries, not all at once
    (they are about 14 KB per entry), and travel in the bundle."""
    import base64
    from backend.models import NodeEmbedding
    from backend.scripts import dump_user
    with world.lab.app_context():
        u = _seed_lab_member()
        for node in Node.query.filter_by(human_owner_id=u.id):
            db.session.add(NodeEmbedding(node_id=node.id, user_id=u.id,
                                         model="text-embedding-3-small",
                                         content_hash="h", vector=b"\x00" * 8))
        db.session.commit()
    from sqlalchemy import event
    monkeypatch.setattr(dump_user, "NODE_BATCH", 3)
    queries = []

    def spy(conn, cursor, statement, params, context, many):
        if "FROM node_embedding" in statement and "vector" in statement:
            queries.append(statement)
    with world.lab.app_context():
        event.listen(db.engine, "before_cursor_execute", spy)
        try:
            counts = _export(world, monkeypatch)
        finally:
            event.remove(db.engine, "before_cursor_execute", spy)
    # One query per batch of 3 entries (7 entries: 3 batches), not one for
    # the whole account.
    assert counts["exported"] == 1 and len(queries) == 3
    m = json.loads(world.storage.read_bytes("bundles/1001/manifest.json"))
    assert m["counts"]["embeddings"] == 7
    entries = pb.read_member(world.storage, "1001", m["object"]["members"][1])
    assert base64.b64decode(entries[0]["embedding"]["vector"]) == b"\x00" * 8


def test_export_only_and_the_encryption_guard(world, monkeypatch):
    with world.lab.app_context():
        _seed_lab_member()
        _seed_lab_member("ca_bob", "bob", "1002", n=3)
    assert _export(world, monkeypatch, only="1002")["exported"] == 1
    assert world.storage.exists("bundles/1002/manifest.json")
    assert not world.storage.exists("bundles/1001/manifest.json")
    # Where content is encrypted (any server but the lab) export refuses.
    _prod_mode(monkeypatch)
    with world.lab.app_context(), pytest.raises(SystemExit):
        cli.run_export(world.storage, out=lambda *_: None)
    # The same with encryption off and a key name set: what was stored
    # encrypted earlier would be decrypted on read there.
    monkeypatch.setenv("ENCRYPTION_DISABLED", "true")
    with world.lab.app_context(), pytest.raises(SystemExit):
        cli.run_export(world.storage, out=lambda *_: None)


def test_a_deletion_before_an_account_is_written_is_kept(world, monkeypatch):
    """The export read the exclusion list, then a deletion came for an X
    id it has still to write: the check just before writing sees it."""
    with world.lab.app_context():
        _seed_lab_member()
    monkeypatch.setattr(pb, "excluded_x_ids", lambda storage: set())  # read earlier
    pb.delete_bundle(world.storage, "1001", "deletion_request")
    counts = _export(world, monkeypatch)
    assert counts.get("exported", 0) == 0 and counts["skipped_excluded"] == 1
    assert sorted(world.storage.list("")) == ["excluded/1001.json"]


def test_a_deletion_while_an_account_is_written_is_kept(world, monkeypatch):
    """A deletion made while the account's bundle is uploading: either the
    check after writing sees it and removes what was written, or the
    deletion removes it. Nothing of the person stays."""
    with world.lab.app_context():
        _seed_lab_member()

    class DeleteDuringUpload(LocalDirStorage):
        def upload(self, name, src_path, content_type="application/gzip"):
            super().upload(name, src_path, content_type)
            pb.delete_bundle(LocalDirStorage(self.root), "1001", "deletion_request")
    counts = _export(world, monkeypatch, storage=DeleteDuringUpload(str(world.bucket)))
    assert counts.get("exported", 0) == 0 and counts["skipped_excluded"] == 1
    assert sorted(world.storage.list("")) == ["excluded/1001.json"]
    # And a later run writes nothing either.
    assert _export(world, monkeypatch)["skipped_excluded"] == 1
    assert sorted(world.storage.list("")) == ["excluded/1001.json"]


def test_a_bundle_holds_only_what_a_prefill_makes(world, monkeypatch):
    """A model's reply is no pre-fill material: the lab does not export
    an account holding one."""
    with world.lab.app_context():
        alice = _seed_lab_member()
        llm = User(username="claude-opus-5", twitter_id="llm-claude-opus-5")
        db.session.add(llm)
        db.session.flush()
        reply = Node(user_id=llm.id, human_owner_id=alice.id, node_type="llm",
                     privacy_level="private", ai_usage="chat", token_count=1)
        reply.set_content("a model's reply")
        db.session.add(reply)
        db.session.commit()
    counts = _export(world, monkeypatch)
    assert counts.get("exported", 0) == 0 and counts["skipped_other_material"] == 1


def test_the_lab_does_not_export_an_unfinished_profile(world, monkeypatch):
    """A window set whose final merge never came: production would build
    it, which is a model call. Not exported."""
    with world.lab.app_context():
        alice = _seed_lab_member()
        UserProfile.query.filter_by(user_id=alice.id,
                                    generation_type="integration").delete()
        db.session.commit()
    counts = _export(world, monkeypatch)
    assert counts.get("exported", 0) == 0 and counts["skipped_unfinished_profile"] == 1


@pytest.mark.parametrize("extra", ["todo", "ai_preferences"])
def test_the_lab_does_not_export_what_production_refuses(world, monkeypatch, extra):
    """A todo list or an artifact kind no pre-fill drafts: production
    would refuse the bundle, so the lab does not write it."""
    from backend.models import UserTodo
    with world.lab.app_context():
        alice = _seed_lab_member()
        row = (UserTodo(user_id=alice.id, generated_by="m") if extra == "todo"
               else UserArtifact(user_id=alice.id, kind=extra, title=extra,
                                 generated_by="m"))
        row.set_content("x")
        db.session.add(row)
        db.session.commit()
    counts = _export(world, monkeypatch)
    assert counts.get("exported", 0) == 0 and counts["skipped_other_material"] == 1


def _node(user_id, owner_id, content, **kw):
    fields = dict(node_type="user", privacy_level="private", ai_usage="chat",
                  origin="twitter", provenance="prefill_ca", token_count=1,
                  source_key=f"twitter:x{content}")
    fields.update(kw)
    node = Node(user_id=user_id, human_owner_id=owner_id, **fields)
    node.set_content(content)
    db.session.add(node)
    db.session.flush()
    return node


def _account_queries_population():
    """Accounts whose entries sit on either column, interleaved by id: a
    clean pre-fill, entries one account wrote in another's thread, a
    model's reply in an account's thread, one entry per kind of material
    no pre-fill makes, deleted ones, a public one."""
    alice = _seed_lab_member(n=3)
    bob = _seed_lab_member("ca_bob", "bob", "1002", n=3)
    carol = _seed_lab_member("ca_carol", "carol", "1003", n=3)
    dave = _seed_lab_member("ca_dave", "dave", "1004", n=3)
    _seed_lab_member("ca_clean", "clean", "1005", n=3)
    llm = User(username="claude-opus-5", twitter_id="llm-claude-opus-5")
    db.session.add(llm)
    db.session.flush()
    # Alice wrote in Bob's thread: hers by user_id, Bob's by owner.
    _node(alice.id, bob.id, "alice in bob's thread", origin=None,
          provenance=None, source_key=None)
    _node(alice.id, alice.id, "alice public", privacy_level="public")
    _node(alice.id, alice.id, "alice deleted", origin="upload",
          deleted_at=datetime(2026, 1, 1))
    # A model's reply in Carol's thread: hers by owner only.
    _node(llm.id, carol.id, "reply to carol", node_type="llm", origin=None,
          provenance=None, source_key=None)
    # Dave: one entry per branch of "not a fetched tweet", each deleted
    # but one, so only that one counts.
    _node(dave.id, dave.id, "dave upload", origin="upload",
          deleted_at=datetime(2026, 1, 1))
    _node(dave.id, dave.id, "dave import", provenance="import",
          deleted_at=datetime(2026, 1, 1))
    _node(dave.id, dave.id, "dave no key", source_key=None)
    _seed_lab_member("ca_late", "late", "1006", n=2)   # ids after the others
    db.session.commit()


def test_account_queries_select_what_one_or_query_selects(world, monkeypatch):
    """The checks ask each column on its own (account_node_exists): the
    same accounts as the one query over both columns they replace, for
    every condition they are asked with (the lab's material check, the
    load's own-writing checks)."""
    from sqlalchemy import func, or_
    from backend.utils.privacy import PREFILL_PROVENANCES
    with world.lab.app_context():
        _account_queries_population()
        alive = Node.deleted_at.is_(None)
        condition_sets = {
            "other_material": (alive, or_(
                func.coalesce(Node.origin, "") != "twitter",
                func.coalesce(Node.provenance, "").notin_(PREFILL_PROVENANCES),
                Node.source_key.is_(None), Node.node_type != "user")),
            "own_writing": (alive, Node.node_type != "llm",
                            func.coalesce(Node.provenance, "").notin_(
                                PREFILL_PROVENANCES)),
            "unlabelled": (alive, Node.node_type != "llm",
                           Node.origin == "twitter", Node.provenance.is_(None)),
            "public": (alive, Node.privacy_level == "public"),
            "any": (alive,),
        }
        found = {}
        for name, conds in condition_sets.items():
            for user in User.query.order_by(User.id):
                one_query = db.session.query(Node.id).filter(
                    or_(Node.user_id == user.id, Node.human_owner_id == user.id),
                    *conds).first() is not None
                assert pbl.account_node_exists(user.id, *conds) == one_query, \
                    (name, user.username)
                found[(name, user.username)] = one_query
        names = lambda cond: sorted(u for (c, u), hit in found.items()  # noqa: E731
                                    if c == cond and hit)
        # The model wrote its reply: user_id is its own.
        assert names("other_material") == ["ca_alice", "ca_bob", "ca_carol",
                                           "ca_dave", "claude-opus-5"]
        assert names("public") == ["ca_alice"]
        # The material check as a whole: the same accounts.
        assert sorted(u.username for u in User.query.filter(
            User.prefilled_handle.isnot(None))
            if cli.holds_other_material(u.id)) == names("other_material")[:-1]


def test_a_dump_holds_the_same_entries_in_the_same_order(world, monkeypatch):
    """dump_user reads the account's ids per column and then the entries
    in batches by id: the entries and the order of the one query over
    both columns ordered by id, private ones or public only. (A control:
    the keyset it replaces passes it too.)"""
    from sqlalchemy import or_
    from backend.scripts import dump_user
    monkeypatch.setattr(dump_user, "NODE_BATCH", 2)
    with world.lab.app_context():
        _account_queries_population()
        for username in ("ca_alice", "ca_bob", "ca_carol", "ca_clean"):
            user = User.query.filter_by(username=username).one()
            for include_private in (True, False):
                expected = Node.query.filter(
                    or_(Node.user_id == user.id, Node.human_owner_id == user.id),
                    Node.deleted_at.is_(None))
                if not include_private:
                    expected = expected.filter(Node.privacy_level == "public")
                expected = [n.id for n in expected.order_by(Node.id)]
                out = world.tmp / f"{username}-{include_private}.jsonl"
                dump_user._run(username, str(out), include_private=include_private)
                with open(out, encoding="utf-8") as f:
                    rows = [json.loads(line) for line in f][1:]
                assert [r["id"] for r in rows] == expected, (username, include_private)
        # Not a trivial match: the cross-column entries are in.
        alice = User.query.filter_by(username="ca_alice").one()
        bob = User.query.filter_by(username="ca_bob").one()
        with open(world.tmp / "ca_bob-True.jsonl", encoding="utf-8") as f:
            bob_rows = [json.loads(line) for line in f][1:]
        assert [r["content"] for r in bob_rows
                if r["author_username"] == "ca_alice"] == ["alice in bob's thread"]
        assert len(bob_rows) == 4 and alice.id != bob.id


def test_no_account_query_over_entries_has_a_limit(world, monkeypatch):
    """A LIMIT on a query over an account's entries made Postgres scan
    the whole node table per account: it expects an early match, picks
    a scan that can stop at the first one, and with nothing to find that
    scan reads every row (or, for an ORDER BY id, walks the primary key
    to the end of the table). The export, the material check and the
    load's checks send no such query."""
    import re
    from sqlalchemy import event
    from backend.scripts import dump_user
    monkeypatch.setattr(dump_user, "NODE_BATCH", 2)
    with world.lab.app_context():
        _account_queries_population()
    statements = []

    def spy(conn, cursor, statement, params, context, many):
        if re.search(r"\bFROM node\b", statement):
            statements.append(" ".join(statement.split()))
    with world.lab.app_context():
        event.listen(db.engine, "before_cursor_execute", spy)
        try:
            counts = _export(world, monkeypatch)
            for user in User.query.filter(User.prefilled_handle.isnot(None)):
                pbl.own_writing_reason(user.id)
        finally:
            event.remove(db.engine, "before_cursor_execute", spy)
    assert counts["exported"] == 2 and counts["skipped_other_material"] == 4
    account = re.compile(r"node\.(user_id|human_owner_id) = \?")
    limited = [s for s in statements if account.search(s) and " LIMIT " in s]
    assert limited == []
    # The checks did run, one column at a time.
    for column in ("user_id", "human_owner_id"):
        assert any(s.startswith("SELECT count(node.id)")
                   and f"WHERE node.{column} = ?" in s for s in statements)


# ── Load on production ────────────────────────────────────────────────────

def test_round_trip_equals_a_direct_dump_and_load(world, monkeypatch):
    """dump -> bucket -> bundle load into a fresh database holds exactly
    what load_user.py makes from the same dump in another fresh one."""
    _bundle(world, monkeypatch)
    raw = world.tmp / "direct.jsonl"
    gz = world.tmp / "direct.jsonl.gz"
    gz.write_bytes(world.storage.read_bytes("bundles/1001/bundle.jsonl.gz"))
    with gzip.open(str(gz), "rb") as src, open(raw, "wb") as dst:
        dst.write(src.read())

    direct = world.prod("direct")
    with direct.app_context():
        load_user._run(str(raw), "alice", merge=False, create_approved=False)
        expected = _snapshot(User.query.filter_by(username="alice").one().id)

    prod = world.prod()
    with prod.app_context():
        load, refusal = _start("alice")
        assert refusal is None and load.origin == "admin"
        assert _run_until_done(load.id) == "done"
        user = User.query.filter_by(twitter_id="1001").one()
        assert user.username == "alice"
        assert _snapshot(user.id) == expected
        # Encrypted on write with this server's key (one data key per part).
        tweet = Node.query.filter_by(human_owner_id=user.id, source_key="twitter:1001000").one()
        assert _raw(tweet.id).startswith(encryption.ENCRYPTED_PREFIX_V2)
        # A window set keeps its columns.
        final = UserProfile.query.filter_by(user_id=user.id, generation_type="integration").one()
        assert final.window_set == "set-1"
        assert final.parent_profile_id == UserProfile.query.filter_by(
            user_id=user.id, generation_type="window").one().id


# Characters str.splitlines() breaks a line at besides "\n" and "\r":
# json.dumps(ensure_ascii=False) leaves the last three raw in an entry and
# escapes the others; "\r\n", "\r" and "\n" inside a text are escaped too.
LINE_BREAKERS = ["\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", " ",
                 " ", "\r\n", "\r", "\n"]


def test_entries_with_line_separators_load_unchanged(world, monkeypatch):
    """An entry holding a character str.splitlines() splits at (U+2028 in
    a tweet, say) loads byte for byte: a part is split on "\\n" only, as
    the export ends its lines, and holds as many entries as its manifest
    counts. The header (a profile) too."""
    texts = [f"tweet {i}: a{ch}b{ch}" for i, ch in enumerate(LINE_BREAKERS)]
    profile = "final profile second line \x85end"
    with world.lab.app_context():
        alice = _seed_lab_member(n=len(texts))
        nodes = Node.query.filter_by(human_owner_id=alice.id).order_by(Node.id).all()
        for node, text in zip(nodes, texts):
            node.set_content(text)
        final = UserProfile.query.filter_by(user_id=alice.id,
                                            generation_type="integration").one()
        final.set_content(profile)
        db.session.commit()
    _export(world, monkeypatch)
    _prod_mode(monkeypatch)
    m = pb.read_manifest(world.storage, "1001")
    members = m["object"]["members"]
    raw = world.storage.read_bytes(pb.bundle_name("1001"))
    for member in members:
        part = gzip.decompress(raw[member["offset"]:member["offset"] + member["length"]])
        assert part.count(b"\n") == member["lines"]
        assert len(pb.read_member(world.storage, "1001", member)) == member["lines"]
    read = [e for member in members[1:]
            for e in pb.read_member(world.storage, "1001", member)]
    assert len(read) + 1 == m["object"]["lines"] == len(texts) + 1
    assert [e["content"] for e in read] == texts
    header = pb.read_member(world.storage, "1001", members[0])[0]
    assert header["profiles"][-1]["content"] == profile

    prod = world.prod()
    with prod.app_context():
        load, refusal = _start("alice")
        assert refusal is None
        assert _run_until_done(load.id) == "done"
        user = User.query.filter_by(twitter_id="1001").one()
        loaded = Node.query.filter_by(human_owner_id=user.id).order_by(Node.created_at)
        assert [n.get_content() for n in loaded] == texts
        assert [n.get_content().encode("utf-8") for n in loaded] == \
            [t.encode("utf-8") for t in texts]
        assert UserProfile.query.filter_by(
            user_id=user.id, generation_type="integration").one().get_content() == profile


def test_a_part_is_split_on_newlines_only(world, monkeypatch):
    """A part whose lines end in "\\r\\n", or with a blank line, reads as
    its entries; one that holds fewer or more entries than its manifest
    counts is refused, since a load counts its progress by them."""
    entries = [_entry(0, content="one two"), _entry(1), _entry(2)]
    path = world.tmp / "crlf.jsonl.gz"
    lines = [json.dumps({"format": 2}) + "\r\n"] + \
        [json.dumps(e, ensure_ascii=False) + "\r\n" for e in entries]
    obj = pb.write_members(iter(lines), str(path))
    world.storage.upload(pb.bundle_name("1001"), str(path))
    assert [p["lines"] for p in obj["members"]] == [1, 3]
    assert pb.read_member(world.storage, "1001", obj["members"][1]) == entries
    assert pb.split_lines("a b\n\nc\r\n \n") == ["a b", "c"]
    with pytest.raises(pb.BundleError) as err:
        pb.read_member(world.storage, "1001", dict(obj["members"][1], lines=2))
    assert err.value.code == "format"


def test_admin_load_makes_an_account_its_owner_x_sign_in_finds(world, monkeypatch):
    _bundle(world, monkeypatch)
    prod = world.prod()
    with prod.app_context():
        load, _ = _start("1001", admin_id=7)
        assert world.dispatched == [load.id]
        assert _run_until_done(load.id) == "done"
        load = db.session.get(PrefillBundleLoad, load.id)
        assert (load.created_count, load.skipped_count) == (7, 0)
        assert load.profiles_count == 2 and load.artifacts_count == 1
        assert load.relinked_count == 3      # 2 replies, 1 continuation
        assert PrefillBundleNodeMap.query.count() == 0
        user = db.session.get(User, load.user_id)
        assert user.twitter_id == "1001"
        # The admin's load lets nobody in and sets no plan (#700's rule
        # owns that): the admin approves as for any account.
        assert user.approved is False and user.approved_at is None
        assert user.plan == "alpha"
        assert user.profile_private_read is True and user.profile_force_batch is True
        assert user.preferred_model is None     # the lab's model is not the person's
        # Safe to repeat: the same bundle is not loaded twice.
        again, refusal = pbl.start_admin_load("alice", admin_id=7)
        assert again is None and refusal[0] == "already_loaded"
        assert Node.query.filter_by(human_owner_id=user.id).count() == 7


def _person_signs(user):
    """What would tell the deletion of unclaimed pre-filled accounts
    (#685, PR #701) that a person used the account: the user-row signals
    of utils/unclaimed_accounts._COLUMN_SIGNALS (and the time zone, which
    it leaves out), and the row checks a load could trip, asserted here
    field by field as well as through that module."""
    from backend.models import (
        ApiToken, ChangelogReadState, Draft, ExternalAccount, NodeVersion,
        UsernameHistory, UserPrompt, UserTodo, APICostLog)
    checks = {
        "signed in": user.last_seen_at is not None,
        "terms": user.accepted_terms_at is not None or bool(user.accepted_terms_version),
        "signed in with X": bool(user.twitter_handle) or user.x_connected_at is not None,
        "consent": user.prefill_consent is not None or user.prefill_consent_at is not None,
        "email change": bool(user.pending_email) or bool(user.email_change_token_hash),
        "deletion asked": bool(user.account_deletion_token_hash),
        "profile models": bool(user.profile_both_providers)
        or user.profile_both_providers_answered_at is not None,
        "glean": user.glean_enabled is not None,
        "settings": bool(user.craft_mode or user.public_sharing_enabled),
        "defaults": (user.default_ai_usage or "chat") != "chat"
        or (user.default_privacy_level or "private") != "private",
        "time zone": (user.timezone or "UTC") != "UTC",
    }
    out = [k for k, v in checks.items() if v]
    uid = user.id
    own = Node.query.filter((Node.user_id == uid) | (Node.human_owner_id == uid))
    if own.filter((Node.origin.is_(None)) | (Node.origin != "twitter")
                  | (Node.provenance.notin_(("prefill_ca", "prefill_x")))).first():
        out.append("an entry of their own")
    if NodeVersion.query.join(Node, NodeVersion.node_id == Node.id).filter(
            (Node.user_id == uid) | (Node.human_owner_id == uid)).first():
        out.append("edited an entry")
    for model in (UserProfile, UserTodo, UserArtifact, UserPrompt):
        if model.query.filter(model.user_id == uid,
                              model.generated_by.in_(("user", "revert"))).first():
            out.append(f"saved {model.__name__}")
    if UserArtifact.query.filter(UserArtifact.user_id == uid,
                                 UserArtifact.updated_at.isnot(None)).first():
        out.append("saved a document")
    for model in (APICostLog, Draft, ApiToken, ChangelogReadState,
                  UsernameHistory, ExternalAccount):
        if model.query.filter(model.user_id == uid).first():
            out.append(model.__name__)
    return out


def test_an_account_made_ready_stays_recognisably_unclaimed(world, monkeypatch):
    """An account the admin made ready that nobody signed in to must still
    look unclaimed to the deletion after 90 days (#685): the load sets
    prefilled_handle and nothing a person's own action sets, not even a
    time zone or other account fields a bundle's header names, and its
    entries' updated_at is when this server stored them (the deletion
    counts from the first)."""
    _bundle(world, monkeypatch)
    _put_bundle(world, [_entry(0), _entry(1)], x_id="2001",
                user={"username": "ca_hand", "timezone": "Europe/Prague",
                      "preferred_model": "gpt-6-sol", "plan": "pro"})
    prod = world.prod()
    with prod.app_context():
        before = datetime.utcnow()
        for query in ("alice", "2001"):
            load, _ = _start(query)
            assert _run_until_done(load.id) == "done"
            user = db.session.get(User, load.user_id)
            from backend.utils.activity import sign_in_status
            assert user.prefilled_handle and sign_in_status(user) == "never"
            assert _person_signs(user) == []
            assert (user.timezone, user.preferred_model, user.plan) == ("UTC", None, "alpha")
            first_stored = db.session.query(db.func.min(Node.updated_at)).filter(
                Node.human_owner_id == user.id).scalar()
            assert first_stored >= before
            # #701's own reading: no sign of a person, and the 90 days
            # count from the load (prefilled_at, this server's clock).
            from backend.utils import unclaimed_accounts as ua
            assert ua.person_signals(user) == []
            assert user.prefilled_at is not None and user.prefilled_at >= before
            seen = ua.assess(user, datetime.utcnow(), config=prod.config)
            assert (seen.status, seen.basis) == ("waiting", "prefilled")
            assert seen.opened_at == user.prefilled_at
            assert user.id in {u.id for u in ua.candidates()}


def test_a_load_again_opens_the_account_again(world, monkeypatch):
    """Every load sets prefilled_at to now (#685: preparing an account
    again opens it again), as the admin's pre-fills and load_user.py do."""
    _bundle(world, monkeypatch)
    prod = world.prod()
    with prod.app_context():
        load, _ = _start("alice")
        assert _run_until_done(load.id) == "done"
        user = db.session.get(User, load.user_id)
        user.prefilled_at = T0
        db.session.commit()
        _put_bundle(world, [_entry(0)], x_id="1001", handle="alice")
        again, refusal = _start("1001")
        assert refusal is None
        assert _run_until_done(again.id) == "done"
        assert db.session.get(User, load.user_id).prefilled_at > T0


def test_x_api_posts_in_a_bundle_are_recorded_on_the_account(world, monkeypatch):
    """A bundle's tweets fetched through the X API (provenance prefill_x)
    stay at Chat at most, and the account gets the $0 X API pre-fill
    record once, as load_user.py writes it (#689): its derived documents
    then read as Chat at most too. A Community Archive bundle gets none."""
    from backend.models import APICostLog
    from backend.utils import dump_rows
    from backend.utils.privacy import (
        X_API_PREFILL_REQUEST, train_refused, x_api_account)
    _put_bundle(world, [_entry(0, provenance="prefill_x", ai_usage="train"),
                        _entry(1, provenance="prefill_x")], x_id="2001")
    _put_bundle(world, [_entry(0, x_id="3001")], x_id="3001", handle="other")
    _prod_mode(monkeypatch)
    prod = world.prod()
    with prod.app_context():
        load, _ = _start("2001")
        assert _run_until_done(load.id) == "done"
        uid = load.user_id
        rows = APICostLog.query.filter_by(
            user_id=uid, request_type=X_API_PREFILL_REQUEST).all()
        assert len(rows) == 1 and rows[0].cost_microdollars == 0
        assert x_api_account(uid)
        assert {n.ai_usage for n in Node.query.filter_by(human_owner_id=uid)} == {"chat"}
        profile = UserProfile.query.filter_by(user_id=uid).one()
        assert profile.ai_usage == "chat" and train_refused(profile)
        # Once per account: a later part or load writes no second record.
        assert dump_rows.record_x_api_posts(uid, "prefill_bundle") is False
        db.session.commit()
        assert APICostLog.query.filter_by(
            user_id=uid, request_type=X_API_PREFILL_REQUEST).count() == 1

        other, _ = _start("3001")
        assert _run_until_done(other.id) == "done"
        assert APICostLog.query.filter_by(user_id=other.user_id).count() == 0
        assert not x_api_account(other.user_id)


def _x_api_second_part(world, first_part, x_id="2001", **header_over):
    """A bundle whose first part (3 entries) is ``first_part`` and whose
    second part holds three tweets fetched through the X API, with an
    intentions version in the header."""
    header_over.setdefault("artifacts", [{
        "kind": "intentions", "title": "Intentions",
        "content": "intentions drafted", "generated_by": "gpt-6.1-sol",
        "created_at": "2024-02-02T00:00:00", "privacy_level": "private",
        "ai_usage": "chat"}])
    second = [_entry(3 + i, x_id=x_id, provenance="prefill_x") for i in range(3)]
    _put_bundle(world, first_part + second, x_id=x_id, **header_over)


def _documents_read_as_chat(uid):
    """The account's X API record is there, and its loaded profile and
    intentions are refused Train by it (#689)."""
    from backend.utils.privacy import train_refused, x_api_account
    profile = UserProfile.query.filter_by(user_id=uid).one()
    intentions = UserArtifact.query.filter_by(user_id=uid, kind="intentions").one()
    return (x_api_account(uid), train_refused(profile), train_refused(intentions))


def test_the_x_api_record_comes_with_the_header_when_a_no_stops_the_load(world, monkeypatch):
    """The bundle's X API posts are in its second part. A no after the
    first part stops the load before them; the profile and intentions it
    loaded read as Chat at most all the same: the record is written with
    the header, before them (#689)."""
    _x_api_second_part(world, [_entry(i, x_id="2001") for i in range(3)])
    _prod_mode(monkeypatch)
    prod = world.prod()
    with prod.app_context():
        load, _ = _start("2001")
        assert pbl.run_load(load.id, max_chunks=1) == "continuing"
        uid = load.user_id
        assert Node.query.filter_by(human_owner_id=uid).count() == 3
        db.session.query(User).filter_by(id=uid).update({"prefill_consent": "no"})
        db.session.commit()
        assert _run_until_done(load.id) == "stopped"
        assert Node.query.filter_by(human_owner_id=uid, provenance="prefill_x").count() == 0
        assert _documents_read_as_chat(uid) == (True, True, True)


def test_the_x_api_record_comes_with_the_header_when_a_part_fails(world, monkeypatch):
    """The first part is refused (an entry by another account), so the
    load fails before the part with the X API posts; the profile and
    intentions written with the header still read as Chat at most."""
    _x_api_second_part(world, [_entry(0, x_id="2001"),
                               _entry(1, x_id="2001", author_username="someone_else"),
                               _entry(2, x_id="2001")])
    _prod_mode(monkeypatch)
    prod = world.prod()
    with prod.app_context():
        load, _ = _start("2001")
        assert _run_until_done(load.id) == "failed"
        assert db.session.get(PrefillBundleLoad, load.id).error == "foreign_author"
        uid = load.user_id
        assert Node.query.filter_by(human_owner_id=uid).count() == 0
        assert _documents_read_as_chat(uid) == (True, True, True)


def test_the_x_api_record_needs_x_api_input_or_the_headers_flag(world, monkeypatch):
    """Control: a bundle with no X API input gets no record, and its
    documents may be at Train as the person sets them. The header's flag
    alone (the lab's X API record, its posts deleted there before export)
    writes the record; so does an intentions version marked as written
    from X API posts, which keeps its mark."""
    from backend.models import APICostLog
    from backend.utils.privacy import train_refused, x_api_account
    marked = [{"kind": "intentions", "title": "Intentions", "content": "drafted",
               "generated_by": "gpt-6.1-sol", "created_at": "2024-02-02T00:00:00",
               "unlicensed_input": "x_api"}]
    _put_bundle(world, [_entry(i, x_id="3001") for i in range(4)], x_id="3001",
                handle="plain")
    _put_bundle(world, [_entry(i, x_id="4001") for i in range(2)], x_id="4001",
                handle="flagged", x_api_input=True)
    _put_bundle(world, [_entry(i, x_id="5001") for i in range(2)], x_id="5001",
                handle="marked", artifacts=marked)
    _prod_mode(monkeypatch)
    prod = world.prod()
    with prod.app_context():
        plain, _ = _start("3001")
        assert _run_until_done(plain.id) == "done"
        assert APICostLog.query.filter_by(user_id=plain.user_id).count() == 0
        assert not x_api_account(plain.user_id)
        assert not train_refused(UserProfile.query.filter_by(user_id=plain.user_id).one())
        flagged, _ = _start("4001")
        assert _run_until_done(flagged.id) == "done"
        assert x_api_account(flagged.user_id)
        assert train_refused(UserProfile.query.filter_by(user_id=flagged.user_id).one())
        loaded_marked, _ = _start("5001")
        assert _run_until_done(loaded_marked.id) == "done"
        assert x_api_account(loaded_marked.user_id)
        art = UserArtifact.query.filter_by(user_id=loaded_marked.user_id).one()
        assert art.unlicensed_input == "x_api"


def test_export_says_whether_a_bundle_holds_x_api_input(world, monkeypatch):
    """The header and the manifest say it (#689): an X API tweet, or the
    lab's X API record with no such tweet left. An account whose bundle
    was exported before it said so, and that holds X API input, is
    exported again; the others stay unchanged."""
    from backend.models import APICostLog
    with world.lab.app_context():
        alice = _seed_lab_member()
        bob = _seed_lab_member("ca_bob", "bob", "1002", n=3)
        Node.query.filter_by(human_owner_id=bob.id, source_key="twitter:1002001") \
            .update({"provenance": "prefill_x"})
        db.session.commit()
        alice_id = alice.id
    assert _export(world, monkeypatch)["exported"] == 2

    def flags(x_id):
        m = json.loads(world.storage.read_bytes(f"bundles/{x_id}/manifest.json"))
        header = pb.read_member(world.storage, x_id, m["object"]["members"][0])[0]
        return m["x_api_input"], m["counts"]["x_api_entries"], header["x_api_input"]
    assert flags("1001") == (False, 0, False)
    assert flags("1002") == (True, 1, True)

    with world.lab.app_context():
        db.session.add(APICostLog(
            user_id=alice_id, model_id="x-api/timeline", request_type="x_prefill",
            input_tokens=0, output_tokens=0, cost_microdollars=0))
        db.session.commit()
    again = _export(world, monkeypatch)
    assert again["exported"] == 1 and again["unchanged"] == 1
    assert flags("1001") == (True, 0, True)


def test_a_chunked_load_resumes_after_a_killed_run(world, monkeypatch):
    """One part per step; the third run is killed mid-part (no release, as
    a SIGKILL leaves it); the beat sends it again once stale and the load
    ends exactly as an uninterrupted one."""
    _bundle(world, monkeypatch)
    prod = world.prod()
    with prod.app_context():
        load, _ = _start("alice")
        assert pbl.run_load(load.id, max_chunks=1) == "continuing"
        assert pbl.run_load(load.id, max_chunks=1) == "continuing"
        assert db.session.get(PrefillBundleLoad, load.id).nodes_done == 6

        class Killed(BaseException):
            pass
        real = pbl.dump_rows.new_node

        def dying(*a, **k):
            raise Killed()
        monkeypatch.setattr(pbl.dump_rows, "new_node", dying)
        with pytest.raises(Killed):
            pbl.run_load(load.id, max_chunks=1)
        db.session.rollback()
        monkeypatch.setattr(pbl.dump_rows, "new_node", real)
        # The dead run still holds the load until its heartbeat is stale.
        assert pbl.run_load(load.id) == "busy"
        assert pbl.stalled_load_ids() == []
        db.session.query(PrefillBundleLoad).update(
            {PrefillBundleLoad.heartbeat_at: datetime.utcnow() - timedelta(minutes=6)})
        db.session.commit()
        assert pbl.stalled_load_ids() == [load.id]
        assert _run_until_done(load.id) == "done"
        user = User.query.filter_by(twitter_id="1001").one()
        got = _snapshot(user.id)

    straight = world.prod("straight")
    with straight.app_context():
        load, _ = _start("alice")
        assert _run_until_done(load.id) == "done"
        assert _snapshot(User.query.filter_by(twitter_id="1001").one().id) == got


def test_each_part_is_read_once_by_its_range(world, monkeypatch):
    """A load reads each part by its byte range: once to check it before
    anything is written, once per pass. Never the whole object at once,
    never a part again for a later part."""
    _bundle(world, monkeypatch)
    reads = []
    real = LocalDirStorage.read_range
    monkeypatch.setattr(LocalDirStorage, "read_range",
                        lambda self, n, s, ln: reads.append((n, s)) or real(self, n, s, ln))
    monkeypatch.setattr(LocalDirStorage, "read_bytes",
                        lambda self, n, _r=LocalDirStorage.read_bytes: (
                            (_ for _ in ()).throw(AssertionError(n))
                            if n.endswith(".gz") else _r(self, n)))
    prod = world.prod()
    with prod.app_context():
        load, _ = _start("alice")
        reads.clear()
        assert _run_until_done(load.id, max_chunks=1) == "done"
    m = json.loads(world.storage.read_bytes("bundles/1001/manifest.json"))
    offsets = [p["offset"] for p in m["object"]["members"]]
    entry_parts = len(offsets) - 1
    assert all(n == "bundles/1001/bundle.jsonl.gz" for n, _ in reads)
    # verify (all parts) + header per run + each entry part twice
    # (entries, links); runs: one per part here.
    per_part = {o: sum(1 for _, s in reads if s == o) for o in offsets[1:]}
    assert all(c == 3 for c in per_part.values()), per_part
    assert len(per_part) == entry_parts


def test_runs_killed_again_and_again_stop_the_load(world, monkeypatch):
    _bundle(world, monkeypatch)
    prod = world.prod()
    with prod.app_context():
        load, _ = _start("alice")
        for _ in range(pbl.MAX_STALLED_RUNS):
            db.session.query(PrefillBundleLoad).update(
                {PrefillBundleLoad.run_token: None})
            db.session.commit()
            pbl._claim(load.id)          # a run that started and died
        db.session.query(PrefillBundleLoad).update({PrefillBundleLoad.run_token: None})
        db.session.commit()
        assert pbl.run_load(load.id) == "failed"
        assert db.session.get(PrefillBundleLoad, load.id).error == "stalled"


def test_a_checksum_mismatch_is_refused_before_anything_is_written(world, monkeypatch):
    _bundle(world, monkeypatch)
    obj = world.bucket / "bundles" / "1001" / "bundle.jsonl.gz"
    data = bytearray(obj.read_bytes())
    data[-5] ^= 0xFF          # a byte of the last part
    obj.write_bytes(bytes(data))
    prod = world.prod()
    with prod.app_context():
        load, _ = _start("alice")
        assert pbl.run_load(load.id) == "failed"
        load = db.session.get(PrefillBundleLoad, load.id)
        assert load.status == "failed" and load.error == "checksum"
        assert Node.query.filter_by(human_owner_id=load.user_id).count() == 0
        assert UserProfile.query.filter_by(user_id=load.user_id).count() == 0


def test_an_x_id_mismatch_is_refused(world, monkeypatch):
    _bundle(world, monkeypatch)
    # A manifest stored under one X id that names another.
    m = json.loads(world.storage.read_bytes("bundles/1001/manifest.json"))
    world.storage.write_bytes("bundles/2002/manifest.json", json.dumps(m).encode())
    prod = world.prod()
    with prod.app_context():
        load, refusal = _start("2002")
        assert load is None and refusal[0] == "x_id_mismatch"
        # The account loses the bundle's X id while the load runs.
        load, _ = _start("1001")
        user = db.session.get(User, load.user_id)
        user.twitter_id = None
        db.session.commit()
        assert pbl.run_load(load.id) == "failed"
        assert db.session.get(PrefillBundleLoad, load.id).error == "x_id_mismatch"
        assert Node.query.filter_by(human_owner_id=user.id).count() == 0


def test_a_handle_never_matches_an_account(world, monkeypatch):
    """An account under the bundle's handle but with another X id gets
    nothing: the admin's load opens a separate account for the X id, and
    that account's own Yes finds no bundle."""
    _bundle(world, monkeypatch)
    prod = world.prod()
    with prod.app_context():
        other = _x_user(twitter_id="3003", approved=True, prefill_consent="yes")
        other_id = other.id
        check = pbl.maybe_start_self_load(other)
        assert _run_until_done(check.id) == "no_bundle"
        load, _ = _start("alice")
        assert load.user_id != other_id
        assert db.session.get(User, load.user_id).username == "alice2"
        assert _run_until_done(load.id) == "done"
        assert Node.query.filter_by(human_owner_id=other_id).count() == 0


@pytest.mark.parametrize("field,value,code", [
    ("prefill_consent", "no", "prefill_declined"),
    ("default_ai_usage", "none", "ai_opt_out"),
])
def test_a_no_and_ai_none_are_refused_even_when_forced(world, monkeypatch, field, value, code):
    _bundle(world, monkeypatch)
    prod = world.prod()
    with prod.app_context():
        user = User(username="alice", twitter_id="1001", **{field: value})
        db.session.add(user)
        db.session.commit()
        load, refusal = _start("alice", force=True)
        assert load is None and refusal[0] == code


def test_an_owner_who_signed_in_or_wrote_is_protected_unless_forced(world, monkeypatch):
    _bundle(world, monkeypatch)
    prod = world.prod()
    with prod.app_context():
        user = User(username="alice", twitter_id="1001",
                    last_seen_at=datetime.utcnow())
        db.session.add(user)
        db.session.commit()
        load, refusal = _start("alice")
        assert load is None and refusal[0] == "signed_in"
        assert pbl.check("alice")["refusal"]["forceable"] is True
        user.last_seen_at = None
        own = Node(user_id=user.id, human_owner_id=user.id, node_type="user",
                   privacy_level="private", ai_usage="chat", token_count=1)
        own.set_content("my own entry")
        db.session.add(own)
        db.session.commit()
        load, refusal = _start("alice")
        assert load is None and refusal[0] == "own_writing"
        user_id = user.id
        load, refusal = _start("alice", force=True)
        assert refusal is None and load.forced is True
        assert _run_until_done(load.id) == "done"
        assert Node.query.filter_by(human_owner_id=user_id).count() == 8


def test_old_unlabelled_prefills_are_named_not_guessed(world, monkeypatch):
    """Tweets a production pre-fill stored before 2026-09-21 have no
    provenance: they are neither guessed to be fetched nor counted as
    the person's writing. A Yes is refused with its own reason, which the
    admin sees (#691's labelling settles them)."""
    _bundle(world, monkeypatch)
    prod = world.prod()
    with prod.app_context():
        user = _x_user(prefill_consent="yes")
        old = Node(user_id=user.id, human_owner_id=user.id, node_type="user",
                   privacy_level="private", ai_usage="chat", token_count=1,
                   origin="twitter", source_key="twitter:5")
        old.set_content("an old pre-filled tweet")
        db.session.add(old)
        db.session.commit()
        assert pbl.own_writing_reason(user.id) == "unlabelled_tweets"
        check = pbl.maybe_start_self_load(user)
        assert _run_until_done(check.id) == "refused"
        refused = PrefillBundleLoad.query.one()
        assert refused.error == "unlabelled_tweets"
        assert pbl.serialize_load(refused)["error"] == "unlabelled_tweets"
        assert pbl.check("1001")["account"]["own_writing"] == "unlabelled_tweets"


def test_no_model_and_no_network_during_a_load(world, monkeypatch):
    """The whole load, from the admin's start to done, opens no network
    connection (no model, no provider), and afterwards the profile
    pipeline has nothing to build: the loaded profile is current."""
    _bundle(world, monkeypatch)
    prod = world.prod()

    def no_network(*a, **k):
        raise AssertionError("a network connection during a bundle load")
    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)
    with prod.app_context():
        load, _ = _start("alice")
        assert _run_until_done(load.id) == "done"
        user = db.session.get(User, load.user_id)
        user.approved = True
        db.session.commit()
        from backend.tasks.profile_batch import _should_seed
        assert _should_seed(user) is False
        assert user.profile_needs_full_regen is False


def test_two_loads_into_one_account_run_one_after_the_other(world, monkeypatch):
    """Two loads started at once (a double click, or the admin and the
    person's Yes): the later one waits for the earlier, then finds every
    entry there and adds nothing twice."""
    _bundle(world, monkeypatch)
    prod = world.prod()
    with prod.app_context():
        first, _ = _start("alice")
        earlier = db.session.get(PrefillBundleLoad, first.id)
        second = PrefillBundleLoad(
            user_id=earlier.user_id, x_id="1001", handle="alice", origin="admin",
            stage="header", bundle_sha256=earlier.bundle_sha256,
            members=earlier.members, nodes_total=earlier.nodes_total,
            heartbeat_at=datetime.utcnow())
        db.session.add(second)
        db.session.commit()
        second_id = second.id
        assert pbl.run_load(second_id) == "busy"
        assert _run_until_done(first.id) == "done"
        assert _run_until_done(second_id) == "done"
        later = db.session.get(PrefillBundleLoad, second_id)
        assert (later.created_count, later.skipped_count, later.profiles_count) == (0, 7, 0)
        assert Node.query.filter_by(human_owner_id=first.user_id).count() == 7
        assert UserProfile.query.filter_by(user_id=first.user_id).count() == 2


def test_switched_off_nothing_reads_the_storage(world, monkeypatch):
    _bundle(world, monkeypatch)
    prod = world.prod(enabled=False)
    monkeypatch.setattr(LocalDirStorage, "read_bytes",
                        lambda *a: (_ for _ in ()).throw(AssertionError("read")))
    with prod.app_context():
        user = _x_user(prefill_consent="yes")
        assert pbl.maybe_start_self_load(user) is None
        assert pbl.start_admin_load("alice", admin_id=None)[1][0] == "disabled"
        assert pbl.run_load(1) == "disabled"
        assert pbl.stalled_load_ids() == []
        client = prod.test_client()
        _login(client, user.id)
        assert client.get("/api/dashboard/starting-point").get_json()["starting_point"] is None


# ── A bundle is not trusted ──────────────────────────────────────────────

def test_a_bundle_cannot_make_an_entry_public_or_trainable(world, monkeypatch):
    """Whatever the bundle says, entries are stored private, with AI usage
    at most "chat" (never "train"; a lower value stays), encrypted; so are
    the profile, recent contexts and intentions. Fields outside the
    allow-list are dropped."""
    entries = [_entry(0, privacy_level="public", ai_usage="train",
                      distributed_tokens=99, is_pinned=True, pinned_by=1),
               _entry(1, ai_usage="none")]
    _put_bundle(world, entries,
                profiles=[{"id": 1, "content": "a drafted profile",
                           "generated_by": "gpt-6.1-sol",
                           "generation_type": "integration",
                           "created_at": "2024-02-01T00:00:00",
                           "privacy_level": "public", "ai_usage": "train"}],
                recent_contexts=[{"content": "recent", "generated_by": "m",
                                  "created_at": "2024-02-02T00:00:00",
                                  "ai_usage": "train"}],
                artifacts=[{"kind": "intentions", "title": "Intentions",
                            "content": "to write", "generated_by": "m",
                            "created_at": "2024-02-03T00:00:00",
                            "privacy_level": "public", "ai_usage": "train"}])
    _prod_mode(monkeypatch)
    prod = world.prod()
    with prod.app_context():
        load, _ = _start("hand")
        assert _run_until_done(load.id) == "done"
        nodes = Node.query.filter_by(human_owner_id=load.user_id).all()
        # Never public, never more than "chat"; a "none" stays "none".
        assert sorted((n.source_key[-2:], n.privacy_level, n.ai_usage,
                       n.distributed_tokens) for n in nodes) == [
            ("00", "private", "chat", 0), ("01", "private", "none", 0)]
        assert all(_raw(n.id).startswith(encryption.ENCRYPTED_PREFIX_V2) for n in nodes)
        p = UserProfile.query.filter_by(user_id=load.user_id).one()
        a = UserArtifact.query.filter_by(user_id=load.user_id).one()
        r = UserRecentContext.query.filter_by(user_id=load.user_id).one()
        assert (p.privacy_level, p.ai_usage) == ("private", "chat")
        assert (a.privacy_level, a.ai_usage) == ("private", "chat")
        assert r.ai_usage == "chat"
        assert p.content.startswith(encryption.ENCRYPTED_PREFIX_V2)


@pytest.mark.parametrize("over", [
    {"prompt_key": "glean"},
    {"tool_calls_meta": {"calls": 1}},
    {"llm_model": "claude-opus-5"},
    {"node_type": "llm"},
    {"origin": None},
    {"provenance": "archive_upload"},
    {"source_key": None},
    {"owner_is_user": False},
    {"prompt": {"prompt_key": "textmode", "content": "You are Loore."}},
])
def test_an_entry_no_prefill_makes_is_refused_before_its_part_is_written(world, monkeypatch, over):
    entries = [_entry(0), _entry(1), _entry(2), _entry(3, **over)]
    _put_bundle(world, entries)
    _prod_mode(monkeypatch)
    prod = world.prod()
    with prod.app_context():
        load, _ = _start("hand")
        assert _run_until_done(load.id) == "failed"
        assert db.session.get(PrefillBundleLoad, load.id).error == "not_prefill"
        # The first part (3 entries) went in; the part holding it did not.
        assert Node.query.filter_by(human_owner_id=load.user_id).count() == 3


def test_an_entry_by_another_account_is_refused(world, monkeypatch):
    _put_bundle(world, [_entry(0, author_username="someone_else")])
    _prod_mode(monkeypatch)
    prod = world.prod()
    with prod.app_context():
        load, _ = _start("hand")
        assert _run_until_done(load.id) == "failed"
        assert db.session.get(PrefillBundleLoad, load.id).error == "foreign_author"


@pytest.mark.parametrize("header_over", [
    {"todos": [{"content": "a todo", "generated_by": "m"}]},
    {"artifacts": [{"kind": "ai_preferences", "content": "x", "generated_by": "m"}]},
    {"profiles": [{"id": 1, "content": "mine", "generated_by": "user",
                   "generation_type": "user"}]},
])
def test_a_header_no_prefill_makes_is_refused_before_anything_is_written(world, monkeypatch, header_over):
    _put_bundle(world, [_entry(0)], **header_over)
    _prod_mode(monkeypatch)
    prod = world.prod()
    with prod.app_context():
        load, _ = _start("hand")
        assert _run_until_done(load.id) == "failed"
        assert db.session.get(PrefillBundleLoad, load.id).error == "not_prefill"
        assert Node.query.filter_by(human_owner_id=load.user_id).count() == 0
        assert UserProfile.query.filter_by(user_id=load.user_id).count() == 0


# ── The automatic path ───────────────────────────────────────────────────

def test_a_yes_loads_the_prepared_material_and_lets_the_person_in(world, monkeypatch):
    """The Yes request does no storage work: it queues a check, and the
    background task finds the bundle, loads it and lets the person in."""
    _bundle(world, monkeypatch)
    prod = world.prod()
    with prod.app_context():
        user = _x_user()
        user_id = user.id
        client = prod.test_client()
        _login(client, user_id)
        touched = []
        for name in ("read_bytes", "read_range", "exists", "list"):
            real = getattr(LocalDirStorage, name)
            monkeypatch.setattr(LocalDirStorage, name,
                                lambda self, *a, _r=real, _n=name: touched.append(_n) or _r(self, *a))
        resp = _yes(client)
        assert resp.status_code == 200 and touched == []
        assert resp.get_json()["user"]["starting_point"]["status"] == "checking"
        assert len(world.dispatched) == 1
        assert _run_until_done(world.dispatched[0], max_chunks=1) == "done"
        state = client.get("/api/dashboard/starting-point").get_json()
        assert state["starting_point"]["status"] == "ready" and state["approved"] is True
        user = db.session.get(User, user_id)
        # The person's own account is not marked as prepared in advance
        # (A.202): it stays in the day's count of new accounts.
        assert user.prefilled_handle is None and user.prefilled_at is None
        assert user.plan == "alpha"
        # The loaded window and final, and the final merged again (#698).
        assert UserProfile.query.filter_by(user_id=user_id).count() == 3
        assert len(world.calls) == 1
        assert UserArtifact.latest_for(user_id, "intentions").get_content() == "intentions of alice"
        assert Node.query.filter_by(human_owner_id=user_id, provenance="prefill_ca").count() == 7
        load = PrefillBundleLoad.query.one()
        assert load.origin == "self" and load.approve_when_done is True
        assert load.merge_status == "done"
        # The merge ended within the wait: the merged profile is the first
        # the person reads, and no profile notice follows it (#731).
        _login(client, user_id)
        me = client.get("/api/dashboard/?profile=0").get_json()["user"]
        assert me["profile_merge_pending"] is False
        # A second Yes starts nothing new, and makes no second call.
        _yes(client)
        assert PrefillBundleLoad.query.count() == 1 and len(world.calls) == 1


def test_a_yes_after_a_no_continues_where_the_no_stopped(world, monkeypatch):
    """Yes, part of the load, No: the run stops there, links what it
    loaded, and lets nobody in (what was loaded stays, #662). Yes again:
    a new load skips what is there and loads the rest, with nothing
    twice, and lets the person in."""
    _bundle(world, monkeypatch)
    prod = world.prod()
    with prod.app_context():
        user_id = _x_user().id
        client = prod.test_client()
        _login(client, user_id)
        _yes(client)
        first = world.dispatched[-1]
        assert pbl.run_load(first, max_chunks=1) == "continuing"
        assert Node.query.filter_by(human_owner_id=user_id).count() == 3
        _login(client, user_id)
        client.put("/api/dashboard/user", json={"prefill_consent": "no"})
        assert _run_until_done(first) == "stopped"
        stopped = db.session.get(PrefillBundleLoad, first)
        assert (stopped.status, stopped.error) == ("stopped", "prefill_declined")
        assert stopped.links_done == stopped.nodes_done == 3
        assert db.session.get(User, user_id).approved is False
        reply = Node.query.filter_by(human_owner_id=user_id,
                                     source_key="twitter:1001002").one()
        assert reply.parent_id is not None       # linked though stopped
        assert client.get("/api/dashboard/starting-point").get_json()["starting_point"] is None
        assert PrefillBundleNodeMap.query.count() == 0

        _yes(client)
        second = world.dispatched[-1]
        assert second != first
        assert _run_until_done(second) == "done"
        later = db.session.get(PrefillBundleLoad, second)
        assert (later.created_count, later.skipped_count) == (4, 3)
        assert Node.query.filter_by(human_owner_id=user_id).count() == 7
        # The loaded profile versions once; the merge once, by the second
        # load (the stopped one made none: a no).
        assert UserProfile.query.filter(UserProfile.user_id == user_id,
                                        UserProfile.generated_by != "claude-opus-5.5").count() == 2
        assert len(world.calls) == 1
        assert db.session.get(User, user_id).approved is True
        # The continuation from an entry of the first load to one of the
        # second is set: an entry already there gets the links it lacks.
        first_entry = Node.query.filter_by(human_owner_id=user_id,
                                           source_key="twitter:1001001").one()
        assert first_entry.continuation_node_id == Node.query.filter_by(
            human_owner_id=user_id, source_key="twitter:1001004").one().id


def test_a_yes_after_a_failed_load_loads_again(world, monkeypatch):
    """A load that failed (the bundle was gone for a moment) does not
    block the next Yes."""
    _bundle(world, monkeypatch)
    obj = world.bucket / "bundles" / "1001" / "bundle.jsonl.gz"
    data = obj.read_bytes()
    prod = world.prod()
    with prod.app_context():
        user_id = _x_user().id
        client = prod.test_client()
        _login(client, user_id)
        _yes(client)
        first = world.dispatched[-1]
        obj.unlink()
        assert _run_until_done(first) == "failed"
        assert db.session.get(PrefillBundleLoad, first).error == "no_bundle"
        obj.write_bytes(data)
        _yes(client)
        second = world.dispatched[-1]
        assert second != first and _run_until_done(second) == "done"
        assert Node.query.filter_by(human_owner_id=user_id).count() == 7


@pytest.mark.parametrize("answer", ["no", None])
def test_a_no_or_no_answer_never_loads(world, monkeypatch, answer):
    _bundle(world, monkeypatch)
    prod = world.prod()
    with prod.app_context():
        user = _x_user()
        client = prod.test_client()
        _login(client, user.id)
        body = {"prefill_consent": answer} if answer else {"craft_mode": True}
        resp = client.put("/api/dashboard/user", json=body)
        assert resp.status_code == 200
        assert resp.get_json()["user"]["starting_point"] is None
        assert world.dispatched == [] and PrefillBundleLoad.query.count() == 0


def test_a_yes_needs_an_x_sign_in_and_a_bundle(world, monkeypatch):
    _bundle(world, monkeypatch)
    prod = world.prod()
    with prod.app_context():
        # The X id set by an admin, never proven by an X sign-in.
        unproven = _x_user(twitter_handle=None, prefill_consent="yes")
        assert pbl.maybe_start_self_load(unproven) is None
        # A proven X id the lab has no bundle for: the check finds none,
        # leaves no trace, and nothing changes.
        stranger = _x_user(username="carol", twitter_id="4004", twitter_handle="carol",
                           prefill_consent="yes")
        stranger_id = stranger.id
        check = pbl.maybe_start_self_load(stranger)
        assert pbl.starting_point(stranger_id)["status"] == "checking"
        assert _run_until_done(check.id) == "no_bundle"
        assert PrefillBundleLoad.query.count() == 0
        assert pbl.starting_point(stranger_id) is None


def test_a_yes_from_someone_with_own_writing_is_recorded_not_loaded(world, monkeypatch):
    _bundle(world, monkeypatch)
    prod = world.prod()
    with prod.app_context():
        user = _x_user(prefill_consent="yes")
        user_id = user.id
        own = Node(user_id=user.id, human_owner_id=user.id, node_type="user",
                   privacy_level="private", ai_usage="chat", token_count=1)
        own.set_content("mine")
        db.session.add(own)
        db.session.commit()
        for _ in range(2):
            check = pbl.maybe_start_self_load(db.session.get(User, user_id))
            assert _run_until_done(check.id) == "refused"
        refused = PrefillBundleLoad.query.one()
        assert (refused.status, refused.error) == ("refused", "own_writing")
        assert pbl.starting_point(user_id) is None


# ── The final merge again on production (Peter, 2026-11-13) ─────────────

def _current_profile(user_id):
    from backend.utils.profile_versions import current_profile_query
    return current_profile_query(user_id).first()


def test_a_small_model_final_is_merged_again_once_from_the_windows(world, monkeypatch):
    """The lab's final was written by a small model: one live call by the
    account's merge model (Opus 5.5 for a new person), whose input is the
    loaded window versions and the merge prompt, never a tweet. Its
    result is the account's profile; its cost is on the account."""
    from backend.models import APICostLog
    _bundle(world, monkeypatch)
    m = json.loads(world.storage.read_bytes("bundles/1001/manifest.json"))
    assert m["final_generated_by"] == "gpt-6.1-sol"
    prod = world.prod()
    with prod.app_context():
        load, _ = _start("alice", merge=True)
        assert _run_until_done(load.id) == "done"
        assert len(world.calls) == 1
        call = world.calls[0]
        assert call["model"] == "claude-opus-5.5"
        text = "\n".join(c["text"] for msg in call["messages"] for c in msg["content"])
        assert "window profile of alice" in text
        assert not any(f"tweet {i} by alice" in text for i in range(7))
        assert "final profile of alice" not in text
        current = _current_profile(load.user_id)
        assert (current.generated_by, current.generation_type) == ("claude-opus-5.5", "integration")
        assert current.window_set == "set-1"
        assert current.get_content().endswith(MERGED_PROFILE)
        cost = APICostLog.query.filter_by(user_id=load.user_id).one()
        assert (cost.model_id, cost.request_type) == ("claude-opus-5.5", "profile")
        done = db.session.get(PrefillBundleLoad, load.id)
        assert (done.merge_status, done.merge_model) == ("done", "claude-opus-5.5")


def test_a_frontier_final_makes_no_call(world, monkeypatch):
    """An account the lab merged again with the account's merge model
    (the outreach accounts) needs no call."""
    with world.lab.app_context():
        u = _seed_lab_member()
        final = UserProfile.query.filter_by(user_id=u.id, generation_type="integration").one()
        final.generated_by = "claude-opus-5.5"
        db.session.commit()
    _export(world, monkeypatch)
    _prod_mode(monkeypatch)
    prod = world.prod()
    with prod.app_context():
        load, _ = _start("alice", merge=True)
        assert _run_until_done(load.id) == "done"
        assert world.calls == []
        done = db.session.get(PrefillBundleLoad, load.id)
        assert (done.merge_status, done.merge_error) == ("skipped", "current")


def test_the_admin_option_off_makes_no_call(world, monkeypatch):
    _bundle(world, monkeypatch)
    prod = world.prod()
    with prod.app_context():
        load, _ = _start("alice", merge=False)
        assert _run_until_done(load.id) == "done"
        assert world.calls == [] and db.session.get(PrefillBundleLoad, load.id).merge_status is None


def test_a_failed_merge_lets_the_person_in_and_is_retried_and_their_edit_wins(world, monkeypatch):
    """The merge fails: after the wait the person is let in with the
    loaded profile; the merge is retried. A version the person saved
    meanwhile wins: the late merge is not saved (its cost row is)."""
    _bundle(world, monkeypatch)
    prod = world.prod()
    with prod.app_context():
        user_id = _x_user(prefill_consent="yes").id
        check_id = pbl.maybe_start_self_load(db.session.get(User, user_id)).id
        world.state["fail"] = 1
        # Run the load to the merge; the first merge attempt fails.
        for _ in range(10):
            out = pbl.run_load(check_id, dispatch=lambda *a, **k: None)
            if out == "merging":
                break
        assert pbm.run_merge(check_id, dispatch=lambda *a, **k: None) == "retry"
        assert pbl.starting_point(user_id)["status"] == "preparing"
        # The wait is over: the person is let in with the loaded profile.
        db.session.query(PrefillBundleLoad).update(
            {PrefillBundleLoad.merge_started_at: datetime.utcnow() - timedelta(minutes=4)})
        db.session.commit()
        assert pbl.run_load(check_id, dispatch=lambda *a, **k: None) == "done"
        assert db.session.get(User, user_id).approved is True
        assert _current_profile(user_id).generated_by == "gpt-6.1-sol"
        assert pbl.starting_point(user_id)["status"] == "ready"
        # The person edits their profile while the retry runs: the merge
        # lands after the edit and is not saved (its cost row is).

        def edit_now():
            edit = UserProfile(user_id=user_id, generated_by="user", generation_type="user")
            edit.set_content("my own words")
            db.session.add(edit)
            db.session.commit()
        world.state["during"] = edit_now
        assert pbm.run_merge(check_id, dispatch=lambda *a, **k: None) == "superseded"
        assert len(world.calls) == 2
        assert _current_profile(user_id).get_content() == "my own words"
        assert db.session.get(PrefillBundleLoad, check_id).merge_attempts == 2
        # An edit made before a retry: no call at all.
        db.session.query(PrefillBundleLoad).update({PrefillBundleLoad.merge_status: "retry"})
        db.session.commit()
        assert pbm.run_merge(check_id, dispatch=lambda *a, **k: None) == "skipped"
        assert db.session.get(PrefillBundleLoad, check_id).merge_error == "user_version"
        assert len(world.calls) == 2


def test_the_payload_says_a_merge_goes_on_only_after_the_person_was_let_in(world, monkeypatch):
    """#731: the user payload's profile_merge_pending starts the app's
    usual profile watcher. It is true only while the merge goes on after
    the wait let the person in: not while they wait for it, and not once
    it ended, so an app opened after the merge landed gives no notice."""
    _bundle(world, monkeypatch)
    prod = world.prod()
    with prod.app_context():
        user_id = _x_user(prefill_consent="yes").id
        client = prod.test_client()

        def merge_pending():
            _login(client, user_id)
            user = client.get("/api/dashboard/?profile=0").get_json()["user"]
            return user["profile_merge_pending"]
        check_id = pbl.maybe_start_self_load(db.session.get(User, user_id)).id
        world.state["fail"] = 1
        _to_the_merge(check_id)
        assert merge_pending() is False, "the person waits for it"
        assert pbm.run_merge(check_id, dispatch=lambda *a, **k: None) == "retry"
        assert merge_pending() is False, "still within the wait"
        db.session.query(PrefillBundleLoad).update(
            {PrefillBundleLoad.merge_started_at: datetime.utcnow() - pbm.MERGE_WAIT})
        db.session.commit()
        assert pbl.run_load(check_id, dispatch=lambda *a, **k: None) == "done"
        assert db.session.get(User, user_id).approved is True
        assert merge_pending() is True, "let in while the merge goes on"
        assert pbm.run_merge(check_id, dispatch=lambda *a, **k: None) == "done"
        assert _current_profile(user_id).generated_by == "claude-opus-5.5"
        assert merge_pending() is False, "it ended: nothing left to follow"


def test_a_merge_failing_every_time_stops_and_reports(world, monkeypatch, caplog):
    import logging
    _bundle(world, monkeypatch)
    prod = world.prod()
    with prod.app_context():
        load, _ = _start("alice", merge=True)
        world.state["fail"] = 10
        for _ in range(10):
            if pbl.run_load(load.id, dispatch=lambda *a, **k: None) == "merging":
                break
        with caplog.at_level(logging.ERROR):
            outcomes = [pbm.run_merge(load.id, dispatch=lambda *a, **k: None)
                        for _ in range(pbm.MAX_MERGE_ATTEMPTS + 1)]
        assert outcomes == ["retry", "retry", "failed", "busy"]
        assert len(world.calls) == pbm.MAX_MERGE_ATTEMPTS
        assert any("final merge failed" in r.getMessage() for r in caplog.records)


def test_no_merge_for_ai_none_or_a_no(world, monkeypatch):
    """No AI means no AI, and a no stops it: no call; the loaded profile
    stays."""
    _bundle(world, monkeypatch)
    prod = world.prod()
    with prod.app_context():
        load, _ = _start("alice", merge=True)
        for _ in range(10):
            if pbl.run_load(load.id, dispatch=lambda *a, **k: None) == "merging":
                break
        user = db.session.get(User, load.user_id)
        user.default_ai_usage = "none"
        db.session.commit()
        assert pbm.run_merge(load.id, dispatch=lambda *a, **k: None) == "skipped"
        assert db.session.get(PrefillBundleLoad, load.id).merge_error == "ai_none"
        user = db.session.get(User, load.user_id)
        user.default_ai_usage = "chat"
        user.prefill_consent = "no"
        db.session.query(PrefillBundleLoad).update({PrefillBundleLoad.merge_status: "retry"})
        db.session.commit()
        assert pbm.run_merge(load.id, dispatch=lambda *a, **k: None) == "skipped"
        assert db.session.get(PrefillBundleLoad, load.id).merge_error == "declined"
        assert world.calls == []


def test_a_reload_makes_no_second_merge(world, monkeypatch):
    """Once an account's final was merged again, a later load of a newer
    bundle (re-exported on the lab) makes no second call."""
    _bundle(world, monkeypatch)
    prod = world.prod()
    with prod.app_context():
        load, _ = _start("alice", merge=True)
        assert _run_until_done(load.id) == "done"
        assert len(world.calls) == 1
    _lab_mode(monkeypatch)
    with world.lab.app_context():
        u = User.query.filter_by(username="ca_alice").one()
        n = Node(user_id=u.id, human_owner_id=u.id, node_type="user",
                 privacy_level="private", ai_usage="chat", origin="twitter",
                 provenance="prefill_ca", source_key="twitter:1001999", token_count=1)
        n.set_content("a late tweet")
        db.session.add(n)
        db.session.commit()
    _export(world, monkeypatch, only="alice")
    _prod_mode(monkeypatch)
    with prod.app_context():
        again, refusal = _start("alice", merge=True)
        assert refusal is None
        assert _run_until_done(again.id) == "done"
        assert len(world.calls) == 1
        assert db.session.get(PrefillBundleLoad, again.id).merge_error in ("already_merged", "current")


def _to_the_merge(load_id):
    """Run a load until it waits for its final merge."""
    for _ in range(10):
        if pbl.run_load(load_id, dispatch=lambda *a, **k: None) == "merging":
            return
    raise AssertionError("the load did not reach its merge")


@pytest.mark.parametrize("reply", [
    {"content": "# Surface Map\nmerged surf", "truncated": True},
    {"content": "", "truncated": True},
    {"content": "I can't help with that.", "refused": True},
    {"content": "Here is what the windows say."},
])
def test_a_merge_whose_output_is_never_a_profile_leaves_the_account_alone(world, monkeypatch, caplog, reply):
    """Every attempt's output is cut off, refused or not a profile: the
    calls are billed and each has its cost row, but none counts toward the
    account's profile-build backoff, nothing on the account says stopped,
    the person keeps the loaded profile, and the failure is one ERROR."""
    import logging
    from backend.llm_providers import DEFAULT_MAX_OUTPUT_TOKENS
    from backend.models import APICostLog
    from backend.utils import refusal_backoff as rb
    _bundle(world, monkeypatch)
    prod = world.prod()
    with prod.app_context():
        load, _ = _start("alice", merge=True)
        world.state["reply"] = reply
        _to_the_merge(load.id)
        with caplog.at_level(logging.WARNING):
            outcomes = [pbm.run_merge(load.id, dispatch=lambda *a, **k: None)
                        for _ in range(pbm.MAX_MERGE_ATTEMPTS)]
        assert outcomes == ["retry", "retry", "failed"]
        assert len(world.calls) == pbm.MAX_MERGE_ATTEMPTS
        # A normal final merge's output bound (profile_windows._request).
        assert {c["kw"]["max_tokens"] for c in world.calls} == {DEFAULT_MAX_OUTPUT_TOKENS}
        errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
        assert len(errors) == 1 and "final merge failed" in errors[0].getMessage()
        user = db.session.get(User, load.user_id)
        assert user.profile_seed_error is None
        assert rb.profile_backoff_state(user.id) == (0, None, False)
        assert rb.profile_in_backoff(user.id) is False
        rows = APICostLog.query.filter_by(user_id=user.id).all()
        assert len(rows) == pbm.MAX_MERGE_ATTEMPTS
        assert {(r.request_type, r.request_ref) for r in rows} == {(pbm.UNUSED_OUTPUT_REQUEST_TYPE, None)}
        assert pbm.UNUSED_OUTPUT_REQUEST_TYPE not in rb.PROFILE_REQUEST_TYPES
        assert _current_profile(user.id).generated_by == "gpt-6.1-sol"
        done = db.session.get(PrefillBundleLoad, load.id)
        assert done.merge_status == "failed" and done.merge_error.startswith("output: ")


def test_an_openai_merge_sends_its_batch_requests_reasoning_effort(world, monkeypatch):
    """A set of more than one window is merged by the provider's merge
    model; for OpenAI the live call sends the reasoning effort its batch
    request would, and the same output bound."""
    from backend.llm_providers import DEFAULT_MAX_OUTPUT_TOKENS
    from backend.tasks import profile_windows as pw
    with world.lab.app_context():
        u = _seed_lab_member()
        final = UserProfile.query.filter_by(user_id=u.id, generation_type="integration").one()
        final.generated_by = "gpt-6-luna"
        db.session.commit()
    _export(world, monkeypatch)
    _prod_mode(monkeypatch)
    # The models of a pass over more than one window (pass_models).
    monkeypatch.setattr(pw, "pass_models",
                        lambda user, state, base, cross: pw.profile_models_for(user, cross=cross))
    prod = world.prod()
    prod.config["PROFILE_MERGE_REASONING_EFFORT_OPENAI"] = "high"
    with prod.app_context():
        load, _ = _start("alice", merge=True)
        _to_the_merge(load.id)
        user = db.session.get(User, load.user_id)
        user.preferred_model = "gpt-6-astra"
        db.session.commit()
        assert pbm.run_merge(load.id, dispatch=lambda *a, **k: None) == "done"
        (call,) = world.calls
        assert call["model"] == "gpt-6.1-sol"
        assert call["kw"]["reasoning_effort"] == "high"
        assert call["kw"]["max_tokens"] == DEFAULT_MAX_OUTPUT_TOKENS


def test_a_first_sign_in_before_the_merge_call_keeps_it_on_the_own_provider(
        world, monkeypatch):
    """Peter, 2026-12-14: an account the admin made ready that nobody has
    used is merged by Opus 5.5, his choice, also on a server whose default
    model is another provider's. When its first sign-in comes between the
    choice of the model and the call, nothing goes to Anthropic: the
    attempt is retried with the models of the person's own provider."""
    from backend.tasks import profile_windows as pw
    with world.lab.app_context():
        u = _seed_lab_member()
        final = UserProfile.query.filter_by(user_id=u.id, generation_type="integration").one()
        final.generated_by = "gpt-6-luna"       # a small model's final
        db.session.commit()
    _export(world, monkeypatch)
    _prod_mode(monkeypatch)
    monkeypatch.setattr(pw, "pass_models",
                        lambda user, state, base, cross: pw.profile_models_for(user, cross=cross))
    prod = world.prod()
    prod.config["DEFAULT_LLM_MODEL"] = "gpt-6.2-astra"
    with prod.app_context():
        load, _ = _start("alice", merge=True)
        _to_the_merge(load.id)
        user = db.session.get(User, load.user_id)
        assert user.profile_private_read is True        # the load's mark
        assert pw.prepared_and_unused(user) is True
        real = pw.merge_over_cap

        def sign_in_then_count(*a, **k):
            db.session.execute(User.__table__.update().where(
                User.__table__.c.id == load.user_id).values(
                last_seen_at=datetime.utcnow()))
            db.session.commit()
            return real(*a, **k)
        monkeypatch.setattr(pw, "merge_over_cap", sign_in_then_count)
        assert pbm.run_merge(load.id, dispatch=lambda *a, **k: None) == "retry"
        assert world.calls == []
        monkeypatch.setattr(pw, "merge_over_cap", real)
        assert pbm.run_merge(load.id, dispatch=lambda *a, **k: None) == "done"
        (call,) = world.calls
        assert call["model"] == "gpt-6.1-sol"


def test_an_unused_account_is_merged_by_opus_whatever_the_default_model(
        world, monkeypatch):
    """The same account with nobody signing in: Opus 5.5 merges it, not
    the merge model of the default model's provider."""
    from backend.tasks import profile_windows as pw
    with world.lab.app_context():
        u = _seed_lab_member()
        final = UserProfile.query.filter_by(user_id=u.id, generation_type="integration").one()
        final.generated_by = "gpt-6-luna"
        db.session.commit()
    _export(world, monkeypatch)
    _prod_mode(monkeypatch)
    monkeypatch.setattr(pw, "pass_models",
                        lambda user, state, base, cross: pw.profile_models_for(user, cross=cross))
    prod = world.prod()
    prod.config["DEFAULT_LLM_MODEL"] = "gpt-6.2-astra"
    with prod.app_context():
        load, _ = _start("alice", merge=True)
        _to_the_merge(load.id)
        assert pbm.run_merge(load.id, dispatch=lambda *a, **k: None) == "done"
        (call,) = world.calls
        assert call["model"] == "claude-opus-5.5"


def _stop_account(user_id, how):
    """The account deactivated by an admin (routes/admin.toggle_user_status),
    deleted, or held by a waiting account deletion."""
    from backend.models import UserDataPurge
    user = db.session.get(User, user_id)
    now = datetime.utcnow()
    if how == "blocked":
        user.approved = False
        user.deactivated_at = now
    elif how == "deleted":
        user.deleted_at = now
    else:
        db.session.add(UserDataPurge(
            user_id=user_id, source="self", scope="all", delete_account=True,
            status="scheduled", requested_at=now,
            scheduled_for=now + timedelta(days=30)))
    db.session.commit()


def _watch_storage(monkeypatch):
    touched = []
    for name in ("read_bytes", "read_range", "exists", "list"):
        real = getattr(LocalDirStorage, name)
        monkeypatch.setattr(LocalDirStorage, name,
                            lambda self, *a, _r=real, _n=name: touched.append(_n) or _r(self, *a))
    return touched


def test_a_deactivated_accounts_yes_loads_nothing(world, monkeypatch):
    """The approval gate lets a deactivated account's Yes through: the
    answer is saved, and nothing is queued or read."""
    _bundle(world, monkeypatch)
    prod = world.prod()
    with prod.app_context():
        user_id = _x_user().id
        _stop_account(user_id, "blocked")
        client = prod.test_client()
        _login(client, user_id)
        touched = _watch_storage(monkeypatch)
        resp = _yes(client)
        assert resp.status_code == 200
        assert db.session.get(User, user_id).prefill_consent == "yes"
        assert world.dispatched == [] and PrefillBundleLoad.query.count() == 0
        assert touched == [] and world.calls == []


@pytest.mark.parametrize("how", ["blocked", "deleted", "held"])
def test_no_load_for_an_account_deactivated_deleted_or_held(world, monkeypatch, how):
    """Deactivated, deleted or in its deletion grace: nothing is queued at
    the Yes; a check queued before the account was stopped is removed
    before it reads storage."""
    _bundle(world, monkeypatch)
    prod = world.prod()
    with prod.app_context():
        user_id = _x_user(prefill_consent="yes").id
        _stop_account(user_id, how)
        assert pbl.maybe_start_self_load(db.session.get(User, user_id)) is None
        assert PrefillBundleLoad.query.count() == 0
        # Stopped after the Yes, before the check ran.
        other_id = _x_user(username="bob", twitter_id="2002", twitter_handle="bob",
                           prefill_consent="yes").id
        check_id = pbl.maybe_start_self_load(db.session.get(User, other_id)).id
        _stop_account(other_id, how)
        touched = _watch_storage(monkeypatch)
        assert pbl.run_load(check_id, dispatch=lambda *a, **k: None) == "refused"
        assert touched == [] and PrefillBundleLoad.query.count() == 0


def test_a_load_or_merge_stops_when_the_account_is_deactivated(world, monkeypatch):
    """A load under way stops before its next storage read; a merge stops
    before its model call, also when the account is deactivated while the
    merge reads its inputs."""
    from backend.tasks import profile_windows as pw
    _bundle(world, monkeypatch)
    prod = world.prod()
    with prod.app_context():
        user_id = _x_user(prefill_consent="yes").id
        check_id = pbl.maybe_start_self_load(db.session.get(User, user_id)).id
        assert pbl.run_load(check_id, dispatch=lambda *a, **k: None, max_chunks=1) == "continuing"
        _stop_account(user_id, "blocked")
        touched = _watch_storage(monkeypatch)
        assert pbl.run_load(check_id, dispatch=lambda *a, **k: None) == "failed"
        assert touched == []
        assert db.session.get(PrefillBundleLoad, check_id).error == "blocked"
        assert db.session.get(User, user_id).approved is False
    # A merge: stopped before the attempt, and between its reads and its call.
    with world.prod("prod2").app_context():
        load, _ = _start("alice", merge=True)
        _to_the_merge(load.id)
        _stop_account(load.user_id, "blocked")
        assert pbm.run_merge(load.id, dispatch=lambda *a, **k: None) == "skipped"
        assert db.session.get(PrefillBundleLoad, load.id).merge_error == "blocked"
        user = db.session.get(User, load.user_id)
        user.approved = True          # the admin's Activate
        db.session.query(PrefillBundleLoad).filter_by(id=load.id).update(
            {PrefillBundleLoad.merge_status: "retry"})
        db.session.commit()
        real_cap = pw.merge_over_cap

        def deactivated_meanwhile(*a, **k):
            _stop_account(load.user_id, "blocked")
            return real_cap(*a, **k)
        monkeypatch.setattr(pw, "merge_over_cap", deactivated_meanwhile)
        assert pbm.run_merge(load.id, dispatch=lambda *a, **k: None) == "skipped"
        assert db.session.get(PrefillBundleLoad, load.id).merge_error == "blocked"
        assert world.calls == []


def test_overlapping_merges_of_one_account_make_one_call(world, monkeypatch):
    """Two loads of one account wait for their merge at once: the second
    merge starts while the first's call is in flight, finds it under the
    account's lock and makes no call; a retry of the second after the
    first is done makes none either. A "running" merge older than
    MERGE_STALE is over (its task was killed) and no longer holds."""
    _bundle(world, monkeypatch)
    prod = world.prod()
    with prod.app_context():
        first, _ = _start("alice", merge=True)
        _to_the_merge(first.id)
        earlier = db.session.get(PrefillBundleLoad, first.id)
        now = datetime.utcnow()
        second = PrefillBundleLoad(
            user_id=earlier.user_id, x_id="1001", handle="alice", origin="self",
            stage="merge", status="running", bundle_sha256=earlier.bundle_sha256,
            members=earlier.members, merge_wanted=True, merge_status="due",
            merge_started_at=now, merge_heartbeat_at=now, heartbeat_at=now,
            created_at=now)
        db.session.add(second)
        db.session.commit()
        second_id = second.id
        outcomes = []
        world.state["during"] = lambda: outcomes.append(
            pbm.run_merge(second_id, dispatch=lambda *a, **k: None))
        assert pbm.run_merge(first.id, dispatch=lambda *a, **k: None) == "done"
        assert outcomes == ["skipped"] and len(world.calls) == 1
        later = db.session.get(PrefillBundleLoad, second_id)
        assert (later.merge_status, later.merge_error) == ("skipped", "merging_elsewhere")
        assert later.merge_attempts == 0
        db.session.query(PrefillBundleLoad).filter_by(id=second_id).update(
            {PrefillBundleLoad.merge_status: "retry"})
        db.session.commit()
        assert pbm.run_merge(second_id, dispatch=lambda *a, **k: None) == "skipped"
        assert db.session.get(PrefillBundleLoad, second_id).merge_error == "already_merged"
        assert len(world.calls) == 1
        # A claim long dead does not hold the account.
        db.session.query(PrefillBundleLoad).filter_by(id=first.id).update(
            {PrefillBundleLoad.merge_status: "running",
             PrefillBundleLoad.merge_heartbeat_at:
                 datetime.utcnow() - pbm.MERGE_STALE - timedelta(minutes=1)})
        db.session.query(PrefillBundleLoad).filter_by(id=second_id).update(
            {PrefillBundleLoad.merge_status: "due"})
        db.session.commit()
        assert pbm._claim(second_id) == "running"


def test_let_in_when_ready_with_payments_off_approves_as_activate(world, monkeypatch):
    """Payments off, #700's approval.let_in approves nobody (everyone waits
    for the admin then): the load approves a never-approved account
    itself, as the admin's Activate does, and leaves a blocked or an
    already approved account alone. The plan stays the account's."""
    from backend.utils.approval import is_blocked
    prod = world.prod()
    with prod.app_context():
        prod.config["PAYMENTS_ENABLED"] = False
        blocked = User(username="b", approved=False, deactivated_at=datetime.utcnow())
        fresh = User(username="f", approved=False)
        earlier = User(username="e", approved=True, approved_at=T0)
        db.session.add_all([blocked, fresh, earlier])
        db.session.commit()
        assert pbl.let_in_when_ready(blocked) is False and is_blocked(blocked)
        assert pbl.let_in_when_ready(fresh) is True
        assert fresh.approved is True and fresh.approved_at is not None
        assert fresh.plan == "alpha" and fresh.let_in_at is None
        assert pbl.let_in_when_ready(earlier) is False and earlier.approved_at == T0


def test_let_in_when_ready_with_payments_off_follows_the_admins_marks(world, monkeypatch):
    """Payments off: an account the admin marked as spam is not let in by
    its Yes (it waits for the admin, as before). An account the gate let
    in while payments were on, waiting again now that they are off
    (approval.waiting_again), is approved by hand as Activate approves
    it, so it does not stay on the waitlist with its starting point
    ready."""
    from backend.utils.approval import counts_as_approved, waiting_again
    prod = world.prod()
    with prod.app_context():
        prod.config["PAYMENTS_ENABLED"] = False
        spam = User(username="s", approved=False, spam=True)
        again = User(username="w", approved=True, approved_at=T0, let_in_at=T0,
                     plan="free")
        db.session.add_all([spam, again])
        db.session.commit()
        assert waiting_again(again) and not counts_as_approved(again)
        assert pbl.let_in_when_ready(spam) is False and spam.approved is False
        assert pbl.let_in_when_ready(again) is True
        assert again.let_in_at is None and again.approved_at > T0
        assert counts_as_approved(again) and not waiting_again(again)
        assert again.plan == "free"
        # Payments on, a spam-marked account is not let in by its Yes either.
        prod.config["PAYMENTS_ENABLED"] = True
        assert pbl.let_in_when_ready(spam) is False and spam.approved is False


def test_let_in_when_ready_with_payments_on_is_approval_let_in(world, monkeypatch):
    """Payments on: #700's approval.let_in, so its rules hold here too.
    The default "alpha" plan becomes "free" (the trial step follows),
    let_in_at says the admin did not do it, and a blocked or a system
    account is never let in. An account the gate let in at its first
    request is left as it is."""
    from backend.utils.approval import is_blocked
    from backend.utils.system_accounts import SYSTEM_USERNAMES
    prod = world.prod()
    with prod.app_context():
        prod.config["PAYMENTS_ENABLED"] = True
        # Accounts from before payments carry the old default plan, "alpha".
        blocked = User(username="b", approved=False, plan="alpha",
                       deactivated_at=datetime.utcnow())
        fresh = User(username="f", approved=False, plan="alpha")
        system = User(username=SYSTEM_USERNAMES[0], approved=False)
        gate = User(username="g", approved=True, approved_at=T0, let_in_at=T0,
                    plan="free")
        db.session.add_all([blocked, fresh, system, gate])
        db.session.commit()
        assert pbl.let_in_when_ready(blocked) is False and is_blocked(blocked)
        assert blocked.plan == "alpha"
        assert pbl.let_in_when_ready(fresh) is True
        assert fresh.approved is True and fresh.plan == "free"
        assert fresh.let_in_at is not None and fresh.approved_at == fresh.let_in_at
        assert pbl.let_in_when_ready(system) is False and system.approved is False
        assert pbl.let_in_when_ready(gate) is False
        assert (gate.approved_at, gate.let_in_at, gate.plan) == (T0, T0, "free")


@pytest.mark.parametrize("payments", [False, True])
def test_a_yes_lets_in_by_the_rule_of_the_payments_switch(world, monkeypatch, payments):
    """The whole automatic path for an account never let in (the test app
    has no approval gate): payments off, it is approved with its plan;
    on, #700's let_in makes the plan "free"."""
    _bundle(world, monkeypatch)
    prod = world.prod()
    with prod.app_context():
        prod.config["PAYMENTS_ENABLED"] = payments
        user_id = _x_user().id
        client = prod.test_client()
        _login(client, user_id)
        _yes(client)
        assert _run_until_done(world.dispatched[0]) == "done"
        user = db.session.get(User, user_id)
        assert user.approved is True
        assert user.plan == ("free" if payments else "alpha")
        assert (user.let_in_at is not None) is payments
        assert len(world.calls) == 1


def test_payments_on_the_final_merge_runs_for_an_account_without_a_subscription(world, monkeypatch):
    """Payments on, the gate let the person in at their first request
    (plan "free", no trial, no subscription: no billed call of their own).
    Their Yes loads the bundle and the final merge is made all the same:
    the one exemption, the prepared profile they see before a card form.
    Nothing else of the account changes."""
    from backend.utils.subscriptions import access_state, ai_replies_allowed
    _bundle(world, monkeypatch)
    prod = world.prod()
    with prod.app_context():
        prod.config["PAYMENTS_ENABLED"] = True
        let_in = datetime.utcnow()
        user_id = _x_user(approved=True, approved_at=let_in, let_in_at=let_in,
                          plan="free").id
        user = db.session.get(User, user_id)
        assert access_state(user) == "none" and not ai_replies_allowed(user)
        client = prod.test_client()
        _login(client, user_id)
        _yes(client)
        assert _run_until_done(world.dispatched[0]) == "done"
        load = PrefillBundleLoad.query.one()
        assert load.merge_status == "done" and len(world.calls) == 1
        user = db.session.get(User, user_id)
        assert (user.approved, user.plan, user.let_in_at) == (True, "free", let_in)
        assert access_state(user) == "none"
        current = UserProfile.query.filter_by(user_id=user_id).order_by(
            UserProfile.id.desc()).first()
        assert current.generated_by == "claude-opus-5.5"
        _login(client, user_id)
        state = client.get("/api/dashboard/starting-point").get_json()
        assert state["starting_point"]["status"] == "ready" and state["approved"] is True


# ── Removal and the exclusion list ───────────────────────────────────────

def test_delete_excludes_the_x_id_from_export_and_load(world, monkeypatch):
    _bundle(world, monkeypatch)
    deleted = pb.delete_bundle(world.storage, "1001", "deletion_request")
    assert sorted(deleted) == ["bundles/1001/bundle.jsonl.gz",
                               "bundles/1001/manifest.json", "handles/alice.json"]
    assert pb.exclusion(world.storage, "1001")["reason"] == "deletion_request"
    counts = _export(world, monkeypatch)
    assert counts["skipped_excluded"] == 1 and not world.storage.exists(
        "bundles/1001/manifest.json")
    # A bundle that reappeared (an old export's copy) is still not loaded.
    pb.remove_exclusion(world.storage, "1001")
    _export(world, monkeypatch)
    pb.write_exclusion(world.storage, "1001", "declined")
    _prod_mode(monkeypatch)
    prod = world.prod()
    with prod.app_context():
        assert pbl.start_admin_load("1001", admin_id=None)[1][0] == "excluded"
        user = _x_user(prefill_consent="yes")
        check = pbl.maybe_start_self_load(user)
        assert _run_until_done(check.id) == "refused"
        assert PrefillBundleLoad.query.one().error == "excluded"


def test_the_cli_delete_and_status(world, monkeypatch, capsys):
    _bundle(world, monkeypatch)
    with world.lab.app_context():
        cli.run_status(world.storage)
        cli.run_status(world.storage, "1001")
    out = capsys.readouterr().out
    assert "bundles: 1, excluded X ids: 0" in out and '"handle": "alice"' in out
    assert "tweet" not in out


# ── Admin routes ─────────────────────────────────────────────────────────

def test_admin_routes_check_start_and_follow_a_load(world, monkeypatch):
    _bundle(world, monkeypatch)
    prod = world.prod()
    with prod.app_context():
        admin = User(username="boss", is_admin=True, approved=True)
        plain = User(username="plain", approved=True)
        db.session.add_all([admin, plain])
        db.session.commit()
        client = prod.test_client()
        _login(client, plain.id)
        assert client.get("/api/admin/prefill-bundles/check?q=alice").status_code == 403
        _login(client, admin.id)
        assert client.get("/api/admin/prefill-bundles/config").get_json() == {"enabled": True}
        check = client.get("/api/admin/prefill-bundles/check?q=@alice").get_json()
        assert check["x_id"] == "1001" and check["account"]["exists"] is False
        assert check["bundle"]["counts"]["nodes"] == 7
        assert "tweet" not in json.dumps(check)
        assert client.get("/api/admin/prefill-bundles/check?q=nobody").status_code == 404
        resp = client.post("/api/admin/prefill-bundles/loads", json={"q": "alice"})
        assert resp.status_code == 202
        load_id = resp.get_json()["load"]["id"]
        _run_until_done(load_id)
        got = client.get(f"/api/admin/prefill-bundles/loads/{load_id}").get_json()["load"]
        assert got["status"] == "done" and got["created"] == 7 and got["approved"] is False
        listed = client.get("/api/admin/prefill-bundles/loads").get_json()["loads"]
        assert [ld["id"] for ld in listed] == [load_id]
        assert "tweet" not in json.dumps(listed)
        again = client.post("/api/admin/prefill-bundles/loads", json={"q": "alice"})
        assert again.status_code == 409 and again.get_json()["code"] == "already_loaded"


def test_admin_routes_answer_502_when_the_storage_fails(world, monkeypatch):
    prod = world.prod()
    with prod.app_context():
        admin = User(username="boss", is_admin=True, approved=True)
        db.session.add(admin)
        db.session.commit()
        client = prod.test_client()
        _login(client, admin.id)

        class Down(LocalDirStorage):
            def read_bytes(self, name):
                raise StorageError("storage call failed (TimeoutError)")
        monkeypatch.setattr(pb, "configured_storage", lambda config=None: Down(str(world.bucket)))
        for resp in (client.get("/api/admin/prefill-bundles/check?q=alice"),
                     client.post("/api/admin/prefill-bundles/loads", json={"q": "alice"})):
            assert resp.status_code == 502 and resp.get_json()["code"] == "storage"
