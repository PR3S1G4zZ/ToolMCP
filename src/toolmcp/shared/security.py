"""Path sandboxing and URL SSRF validation guards."""

from __future__ import annotations

import ipaddress
import os
import re
import socket
from pathlib import Path
from typing import Callable, Iterable
from urllib.parse import urlparse

SAFE_ID_PATTERN = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
DEFAULT_MAX_FILE_BYTES = 50 * 1024 * 1024  # 50 MB


class SecurityError(ValueError):
    """Raised when a path, identifier, or URL violates security policy."""


def validate_safe_id(value: str, label: str = "id") -> str:
    """Validate identifiers used in filesystem paths to prevent traversal."""
    if not SAFE_ID_PATTERN.fullmatch(value):
        raise SecurityError(
            f"Invalid {label} {value!r}: must match ^[a-zA-Z0-9_-]{{1,64}}$."
        )
    return value


def parse_allowed_dirs(
    env_var: str = "TOOLMCP_ALLOWED_DIRS",
    defaults: Iterable[Path] = (),
) -> list[Path]:
    """Build list of resolved root directories allowed for local file operations."""
    roots: list[Path] = []
    raw_env = os.environ.get(env_var, "").strip()
    if raw_env:
        for entry in raw_env.split(os.pathsep):
            cleaned = entry.strip()
            if cleaned:
                roots.append(Path(cleaned).expanduser().resolve(strict=False))
    for item in defaults:
        resolved = Path(item).expanduser().resolve(strict=False)
        if resolved not in roots:
            roots.append(resolved)
    return roots


def _ensure_within_roots(path: Path, allowed_roots: Iterable[Path]) -> None:
    roots = list(allowed_roots)
    if not roots:
        return
    if not any(path.is_relative_to(root) for root in roots):
        roots_display = ", ".join(str(r) for r in roots)
        raise SecurityError(
            f"Access denied for path {str(path)!r}. Allowed roots: [{roots_display}]."
        )


def validate_read_path(
    path_str: str,
    allowed_roots: Iterable[Path],
    max_bytes: int = DEFAULT_MAX_FILE_BYTES,
) -> Path:
    """Resolve an input file path and enforce sandbox root and size checks."""
    if not path_str or not path_str.strip():
        raise SecurityError("File path cannot be empty.")
    candidate = Path(path_str).expanduser().resolve(strict=False)
    _ensure_within_roots(candidate, allowed_roots)
    if not candidate.exists():
        raise FileNotFoundError(f"Input file not found: {candidate}")
    if not candidate.is_file():
        raise SecurityError(f"Path must point to a regular file: {candidate}")
    size = candidate.stat().st_size
    if size > max_bytes:
        raise SecurityError(
            f"File {candidate.name} ({size} bytes) exceeds limit of {max_bytes} bytes."
        )
    return candidate


def validate_write_path(path_str: str, allowed_roots: Iterable[Path]) -> Path:
    """Resolve an output path and enforce allowed write root boundaries."""
    if not path_str or not path_str.strip():
        raise SecurityError("Output path cannot be empty.")
    candidate = Path(path_str).expanduser().resolve(strict=False)
    _ensure_within_roots(candidate, allowed_roots)
    return candidate


def _is_disallowed_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def _default_dns_resolver(hostname: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    return [info[4][0] for info in infos if info[4]]


def validate_public_url(
    url: str,
    *,
    allow_private_network: bool = False,
    dns_resolver: Callable[[str, int], list[str]] | None = None,
) -> str:
    """Validate HTTP(S) URL and block SSRF targets such as loopback or private networks."""
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"}:
        raise SecurityError(
            f"Unsupported URL scheme {parsed.scheme!r}: only http and https are allowed."
        )
    if not parsed.hostname:
        raise SecurityError("URL must contain a valid hostname.")
    if parsed.username or parsed.password:
        raise SecurityError("URLs containing embedded credentials are not allowed.")

    if allow_private_network:
        return cleaned

    hostname = parsed.hostname.lower().rstrip(".")
    blocked_names = {"localhost", "localhost.localdomain", "metadata.google.internal"}
    if hostname in blocked_names or hostname.endswith((".local", ".internal", ".localhost")):
        raise SecurityError(f"Blocked internal hostname: {hostname!r}.")

    try:
        literal_ip = ipaddress.ip_address(hostname)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        if _is_disallowed_ip(literal_ip):
            raise SecurityError(f"Blocked private or non-routable IP address: {hostname}.")
        return cleaned

    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    resolver = dns_resolver or _default_dns_resolver
    try:
        resolved_ips = resolver(hostname, port)
    except OSError as exc:
        raise SecurityError(f"Could not resolve hostname {hostname!r}: {exc}") from exc

    if not resolved_ips:
        raise SecurityError(f"Hostname {hostname!r} did not resolve to any IP address.")

    for ip_str in resolved_ips:
        # Strip IPv6 zone identifier if present
        ip_clean = ip_str.split("%", 1)[0]
        ip_obj = ipaddress.ip_address(ip_clean)
        if _is_disallowed_ip(ip_obj):
            raise SecurityError(
                f"Hostname {hostname!r} resolved to blocked IP {ip_clean}."
            )

    return cleaned
