import io
import os
import zipfile
from pathlib import Path

import pytest
from docx import Document as DocxDocument
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from pptx import Presentation

# Use isolated test DB & workspaces
os.environ["NEURO_DATA_DIR"] = "/tmp/neuro_test_data"
os.environ["NEURO_WORKSPACES_DIR"] = "/tmp/neuro_test_ws"
os.environ["NEURO_JWT_SECRET"] = "test-jwt-secret-that-is-long-enough-for-hs256-32bytes"
os.environ["NEURO_ENCRYPTION_KEY"] = "3k4M8L8w8bV5hW1_4zV1aP7G6qQ9e8l1v4r5t6y7u8I="
os.environ["NVIDIA_API_KEY"] = ""

from app.config import get_settings
get_settings.cache_clear()
from app.db import init_db
from app.main import app


@pytest.fixture(scope="module")
def client():
    import shutil
    shutil.rmtree("/tmp/neuro_test_data", ignore_errors=True)
    shutil.rmtree("/tmp/neuro_test_ws", ignore_errors=True)
    init_db()
    with TestClient(app) as c:
        yield c


def _register_and_login(client: TestClient, email: str, name: str, password: str = "StrongPass123!"):
    r = client.post("/api/auth/register", json={"email": email, "name": name, "password": password})
    assert r.status_code == 201, r.text
    vtoken = r.json()["verification_token"]

    # Unverified login must fail
    r_unv = client.post("/api/auth/login", json={"email": email, "password": password})
    assert r_unv.status_code == 403

    r_ver = client.post("/api/auth/verify", json={"token": vtoken})
    assert r_ver.status_code == 200

    r_log = client.post("/api/auth/login", json={"email": email, "password": password})
    assert r_log.status_code == 200, r_log.text
    return r_log.json()


def test_health(client: TestClient):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_multi_tenant_isolation_and_exports(client: TestClient):
    import uuid
    s = uuid.uuid4().hex[:6]
    u1 = _register_and_login(client, f"alice-{s}@example.com", "Alice")
    u2 = _register_and_login(client, f"bob-{s}@example.com", "Bob")

    h1 = {"Authorization": f"Bearer {u1['access_token']}"}
    h2 = {"Authorization": f"Bearer {u2['access_token']}"}

    # Both users can create a project with the exact same name
    p1 = client.post("/api/projects", json={"name": "SharedName", "project_type": "app"}, headers=h1)
    p2 = client.post("/api/projects", json={"name": "SharedName", "project_type": "app"}, headers=h2)
    assert p1.status_code == 201
    assert p2.status_code == 201
    pid1 = p1.json()["id"]
    pid2 = p2.json()["id"]
    assert pid1 != pid2

    # Same user duplicate name must fail with 409
    p1_dup = client.post("/api/projects", json={"name": "SharedName", "project_type": "app"}, headers=h1)
    assert p1_dup.status_code == 409

    # Write a file as Alice (including a simulated secret string that must be scrubbed in exports)
    wf = client.put(
        f"/api/projects/{pid1}/file",
        json={"rel_path": "index.html", "content": "<h1>Alice App</h1><!-- nvapi-FAKE1234567890ABCDEFGH -->"},
        headers=h1,
    )
    assert wf.status_code == 200

    # Secret filename & path traversal must be blocked
    assert client.put(f"/api/projects/{pid1}/file", json={"rel_path": ".env", "content": "SECRET=1"}, headers=h1).status_code == 403
    assert client.put(f"/api/projects/{pid1}/file", json={"rel_path": "../../escape.txt", "content": "x"}, headers=h1).status_code == 400

    # Bob cannot read Alice's project or files
    assert client.get(f"/api/projects/{pid1}", headers=h2).status_code == 404
    assert client.get(f"/api/projects/{pid1}/file?path=index.html", headers=h2).status_code == 404

    # Alice's memory is isolated from Bob
    m1 = client.post("/api/memories", json={"project_id": pid1, "memory_type": "knowledge", "key": "secret_note", "content": "Alice private"}, headers=h1)
    assert m1.status_code == 201
    assert all(m["key"] != "secret_note" for m in client.get("/api/memories", headers=h2).json())

    # Refresh token rotation & reuse detection
    r_ref = client.post("/api/auth/refresh", json={"refresh_token": u1["refresh_token"]})
    assert r_ref.status_code == 200
    new_h1 = {"Authorization": f"Bearer {r_ref.json()['access_token']}"}

    # Export all formats and validate integrity
    for fmt in ("zip", "pdf", "docx", "pptx", "xlsx", "csv", "json", "md", "html"):
        exp = client.post(f"/api/exports/{pid1}", json={"format": fmt}, headers=new_h1)
        assert exp.status_code == 201, f"{fmt} failed: {exp.text}"
        exp_id = exp.json()["id"]
        # Bob cannot download Alice's export
        assert client.get(f"/api/exports/download/{exp_id}", headers=h2).status_code == 404
        dl = client.get(f"/api/exports/download/{exp_id}", headers=new_h1)
        assert dl.status_code == 200
        raw = dl.content
        assert b"nvapi-FAKE1234567890ABCDEFGH" not in raw
        if fmt == "zip":
            with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
                assert zf.testzip() is None
                assert "index.html" in zf.namelist()
        elif fmt == "pdf":
            assert raw.startswith(b"%PDF-")
        elif fmt == "docx":
            DocxDocument(io.BytesIO(raw))
        elif fmt == "pptx":
            Presentation(io.BytesIO(raw))
        elif fmt == "xlsx":
            load_workbook(io.BytesIO(raw))

    # Reusing already-rotated refresh token must be rejected
    assert client.post("/api/auth/refresh", json={"refresh_token": u1["refresh_token"]}).status_code == 401
