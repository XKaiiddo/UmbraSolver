"""Umbra Solver - local Cloudflare / reCAPTCHA / hCaptcha solving framework.

No third-party solving services. A hardened browser does the work, locally.

    from umbra import solve_target
    result = solve_target("https://target.example")
"""

from .detect import detect_any, detect_cloudflare, detect_recaptcha, detect_hcaptcha
from .dispatcher import detect_url, solve_target
from .jars import JarStore
from .models import (
    ChallengeType,
    Detection,
    Provider,
    SolveOptions,
    SolveResult,
    SolverError,
)
from .solver import CloudflareSolver, solve

__version__ = "2.0.0"

__all__ = [
    "ChallengeType",
    "Detection",
    "Provider",
    "SolveOptions",
    "SolveResult",
    "SolverError",
    "CloudflareSolver",
    "JarStore",
    "solve",
    "solve_target",
    "detect_url",
    "detect_any",
    "detect_cloudflare",
    "detect_recaptcha",
    "detect_hcaptcha",
    "__version__",
]
