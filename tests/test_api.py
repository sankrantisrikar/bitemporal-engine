from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from timemachine import oracle
from timemachine.datasets import DATASETS
from timemachine.events import Kind, parse_month
from timemachine_api.app import CACHE_ENTRIES, DOMAIN, create_app
from timemachine_api.demo import seed


@pytest.fixture(scope="module")
def client(tmp_path_factory: pytest.TempPathFactory) -> Iterator[TestClient]:
    data = tmp_path_factory.mktemp("data")
    seed(data, entities=600)
    app = create_app(data, bench_dir=data / "no-bench")
    with TestClient(app) as c:
        yield c
    app.state.store.close()


def _meta(client: TestClient, key: str) -> dict[str, object]:
    listed: list[dict[str, object]] = client.get("/api/datasets").json()
    return next(d for d in listed if d["key"] == key)


def test_datasets_lists_all_three_with_their_own_words(client: TestClient) -> None:
    listed = {d["key"]: d for d in client.get("/api/datasets").json()}
    assert set(listed) == {"claims", "cards", "orders"}
    assert "CHARGEBACK" in listed["cards"]["kinds"]
    assert "RETURN" in listed["orders"]["kinds"]
    assert listed["claims"]["labels"]["rejection"] == "Initial denial rate"
    for key, d in listed.items():
        assert d["head_seq"] > 600
        assert set(d["groups"]) == {g.name for g in DATASETS[key].groups}


