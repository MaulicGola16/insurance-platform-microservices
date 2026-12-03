"""Route table (BR-1, BR-2) — prefixes, upstreams, public routes — plus the path guard (BR-7).

Keep in sync with specs/02-architecture.md §3 (change the spec first).
"""

import re
from dataclasses import dataclass
from urllib.parse import unquote_to_bytes


@dataclass(frozen=True)
class Route:
    prefix: str
    upstream: str
    public: tuple[
        tuple[str, str], ...
    ] = ()  # (method, pattern) needing no token; token still verified if sent
    public_methods: tuple[str, ...] = ()  # every path under the prefix is public for these methods
    write_role: str | None = None  # role required for non-GET/HEAD methods (BR-6)
    slow: bool = False  # LLM-backed upstream → AI_UPSTREAM_TIMEOUT_MS (ADR-0005)


ROUTES: tuple[Route, ...] = (
    Route(
        "/api/auth",
        "auth",
        public=(("POST", "/api/auth/signup"), ("POST", "/api/auth/login"), ("POST", "/api/auth/refresh")),
    ),
    Route("/api/catalog", "catalog", public_methods=("GET", "HEAD"), write_role="ADMIN"),
    Route(
        "/api/quotes",
        "quote",
        public=(("POST", "/api/quotes"), ("POST", "/api/quotes/compare"), ("GET", "/api/quotes/:id")),
    ),
    Route("/api/policies", "policy"),
    Route("/api/payments", "payment"),
    Route("/api/claims", "claims"),
    Route("/api/notifications", "notification"),
    Route("/api/knowledge", "rag", slow=True),  # ADR-0005; document writes are ADMIN-only in rag-service
    Route("/api/assistant", "agent", slow=True),  # ADR-0005
    Route("/api/kyc", "kyc"),  # ADR-0008
)

# Rate-limited per user (BR-8): every call here costs LLM tokens.
AI_CHAT_PATHS = frozenset({"/api/assistant/chat", "/api/knowledge/ask", "/api/assistant/recommendations"})

UPLOAD_ROUTE = re.compile(r"^/api/(claims/[^/]+/documents|knowledge/documents|kyc/me/documents)$")
_VALID_ESCAPES = re.compile(r"%(?![0-9A-Fa-f]{2})")
_ENCODED_SLASH = re.compile(r"%(2f|5c)", re.IGNORECASE)
_STILL_ENCODED = re.compile(r"%[0-9A-Fa-f]{2}")


def find_route(path: str) -> Route | None:
    return next((r for r in ROUTES if path == r.prefix or path.startswith(f"{r.prefix}/")), None)


def _matches(pattern: str, path: str) -> bool:
    p, a = pattern.split("/"), path.split("/")
    return len(p) == len(a) and all(
        seg == part or (seg.startswith(":") and part) for seg, part in zip(p, a, strict=True)
    )


def is_public(route: Route, method: str, path: str) -> bool:
    if method in route.public_methods:
        return True
    return any(m == method and _matches(pattern, path) for m, pattern in route.public)


def check_path(raw_path: str) -> str | None:
    """Returns the decoded path, or None if the request must be rejected with 404 (BR-1, BR-7)."""
    if _ENCODED_SLASH.search(raw_path) or _VALID_ESCAPES.search(raw_path):
        return None
    try:
        decoded = unquote_to_bytes(raw_path).decode("utf-8")
    except UnicodeDecodeError:
        return None
    if _STILL_ENCODED.search(decoded):  # double encoding, e.g. %252e
        return None
    if "\\" in decoded or "//" in decoded:
        return None
    segments = decoded.split("/")[1:]
    if any(s in (".", "..") or s.lower() == "internal" for s in segments):
        return None
    return decoded if find_route(decoded) else None
