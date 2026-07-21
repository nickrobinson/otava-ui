#!/usr/bin/env python3
"""Otava dashboard server.

Runs inside the apache/otava image. Serves the static UI plus a small JSON
API. Change-point detection is delegated to the real `otava` CLI
(`otava analyze --output json`); raw series are read from the CSV files
referenced by the otava config.
"""
import csv
import json
import logging
import os
import subprocess
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from ruamel.yaml import YAML

CONFIG_PATH = Path(os.environ.get("OTAVA_CONFIG", "/config/otava.yaml"))
STATIC_DIR = Path(__file__).resolve().parent / "static"
PORT = int(os.environ.get("PORT", "8080"))

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("otava-ui")

_lock = threading.Lock()
_cache = {"stamp": None, "overview": None, "series": {}}


def load_config():
    yaml = YAML(typ="safe")
    with CONFIG_PATH.open() as f:
        return yaml.load(f)


def data_stamp(cfg) -> tuple:
    """Fingerprint of config + all referenced CSVs; used to invalidate caches."""
    files = [CONFIG_PATH] + [Path(t["file"]) for t in cfg["tests"].values() if "file" in t]
    return tuple((str(p), p.stat().st_mtime if p.exists() else 0) for p in files)


def metric_defs(test_cfg) -> dict:
    """Normalize the metrics section to {name: {column, direction, scale}}."""
    metrics = test_cfg.get("metrics", [])
    out = {}
    if isinstance(metrics, list):
        for name in metrics:
            out[name] = {"column": name, "direction": 1, "scale": 1.0}
    else:
        for name, mc in metrics.items():
            mc = mc or {}
            out[name] = {
                "column": mc.get("column", name),
                "direction": int(mc.get("direction", 1)),
                "scale": float(mc.get("scale", 1.0)),
            }
    return out


def read_series(test_name: str, cfg) -> dict:
    test_cfg = cfg["tests"][test_name]
    defs = metric_defs(test_cfg)
    time_col = test_cfg.get("time_column", "time")
    attrs = test_cfg.get("attributes", [])
    times, attributes = [], {a: [] for a in attrs}
    values = {name: [] for name in defs}
    with Path(test_cfg["file"]).open(newline="") as f:
        for row in csv.DictReader(f):
            ts = datetime.strptime(row[time_col].strip(), "%Y-%m-%d %H:%M:%S %z")
            times.append(int(ts.timestamp()))
            for a in attrs:
                attributes[a].append(row.get(a, ""))
            for name, d in defs.items():
                values[name].append(float(row[d["column"]]) * d["scale"])
    return {
        "test": test_name,
        "time": times,
        "attributes": attributes,
        "metrics": [
            {"name": name, "direction": d["direction"], "values": values[name]}
            for name, d in defs.items()
        ],
    }


def run_analyze(test_names: list) -> dict:
    cmd = ["otava", "analyze", "--output", "json", *test_names]
    log.info("running: %s", " ".join(cmd))
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if proc.returncode != 0:
        raise RuntimeError(f"otava analyze failed: {proc.stderr[-2000:]}")
    # otava prints one JSON document per test; merge them
    merged, decoder, buf, pos = {}, json.JSONDecoder(), proc.stdout.strip(), 0
    while pos < len(buf):
        obj, end = decoder.raw_decode(buf, pos)
        merged.update(obj)
        pos = end
        while pos < len(buf) and buf[pos] in " \r\n\t":
            pos += 1
    return merged


def build_overview() -> dict:
    cfg = load_config()
    stamp = data_stamp(cfg)
    with _lock:
        if _cache["stamp"] == stamp and _cache["overview"]:
            return _cache["overview"]

    test_names = list(cfg["tests"].keys())
    analysis = run_analyze(test_names)

    tests, changes = [], []
    for name in test_names:
        s = read_series(name, cfg)
        commits = s["attributes"].get("commit", [])
        test_changes = []
        for group in analysis.get(name, []):
            for ch in group["changes"]:
                direction = next(
                    (m["direction"] for m in s["metrics"] if m["name"] == ch["metric"]), 1
                )
                pct = float(ch["forward_change_percent"])
                test_changes.append(
                    {
                        "test": name,
                        "metric": ch["metric"],
                        "time": group["time"],
                        "commit": group["attributes"].get("commit", ""),
                        "index": ch["index"],
                        "change_percent": pct,
                        "regression": pct * direction < 0,
                        "mean_before": float(ch["mean_before"]),
                        "mean_after": float(ch["mean_after"]),
                        "stddev_before": float(ch["stddev_before"]),
                        "stddev_after": float(ch["stddev_after"]),
                        "pvalue": float(ch["pvalue"]),
                        "direction": direction,
                    }
                )
        changes.extend(test_changes)
        tests.append(
            {
                "name": name,
                "metrics": [
                    {"name": m["name"], "direction": m["direction"]} for m in s["metrics"]
                ],
                "points": len(s["time"]),
                "first_run": s["time"][0] if s["time"] else None,
                "last_run": s["time"][-1] if s["time"] else None,
                "last_commit": commits[-1] if commits else "",
                "changes": len(test_changes),
                "regressions": sum(1 for c in test_changes if c["regression"]),
            }
        )

    changes.sort(key=lambda c: c["time"], reverse=True)
    overview = {"generated_at": int(datetime.now().timestamp()), "tests": tests, "changes": changes}
    with _lock:
        _cache["stamp"] = stamp
        _cache["overview"] = overview
        _cache["series"] = {}
    return overview


def get_series(test_name: str) -> dict:
    cfg = load_config()
    if test_name not in cfg["tests"]:
        raise KeyError(test_name)
    stamp = data_stamp(cfg)
    with _lock:
        if _cache["stamp"] == stamp and test_name in _cache["series"]:
            return _cache["series"][test_name]
    series = read_series(test_name, cfg)
    with _lock:
        if _cache["stamp"] == stamp:
            _cache["series"][test_name] = series
    return series


MIME = {".html": "text/html", ".js": "text/javascript", ".css": "text/css",
        ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        log.info("%s %s", self.address_string(), fmt % args)

    def send_json(self, obj, status=200):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlparse(self.path)
        try:
            if url.path == "/api/overview":
                self.send_json(build_overview())
            elif url.path == "/api/series":
                test = parse_qs(url.query).get("test", [""])[0]
                try:
                    self.send_json(get_series(test))
                except KeyError:
                    self.send_json({"error": f"unknown test: {test}"}, 404)
            elif url.path.startswith("/api/"):
                self.send_json({"error": "not found"}, 404)
            else:
                self.serve_static(url.path)
        except Exception as e:
            log.exception("request failed")
            self.send_json({"error": str(e)}, 500)

    def serve_static(self, path):
        rel = "index.html" if path in ("", "/") else path.lstrip("/")
        target = (STATIC_DIR / rel).resolve()
        if not str(target).startswith(str(STATIC_DIR)) or not target.is_file():
            self.send_json({"error": "not found"}, 404)
            return
        body = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", MIME.get(target.suffix, "application/octet-stream"))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    log.info("otava dashboard listening on :%d (config=%s)", PORT, CONFIG_PATH)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
