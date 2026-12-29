import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/verifyproceed-guard/scripts"))
import guard_check  # noqa: E402


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def run(monkeypatch, capsys, responder, args=("--action", "swap", "--amount-usd", "50", "--pair-address", "0xp"), key="vp_test"):
    if key:
        monkeypatch.setenv("VERIFYPROCEED_API_KEY", key)
    else:
        monkeypatch.delenv("VERIFYPROCEED_API_KEY", raising=False)
    sent = {}

    def fake_urlopen(req, timeout):
        sent["body"] = json.loads(req.data)
        sent["auth"] = req.headers.get("Authorization")
        return responder()
    monkeypatch.setattr(guard_check.urllib.request, "urlopen", fake_urlopen)
    code = guard_check.main(list(args))
    return code, json.loads(capsys.readouterr().out), sent


def ok(verdict):
    return lambda: FakeResp(json.dumps({"verdict": verdict, "risk": "low", "expires_in": 300,
                                        "failure_modes": [], "decision": {"reason": "x"}}).encode())


def test_proceed_exit_0_and_request_shape(monkeypatch, capsys):
    code, out, sent = run(monkeypatch, capsys, ok("proceed"))
    assert code == 0 and out["act"] is True
    assert sent["body"] == {"action": "swap", "chain": "base", "strict_mode": True, "amount_usd": 50.0, "pair_address": "0xp"}
    assert sent["auth"] == "Bearer vp_test"


@pytest.mark.parametrize("verdict,code", [("wait", 10), ("block", 20)])
def test_wait_and_block_do_not_act(monkeypatch, capsys, verdict, code):
    c, out, _ = run(monkeypatch, capsys, ok(verdict))
    assert c == code and out["act"] is False


def test_missing_key_fails_closed_without_calling(monkeypatch, capsys):
    def boom():
        raise AssertionError("should not call")
    c, out, sent = run(monkeypatch, capsys, boom, key=None)
    assert c == 30 and out["act"] is False and sent == {}


@pytest.mark.parametrize("responder", [
    lambda: (_ for _ in ()).throw(TimeoutError()),
    lambda: (_ for _ in ()).throw(urllib.error.HTTPError("u", 500, "x", {}, None)),
    lambda: (_ for _ in ()).throw(urllib.error.HTTPError("u", 402, "x", {}, None)),
    lambda: (_ for _ in ()).throw(urllib.error.HTTPError("u", 429, "x", {}, None)),
    lambda: FakeResp(b"not json"),
    lambda: FakeResp(b'{"verdict":"maybe"}'),
])
def test_errors_fail_closed(monkeypatch, capsys, responder):
    c, out, _ = run(monkeypatch, capsys, responder)
    assert c == 30 and out["act"] is False and out["verdict"] == "block"
