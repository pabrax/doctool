"""Public demo mode: every visitor gets a private library that expires."""

import shutil
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from doctool.config import Settings
from doctool.db import Document, Task, make_session_factory
from doctool.library import purge_expired_documents
from doctool.main import create_app

from .pdfs import make_pdf


@pytest.fixture
def tmp_path(tmp_path, db_template):
    """Start from a ready database: creating one per test is slow on Windows."""
    (tmp_path / "data").mkdir()
    shutil.copy(db_template, tmp_path / "data" / "doctool.sqlite3")
    return tmp_path


COOKIE = "doctool_visitor"
API = "/api/v1"


def settings_for(tmp_path, **kw):
    return Settings(
        data_dir=tmp_path / "data",
        allowed_hosts=["testserver"],
        office_warmup=False,
        **{"visitor_libraries": True, **kw},
    )


@pytest.fixture
def app(tmp_path):
    return create_app(settings_for(tmp_path))


@pytest.fixture
def alice(app):
    with TestClient(app) as c:
        yield c


@pytest.fixture
def bob(app, alice):
    return TestClient(app)  # same running app, separate cookie jar


def upload(c, name="a.pdf"):
    r = c.post(f"{API}/documents", files={"file": (name, make_pdf(2), "application/pdf")})
    assert r.status_code == 201, r.text
    return r.json()


def new_task(c, tool="rotate", params=None):
    r = c.post(f"{API}/tasks", json={"tool": tool, "params": params or {"angle": 90}})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_a_visitor_keeps_their_library_and_others_see_nothing(alice, bob):
    doc = upload(alice)
    assert [d["id"] for d in alice.get(f"{API}/documents").json()] == [doc["id"]]
    assert bob.get(f"{API}/documents").json() == []
    upload(bob, "b.pdf")
    assert [d["name"] for d in bob.get(f"{API}/documents").json()] == ["b.pdf"]
    assert [d["name"] for d in alice.get(f"{API}/documents").json()] == ["a.pdf"]


@pytest.mark.parametrize("has_cookie", [True, False])
def test_document_and_version_routes_reject_other_visitors(alice, bob, has_cookie):
    doc = upload(alice)
    if has_cookie:
        upload(bob, "b.pdf")
    d, v = f"{API}/documents/{doc['id']}", f"{API}/versions/{doc['latest_version']['id']}"
    for url in (d, f"{d}/versions", v, f"{v}/download", f"{v}/thumbnail/1", f"{v}/pages",
                f"{v}/metadata"):
        assert alice.get(url).status_code == 200, url
        assert bob.get(url).status_code == 404, url
    assert bob.patch(d, json={"name": "stolen.pdf"}).status_code == 404
    assert bob.delete(d).status_code == 404
    assert alice.get(d).json()["name"] == "a.pdf"


def test_tasks_reject_other_visitors(alice, bob):
    doc = upload(alice)
    upload(bob, "b.pdf")
    version = {"version_id": doc["latest_version"]["id"]}
    mine = new_task(alice)
    t = f"{API}/tasks/{mine}"
    assert bob.post(f"{t}/files", files={"file": ("x.pdf", make_pdf(1))}).status_code == 404
    assert alice.post(f"{t}/files", data=version).status_code == 201
    assert bob.post(f"{t}/process", json={}).status_code == 404
    assert alice.post(f"{t}/process", json={"save_to_library": True}).status_code == 200
    assert bob.get(t).status_code == 404
    assert bob.get(f"{t}/download").status_code == 404
    assert bob.delete(t).status_code == 404
    assert alice.get(f"{t}/download").status_code == 200
    # a visitor's own task cannot pull in someone else's document
    theirs = new_task(bob)
    assert bob.post(f"{API}/tasks/{theirs}/files", data=version).status_code == 404


def test_saved_results_belong_to_the_visitor(alice, bob):
    task = new_task(alice)
    alice.post(f"{API}/tasks/{task}/files", files={"file": ("x.pdf", make_pdf(1))})
    r = alice.post(f"{API}/tasks/{task}/process", json={"save_to_library": True})
    assert r.status_code == 200, r.text
    assert len(alice.get(f"{API}/documents").json()) == 1
    assert bob.get(f"{API}/documents").json() == []


