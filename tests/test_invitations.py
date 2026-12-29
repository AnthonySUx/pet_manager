import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from threading import Barrier, Lock
from uuid import uuid4

import httpx
import pytest
import yaml
from jsonschema import Draft202012Validator, FormatChecker
from pymysql.err import OperationalError as MySQLError
from sqlalchemy import event, inspect, update
from sqlalchemy.exc import OperationalError

from pet_manager.api import idempotency, invite_services, space_services
from pet_manager.api.models import ActivityLog, Base, HouseholdSettings, Invitation, Member, Space, WriteReceipt, utcnow
from conftest import STOCK_KEY, subject
from test_spaces import configured_api, create, data, error, join, request, seed_identities, token

SPACES = "/api/spaces"
IMPORT = SPACES + "/import"
IMPORT_CANDIDATES = SPACES + "/import-candidates"
JOIN = SPACES + "/join"
INCOMING = "/api/invitations"
INVITES = SPACES + "/{space_id}/invites"
CANDIDATES = SPACES + "/{space_id}/invite-candidates"
CANCEL = INVITES + "/{invite_id}"
ACCEPT = INCOMING + "/{invitation_id}/accept"
DECLINE = INCOMING + "/{invitation_id}/decline"
STOCK_NAMES = {1: "Lin", 2: "Mei", 3: "Rui", 4: "Aki", 5: "Ana", 6: "Kai", 7: "Ira"}
STOCK_COLOR = "#cBa012"


class Stock:
    def __init__(self):
        self.households = {22: list(STOCK_NAMES), 11: [1, 2, 3], 33: [1]}
        self.calls = []
        self.override = lambda _request: None

    def __call__(self, upstream):
        from uuid import UUID

        account_id = UUID(json.loads(upstream.content)["account_id"]).int
        path = upstream.url.path
        assert upstream.method == "POST"
        assert path == "/api/internal/households/list"
        assert upstream.headers["Authorization"] == "Bearer " + STOCK_KEY
        assert "Cookie" not in upstream.headers
        self.calls.append((account_id, path))
        overridden = self.override(upstream)
        if overridden is not None:
            return overridden
        return httpx.Response(200, json={"households": [
            self.space(space_id, members) for space_id, members in self.households.items() if account_id in members
        ]})

    @staticmethod
    def space(space_id, members):
        return {"id": space_id, "name": f"Stock {space_id}", "members": [Stock.member(member) for member in members]}

    @staticmethod
    def member(who):
        return {"account_id": subject(who), "name": STOCK_NAMES[who], "color": STOCK_COLOR}


@pytest.fixture
def api(app, migrated_database, monkeypatch):
    stock = Stock()
    seed_identities(migrated_database)
    with configured_api(app, monkeypatch, stock=stock) as client:
        client.stock = stock
        yield client


@pytest.fixture(scope="module")
def contract():
    return yaml.safe_load((Path(__file__).parents[1] / "docs/api/pet-manager.yaml").read_text())


def check_response(contract, response, template, *, code=None, status=None):
    if status is not None:
        assert response.status_code == status, response.text
    method = response.request.method.lower()
    declared = contract["paths"][template][method]["responses"][str(response.status_code)]
    if "$ref" in declared:
        declared = contract["components"]["responses"][declared["$ref"].split("/")[-1]]
    if response.status_code == 204:
        assert response.content == b""
        return
    if code is not None:
        error(response, response.status_code, code)
    schema = declared["content"]["application/json"]["schema"]
    validator = Draft202012Validator(
        {"$ref": "#/$defs/response", "$defs": {"response": schema}, "components": contract["components"]},
        format_checker=FormatChecker(),
    )
    validator.validate(response.json())


def open_household(api, who="a", source=22):
    result = request(api, "POST", IMPORT, who=who, body={"source_space_ids": [source]})
    assert result.status_code == 200, result.text
    entry, = result.json()["results"]
    assert entry["status"] == "opened"
    return entry["space"]


def send_invites(api, space, *accounts, who="a", key=None):
    body = {"type": "members", "account_ids": [subject(value) for value in accounts]} if accounts else {"type": "code"}
    return request(api, "POST", INVITES.format(space_id=space), who=who, body=body, key=key)


def mint(api, space, who="a"):
    response = send_invites(api, space, who=who)
    assert response.status_code == 201, response.text
    invite, = response.json()["invites"]
    return invite


def apply_code(api, invite, *, who="b", key=None):
    return request(api, "POST", JOIN, who=who, body={"code": f" {invite['code'].lower()} "}, key=key)


