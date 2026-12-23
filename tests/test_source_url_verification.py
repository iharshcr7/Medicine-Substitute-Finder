"""Source URL verification tests (SSRF prevention, redirects, limits)."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services import source_url_verification_service as module  # noqa: E402
from app.services.source_url_verification_service import (  # noqa: E402
    OUTCOME_ACCESSIBLE,
    OUTCOME_BLOCKED,
    OUTCOME_FAILED,
    OUTCOME_INACCESSIBLE,
    SourceUrlVerifier,
)

PUBLIC_IP = {"93.184.216.34"}


class SourceUrlVerificationTest(unittest.TestCase):
    def check(self, url, *, addresses=None, responses=None, max_bytes=None):
        addresses = PUBLIC_IP if addresses is None else addresses
        responses = responses or {}
        self.pinned_addresses = []

        def fake_fetch(target, *, address, timeout_seconds, max_bytes):
            self.pinned_addresses.append(address)
            result = responses.get(target)
            if isinstance(result, Exception):
                raise result
            return (200, {}, 100) if result is None else result

        with patch.object(module, "_resolve_host_ips", return_value=addresses), \
             patch.object(module, "_http_fetch", side_effect=fake_fetch):
            verifier = SourceUrlVerifier(max_bytes=max_bytes) if max_bytes else SourceUrlVerifier()
            return verifier.check(url)

    def test_valid_https_url_is_accessible(self):
        result = self.check("https://example.test/label")
        self.assertTrue(result.accessible)
        self.assertEqual(result.outcome, OUTCOME_ACCESSIBLE)
        self.assertEqual(result.http_status, 200)
        self.assertEqual(result.hostname, "example.test")
        self.assertIsNotNone(result.checked_at)

    def test_http_external_url_is_rejected(self):
        result = self.check("http://example.test/label")
        self.assertEqual(result.outcome, OUTCOME_FAILED)
        self.assertFalse(result.accessible)
        self.assertIn("https", result.error)

    def test_invalid_url_is_rejected(self):
        for url in ("not a url", "ftp://example.test/file", "https://"):
            self.assertEqual(self.check(url).outcome, OUTCOME_FAILED, url)

    def test_inaccessible_url(self):
        result = self.check(
            "https://example.test/missing",
            responses={"https://example.test/missing": (404, {}, 10)},
        )
        self.assertFalse(result.accessible)
        self.assertEqual(result.outcome, OUTCOME_INACCESSIBLE)
        self.assertEqual(result.http_status, 404)

    def test_redirect_is_followed_and_final_url_recorded(self):
        result = self.check("https://example.test/old", responses={
            "https://example.test/old": (302, {"location": "https://example.test/new"}, 0),
            "https://example.test/new": (200, {}, 10),
        })
        self.assertTrue(result.accessible)
        self.assertEqual(result.final_url, "https://example.test/new")
        self.assertEqual(result.redirect_count, 1)

    def test_redirect_to_private_ip_is_blocked(self):
        resolved = iter([{"93.184.216.34"}, {"10.0.0.5"}])
        with patch.object(module, "_resolve_host_ips",
                          side_effect=lambda host: next(resolved)), \
             patch.object(module, "_http_fetch",
                          return_value=(302, {"location": "https://internal.test/"}, 0)):
            result = SourceUrlVerifier().check("https://example.test/old")
        self.assertEqual(result.outcome, OUTCOME_BLOCKED)
        self.assertFalse(result.accessible)

    def test_localhost_is_blocked(self):
        for address in ("127.0.0.1", "::1"):
            result = self.check("https://localhost/label", addresses={address})
            self.assertEqual(result.outcome, OUTCOME_BLOCKED, address)

    def test_private_and_link_local_networks_are_blocked(self):
        for address in ("10.1.2.3", "192.168.1.5", "172.16.0.1",
                        "169.254.169.254", "fd00::1", "0.0.0.0"):
            result = self.check("https://internal.test/", addresses={address})
            self.assertEqual(result.outcome, OUTCOME_BLOCKED, address)

    def test_one_blocked_address_among_public_ones_is_blocked(self):
        result = self.check("https://mixed.test/",
                            addresses={"93.184.216.34", "192.168.0.10"})
        self.assertEqual(result.outcome, OUTCOME_BLOCKED)

    def test_timeout(self):
        result = self.check(
            "https://example.test/slow",
            responses={"https://example.test/slow": httpx.TimeoutException("timeout")},
        )
        self.assertEqual(result.outcome, OUTCOME_FAILED)
        self.assertIn("timed out", result.error)

    def test_oversized_response(self):
        result = self.check(
            "https://example.test/big",
            responses={"https://example.test/big": (200, {}, 10_000)},
            max_bytes=1024,
        )
        self.assertEqual(result.outcome, OUTCOME_FAILED)
        self.assertIn("size limit", result.error)

    def test_too_many_redirects(self):
        with patch.object(module, "_resolve_host_ips", return_value=PUBLIC_IP), \
             patch.object(module, "_http_fetch",
                          side_effect=lambda url, **kwargs: (
                              302, {"location": url + "x"}, 0)):
            result = SourceUrlVerifier().check("https://example.test/")
        self.assertEqual(result.outcome, OUTCOME_FAILED)
        self.assertIn("redirects", result.error)

    def test_unresolvable_hostname(self):
        with patch.object(module, "_resolve_host_ips",
                          side_effect=OSError("no such host")):
            result = SourceUrlVerifier().check("https://missing.test/")
        self.assertEqual(result.outcome, OUTCOME_FAILED)

    def test_connection_is_pinned_to_the_validated_ip(self):
        self.check("https://example.test/label", addresses={"93.184.216.34"})
        self.assertEqual(self.pinned_addresses, ["93.184.216.34"])

    def test_public_ipv6_is_allowed_and_pinned(self):
        result = self.check("https://example.test/label",
                            addresses={"2606:4700::6810:179a"})
        self.assertEqual(result.outcome, OUTCOME_ACCESSIBLE)
        self.assertEqual(self.pinned_addresses, ["2606:4700::6810:179a"])

    def test_ipv4_mapped_ipv6_private_address_is_blocked(self):
        result = self.check("https://example.test/", addresses={"::ffff:10.0.0.5"})
        self.assertEqual(result.outcome, OUTCOME_BLOCKED)

    def test_malformed_dns_answer_is_blocked(self):
        result = self.check("https://example.test/", addresses={"not-an-ip"})
        self.assertEqual(result.outcome, OUTCOME_BLOCKED)

    def test_dns_timeout(self):
        with patch.object(module, "_resolve_host_ips", side_effect=TimeoutError("dns")):
            result = SourceUrlVerifier().check("https://example.test/")
        self.assertEqual(result.outcome, OUTCOME_FAILED)

    def test_each_redirect_hop_is_re_resolved_and_pinned(self):
        resolved = iter([{"93.184.216.34"}, {"8.8.8.8"}])

        def fake_fetch(target, *, address, timeout_seconds, max_bytes):
            self.pinned_addresses.append(address)
            if target == "https://example.test/old":
                return (302, {"location": "https://other.test/new"}, 0)
            return (200, {}, 10)

        self.pinned_addresses = []
        with patch.object(module, "_resolve_host_ips",
                          side_effect=lambda host: next(resolved)), \
             patch.object(module, "_http_fetch", side_effect=fake_fetch):
            result = SourceUrlVerifier().check("https://example.test/old")
        self.assertTrue(result.accessible)
        self.assertEqual(self.pinned_addresses, ["93.184.216.34", "8.8.8.8"])


if __name__ == "__main__":
    unittest.main()