def test_cookie_is_protected_and_stored_hashed(app, alice):
    r = alice.post(f"{API}/documents", files={"file": ("a.pdf", make_pdf(1))},
                   headers={"X-Forwarded-Proto": "https"})
    header = r.headers["set-cookie"].lower()
    for flag in ("httponly", "samesite=lax", "secure", "path=/"):
        assert flag in header
    token = r.cookies[f"__Host-{COOKIE}"]  # a sibling domain cannot plant this name
    assert len(token) >= 43
    with app.state.session_factory() as db:
        assert db.query(Document).one().owner not in ("", token)


def test_page_load_sets_the_cookie_once_and_reads_do_not(tmp_path):
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text("<html></html>")
    with TestClient(create_app(settings_for(tmp_path, web_dir=web))) as c:
        # parallel reads without a cookie must not each hand out a different identity
        assert "set-cookie" not in c.get(f"{API}/documents").headers
        assert "set-cookie" in c.get("/").headers
        assert "set-cookie" not in c.get("/").headers


@pytest.mark.parametrize("forged", ["", "short", "x" * 500])
def test_malformed_cookie_is_replaced(alice, forged):
    r = alice.post(f"{API}/documents", files={"file": ("a.pdf", make_pdf(1))},
                   headers={"Cookie": f"{COOKIE}={forged}"})
    assert r.status_code == 201
    assert r.cookies[COOKIE] != forged


def test_private_responses_are_not_shared_by_caches(alice):
    doc = upload(alice)
    v = f"{API}/versions/{doc['latest_version']['id']}"
    for url in (f"{API}/documents", f"{v}/download", f"{v}/thumbnail/1"):
        cache = alice.get(url).headers["cache-control"]
        assert "public" not in cache and ("private" in cache or "no-store" in cache), url


def test_expiry_deletes_old_visitor_documents_and_files_only(app, alice):
    old, fresh = upload(alice, "old.pdf"), upload(alice, "fresh.pdf")
    blobs = app.state.blobs
    with app.state.session_factory() as db:
        # different bytes, so the two documents do not share a blob
        legacy = Document(name="legacy.pdf", tags=[], owner="",
                          created_at=datetime.now(UTC) - timedelta(days=400))
        db.add(legacy)
        doc = db.get(Document, old["id"])
        doc.created_at = datetime.now(UTC) - timedelta(hours=25)
        sha = blobs.put(b"only the old document uses this")
        doc.versions[0].sha256 = sha
        db.commit()
        assert purge_expired_documents(db, blobs, 24) == 1
        assert not blobs.exists(sha)
        names = {d.name for d in db.query(Document)}
    assert names == {"legacy.pdf", "fresh.pdf"}
    assert [d["id"] for d in alice.get(f"{API}/documents").json()] == [fresh["id"]]


def test_expiry_runs_while_the_server_is_up(tmp_path):
    app = create_app(settings_for(tmp_path, purge_interval_seconds=0.05))
    with TestClient(app) as c:
        doc = upload(c)
        with app.state.session_factory() as db:
            db.get(Document, doc["id"]).created_at = datetime.now(UTC) - timedelta(hours=25)
            db.commit()
        deadline = datetime.now(UTC) + timedelta(seconds=10)
        while c.get(f"{API}/documents").json() and datetime.now(UTC) < deadline:
            pass
        assert c.get(f"{API}/documents").json() == []


def test_off_by_default_one_shared_library_without_cookie(tmp_path):
    app = create_app(settings_for(tmp_path, visitor_libraries=False))
    with TestClient(app) as c:
        r = c.post(f"{API}/documents", files={"file": ("a.pdf", make_pdf(1))})
        assert "set-cookie" not in r.headers
        assert len(TestClient(app).get(f"{API}/documents").json()) == 1
    assert Settings().visitor_libraries is False


