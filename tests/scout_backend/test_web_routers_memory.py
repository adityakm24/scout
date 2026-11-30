"""Desktop Persona tab contract: the overview reflects every memory layer, and forget through the
API removes the item from all of them (same path as the memory tool's ``forget``)."""

import json

import pytest


@pytest.fixture
def client(monkeypatch):
    try:
        from starlette.testclient import TestClient
    except ImportError:
        pytest.skip("fastapi/starlette not installed")
    import scout_state
    from scout_constants import get_scout_home
    from scout_backend.web_server import app, _SESSION_HEADER_NAME, _SESSION_TOKEN

    monkeypatch.setattr(scout_state, "DEFAULT_DB_PATH", get_scout_home() / "state.db")
    c = TestClient(app)
    c.headers[_SESSION_HEADER_NAME] = _SESSION_TOKEN
    return c


def test_overview_and_forget_round_trip(client):
    from tools.memory_tool import load_on_disk_store, memory_tool

    store = load_on_disk_store()

    def call(messages=None, **args):
        return json.loads(memory_tool(store=store, layer_args=args, messages=messages, action=args["action"],
                                      target=args.get("target", "memory"), content=args.get("content")))
    call(action="write", note="garden", title="Garden", content="Grows tomatoes on the balcony",
         entities=["project:Balcony garden"])
    web = [{"role": "user", "content": "check that site"},
           {"role": "assistant", "tool_calls": [{"function": {"name": "browse_task",
                                                              "arguments": '{"url": "https://seeds.example"}'}}]}]
    call(web, action="write", note="seeds", title="Seed shop", content="Seeds ship on Mondays")
    r = client.put("/api/memory/about-you", json={"facts": [{"label": "Name", "value": "Asha"},
                                                           {"label": "", "value": "Vegetarian"}]})
    assert r.status_code == 200 and [f["label"] for f in r.json()] == ["Name", ""]

    over = client.get("/api/memory/overview").json()
    notes = {n["id"]: n for n in over["notes"]}
    assert notes["seeds"]["untrusted"] and notes["seeds"]["source"] == "web"
    assert notes["seeds"]["source_ref"] == "https://seeds.example"
    assert not notes["garden"]["untrusted"] and over["index"]["used"] > 0
    assert {e["name"] for e in over["entities"]} == {"Balcony garden"}
    assert {"enabled", "last_run_at", "runs_today", "max_per_day"} <= set(over["ponder"])
    assert client.get("/api/memory/notes/garden").json()["body"] == "Grows tomatoes on the balcony"

    entity_id = over["entities"][0]["id"]
    fact_id = next(f["id"] for f in over["about_you"] if f["value"] == "Vegetarian")
    for ref in ({"kind": "note", "id": "garden"}, {"kind": "entity", "id": entity_id}, {"kind": "fact", "id": fact_id}):
        assert client.post("/api/memory/forget", json=ref).json() == {"ok": True}

    after = client.get("/api/memory/overview").json()
    assert "garden" not in {n["id"] for n in after["notes"]}
    assert after["entities"] == []
    assert [f["value"] for f in after["about_you"]] == ["Asha"]
    assert "garden" not in json.dumps(store._read_file(store._path_for("memory")))
    assert client.get("/api/memory/notes/garden").status_code == 404

    assert client.post("/api/memory/confirm", json={"kind": "note", "id": "seeds"}).json() == {"ok": True}
    confirmed = {n["id"]: n for n in client.get("/api/memory/overview").json()["notes"]}["seeds"]
    assert not confirmed["untrusted"]
    assert any("[note:seeds]" in e for e in store._read_file(store._path_for("memory")))


def test_short_memories_kept_in_the_index_are_listed_editable_and_forgettable(client):
    """Short memories stay as INDEX lines instead of becoming notes; the panel must still list
    them, or a full memory reads as empty (15 entries showed as "0 notes")."""
    from tools.memory_tool import load_on_disk_store

    store = load_on_disk_store()
    store.add("memory", "Zepto needs a store picked before searching")
    store.add("memory", "Prefers Amazon.in for price checks")

    index_notes = [n for n in client.get("/api/memory/overview").json()["notes"] if n["id"].startswith("index:")]
    assert {n["title"] for n in index_notes} == {"Zepto needs a store picked before searching",
                                                 "Prefers Amazon.in for price checks"}

    zepto = next(n for n in index_notes if n["title"].startswith("Zepto"))
    assert client.get(f"/api/memory/notes/{zepto['id']}").json()["body"] == zepto["title"]
    edited = client.put(f"/api/memory/notes/{zepto['id']}", json={"body": "Zepto: pick the store first"})
    assert edited.status_code == 200
    assert "Zepto: pick the store first" in store._read_file(store._path_for("memory"))

    amazon = next(n for n in index_notes if n["title"].startswith("Prefers"))
    assert client.post("/api/memory/forget", json={"kind": "note", "id": amazon["id"]}).json() == {"ok": True}
    assert not any("Amazon.in" in e for e in load_on_disk_store()._read_file(store._path_for("memory")))