def test_import_and_live_candidates(api, contract, migrated_database):
    response = request(api, "GET", IMPORT_CANDIDATES)
    check_response(contract, response, IMPORT_CANDIDATES, status=200)
    assert [(row["source_space_id"], row["status"]) for row in response.json()] == [
        (22, "available"), (11, "available"), (33, "available"),
    ]

    body = {"source_space_ids": [11, 10, 22, 99], "timezone": "Asia/Tokyo"}
    key = str(uuid4())
    opened = request(api, "POST", IMPORT, body=body, key=key)
    check_response(contract, opened, IMPORT, status=200)
    first, personal, second, missing = opened.json()["results"]
    assert [item["status"] for item in (first, personal, second, missing)] == [
        "opened", "not_found", "opened", "not_found",
    ]
    assert first["space"]["id"] < second["space"]["id"]
    home = second["space"]["id"]
    assert second["space"] == {
        "id": home, "kind": "shared", "name": "Stock 22", "member_count": 1,
        "member_id": second["space"]["member_id"], "imported": True, "can_remove": True,
    }
    member, = data(migrated_database, Member, Member.space_id == home)
    settings, = data(migrated_database, HouseholdSettings, HouseholdSettings.space_id == home)
    assert (member.name, member.color, settings.timezone) == ("Lin", STOCK_COLOR, "Asia/Tokyo")
    assert [row.action for row in data(migrated_database, ActivityLog)] == ["space.import", "space.import"]
    assert request(api, "GET", SPACES).json()[-2]["imported"] is True

    joined = request(api, "POST", IMPORT, body={"source_space_ids": [22]}).json()["results"][0]
    assert joined == {"source_space_id": 22, "status": "joined", "space": second["space"], "opened_by": None}
    other = request(api, "POST", IMPORT, who="b", body={"source_space_ids": [22]}).json()["results"][0]
    assert other == {"source_space_id": 22, "status": "already_opened", "space": None, "opened_by": "Lin"}

    candidates = request(api, "GET", IMPORT_CANDIDATES, who="b").json()
    assert [(row["status"], row["opened_by"]) for row in candidates] == [("opened", "Lin"), ("opened", "Lin")]
    invites = send_invites(api, home, 2)
    invite, = invites.json()["invites"]
    candidate = request(api, "GET", IMPORT_CANDIDATES, who="b").json()[0]
    assert candidate["status"] == "invited" and candidate["invitation_id"] == invite["id"]
    accepted = request(api, "POST", ACCEPT.format(invitation_id=invite["id"]), who="b")
    assert accepted.status_code == 200, accepted.text
    assert request(api, "GET", IMPORT_CANDIDATES, who="b").json()[0]["status"] == "joined"
    assert request(api, "POST", f"{SPACES}/{home}/leave", body={}).status_code == 204
    assert request(api, "GET", IMPORT_CANDIDATES).json()[0]["opened_by"] == "Mei"
    assert request(api, "POST", f"{SPACES}/{home}/leave", who="b", body={"delete_household": True}).status_code == 204
    replay = request(api, "POST", IMPORT, body=body, key=key)
    assert replay.headers["Idempotency-Replayed"] == "true" and replay.json() == opened.json()
    assert open_household(api)["id"] > home


def test_direct_invitation_order_and_lifecycle(api, contract, migrated_database):
    home = open_household(api)["id"]
    invitation_path = INVITES.format(space_id=home)
    path = CANDIDATES.format(space_id=home)
    response = request(api, "GET", path)
    check_response(contract, response, CANDIDATES, status=200)
    assert [row["account_id"] for row in response.json()] == [subject(value) for value in range(2, 8)]
    assert all(row["invite_id"] is None for row in response.json())
    key = str(uuid4())
    invalid = send_invites(api, home, 3, 99, 1)
    check_response(contract, invalid, INVITES, status=422, code="invite_target_invalid")
    assert invalid.json()["params"] == {"account_ids": [subject(99), subject(1)]}
    assert not data(migrated_database, Invitation)

    response = send_invites(api, home, 3, 2, key=key)
    check_response(contract, response, INVITES, status=201)
    rui, mei = response.json()["invites"]
    assert (rui["name"], mei["name"]) == ("Rui", "Mei")
    assert mei["color"] == STOCK_COLOR and mei["created_at"].endswith("Z")
    assert response.json() == send_invites(api, home, 3, 2, key=key).json()
    assert not data(migrated_database, WriteReceipt, WriteReceipt.request_key == key)
    assert len(data(migrated_database, ActivityLog, ActivityLog.action == "space.invite_create")) == 1

    upstream = request(api, "GET", path).json()
    assert [(row["account_id"], row["invite_id"]) for row in upstream][:2] == [(subject(2), mei["id"]), (subject(3), rui["id"])]
    listing = request(api, "GET", invitation_path)
    check_response(contract, listing, INVITES, status=200)
    assert listing.json() == [mei, rui]
    incoming = request(api, "GET", INCOMING, who="b")
    check_response(contract, incoming, INCOMING, status=200)
    assert incoming.json() == [{
        "id": mei["id"], "space_name": "Stock 22", "member_count": 1,
        "invited_by_name": "Lin", "created_at": mei["created_at"],
    }]
    assert request(api, "GET", INCOMING, who="d").json() == []

    accept = ACCEPT.format(invitation_id=mei["id"])
    decline = DECLINE.format(invitation_id=rui["id"])
    for path, template in [(accept, ACCEPT), (decline, DECLINE)]:
        check_response(contract, request(api, "POST", path, who="d"), template,
                       status=404, code="invitation_not_found")
    accept_key, decline_key = str(uuid4()), str(uuid4())
    joined = request(api, "POST", accept, who="b", key=accept_key)
    check_response(contract, joined, ACCEPT, status=200)
    new, = data(migrated_database, Member, Member.id == joined.json()["member_id"])
    assert (new.name, new.color) == ("Mei", STOCK_COLOR)
    declined = request(api, "POST", decline, who="c", key=decline_key)
    check_response(contract, declined, DECLINE, status=204)
    assert request(api, "POST", f"{SPACES}/{home}/leave", who="b", body={}).status_code == 204
    for path, who, key, original in [(accept, "b", accept_key, joined), (decline, "c", decline_key, declined)]:
        replay = request(api, "POST", path, who=who, key=key)
        assert replay.status_code == original.status_code
        assert replay.headers["Idempotency-Replayed"] == "true"
        if original.status_code == 204:
            assert replay.content == original.content == b""
        else:
            assert replay.json() == original.json()
        error(request(api, "POST", path, who=who), 404, "invitation_not_found")
    assert len(data(migrated_database, ActivityLog, ActivityLog.action == "space.join")) == 1
    assert not data(migrated_database, Invitation)
    invited_again, = send_invites(api, home, 2).json()["invites"]
    assert invited_again["id"] > max(mei["id"], rui["id"])


