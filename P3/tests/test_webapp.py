import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

P3 = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(P3))

from leo_p3 import webapp


@pytest.fixture(scope="module")
def base_url():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), webapp.Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}"
    finally:
        srv.shutdown()
        srv.server_close()


def _get(base: str, path: str):
    with urllib.request.urlopen(base + path, timeout=20) as r:
        return r.status, r.read()


def _post(base: str, payload: dict):
    req = urllib.request.Request(base + "/api/run", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def test_index_overview_and_experiments(base_url):
    code, body = _get(base_url, "/")
    assert code == 200 and b"K3" in body and b"/api/run" in body
    code, body = _get(base_url, "/api/overview")
    o = json.loads(body)
    assert [s["id"] for s in o["stages"]] == ["alpha", "beta", "gamma", "delta", "epsilon", "zeta"]
    assert len(o["slices"]) == 6 and o["tests"] >= 20
    assert set(o["run_options"]["protocols"]) == {"cbr", "tcp", "quic", "mpquic_rr", "dtn"}
    code, body = _get(base_url, "/api/experiments")
    ds = json.loads(body)["datasets"]
    for key in ("alpha_headroom", "alpha_maxdemand", "beta", "gamma_outage", "gamma_fairness", "delta"):
        assert key in ds and isinstance(ds[key], list)


def test_slice_detail_endpoint(base_url):
    if not (P3 / "results_beta" / "slices" / "s1_maxdemand.json").exists():
        pytest.skip("beta slice spec not built yet")
    code, body = _get(base_url, "/api/slice?id=beta_maxdemand")
    s = json.loads(body)["slice"]
    assert s["path_len_hops"] == 7 and s["n_paths"] == 2 and len(s["links"]) >= 7
    assert len(s["links"][0]["residual_gbps"]) == s["window"]["n_epochs"]
    code, body = _get(base_url, "/api/slice?id=alpha_maxdemand")
    assert json.loads(body)["slice"]["n_paths"] == 1
    with pytest.raises(urllib.error.HTTPError) as ei:
        _get(base_url, "/api/slice?id=nope")
    assert ei.value.code == 400


def test_run_endpoint_cbr_and_validation(base_url):
    if not (P3 / "results_beta" / "slices" / "s1_maxdemand.json").exists():
        pytest.skip("beta slice spec not built yet")
    res = _post(base_url, {"slice": "s1_maxdemand", "protocol": "cbr", "gap_s": 0.0, "active_s": 0.5})
    assert res["ok"] is True and res["outage"] is None
    assert res["row"]["delivery_ratio"] == 1.0 and res["row"]["queue_drops"] == 0
    assert res["row"]["goodput_gbps"] > 0 and res["row"]["unique_sent"] > 0
    assert res["row"]["retransmission_ratio"] == 0.0
    with pytest.raises(urllib.error.HTTPError) as ei:
        _post(base_url, {"slice": "s1_maxdemand", "protocol": "bogus"})
    assert ei.value.code == 400
    with pytest.raises(urllib.error.HTTPError) as ei2:
        _post(base_url, {"slice": "s1_maxdemand", "protocol": "cbr", "gap_s": 5.0})
    assert ei2.value.code == 400
