"""HTTP API (Starlette). GET and POST on every solve endpoint.

Base:      /v1
Solvers:   /v1/cloudflare, /v1/recaptcha, /v1/hcaptcha, /v1/solve (auto)
Stores:    /v1/jars
Jobs:      /v1/jobs

Paths are matched case-insensitively, so /v1/CloudFlare/Turnstile works too.
"""

from __future__ import annotations

import asyncio
import os
import sys
import threading
import time
import uuid
from typing import Any, Awaitable, Callable

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from . import __version__
from .dispatcher import detect_url, solve_target
from .jars import JarStore
from .models import ChallengeType, Provider, SolveResult
from .solver import now_iso
from .util import KIND_MAP as RECAPTCHA_KINDS
from .util import as_bool, options_from

STARTED_AT = time.time()
JOB_TTL = 900

MAX_CONCURRENCY = max(1, int(os.environ.get("UMBRA_MAX_CONCURRENCY", "2")))

# A wedged browser call cannot be cancelled: the worker thread holds the
# concurrency slot forever, so every later request queues and the whole API
# looks dead while /v1/health stays green. The watchdog turns that into a fast
# crash so the platform (Railway/Render/Fly restart policy) brings up a clean
# process. 0 disables it.
HARD_TIMEOUT_ENV = float(os.environ.get("UMBRA_HARD_TIMEOUT", "0") or 0)


class SolveWatchdog(threading.Thread):
    def __init__(self) -> None:
        super().__init__(daemon=True, name="umbra-solve-watchdog")
        self._lock = threading.Lock()
        self._runs: dict[int, tuple[float, float, str]] = {}
        self._seq = 0

    def arm(self, limit: float, label: str = "") -> int | None:
        if limit <= 0:
            return None
        with self._lock:
            self._seq += 1
            self._runs[self._seq] = (time.monotonic(), limit, label)
            return self._seq

    def disarm(self, token: int | None) -> None:
        if token is None:
            return
        with self._lock:
            self._runs.pop(token, None)

    def run(self) -> None:
        while True:
            time.sleep(1.0)
            now = time.monotonic()
            with self._lock:
                expired = [
                    (key, started, limit, label)
                    for key, (started, limit, label) in self._runs.items()
                    if now - started > limit
                ]
            if not expired:
                continue
            for _, started, limit, label in expired:
                sys.stderr.write(
                    f"umbra watchdog: solve exceeded {limit:.0f}s "
                    f"({label or 'unknown'}) - exiting so the platform restarts\n"
                )
            sys.stderr.flush()
            os._exit(70)


WATCHDOG = SolveWatchdog()
WATCHDOG.start()

_sem = asyncio.Semaphore(MAX_CONCURRENCY)

JARS = JarStore()
JOBS: dict[str, dict[str, Any]] = {}
_tasks: set[asyncio.Task] = set()

ENDPOINTS = {
    "info": ["GET /v1"],
    "health": ["GET /v1/health"],
    "solvers": ["GET /v1/solvers"],
    "cloudflare": [
        "GET|POST /v1/cloudflare/detect",
        "GET|POST /v1/cloudflare/solve",
        "GET|POST /v1/cloudflare/turnstile",
    ],
    "recaptcha": [
        "GET|POST /v1/recaptcha/solve",
        "GET|POST /v1/recaptcha/v2",
        "GET|POST /v1/recaptcha/v3",
        "GET|POST /v1/recaptcha/enterprise",
    ],
    "hcaptcha": ["GET|POST /v1/hcaptcha/solve"],
    "auto": ["GET|POST /v1/solve"],
    "jobs": ["POST /v1/jobs", "GET /v1/jobs/{id}"],
    "jars": [
        "GET /v1/jars",
        "POST /v1/jars",
        "GET /v1/jars/{id}",
        "DELETE /v1/jars/{id}",
        "POST /v1/jars/{id}/check",
    ],
}


class LowercasePath:
    """Match /v1/CloudFlare/Turnstile like /v1/cloudflare/turnstile."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            scope = dict(scope)
            scope["path"] = scope["path"].lower()
        await self.app(scope, receive, send)


class ApiKeyGuard:
    """Optional X-API-Key auth, enabled only when UMBRA_API_KEY is set."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        expected = os.environ.get("UMBRA_API_KEY")
        if not expected:
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if path in ("/v1", "/v1/health"):
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1")
                   for k, v in scope.get("headers", [])}
        if headers.get("x-api-key") != expected:
            await _err(401, "invalid or missing X-API-Key", _rid())(scope, receive, send)
            return
        await self.app(scope, receive, send)