def test_codes_are_one_use_opaque_and_not_cached(api, contract, migrated_database, caplog):
    home = open_household(api)["id"]
    key = str(uuid4())
    first = send_invites(api, home, key=key)
    second = send_invites(api, home, key=key)
    for response in (first, second):
        check_response(contract, response, INVITES, status=201)
        assert response.headers["Cache-Control"] == "no-store"
        assert "Z" in response.json()["invites"][0]["expires_at"]
    one, two = (response.json()["invites"][0] for response in (first, second))
    assert one["id"] != two["id"] and one["code"] != two["code"]
    pending = request(api, "GET", INVITES.format(space_id=home)).json()
    assert [(row["id"], row["code"]) for row in pending] == [(two["id"], None), (one["id"], None)]
    assert not data(migrated_database, WriteReceipt, WriteReceipt.request_key == key)
    assert all(len(row.code_hash) == 64 for row in data(migrated_database, Invitation))

    # A code redemption removes an existing direct invitation and uses the account name.
    assert send_invites(api, home, 2).status_code == 201
    check_response(contract, apply_code(api, one, who="a"), JOIN, status=409, code="already_member")
    join_key = str(uuid4())
    joined = apply_code(api, one, key=join_key)
    check_response(contract, joined, JOIN, status=200)
    member, = data(migrated_database, Member, Member.id == joined.json()["member_id"])
    assert (member.name, member.color) == ("Lin（2）", space_services.DEFAULT_COLOR)
    assert request(api, "GET", INCOMING, who="b").json() == []
    assert request(api, "POST", f"{SPACES}/{home}/leave", who="b", body={}).status_code == 204
    replay = apply_code(api, one, key=join_key)
    assert replay.json() == joined.json() and replay.headers["Idempotency-Replayed"] == "true"
    check_response(contract, apply_code(api, one, who="c"), JOIN, status=422, code="invite_invalid")

    cancel = CANCEL.format(space_id=home, invite_id=two["id"])
    cancel_key = str(uuid4())
    check_response(contract, request(api, "DELETE", cancel, key=cancel_key), CANCEL, status=204)
    replay = request(api, "DELETE", cancel, key=cancel_key)
    assert replay.status_code == 204 and replay.headers["Idempotency-Replayed"] == "true"
    check_response(contract, request(api, "DELETE", cancel), CANCEL, status=404, code="invitation_not_found")
    error(apply_code(api, two, who="c"), 422, "invite_invalid")
    assert not data(migrated_database, Invitation)
    assert len(data(migrated_database, ActivityLog, ActivityLog.action == "space.invite_cancel")) == 1
    activity = [row.changes for row in data(migrated_database, ActivityLog)]
    receipts = [(row.fingerprint, row.response_json) for row in data(migrated_database, WriteReceipt)]
    for code in (one["code"], two["code"]):
        assert code not in repr(activity) and code not in repr(receipts) and code not in caplog.text
    assert request(api, "POST", f"{SPACES}/{home}/leave", body={"delete_household": True}).status_code == 204
    replay = request(api, "DELETE", cancel, key=cancel_key)
    assert replay.status_code == 204 and replay.headers["Idempotency-Replayed"] == "true"


def test_expiry_rotation_and_isolation(api, contract, migrated_database, app):
    home = create(api)["id"]
    other = create(api, who="b")["id"]
    expired = mint(api, home)
    with migrated_database.begin() as conn:
        conn.execute(update(Invitation).where(Invitation.id == expired["id"]).values(
            expires_at=utcnow() - timedelta(seconds=1),
        ))
    assert request(api, "GET", INVITES.format(space_id=home)).json() == []
    error(apply_code(api, expired), 422, "invite_invalid")
    active = mint(api, home)
    other_code = mint(api, other, who="b")
    assert not data(migrated_database, Invitation, Invitation.id == expired["id"])
    response = request(api, "DELETE", CANCEL.format(space_id=other, invite_id=active["id"]), who="b")
    check_response(contract, response, CANCEL, status=404, code="invitation_not_found")
    response = request(api, "GET", INVITES.format(space_id=home), who="b")
    check_response(contract, response, INVITES, status=404, code="space_not_found")
    consumed = mint(api, home)
    join_key = str(uuid4())
    original = apply_code(api, consumed, who="c", key=join_key)
    assert original.status_code == 200
    from dataclasses import replace

    app.state.account_config = replace(app.state.account_config, invite_key=b"rotated scratch key only for test runs")
    replay = apply_code(api, consumed, who="c", key=join_key)
    assert replay.json() == original.json() and replay.headers["Idempotency-Replayed"] == "true"
    error(apply_code(api, active), 422, "invite_invalid")
    error(apply_code(api, other_code), 422, "invite_invalid")
    fresh = mint(api, home)
    assert apply_code(api, fresh).status_code == 200