@pytest.mark.parametrize("key", list(DATASETS))
def test_views_match_the_oracle_at_several_points(client: TestClient, key: str) -> None:
    engine = client.app.state.store.engines[key]  # type: ignore[attr-defined]
    head = engine.log.head_seq
    for seq in (head // 3, head):
        events = [e for _, e in engine.log.read(0, seq)]
        for day in (60, 200, 400):
            as_of = DOMAIN.date_of(day).isoformat()
            got = client.get(f"/api/{key}/views", params={"as_of": as_of, "as_known_seq": seq})
            body = got.json()
            want = oracle.snapshot(events, DOMAIN, day)
            assert body["as_known_seq"] == seq
            assert {
                (r["group"], parse_month(r["month"])): (r["rejected"], r["decided"])
                for r in body["rejection"]
            } == want.rejection
            assert {r["group"]: (r["n"], r["p50"], r["p90"]) for r in body["settle"]} == want.settle
            assert tuple((r["count"], r["cents"]) for r in body["aging"]) == want.aging


def test_as_known_accepts_a_timestamp(client: TestClient) -> None:
    meta = _meta(client, "claims")
    early = client.get("/api/claims/views", params={"as_known": meta["first_system_time"]}).json()
    late = client.get("/api/claims/views", params={"as_known": meta["last_system_time"]}).json()
    assert 1 <= early["as_known_seq"] < late["as_known_seq"] == meta["head_seq"]


def test_restatement_ends_at_the_current_value(client: TestClient) -> None:
    meta = _meta(client, "claims")
    group, month = meta["groups"][0], meta["months"][2]  # type: ignore[index]
    rows = client.get(
        "/api/claims/restatement", params={"group": group, "month": month, "points": 25}
    ).json()
    assert len(rows) == 25
    assert [r["seq"] for r in rows] == sorted(r["seq"] for r in rows)
    current = client.get("/api/claims/views").json()["rejection"]
    cell = next(r for r in current if r["group"] == group and r["month"] == month)
    assert (rows[-1]["rejected"], rows[-1]["decided"]) == (cell["rejected"], cell["decided"])
    assert len({r["decided"] for r in rows}) > 1, "the number never changed"

    early = DOMAIN.date_of(120).isoformat()
    ask = {"group": group, "month": month, "points": 5, "as_of": early}
    last = client.get("/api/claims/restatement", params=ask).json()[-1]
    current = client.get("/api/claims/views", params={"as_of": early}).json()["rejection"]
    cell = next(r for r in current if r["group"] == group and r["month"] == month)
    assert (last["rejected"], last["decided"]) == (cell["rejected"], cell["decided"])
    assert last["decided"] < rows[-1]["decided"]


@pytest.mark.parametrize("key", list(DATASETS))
def test_explain_adds_up_for_every_metric(client: TestClient, key: str) -> None:
    meta = _meta(client, key)
    window = {"from_known": meta["first_system_time"], "to_known": meta["last_system_time"]}
    group = meta["groups"][0]  # type: ignore[index]
    asks = [
        {"metric": "rejection", "group": group, "month": meta["months"][1]},  # type: ignore[index]
        {"metric": "settle", "group": group},
        {"metric": "aging", "bucket": 3, "as_of": DOMAIN.date_of(300).isoformat()},
    ]
    labels = set()
    for ask in asks:
        body = client.get(f"/api/{key}/explain", params={**window, **ask}).json()
        assert body["sums_match"] is True
        assert body["events"], ask
        for name, total in body["sum_of_contributions"].items():
            assert total == body["after"][name] - body["before"][name]
            assert total == sum(e["contributions"].get(name, 0) for e in body["events"])
        labels |= {e["label"] for e in body["events"]}
        assert {e["kind"] for e in body["events"]} <= set(meta["kinds"])  # type: ignore[call-overload]
    assert {"late arrival", "on time"} <= labels


def test_explain_rejects_bad_requests(client: TestClient) -> None:
    meta = _meta(client, "claims")
    window = {"from_known": meta["last_system_time"], "to_known": meta["first_system_time"]}
    assert (
        client.get("/api/claims/explain", params={"metric": "settle", **window}).status_code == 422
    )
    window = {"from_known": meta["first_system_time"], "to_known": meta["last_system_time"]}
    assert client.get("/api/claims/explain", params={"metric": "nope", **window}).status_code == 422
    assert client.get("/api/nope/views").status_code == 404


def test_ingest_speaks_the_dataset_vocabulary_and_is_idempotent(client: TestClient) -> None:
    meta = _meta(client, "orders")
    stamp = meta["last_system_time"]
    assert isinstance(stamp, str)
    event = {
        "entity_id": "api-order-1",
        "kind": "PLACE",
        "valid_date": DOMAIN.date_of(500).isoformat(),
        "group": "Home",
        "amount_cents": 1234,
    }
    body = {"events": [event, event], "system_time": stamp}
    first = client.post("/api/orders/events", json=body).json()
    assert (first["stored"], first["duplicates"]) == (1, 1)
    again = client.post("/api/orders/events", json=body).json()
    assert (again["stored"], again["duplicates"]) == (0, 2)
    assert again["head_seq"] == first["head_seq"]
    assert DATASETS["orders"].kind_of("PLACE") is Kind.OPEN

    bad_kind = {**event, "kind": "SUBMIT"}
    assert client.post("/api/orders/events", json={"events": [bad_kind]}).status_code == 422
    far = (DOMAIN.epoch + timedelta(days=5000)).isoformat()
    out_of_range = {**event, "valid_date": far}
    assert client.post("/api/orders/events", json={"events": [out_of_range]}).status_code == 422


def test_lateness_and_metrics(client: TestClient) -> None:
    cells = client.get("/api/cards/lateness").json()["cells"]
    head = _meta(client, "cards")["head_seq"]
    assert sum(c["count"] for c in cells) == head
    assert any(c["lag_days"] >= 21 for c in cells)
    m = client.get("/api/cards/metrics").json()
    assert m["head_seq"] == m["applied_seq"] == head
    assert m["state_bytes"] > 0 and m["checkpoints"] >= 1 and m["checkpoint_age_events"] < 1000
    assert client.get("/api/bench").json() == {"available": False}
    assert client.get("/api/bench/refresh").json() == {"available": False}


def test_crash_button_kills_recovers_and_matches_the_oracle(client: TestClient) -> None:
    report = client.post("/api/cards/crash").json()
    assert report["views_match_oracle"] is True
    assert report["log_chain_verified"] is True
    assert report["events_durable"] > 0
    assert report["events_replayed"] == report["events_durable"] - report["checkpoint_seq"]


def _window(meta: dict[str, object]) -> dict[str, object]:
    return {"from_known": meta["first_system_time"], "to_known": meta["last_system_time"]}


@pytest.mark.parametrize("key", list(DATASETS))
def test_changed_rows_account_for_the_change_in_the_rate(client: TestClient, key: str) -> None:
    meta = _meta(client, key)
    group, month = meta["groups"][0], meta["months"][2]  # type: ignore[index]
    ask = {"group": group, "month": month, **_window(meta)}
    diff = client.get(f"/api/{key}/changes", params={**ask, "limit": 500}).json()
    why = client.get(f"/api/{key}/explain", params={**ask, "metric": "rejection"}).json()
    assert diff["total"] == len(diff["rows"]) == sum(m["count"] for m in diff["moves"]) > 0

    def decided(side: str) -> int:
        return sum(
            r[side]["first_decision"] is not None
            and r[side]["group"] == group
            and r[side]["open_date"].startswith(month)
            for r in diff["rows"]
        )

    assert decided("after") - decided("before") == why["sum_of_contributions"]["decided"]
    assert all(r["arrived"] and r["before"] != r["after"] for r in diff["rows"])


def test_changed_rows_limit_and_errors(client: TestClient) -> None:
    window = _window(_meta(client, "claims"))
    short = client.get("/api/claims/changes", params={**window, "limit": 3}).json()
    assert len(short["rows"]) == 3 < short["total"]
    bad = {"from_known": window["to_known"], "to_known": window["from_known"]}
    assert client.get("/api/claims/changes", params=bad).status_code == 422
    assert client.get("/api/claims/entity/E0000001", params=bad).status_code == 422
    assert client.get("/api/claims/changes", params={**window, "month": "March"}).status_code == 422
    assert client.get("/api/claims/entity/nobody", params=window).status_code == 404


def test_a_late_correction_changes_now_and_never_changes_then(client: TestClient) -> None:
    """The guided demo's central claim, end to end through the API."""
    meta = _meta(client, "claims")
    then = meta["last_system_time"]
    assert isinstance(then, str)
    later = (datetime.fromisoformat(then) + timedelta(days=1)).isoformat()
    window = {"from_known": meta["first_system_time"], "to_known": then}
    rows = client.get("/api/claims/changes", params={**window, "limit": 500}).json()["rows"]
    denied = next(r for r in rows if r["after"]["status"] == "denied")
    name, cell = denied["entity_id"], denied["after"]
    trace = client.get(f"/api/claims/entity/{name}", params=window).json()
    denial = next(e for e in trace["events"] if e["kind"] == "DENY" and e["now"] == "counts")

    def rate(known: str) -> tuple[int, int]:
        body = client.get("/api/claims/views", params={"as_known": known}).json()
        month = cell["open_date"][:7]
        for r in body["rejection"]:
            if (r["group"], r["month"]) == (cell["group"], month):
                return r["rejected"], r["decided"]
        return 0, 0

    before = rate(then)
    answer = client.post(
        "/api/claims/events",
        json={
            "system_time": later,
            "events": [
                {
                    "entity_id": name,
                    "kind": "VOID",
                    "valid_date": later[:10],
                    "target": denial["event_id"],
                }
            ],
        },
    ).json()
    assert answer["stored"] == 1 and answer["elapsed_us"] > 0
    assert rate(then) == before, "a past answer changed"
    assert rate(later) == (before[0] - 1, before[1] - 1)

    after = client.get(
        f"/api/claims/entity/{name}", params={"from_known": then, "to_known": later}
    ).json()
    assert (after["before"]["status"], after["after"]["status"]) == ("denied", "submitted")
    moved = {e["seq"]: (e["then"], e["now"]) for e in after["events"]}
    assert moved[denial["seq"]] == ("counts", "voided")
    assert moved[answer["head_seq"]] == ("not_arrived", "counts")
    assert after["events"][-1]["target_seq"] == denial["seq"]

    check = client.post("/api/claims/recompute").json()
    assert check["matches_live_views"] is True and check["events"] == answer["head_seq"]


def test_plane_counts_every_event_once(client: TestClient) -> None:
    cells = client.get("/api/orders/plane").json()["cells"]
    assert sum(c["count"] for c in cells) == _meta(client, "orders")["head_seq"]
    assert all(c["arrival_day"] >= 0 and c["valid_day"] >= 0 for c in cells)


def test_answers_are_cached_up_to_a_limit(client: TestClient) -> None:
    store = client.app.state.store  # type: ignore[attr-defined]
    for n in range(CACHE_ENTRIES + 20):
        store.remember(("test", n), n)
    assert len(store.cache) == CACHE_ENTRIES
    assert ("test", CACHE_ENTRIES + 19) in store.cache and ("test", 0) not in store.cache