def _rid() -> str:
    return uuid.uuid4().hex[:12]


def _err(status: int, message: str, rid: str, **extra) -> JSONResponse:
    return JSONResponse(
        {"ok": False, "request_id": rid, "timestamp": now_iso(), "error": message, **extra},
        status_code=status,
    )


async def _payload(request: Request) -> dict[str, Any]:
    data: dict[str, Any] = {}
    if request.method == "POST":
        try:
            body = await request.json()
            if isinstance(body, dict):
                data.update(body)
        except Exception:
            pass
    data.update({k: v for k, v in request.query_params.items() if k not in data})
    return data


def _envelope(result: SolveResult, rid: str, elapsed_ms: float, options: dict | None = None) -> dict[str, Any]:
    return {
        "ok": result.success,
        "request_id": rid,
        "timestamp": now_iso(),
        "provider": result.provider.value,
        "solver": result.solver,
        "target": {"url": result.url},
        "challenge": result.challenge.to_dict() if result.challenge else None,
        "result": {
            "success": result.success,
            "method": result.method,
            "token": result.token,
            "token_type": result.token_type,
            "cookies": dict(result.cookies),
            "user_agent": result.user_agent,
            "verified": result.verified,
            "verify_status": result.verify_status,
            "transcript": result.transcript,
            "jar_id": result.jar_id,
            "error": result.error,
            "extra": dict(result.extra),
        },
        "timing": {
            "detect_ms": None if result.detect_ms is None else round(result.detect_ms, 1),
            "solve_ms": None if result.solve_ms is None else round(result.solve_ms, 1),
            "elapsed_ms": round(elapsed_ms, 1),
        },
        "request": options or {},
        "error": result.error,
    }


def _solve_limit(options: Any) -> float:
    if HARD_TIMEOUT_ENV > 0:
        return HARD_TIMEOUT_ENV
    try:
        return float(getattr(options, "timeout", 60) or 60) * 2 + 60
    except (TypeError, ValueError):
        return 180.0


async def _execute(call: Callable[[], SolveResult], limit: float = 0.0,
                   label: str = "") -> SolveResult:
    async with _sem:
        token = WATCHDOG.arm(limit, label)
        try:
            return await asyncio.to_thread(call)
        finally:
            WATCHDOG.disarm(token)


async def _handle_solve(request: Request, solver: str) -> JSONResponse:
    rid = _rid()
    try:
        data = await _payload(request)
    except Exception as exc:
        return _err(400, f"bad payload: {exc}", rid)

    url = data.get("url")
    if not url or not str(url).startswith(("http://", "https://")):
        return _err(400, "field 'url' is required (http/https)", rid)

    options = options_from(data)
    kind = RECAPTCHA_KINDS.get(str(data.get("type") or "").lower()) if data.get("type") else None
    started = time.time()

    try:
        result = await _execute(
            lambda: solve_target(
                str(url),
                options,
                solver=solver,
                kind=kind,
                sitekey=data.get("sitekey"),
                action=data.get("action"),
            ),
            limit=_solve_limit(options),
            label=str(url),
        )
    except Exception as exc:
        return _err(500, f"solver crashed: {exc}", rid, provider=solver)

    if as_bool(data.get("save")) and result.success:
        try:
            result.jar_id = JARS.save(result)
        except Exception as exc:
            result.extra["jar_error"] = str(exc)

    echo = {
        "url": str(url),
        "solver": solver,
        "type": data.get("type"),
        "sitekey": data.get("sitekey"),
        "action": data.get("action"),
        "timeout": options.timeout,
        "headless": options.headless,
        "engine": options.engine,
        "proxy": bool(options.proxy),
        "save": as_bool(data.get("save"), False),
    }
    return JSONResponse(_envelope(result, rid, (time.time() - started) * 1000, echo))