@pytest.mark.parametrize(("method", "template", "body"), [
    ("GET", IMPORT_CANDIDATES, None),
    ("POST", IMPORT, {"source_space_ids": [22]}),
    ("GET", CANDIDATES, None),
    ("GET", INVITES, None),
    ("POST", INVITES, {"type": "code"}),
    ("DELETE", CANCEL, None),
    ("POST", JOIN, {"code": "K7PWX3MB"}),
    ("GET", INCOMING, None),
    ("POST", ACCEPT, None),
    ("POST", DECLINE, None),
])
def test_every_invitation_route_requires_an_account(api, contract, migrated_database, method, template, body):
    path = template.format(space_id=1, invite_id=1, invitation_id=1)
    for who, status, code in [(None, 401, "session_invalid"), ("x", 401, "session_invalid")]:
        check_response(contract, request(api, method, path, who=who, body=body), template, status=status, code=code)
    assert not data(migrated_database, Space)
    assert not data(migrated_database, WriteReceipt)


@pytest.mark.parametrize(("template", "method", "body"), [
    (IMPORT, "POST", {"source_space_ids": [22]}),
    (JOIN, "POST", {"code": "K7PWX3MB"}),
    (CANCEL, "DELETE", None),
    (ACCEPT, "POST", None),
    (DECLINE, "POST", None),
])
def test_idempotency_error_contract(api, contract, migrated_database, template, method, body):
    home = open_household(api)["id"]
    invite, = send_invites(api, home, 2).json()["invites"]
    generated = mint(api, home)
    if template == JOIN:
        body = {"code": generated["code"]}
    path = template.format(space_id=home, invite_id=invite["id"], invitation_id=invite["id"])
    who = "b" if template in (ACCEPT, DECLINE, JOIN) else "a"
    check_response(contract, request(api, method, path, who=who, body=body, key="BadKey"),
                   template, status=422, code="idempotency_key_invalid")

    key = str(uuid4())
    original = request(api, method, path, who=who, body=body, key=key)
    assert original.status_code in (200, 204), original.text
    check_response(contract, request(api, method, f"{path}?changed=true", who=who, body=body, key=key),
                   template, status=422, code="idempotency_key_reused")
    with migrated_database.begin() as conn:
        conn.execute(update(WriteReceipt).where(WriteReceipt.request_key == key).values(status_code=None))
    check_response(contract, request(api, method, path, who=who, body=body, key=key),
                   template, status=409, code="request_already_applied")


def test_validation_and_personal_or_missing_spaces(api, contract):
    personal, = request(api, "GET", SPACES).json()
    own = personal["id"]
    home = create(api)["id"]
    for template, method, body, target, status, code in [
        (CANDIDATES, "GET", None, own, 409, "source_household_unavailable"),
        (CANDIDATES, "GET", None, home, 409, "source_household_unavailable"),
        (INVITES, "POST", {"type": "code"}, own, 409, "personal_space_locked"),
        (INVITES, "POST", {"type": "members", "account_ids": [subject(2)]}, own, 409, "personal_space_locked"),
        (INVITES, "POST", {"type": "members", "account_ids": [subject(2)]}, home, 409, "source_household_unavailable"),
        (CANDIDATES, "GET", None, 999, 404, "space_not_found"),
        (INVITES, "POST", {"type": "code"}, "true", 404, "space_not_found"),
        (INVITES, "GET", None, 999, 404, "space_not_found"),
        (CANCEL, "DELETE", None, 999, 404, "space_not_found"),
    ]:
        api.stock.calls.clear()
        response = request(api, method, template.format(space_id=target, invite_id=1), body=body)
        check_response(contract, response, template, status=status, code=code)
        assert not api.stock.calls
    for body in [{}, {"source_space_ids": []}, {"source_space_ids": [True]}, {"source_space_ids": [11, 11]},
                 {"source_space_ids": [11], "timezone": None}]:
        check_response(contract, request(api, "POST", IMPORT, body=body), IMPORT, status=422, code="validation_error")
    check_response(contract, request(api, "POST", IMPORT, body={"source_space_ids": [22], "timezone": "utc"}),
                   IMPORT, status=422, code="timezone_invalid")
    for body in [{}, {"type": "code", "account_ids": [2]}, {"type": "members", "account_ids": [True]},
                 {"type": "members", "account_ids": [subject(2), subject(2)]}, {"type": "members", "account_ids": []}]:
        response = request(api, "POST", INVITES.format(space_id=home), body=body)
        check_response(contract, response, INVITES, status=422, code="validation_error")
    check_response(contract, request(api, "POST", JOIN, body={"code": 34}), JOIN, status=422, code="validation_error")
    check_response(contract, request(api, "POST", JOIN, body={"code": "not-valid"}), JOIN,
                   status=422, code="invite_invalid")
    check_response(contract, request(api, "POST", ACCEPT.format(invitation_id="true")), ACCEPT,
                   status=404, code="invitation_not_found")


