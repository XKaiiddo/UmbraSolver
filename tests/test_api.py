from starlette.testclient import TestClient

import umbra.api as api
from umbra.jars import JarStore
from umbra.models import ChallengeType, Detection, Provider, SolveResult
from umbra.solver import now_iso


def fake_result(url: str = "https://target.example", success: bool = True) -> SolveResult:
    det = Detection(provider=Provider.CLOUDFLARE, type=ChallengeType.CF_TURNSTILE_MANAGED, status=200)
    return SolveResult(
        url=url,
        provider=Provider.CLOUDFLARE,
        solver="cloudflare",
        success=success,
        challenge=det,
        method="browser",
        cookies={"cf_clearance": "abc123"} if success else {},
        token="abc123" if success else None,
        token_type="cf_clearance" if success else None,
        user_agent="Mozilla/5.0 test",
        verified=True if success else None,
        verify_status=200 if success else None,
        elapsed=1.5,
        solved_at=now_iso() if success else None,
        error=None if success else "no clearance",
    )


def test_info():
    client = TestClient(api.app)
    r = client.get("/v1")
    assert r.status_code == 200
    body = r.json()
    assert body["name"] == "Umbra Solver"
    assert "cloudflare" in body["endpoints"]


def test_health():
    client = TestClient(api.app)
    body = client.get("/v1/health").json()
    assert body["version"]
    assert "browser_available" in body


def test_solvers_lists_all_providers():
    client = TestClient(api.app)
    body = client.get("/v1/solvers").json()
    providers = {s["provider"] for s in body["solvers"]}
    assert providers == {"cloudflare", "recaptcha", "hcaptcha"}


def test_solve_requires_url():
    client = TestClient(api.app)
    r = client.post("/v1/cloudflare/solve", json={})
    assert r.status_code == 400
    assert r.json()["ok"] is False


def test_get_solve_envelope(monkeypatch):
    monkeypatch.setattr(api, "solve_target", lambda *a, **k: fake_result())
    monkeypatch.setattr(api, "JARS", JarStore("/tmp/umbra-api-test-jars"))
    client = TestClient(api.app)
    r = client.get("/v1/cloudflare/solve", params={"url": "https://target.example"})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["result"]["token"] == "abc123"
    assert body["challenge"]["type"] == "cloudflare.turnstile.managed"
    assert body["timing"]["elapsed_ms"] >= 0


def test_post_turnstile_and_case_insensitive_path(monkeypatch):
    monkeypatch.setattr(api, "solve_target", lambda *a, **k: fake_result())
    client = TestClient(api.app)
    r = client.post("/v1/CloudFlare/Turnstile", json={"url": "https://target.example", "save": False})
    assert r.status_code == 200
    assert r.json()["ok"] is True


def test_save_writes_jar(monkeypatch, tmp_path):
    monkeypatch.setattr(api, "solve_target", lambda *a, **k: fake_result())
    store = JarStore(tmp_path)
    monkeypatch.setattr(api, "JARS", store)
    client = TestClient(api.app)
    body = client.post("/v1/cloudflare/solve", json={"url": "https://target.example", "save": True}).json()
    jar_id = body["result"]["jar_id"]
    assert jar_id
    assert (tmp_path / f"{jar_id}.json").exists()

    listing = client.get("/v1/jars").json()["jars"]
    assert listing[0]["id"] == jar_id

    one = client.get(f"/v1/jars/{jar_id}").json()
    assert one["jar"]["cookies"]["cf_clearance"] == "abc123"

    removed = client.delete(f"/v1/jars/{jar_id}")
    assert removed.status_code == 200
    assert client.get(f"/v1/jars/{jar_id}").status_code == 404


def test_job_lifecycle(monkeypatch):
    import time

    monkeypatch.setattr(api, "solve_target", lambda *a, **k: fake_result())
    client = TestClient(api.app)
    r = client.post("/v1/jobs", json={"url": "https://target.example", "solver": "cloudflare"})
    assert r.status_code == 202
    job_id = r.json()["job_id"]

    body = {"status": "queued"}
    for _ in range(100):
        body = client.get(f"/v1/jobs/{job_id}").json()
        if body["status"] in ("done", "failed"):
            break
        time.sleep(0.05)
    assert body["status"] == "done"
    assert body["result"]["ok"] is True


def test_api_key_guard(monkeypatch):
    monkeypatch.setenv("UMBRA_API_KEY", "secret-key")
    monkeypatch.setattr(api, "solve_target", lambda *a, **k: fake_result())
    client = TestClient(api.app)

    assert client.get("/v1").status_code == 200          # info stays open
    assert client.get("/v1/health").status_code == 200   # health stays open

    denied = client.post("/v1/cloudflare/solve", json={"url": "https://target.example"})
    assert denied.status_code == 401
    assert denied.json()["ok"] is False

    allowed = client.post(
        "/v1/cloudflare/solve",
        json={"url": "https://target.example"},
        headers={"X-API-Key": "secret-key"},
    )
    assert allowed.status_code == 200
    assert allowed.json()["ok"] is True


def test_get_detect_and_alias_routes(monkeypatch):
    from umbra.models import ChallengeType, Detection

    det = Detection(provider=Provider.CLOUDFLARE, type=ChallengeType.CF_TURNSTILE_MANAGED, status=200)
    monkeypatch.setattr(api, "detect_url", lambda *a, **k: det)
    monkeypatch.setattr(api, "solve_target", lambda *a, **k: fake_result())
    client = TestClient(api.app)

    body = client.get("/v1/cloudflare/detect", params={"url": "https://target.example"}).json()
    assert body["ok"] is True
    assert body["challenge"]["type"] == "cloudflare.turnstile.managed"

    # Case-insensitive aliases must reach the same handler.
    assert client.get("/V1/CLOUDFLARE/TURNSTILE", params={"url": "https://x.example"}).status_code == 200
    assert client.post("/v1/Recaptcha/V3", json={"url": "https://x.example"}).status_code == 200


def test_missing_url_errors_have_envelope():
    client = TestClient(api.app)
    r = client.get("/v1/hcaptcha/solve")
    assert r.status_code == 400
    body = r.json()
    assert body["ok"] is False
    assert "url" in body["error"]
    assert body["request_id"]