async def _handle_detect(request: Request) -> JSONResponse:
    rid = _rid()
    data = await _payload(request)
    url = data.get("url")
    if not url:
        return _err(400, "field 'url' is required", rid)
    options = options_from(data)
    det = await asyncio.to_thread(detect_url, str(url), options)
    return JSONResponse({
        "ok": det.status is not None,
        "request_id": rid,
        "timestamp": now_iso(),
        "target": {"url": str(url)},
        "challenge": det.to_dict(),
        "error": None if det.status is not None else "preflight failed",
    })


async def _handle_info(request: Request) -> JSONResponse:
    return JSONResponse({
        "name": "Umbra Solver",
        "version": __version__,
        "api": "/v1",
        "endpoints": ENDPOINTS,
        "auth": (
            "X-API-Key required (UMBRA_API_KEY is set)"
            if os.environ.get("UMBRA_API_KEY")
            else "none (set UMBRA_API_KEY to require X-API-Key)"
        ),
        "limits": {"max_concurrency": MAX_CONCURRENCY},
    })


async def _handle_health(request: Request) -> JSONResponse:
    browser = True
    engine = "unknown"
    try:
        from .browser import _load_sync_playwright

        _, engine = _load_sync_playwright("auto")
    except Exception:
        browser = False
    return JSONResponse({
        "ok": browser,
        "status": "up" if browser else "degraded",
        "version": __version__,
        "uptime_s": round(time.time() - STARTED_AT, 1),
        "engine": engine,
        "browser_available": browser,
        "jobs": len(JOBS),
        "jars": len(JARS.list(limit=1000)),
        "max_concurrency": MAX_CONCURRENCY,
        "solve_watchdog": True,
        "hard_timeout_s": HARD_TIMEOUT_ENV or None,
    })


async def _handle_solvers(request: Request) -> JSONResponse:
    return JSONResponse({
        "ok": True,
        "solvers": [
            {
                "provider": "cloudflare",
                "solver": "cloudflare",
                "types": [t.value for t in ChallengeType if t.value.startswith("cloudflare.")],
                "outputs": ["cf_clearance", "turnstile token"],
            },
            {
                "provider": "recaptcha",
                "solver": "recaptcha",
                "types": [t.value for t in ChallengeType if t.value.startswith("recaptcha.")],
                "outputs": ["g-recaptcha-response token"],
                "audio": {"engine": "vosk", "model_env": "UMBRA_VOSK_MODEL"},
            },
            {
                "provider": "hcaptcha",
                "solver": "hcaptcha",
                "types": [t.value for t in ChallengeType if t.value.startswith("hcaptcha.")],
                "outputs": ["h-captcha-response token"],
            },
        ],
    })


async def _handle_jobs_create(request: Request) -> JSONResponse:
    rid = _rid()
    data = await _payload(request)
    url = data.get("url")
    if not url:
        return _err(400, "field 'url' is required", rid)

    job_id = uuid.uuid4().hex[:12]
    JOBS[job_id] = {
        "job_id": job_id,
        "status": "queued",
        "created_at": now_iso(),
        "created_epoch": time.time(),
        "payload": data,
        "result": None,
        "error": None,
    }

    async def runner() -> None:
        JOBS[job_id]["status"] = "running"
        options = options_from(data)
        solver = str(data.get("solver") or "auto")
        kind = RECAPTCHA_KINDS.get(str(data.get("type") or "").lower()) if data.get("type") else None
        started = time.time()
        try:
            result = await _execute(
                lambda: solve_target(str(url), options, solver=solver, kind=kind,
                                     sitekey=data.get("sitekey"), action=data.get("action")),
                limit=_solve_limit(options),
                label=str(url),
            )
            if as_bool(data.get("save")) and result.success:
                result.jar_id = JARS.save(result)
            JOBS[job_id]["result"] = _envelope(result, rid, (time.time() - started) * 1000)
            JOBS[job_id]["status"] = "done" if result.success else "failed"
        except Exception as exc:
            JOBS[job_id]["error"] = str(exc)
            JOBS[job_id]["status"] = "failed"
        finally:
            JOBS[job_id]["finished_epoch"] = time.time()

    task = asyncio.create_task(runner())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return JSONResponse(
        {"ok": True, "request_id": rid, "job_id": job_id, "status": "queued",
         "poll": f"/v1/jobs/{job_id}"},
        status_code=202,
    )