@pytest.mark.parametrize("fault", ["connect", "timeout", "401", "500", "json", "missing", "bool", "color", "current_missing"])
def test_upstream_failure_never_writes_or_leaks(api, contract, migrated_database, caplog, fault):
    request(api, "GET", SPACES)
    body = {"source_space_ids": [22, 11]}
    secret = "a" * 43

    def bad_response(upstream):
        if fault == "connect":
            raise httpx.ConnectError(secret, request=upstream)
        if fault == "timeout":
            raise httpx.ReadTimeout(secret, request=upstream)
        if fault == "401":
            return httpx.Response(401, json={"code": "session_invalid", "detail": secret})
        if fault == "500":
            return httpx.Response(500, text=secret)
        if fault == "json":
            return httpx.Response(200, text=secret)
        if fault == "missing":
            return httpx.Response(200, json={"households": [{"id": 1, "name": secret}]})
        if fault == "bool":
            return httpx.Response(200, json={"households": [{"id": 1, "name": "Home", "members": [{"account_id": True, "name": "Lin", "color": STOCK_COLOR}]}]})
        if fault == "current_missing":
            return httpx.Response(200, json={"households": [Stock.space(22, [2])]})
        return httpx.Response(200, json={"households": [{"id": 1, "name": "Home", "members": [{"account_id": subject(1), "name": "Lin", "color": secret}]}]})

    api.stock.override = bad_response
    response = request(api, "POST", IMPORT, body=body)
    check_response(contract, response, IMPORT, status=503, code="stock_manager_unavailable")
    assert request(api, "GET", SPACES).status_code == 200
    assert secret not in response.text and secret not in caplog.text
    assert [row.kind for row in data(migrated_database, Space)] == ["personal"]
    assert len(data(migrated_database, Member)) == 1
    for model in (Invitation, ActivityLog, WriteReceipt):
        assert not data(migrated_database, model)


def test_first_import_upstream_outage_commits_only_personal_then_same_key_works(api, migrated_database):
    api.stock.override = lambda _: httpx.Response(500)
    key = str(uuid4())
    body = {"source_space_ids": [22]}
    error(request(api, "POST", IMPORT, body=body, key=key), 503, "stock_manager_unavailable")
    personal, = data(migrated_database, Space)
    member, = data(migrated_database, Member)
    settings, = data(migrated_database, HouseholdSettings)
    assert personal.kind == "personal" and member.space_id == settings.space_id == personal.id
    for model in (Invitation, ActivityLog, WriteReceipt):
        assert not data(migrated_database, model)
    api.stock.override = lambda _: None
    response = request(api, "POST", IMPORT, body=body, key=key)
    assert response.status_code == 200 and response.json()["results"][0]["status"] == "opened"
    assert "Idempotency-Replayed" not in response.headers


def test_disappeared_stock_household_and_no_remote_transaction(api, migrated_database):
    checkouts = set()

    def checked_out(_connection, record, _proxy):
        checkouts.add(record)

    def checked_in(_connection, record):
        checkouts.remove(record)

    def observe(upstream):
        assert not checkouts
        return httpx.Response(200, json={"households": [Stock.space(11, [1, 2, 3])]})

    event.listen(migrated_database, "checkout", checked_out)
    event.listen(migrated_database, "checkin", checked_in)
    try:
        home = open_household(api)["id"]
        api.stock.override = observe
        results = request(api, "POST", IMPORT, body={"source_space_ids": [22, 11]}).json()["results"]
        assert [row["status"] for row in results] == ["not_found", "opened"]
        error(request(api, "GET", CANDIDATES.format(space_id=home)), 409, "source_household_unavailable")
        error(send_invites(api, home, 2), 409, "source_household_unavailable")
        assert not data(migrated_database, Invitation)
    finally:
        event.remove(migrated_database, "checkout", checked_out)
        event.remove(migrated_database, "checkin", checked_in)


def test_local_flows_continue_with_cached_login_when_stock_is_down(api):
    home = open_household(api)["id"]
    second = open_household(api, source=11)["id"]
    invitation, = send_invites(api, home, 2).json()["invites"]
    assert request(api, "GET", SPACES, who="b").status_code == 200
    api.stock.calls.clear()
    api.stock.override = lambda _: httpx.Response(503)
    assert request(api, "GET", SPACES).status_code == 200
    create(api)
    code = mint(api, second)
    assert apply_code(api, code).status_code == 200
    assert request(api, "GET", INCOMING, who="b").status_code == 200
    assert request(api, "POST", ACCEPT.format(invitation_id=invitation["id"]), who="b").status_code == 200
    assert api.stock.calls == []


