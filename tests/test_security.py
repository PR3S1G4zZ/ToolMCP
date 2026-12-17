"""Tests for path sandboxing, identifier validation, and SSRF protection."""

from __future__ import annotations

from pathlib import Path

import pytest

from toolmcp.shared.security import (
    SecurityError,
    validate_public_url,
    validate_read_path,
    validate_safe_id,
    validate_write_path,
)


def test_validate_safe_id() -> None:
    assert validate_safe_id("run_abc-123", "run_id") == "run_abc-123"
    for bad in ("", "../etc", "run/1", "run 1", "a" * 65, "run:1"):
        with pytest.raises(SecurityError):
            validate_safe_id(bad, "run_id")


def test_validate_read_and_write_paths(tmp_path: Path) -> None:
    allowed = tmp_path / "allowed"
    outside = tmp_path / "outside"
    allowed.mkdir()
    outside.mkdir()

    ok_file = allowed / "sample.csv"
    ok_file.write_text("a,b\n1,2\n", encoding="utf-8")
    outside_file = outside / "secret.csv"
    outside_file.write_text("x\n", encoding="utf-8")

    assert validate_read_path(str(ok_file), [allowed]) == ok_file.resolve()

    with pytest.raises(SecurityError):
        validate_read_path(str(outside_file), [allowed])

    with pytest.raises(FileNotFoundError):
        validate_read_path(str(allowed / "missing.csv"), [allowed])

    with pytest.raises(SecurityError):
        validate_read_path(str(ok_file), [allowed], max_bytes=2)

    out_ok = validate_write_path(str(allowed / "sub" / "report.docx"), [allowed])
    assert out_ok == (allowed / "sub" / "report.docx").resolve()

    with pytest.raises(SecurityError):
        validate_write_path(str(outside / "evil.docx"), [allowed])


def test_validate_public_url_blocks_ssrf() -> None:
    def public_dns(host: str, port: int) -> list[str]:
        return ["93.184.216.34"]
    assert (
        validate_public_url("https://example.com/data", dns_resolver=public_dns)
        == "https://example.com/data"
    )

    for bad_url in (
        "file:///etc/passwd",
        "ftp://example.com/a",
        "https://user:pass@example.com/",
        "http://localhost:8000/secret",
        "http://127.0.0.1/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/internal",
        "http://service.internal/api",
    ):
        with pytest.raises(SecurityError):
            validate_public_url(bad_url, dns_resolver=public_dns)

    # DNS rebinding / hostname resolving to loopback must be blocked
    def rebind_dns(host: str, port: int) -> list[str]:
        return ["127.0.0.1"]
    with pytest.raises(SecurityError):
        validate_public_url("https://rebind.example.com/", dns_resolver=rebind_dns)

    # Opt-in private network access
    assert (
        validate_public_url("http://127.0.0.1:8080/test", allow_private_network=True)
        == "http://127.0.0.1:8080/test"
    )