async def _handle_job_get(request: Request) -> JSONResponse:
    rid = _rid()
    job_id = request.path_params["job_id"]
    cutoff = time.time() - JOB_TTL
    for jid in [j for j, rec in JOBS.items() if rec["created_epoch"] < cutoff]:
        JOBS.pop(jid, None)

    job = JOBS.get(job_id)
    if not job:
        return _err(404, f"job {job_id} not found", rid)
    body = {
        "ok": job["status"] in ("queued", "running", "done"),
        "request_id": rid,
        "job_id": job_id,
        "status": job["status"],
        "created_at": job["created_at"],
        "result": job["result"],
        "error": job["error"],
    }
    return JSONResponse(body)


async def _handle_jars(request: Request) -> JSONResponse:
    rid = _rid()
    if request.method == "GET":
        return JSONResponse({"ok": True, "request_id": rid, "jars": JARS.list()})

    data = await _payload(request)
    jar_id = data.get("jar_id")
    if not jar_id:
        return _err(400, "field 'jar_id' is required", rid)
    try:
        record = JARS.load(str(jar_id))
    except Exception as exc:
        return _err(404, str(exc), rid)
    return JSONResponse({"ok": True, "request_id": rid, "jar": record})


async def _handle_jar_item(request: Request) -> JSONResponse:
    rid = _rid()
    jar_id = request.path_params["jar_id"]
    if request.method == "DELETE":
        removed = JARS.delete(jar_id)
        return JSONResponse({"ok": removed, "request_id": rid, "jar_id": jar_id, "removed": removed},
                            status_code=200 if removed else 404)
    try:
        record = JARS.load(jar_id)
    except Exception as exc:
        return _err(404, str(exc), rid)
    return JSONResponse({"ok": True, "request_id": rid, "jar": record})


async def _handle_jar_check(request: Request) -> JSONResponse:
    rid = _rid()
    jar_id = request.path_params["jar_id"]
    data = await _payload(request)
    options = options_from(data)
    started = time.time()
    try:
        result = await _execute(lambda: JARS.check(jar_id, options),
                                limit=_solve_limit(options), label=f"jar {jar_id}")
    except Exception as exc:
        return _err(404, str(exc), rid)
    return JSONResponse(_envelope(result, rid, (time.time() - started) * 1000))


def _route(path: str, handler, methods=("GET", "POST")) -> Route:
    return Route(path, handler, methods=list(methods))


async def _cf_detect(request):
    return await _handle_detect(request)


async def _auto_solve(request):
    return await _handle_solve(request, "auto")


async def _cf_solve(request):
    return await _handle_solve(request, "cloudflare")


async def _cf_turnstile(request):
    return await _handle_solve(request, "cloudflare")


async def _rc_solve(request):
    return await _handle_solve(request, "recaptcha")


async def _rc_v2(request):
    return await _handle_solve(request, "recaptcha")


async def _rc_v3(request):
    return await _handle_solve(request, "recaptcha")


async def _rc_enterprise(request):
    return await _handle_solve(request, "recaptcha")


async def _hc_solve(request):
    return await _handle_solve(request, "hcaptcha")


app = Starlette(
    routes=[
        Route("/v1", _handle_info, methods=["GET"]),
        Route("/v1/health", _handle_health, methods=["GET"]),
        Route("/v1/solvers", _handle_solvers, methods=["GET"]),
        _route("/v1/solve", _auto_solve),
        _route("/v1/cloudflare/detect", _cf_detect),
        _route("/v1/cloudflare/solve", _cf_solve),
        _route("/v1/cloudflare/turnstile", _cf_turnstile),
        _route("/v1/recaptcha/solve", _rc_solve),
        _route("/v1/recaptcha/v2", _rc_v2),
        _route("/v1/recaptcha/v3", _rc_v3),
        _route("/v1/recaptcha/enterprise", _rc_enterprise),
        _route("/v1/hcaptcha/solve", _hc_solve),
        Route("/v1/jobs", _handle_jobs_create, methods=["POST"]),
        Route("/v1/jobs/{job_id}", _handle_job_get, methods=["GET"]),
        Route("/v1/jars", _handle_jars, methods=["GET", "POST"]),
        Route("/v1/jars/{jar_id}", _handle_jar_item, methods=["GET", "DELETE"]),
        Route("/v1/jars/{jar_id}/check", _handle_jar_check, methods=["POST"]),
    ],
    middleware=[
        Middleware(LowercasePath),
        Middleware(ApiKeyGuard),
        Middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"]),
    ],
)