@pytest.mark.parametrize("removed", [False, True])
def test_archival_revokes_only_sender_codes_and_household_cascades(api, migrated_database, removed):
    home = open_household(api)["id"]
    other = open_household(api, source=11)["id"]
    may_join, = send_invites(api, home, 2).json()["invites"]
    joined = request(api, "POST", ACCEPT.format(invitation_id=may_join["id"]), who="b").json()
    member_id = joined["member_id"]
    pending, = send_invites(api, home, 3, who="b").json()["invites"]
    revoked = mint(api, home, who="b")
    retained = mint(api, home)
    other_invite = mint(api, other)
    if removed:
        response = request(api, "DELETE", f"{SPACES}/{home}/members/{member_id}",
                           confirmation=token(home, member_id))
    else:
        response = request(api, "POST", f"{SPACES}/{home}/leave", who="b", body={})
    assert response.status_code == 204, response.text
    error(apply_code(api, revoked, who="c"), 422, "invite_invalid")
    active = request(api, "GET", INVITES.format(space_id=home)).json()
    assert {row["id"] for row in active} == {pending["id"], retained["id"]}
    incoming, = request(api, "GET", INCOMING, who="c").json()
    assert incoming["invited_by_name"] == "Mei"
    response = request(api, "POST", f"{SPACES}/{home}/leave", body={"delete_household": True})
    assert response.status_code == 204
    for table in Base.metadata.tables.values():
        if "space_id" not in table.c:
            continue
        assert any(fk["constrained_columns"] == ["space_id"] and fk["options"].get("ondelete") == "CASCADE"
                   for fk in inspect(migrated_database).get_foreign_keys(table.name))
        model = next(mapper.class_ for mapper in Base.registry.mappers if mapper.local_table is table)
        assert not data(migrated_database, model, table.c.space_id == home)
    assert data(migrated_database, Invitation, Invitation.id == other_invite["id"])


def _race(api, monkeypatch, calls):
    for who, *_ in calls:
        assert request(api, "GET", SPACES, who=who).status_code == 200
    barrier = Barrier(len(calls), timeout=15)
    connections = set()
    seen = set()
    mutex = Lock()
    lock_account = idempotency.lock_authenticated

    def simultaneous(db):
        marker = id(db)
        with mutex:
            first_attempt = marker not in seen
            if first_attempt:
                seen.add(marker)
                raw = db.connection().connection.driver_connection
                connections.add(id(raw))
        if first_attempt:
            barrier.wait()
            db.rollback()
        return lock_account(db)

    monkeypatch.setattr(idempotency, "lock_authenticated", simultaneous)

    def execute(call):
        who, method, path, body = call
        return request(api, method, path, who=who, body=body)

    with ThreadPoolExecutor(max_workers=len(calls)) as executor:
        responses = list(executor.map(execute, calls))
    assert len(connections) == len(calls)
    assert all(response.status_code < 500 for response in responses), [response.text for response in responses]
    return responses


@pytest.mark.parametrize("database", [True], indirect=True)
@pytest.mark.parametrize("double", [False, True])
def test_concurrent_imports_observe_winner(api, migrated_database, monkeypatch, double):
    first = [22, 11] if double else [22]
    second = list(reversed(first))
    responses = _race(api, monkeypatch, [
        ("a", "POST", IMPORT, {"source_space_ids": first}),
        ("b", "POST", IMPORT, {"source_space_ids": second}),
    ])
    by_source = {source_id: [] for source_id in first}
    for response, sent in zip(responses, (first, second), strict=True):
        assert response.status_code == 200, response.text
        results = response.json()["results"]
        assert [item["source_space_id"] for item in results] == sent
        for item in results:
            by_source[item["source_space_id"]].append(item)
    for rows in by_source.values():
        loser, winner = sorted(rows, key=lambda row: row["status"])
        assert (loser["status"], winner["status"]) == ("already_opened", "opened")
        assert loser["opened_by"] in ("Lin", "Mei")
        member, = data(migrated_database, Member, Member.space_id == winner["space"]["id"])
        assert member.name == loser["opened_by"]
    assert len(data(migrated_database, ActivityLog, ActivityLog.action == "space.import")) == len(first)


@pytest.mark.parametrize("database", [True], indirect=True)
def test_six_connections_can_only_redeem_a_code_once(api, migrated_database, monkeypatch):
    home = create(api)["id"]
    code = mint(api, home)
    responses = _race(api, monkeypatch, [
        (who, "POST", JOIN, {"code": code["code"]}) for who in "bcdefg"
    ])
    assert sorted(result.status_code for result in responses) == [200, 422, 422, 422, 422, 422]
    for response in responses:
        if response.status_code == 422:
            error(response, 422, "invite_invalid")
    assert len(data(migrated_database, Member, Member.space_id == home)) == 2
    assert len(data(migrated_database, ActivityLog, ActivityLog.action == "space.join")) == 1
    assert not data(migrated_database, Invitation)


