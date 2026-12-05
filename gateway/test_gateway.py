"""Controlli di accesso del gateway: l'utente viene solo dal token del login.

Serve data/arol.db (README, Setup). Dalla cartella gateway:
    uv run --with-requirements requirements.txt --with pytest pytest
"""

import os
import tempfile
from pathlib import Path

import pytest

# sessioni e cronologia in un DB temporaneo, impostato prima di importare il gateway
os.environ["GATEWAY_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "gateway.db")

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402

pytestmark = pytest.mark.skipif(not main.AROL_DB_PATH.exists(), reason="manca data/arol.db")

client = TestClient(main.app)
TECH = "joaquin.peralta@ebro.example"  # USR-012, technician, CMP-003 (MCH-0004, MCH-0005)
OTHER_MACHINE = "MCH-0001"  # CMP-001


def login(email: str = TECH) -> dict:
    res = client.post("/api/login", json={"email": email, "password": main.TEST_PASSWORD})
    assert res.status_code == 200
    return {"Authorization": f"Bearer {res.json()['session_token']}"}


def test_wrong_password():
    res = client.post("/api/login", json={"email": TECH, "password": "wrong"})
    assert res.status_code == 401


def test_user_id_without_token_is_refused():
    assert client.get("/api/machines", params={"user_id": "USR-001"}).status_code == 401
    assert client.get("/api/machines", headers={"Authorization": "Bearer fake"}).status_code == 401


def test_only_machines_of_own_company():
    data = client.get("/api/machines", headers=login()).json()
    assert data["company_id"] == "CMP-003"
    assert data["machines"]
    assert {m["companyId"] for m in data["machines"]} == {"CMP-003"}


def test_machine_of_other_company_is_forbidden():
    headers = login()
    token = headers["Authorization"].removeprefix("Bearer ")
    manual = client.get(f"/api/machines/{OTHER_MACHINE}/manual", params={"token": token})
    assert manual.status_code == 403
    assert client.get(f"/api/machines/{OTHER_MACHINE}/manual", headers=headers).status_code == 403
    assert client.get(f"/api/machines/{OTHER_MACHINE}/manual").status_code == 401
    chat = client.post("/api/chat", headers=headers, json={"machine_id": OTHER_MACHINE, "message": "hi"})
    assert chat.status_code == 403


def test_history_of_another_user_is_not_visible():
    main.save_chat_message("shared-session", "USR-001", OTHER_MACHINE, "user", "secret")
    res = client.get("/api/history/shared-session", headers=login())
    assert res.status_code == 200
    assert res.json()["history"] == []


def test_logout_invalidates_token():
    headers = login()
    assert client.post("/api/logout", headers=headers).status_code == 200
    assert client.get("/api/machines", headers=headers).status_code == 401


def test_status_follows_visibility():
    tech = client.get("/api/machines/MCH-0004/status", headers=login()).json()
    assert tech["visible"] and tech["status"] and tech["alarms_30d"] > 0
    commercial = client.get("/api/machines/MCH-0004/status", headers=login("ignacio.rueda@ebro.example"))
    assert commercial.json() == {"visible": False}
    assert client.get(f"/api/machines/{OTHER_MACHINE}/status", headers=login()).status_code == 403
