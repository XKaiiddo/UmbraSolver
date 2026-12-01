"""Cookie/token jar storage: the 'save method'.

Every successful solve can be persisted as a JSON jar:

    data/jars/{jar_id}.json
    {
      "id": "a1b2c3d4",
      "provider": "cloudflare",
      "type": "cloudflare.turnstile.managed",
      "url": "...",
      "host": "...",
      "created_at": "...",
      "expires_hint_s": 1800,
      "cookies": {"cf_clearance": "..."},
      "token": "...",
      "token_type": "cf_clearance",
      "user_agent": "Mozilla/5.0 ...",
      "verified": true,
      "verify_status": 200
    }

Reuse requires the same egress IP and the exact same User-Agent.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path
from typing import Any

from .models import Provider, SolveOptions, SolveResult, SolverError
from .solver import CloudflareSolver, now_iso

DEFAULT_ROOT = Path(os.environ.get("UMBRA_JAR_DIR", "data/jars"))
EXPIRY_HINT = {
    "cf_clearance": 1800,
    "turnstile": 300,
    "recaptcha": 120,
    "hcaptcha": 120,
}


class JarStore:
    def __init__(self, root: Path | str | None = None):
        self.root = Path(root or DEFAULT_ROOT)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, jar_id: str) -> Path:
        if not jar_id.replace("-", "").isalnum():
            raise SolverError("invalid jar id")
        return self.root / f"{jar_id}.json"

    def save(self, result: SolveResult) -> str:
        if not result.success:
            raise SolverError("refusing to save a failed solve")
        jar_id = uuid.uuid4().hex[:12]
        token_type = result.token_type or "cf_clearance"
        record = {
            "id": jar_id,
            **result.to_dict(),
            "host": _host(result.url),
            "created_epoch": int(time.time()),
            "expires_hint_s": EXPIRY_HINT.get(token_type, 300),
        }
        self._path(jar_id).write_text(json.dumps(record, indent=2), encoding="utf-8")
        return jar_id

    def load(self, jar_id: str) -> dict[str, Any]:
        path = self._path(jar_id)
        if not path.exists():
            raise SolverError(f"jar {jar_id} not found")
        return json.loads(path.read_text(encoding="utf-8"))

    def list(self, limit: int = 100) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        files = sorted(self.root.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        for path in files[:limit]:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            items.append({
                "id": data.get("id"),
                "provider": data.get("provider"),
                "type": (data.get("challenge") or {}).get("type"),
                "url": data.get("url"),
                "token_type": data.get("token_type"),
                "created_at": data.get("created_at") or data.get("solved_at"),
                "expires_hint_s": data.get("expires_hint_s"),
                "verified": data.get("verified"),
                "file": path.name,
            })
        return items

    def delete(self, jar_id: str) -> bool:
        path = self._path(jar_id)
        if path.exists():
            path.unlink()
            return True
        return False

    def check(self, jar_id: str, options: SolveOptions | None = None) -> SolveResult:
        record = self.load(jar_id)
        provider = record.get("provider")
        url = record.get("url") or ""
        cookies = record.get("cookies") or {}
        ua = record.get("user_agent") or ""
        options = options or SolveOptions()

        if provider == Provider.CLOUDFLARE.value and cookies:
            result = CloudflareSolver(options).solve_with_cookies(url, cookies, ua)
            result.provider = Provider.CLOUDFLARE
            result.solver = "cloudflare"
        else:
            result = SolveResult(
                url=url,
                provider=Provider(provider) if provider else Provider.UNKNOWN,
                solver=record.get("solver"),
                success=False,
                cookies=cookies,
                token=record.get("token"),
                token_type=record.get("token_type"),
                user_agent=ua,
                method="reuse",
                verified=None,
                error="this provider's token cannot be verified without the target's secret key",
            )
        result.jar_id = jar_id
        result.solved_at = now_iso() if result.success else result.solved_at
        return result


def _host(url: str) -> str:
    try:
        from urllib.parse import urlparse

        return urlparse(url).hostname or ""
    except Exception:
        return ""