@pytest.mark.parametrize("database", [True], indirect=True)
def test_acceptance_races_code_join(api, migrated_database, monkeypatch):
    home = open_household(api)["id"]
    invite, = send_invites(api, home, 2).json()["invites"]
    code = mint(api, home)
    accepting, using_code = _race(api, monkeypatch, [
        ("b", "POST", ACCEPT.format(invitation_id=invite["id"]), None),
        ("b", "POST", JOIN, {"code": code["code"]}),
    ])
    if accepting.status_code == 200:
        error(using_code, 409, "already_member")
    else:
        assert using_code.status_code == 200
        error(accepting, 404, "invitation_not_found")
    assert len(data(migrated_database, Member, Member.space_id == home, Member.account_id == 2)) == 1
    assert not data(migrated_database, Invitation, Invitation.account_id == 2)


@pytest.mark.parametrize("database", [True], indirect=True)
def test_acceptance_races_cancellation(api, migrated_database, monkeypatch):
    home = open_household(api)["id"]
    invite, = send_invites(api, home, 2).json()["invites"]
    accepting, canceling = _race(api, monkeypatch, [
        ("b", "POST", ACCEPT.format(invitation_id=invite["id"]), None),
        ("a", "DELETE", CANCEL.format(space_id=home, invite_id=invite["id"]), None),
    ])
    if accepting.status_code == 200:
        error(canceling, 404, "invitation_not_found")
        assert data(migrated_database, Member, Member.space_id == home, Member.account_id == 2)
    else:
        assert canceling.status_code == 204
        error(accepting, 404, "invitation_not_found")
        assert not data(migrated_database, Member, Member.space_id == home, Member.account_id == 2)
    assert not data(migrated_database, Invitation)


@pytest.mark.parametrize("database", [True], indirect=True)
@pytest.mark.parametrize("last", [False, True])
def test_code_join_races_issuer_leaving(api, migrated_database, monkeypatch, last):
    home = create(api)["id"]
    if not last:
        added = mint(api, home)
        assert apply_code(api, added, who="c").status_code == 200
    code = mint(api, home)
    leaving, joining = _race(api, monkeypatch, [
        ("a", "POST", f"{SPACES}/{home}/leave", {"delete_household": last}),
        ("b", "POST", JOIN, {"code": code["code"]}),
    ])
    assert leaving.status_code == 204, leaving.text
    if joining.status_code == 200:
        assert data(migrated_database, Member, Member.space_id == home, Member.account_id == 2)
        assert data(migrated_database, Space, Space.id == home)
    else:
        error(joining, 422, "invite_invalid")
        assert bool(data(migrated_database, Space, Space.id == home)) is not last
    assert not data(migrated_database, Invitation, Invitation.id == code["id"])


@pytest.mark.parametrize("masked", [False, True])
def test_deadlock_retry_rolls_back_whole_write_and_receipt(api, migrated_database, monkeypatch, caplog, masked):
    if migrated_database.dialect.name == "sqlite":
        monkeypatch.setattr(idempotency, "_is_mysql_deadlock", lambda _db, exc: idempotency._is_deadlock(exc))
    operation = invite_services.import_one
    calls = 0
    code = "ABCD2345"
    secret = "a" * 43

    def write_then_fail(db, *args):
        nonlocal calls
        calls += 1
        result = operation(db, *args)
        if calls <= 4:
            original = OperationalError(f"SQL {code}", {"secret": secret}, MySQLError(1213, secret))
            if masked:
                try:
                    raise original
                except OperationalError:
                    raise OperationalError("ROLLBACK TO SAVEPOINT", None, MySQLError(1305, secret))
            raise original
        return result

    monkeypatch.setattr(invite_services, "import_one", write_then_fail)
    key = str(uuid4())
    body = {"source_space_ids": [22]}
    error(request(api, "POST", IMPORT, body=body, key=key), 500, "internal_error")
    assert calls == 4
    assert not data(migrated_database, WriteReceipt)
    assert not data(migrated_database, ActivityLog)
    assert [row.kind for row in data(migrated_database, Space)] == ["personal"]
    assert "OperationalError during write attempt 4" in caplog.text
    assert code not in caplog.text and secret not in caplog.text
    assert request(api, "POST", IMPORT, body=body, key=key).status_code == 200
    assert calls == 5 and len(data(migrated_database, ActivityLog)) == 1


@pytest.mark.parametrize("database", [True], indirect=True)
def test_two_members_inviting_same_person_create_one_invitation(api, migrated_database, monkeypatch):
    home = open_household(api)["id"]
    invitation, = send_invites(api, home, 2).json()["invites"]
    assert request(api, "POST", ACCEPT.format(invitation_id=invitation["id"]), who="b").status_code == 200

    from pet_manager.api import invitations

    original = invitations._read_source
    reached = Barrier(2, timeout=15)

    async def simultaneous(*args, **kwargs):
        result = await original(*args, **kwargs)
        await invitations.run_in_threadpool(reached.wait)
        return result

    monkeypatch.setattr(invitations, "_read_source", simultaneous)
    with ThreadPoolExecutor(max_workers=2) as executor:
        one, two = executor.map(lambda who: send_invites(api, home, 3, who=who), "ab")
    assert one.status_code == two.status_code == 201
    assert one.json() == two.json()
    assert len(data(migrated_database, Invitation, Invitation.space_id == home, Invitation.account_id == 3)) == 1
    actions = data(migrated_database, ActivityLog, ActivityLog.action == "space.invite_create")
    assert sorted(row.changes["names"] for row in actions) == [["Mei"], ["Rui"]]


