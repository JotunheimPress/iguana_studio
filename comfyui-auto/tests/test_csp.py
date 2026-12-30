"""The page may show images and videos from the browser's own storage (service.BlobPolicy)."""
import logging

from fastapi.testclient import TestClient
from pytincture.backend import app as backend

import service

OURS = backend.SERVICE_CONTENT_SECURITY_POLICY


def test_the_page_allows_blobs_and_nothing_else_changes():
    web = TestClient(service.app, base_url="http://localhost")
    for path in ("/iguana/", "/api/health", "/istatic/studio.css"):
        got = web.get(path).headers["content-security-policy"]
        assert "img-src 'self' data: https: blob:; media-src 'self' blob:;" in got, path
        assert got.replace(" blob:; media-src 'self' blob:;", ";", 1) == OURS, path


def test_a_policy_of_another_shape_is_left_alone(caplog):
    for policy in ("default-src 'self'", "img-src 'self'; media-src 'none'", ""):
        assert service.allow_blobs(policy) is None
    wrapped = service.BlobPolicy(None)
    with caplog.at_level(logging.WARNING):
        for _ in range(3):
            pair = (b"content-security-policy", b"default-src 'self'")
            assert wrapped._header(*pair) == pair
    assert len([r for r in caplog.records if "allow_blobs" in r.message]) == 1


def test_a_policy_that_already_allows_blobs_is_not_doubled():
    assert service.allow_blobs("img-src 'self' blob:") == "img-src 'self' blob:; media-src 'self' blob:"