def test_env_switch(monkeypatch):
    monkeypatch.setenv("DOCTOOL_VISITOR_LIBRARIES", "1")
    monkeypatch.setenv("DOCTOOL_LIBRARY_TTL_HOURS", "6")
    s = Settings.from_env()
    assert s.visitor_libraries is True and s.library_ttl_hours == 6
    monkeypatch.setenv("DOCTOOL_VISITOR_LIBRARIES", "0")
    assert Settings.from_env().visitor_libraries is False


def test_existing_database_gets_the_owner_column(tmp_path):
    path = tmp_path / "old.sqlite3"
    make_session_factory(path).kw["bind"].dispose()
    con = sqlite3.connect(path)
    con.execute("DROP INDEX IF EXISTS ix_document_owner")
    con.execute("DROP INDEX IF EXISTS ix_task_owner")
    for table in ("document", "task"):
        con.execute(f"ALTER TABLE {table} DROP COLUMN owner")
    con.execute("INSERT INTO document (id, name, tags, created_at) "
                "VALUES ('1', 'old.pdf', '[]', '2026-01-01 00:00:00.000000')")
    con.commit()
    con.close()
    with make_session_factory(path)() as db:
        assert db.query(Document).one().owner == ""
        assert db.query(Task).all() == []


def test_responses_that_hand_out_an_identity_are_never_cached(tmp_path):
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text("<html></html>")
    (web / "robots.txt").write_text("x")
    app = create_app(settings_for(tmp_path, web_dir=web))
    with TestClient(app):
        for url in ("/", "/index.html", "/robots.txt", "/missing.txt"):
            r = TestClient(app).get(url)
            assert "set-cookie" in r.headers, url
            assert r.headers["cache-control"] == "private, no-store", url


@pytest.mark.parametrize("value,on", [("true", True), ("1", True), ("false", False)])
def test_env_switch_accepts_words(monkeypatch, value, on):
    monkeypatch.setenv("DOCTOOL_VISITOR_LIBRARIES", value)
    assert Settings.from_env().visitor_libraries is on


def test_env_switch_refuses_a_typo_instead_of_turning_privacy_off(monkeypatch):
    monkeypatch.setenv("DOCTOOL_VISITOR_LIBRARIES", "yess")
    with pytest.raises(ValueError, match="DOCTOOL_VISITOR_LIBRARIES"):
        Settings.from_env()


@pytest.mark.parametrize("tool,name", [("word2pdf", "a.rtf"), ("word2pdf", "a.odt"),
                                       ("excel2pdf", "a.ods"), ("ppt2pdf", "a.odp")])
def test_public_server_refuses_formats_whose_links_are_not_neutralised(alice, tool, name):
    """An RTF can embed a server file through INCLUDEPICTURE "file:///..." (measured)."""
    task = new_task(alice, tool, {"_": 0})
    r = alice.post(f"{API}/tasks/{task}/files", files={"file": (name, b"{\\rtf1 hi}")})
    assert r.status_code == 422
    assert "public" in r.json()["detail"]["message"]
    ext = name.split(".")[1]
    tools = {t["id"]: t["extensions"] for t in alice.get(f"{API}/tools").json()}
    assert ext not in tools[tool] and tools[tool]


def test_result_is_kept_when_the_source_expires_during_the_conversion(app, alice, monkeypatch):
    from doctool.tools.base import registry

    doc = upload(alice)
    task = new_task(alice)
    alice.post(f"{API}/tasks/{task}/files", data={"version_id": doc["latest_version"]["id"]})
    tool, run = registry.get("rotate"), registry.get("rotate").run

    def slow_run(inputs, params):
        assert alice.delete(f"{API}/documents/{doc['id']}").status_code == 204
        return run(inputs, params)

    monkeypatch.setattr(tool, "run", slow_run)
    r = alice.post(f"{API}/tasks/{task}/process", json={"save_to_library": True})
    assert r.status_code == 200, r.text
    assert len(alice.get(f"{API}/documents").json()) == 1