def test_invite_code_collision_keeps_transaction_usable(api, migrated_database, monkeypatch):
    first = create(api)["id"]
    second = create(api, who="b")["id"]
    choices = iter("ABCDEFGHABCDEFGH23456789")
    monkeypatch.setattr(invite_services.secrets, "choice", lambda _: next(choices))
    original = mint(api, first)
    generated = mint(api, second, who="b")
    assert generated["code"] == "23456789" and generated["id"] > original["id"]
    assert len(data(migrated_database, Invitation)) == 2


def test_stock_rejected_key_does_not_invalidate_local_session(api, contract, migrated_database):
    assert request(api, "GET", SPACES).status_code == 200
    api.stock.override = lambda _: httpx.Response(401, json={"code": "service_key_invalid"})
    check_response(contract, request(api, "POST", IMPORT, body={"source_space_ids": [11, 22]}), IMPORT,
                   status=503, code="stock_manager_unavailable")
    local = request(api, "GET", SPACES)
    assert local.status_code == 200 and [row["kind"] for row in local.json()] == ["personal"]
    assert not data(migrated_database, WriteReceipt)
def test_accept_reports_existing_member_without_consuming_invitation(api, contract, migrated_database):
    home = open_household(api)["id"]
    invite, = send_invites(api, home, 2).json()["invites"]
    # A pending invitation and existing membership can coexist in imported database records.
    join(migrated_database, home, 2, "Mei")
    response = request(api, "POST", ACCEPT.format(invitation_id=invite["id"]), who="b")
    check_response(contract, response, ACCEPT, status=409, code="already_member")
    assert data(migrated_database, Invitation, Invitation.id == invite["id"])


def test_candidate_lookup_is_read_only_and_direct_invite_creates_placeholder(api, migrated_database):
    from sqlalchemy import delete

    from pet_manager.api.models import Account, AccountSession

    home = open_household(api)["id"]
    with migrated_database.begin() as connection:
        connection.execute(delete(Account).where(Account.id == 7))
        old = utcnow() - timedelta(hours=2)
        connection.execute(update(AccountSession).where(AccountSession.account_id == 1).values(last_used_at=old))

    candidates = request(api, "GET", CANDIDATES.format(space_id=home))
    assert candidates.status_code == 200
    assert subject(7) in {row["account_id"] for row in candidates.json()}
    assert not data(migrated_database, Account, Account.subject == subject(7))
    assert data(migrated_database, AccountSession, AccountSession.account_id == 1)[0].last_used_at == old

    invitation, = send_invites(api, home, 7).json()["invites"]
    placeholder, = data(migrated_database, Account, Account.subject == subject(7))
    assert placeholder.display_name is None and placeholder.ui_locale is None
    assert placeholder.state == "active" and placeholder.session_version == 1
    assert not data(migrated_database, Space, Space.personal_owner_id == placeholder.id)
    assert request(api, "GET", INCOMING, who="g").json()[0]["id"] == invitation["id"]
    assert len(data(migrated_database, Space, Space.personal_owner_id == placeholder.id)) == 1
    assert request(api, "POST", ACCEPT.format(invitation_id=invitation["id"]), who="g").status_code == 200


def test_deleted_account_is_not_an_invitation_candidate(api, migrated_database):
    from pet_manager.api.models import Account

    home = open_household(api)["id"]
    with migrated_database.begin() as connection:
        connection.execute(update(Account).where(Account.id == 2).values(state="deleted"))
    response = request(api, "GET", CANDIDATES.format(space_id=home))
    assert subject(2) not in {row["account_id"] for row in response.json()}
    denied = send_invites(api, home, 2, 3)
    error(denied, 422, "invite_target_invalid")
    assert denied.json()["params"]["account_ids"] == [subject(2)]
    assert not data(migrated_database, Invitation)


def test_direct_invitation_normalizes_subjects_before_duplicates_and_output(api, contract, monkeypatch):
    member = 0xABCD
    monkeypatch.setitem(STOCK_NAMES, member, "Casey")
    api.stock.households[22].append(member)
    home = open_household(api)["id"]
    path = INVITES.format(space_id=home)
    canonical = subject(member)
    uppercase = canonical.upper()
    assert uppercase != canonical

    repeated = request(api, "POST", path, body={"type": "members", "account_ids": [uppercase, canonical]})
    check_response(contract, repeated, INVITES, status=422, code="validation_error")

    missing = subject(0xFEDC)
    invalid = request(api, "POST", path, body={"type": "members", "account_ids": [missing.upper()]})
    check_response(contract, invalid, INVITES, status=422, code="invite_target_invalid")
    assert invalid.json()["params"]["account_ids"] == [missing]

    invited = request(api, "POST", path, body={"type": "members", "account_ids": [uppercase]})
    check_response(contract, invited, INVITES, status=201)
    assert invited.json()["invites"][0]["account_id"] == canonical
