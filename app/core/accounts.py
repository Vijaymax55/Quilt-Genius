"""Which accounts are tests rather than people."""
from __future__ import annotations

TEST_DOMAINS = {"example.com", "example.org", "example.net"}
TEST_SUFFIXES = (".quilt", ".test", ".example", ".invalid", ".localhost")   # sim.quilt, demo.quilt, test.quilt ...


def is_test_account(email: str) -> bool:
    domain = (email or "").rsplit("@", 1)[-1].lower()
    return domain in TEST_DOMAINS or domain.endswith(TEST_SUFFIXES)
