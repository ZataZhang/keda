"""验证维护者固定目标、授权隔离、过期和服务退避。"""

import pytest

from backend.core.shared.models.readiness import ProbeObservation, ProbeRequest
from backend.infrastructure import readiness_http as http


@pytest.mark.parametrize(
    "url,address",
    [
        ("http://host.example/v", "1.1.1.1"),
        ("https://*.example/v", "1.1.1.1"),
        ("https://user:pass@host.example/v", "1.1.1.1"),
        ("https://host.example/v?token=value", "1.1.1.1"),
        ("https://host.example/v", "127.0.0.1"),
        ("https://host.example/v", "::1"),
        ("https://host.example/v", "169.254.169.254"),
        ("https://host.example/v", "localhost"),
    ],
)
def test_invalid_target_never_connects(monkeypatch, url, address):
    monkeypatch.setattr(
        http.socket, "create_connection", lambda *args, **kwargs: pytest.fail("禁止连接")
    )
    policy = {"url": url, "address": address, "field": "version"}
    assert http.read_probe(ProbeRequest(policy, ("fixture",))).reason


def test_only_queue_reuses_probe_and_every_read_respects_backoff(monkeypatch):
    now = [100.0]
    calls = []

    def fetch(policy, token, when):
        calls.append(when)
        if len(calls) == 4:
            return ProbeObservation(when, when + 20, reason="限流")
        return ProbeObservation(when, when + 2, "v1")

    monkeypatch.setattr(http, "_fetch", fetch)
    monkeypatch.setattr(http.time, "time", lambda: now[0])
    monkeypatch.setattr(http, "_BACKOFF", {})
    monkeypatch.setenv("FIXTURE_AUTH", "a")
    policy = {"token_env": "FIXTURE_AUTH"}
    queued = ProbeRequest(policy, ("source",), {})
    critical = ProbeRequest(policy, ("source",))
    assert http.read_probe(queued).value == http.read_probe(queued).value == "v1"
    assert http.read_probe(critical).value == "v1" and len(calls) == 2
    now[0] += 2
    assert http.read_probe(queued).value == "v1" and len(calls) == 3
    assert http.read_probe(critical).reason == "限流"
    assert http.read_probe(queued).value is None and len(calls) == 4
    now[0] += 21
    assert http.read_probe(critical).value == "v1"
    monkeypatch.setenv("FIXTURE_AUTH", "b")
    assert http.read_probe(queued).value == "v1"
    monkeypatch.delenv("FIXTURE_AUTH")
    assert http.read_probe(queued).value is None and len(calls) == 6
