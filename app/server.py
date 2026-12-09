"""JIT bailout recovery analyzer — standard-library HTTP server.

Endpoints
---------
GET  /                     -> static/index.html
GET  /static/<path>        -> static assets
GET  /api/health           -> server + coqc availability
GET  /api/examples         -> built-in scenario presets
POST /api/analyze          -> solve a problem and return the Coq certificate
POST /api/verify-coq       -> compile Coq source with coqc (if installed)

Run:  python3 app/server.py   (or via Docker Compose)
"""

from __future__ import annotations

import json
import os
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import coqcheck  # noqa: E402
import coqgen  # noqa: E402
import solver  # noqa: E402
from examples import SCENARIOS  # noqa: E402

APP_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(APP_DIR, "static")
MAX_BODY = 1_048_576  # 1 MiB

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


class Handler(BaseHTTPRequestHandler):
    server_version = "JitRecoveryAnalyzer/1.0"

    # -- helpers -----------------------------------------------------------
    def _send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, data: bytes, ctype: str, status=200, cache="no-cache"):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self):
        length = int(self.headers.get("Content-Length", 0) or 0)
        if length <= 0:
            return {}
        if length > MAX_BODY:
            raise ValueError("请求体过大（上限 1 MiB）")
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def log_message(self, fmt, *args):  # quieter logs
        sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))

    # -- routing -----------------------------------------------------------
    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            return self._serve_static("index.html")
        if path == "/api/health":
            coqc = coqcheck.find_coqc()
            return self._send_json({
                "ok": True,
                "coqc_available": coqc is not None,
                "coqc": coqc,
                "coqc_version": coqcheck.coqc_version(coqc) if coqc else None,
                "max_instructions": solver.MAX_INSTRUCTIONS,
                "max_exits": solver.MAX_EXITS,
            })
        if path == "/api/examples":
            return self._send_json({"scenarios": SCENARIOS})
        if path.startswith("/static/"):
            return self._serve_static(path[len("/static/"):])
        if path == "/favicon.svg":
            return self._serve_static("favicon.svg")
        return self._send_json({"error": "not found"}, status=404)

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            payload = self._read_json()
        except Exception as exc:
            return self._send_json({"error": f"请求解析失败：{exc}"}, status=400)

        if path == "/api/analyze":
            return self._handle_analyze(payload)
        if path == "/api/verify-coq":
            return self._handle_verify(payload)
        return self._send_json({"error": "not found"}, status=404)

    # -- API handlers ------------------------------------------------------
    def _handle_analyze(self, payload):
        try:
            result = solver.analyze(payload)
            source = coqgen.generate_certificate(result)
        except solver.AnalysisInputError as exc:
            return self._send_json({"ok": False, "error": str(exc)}, status=422)
        except Exception as exc:  # pragma: no cover - defensive
            traceback.print_exc()
            return self._send_json({"ok": False, "error": f"分析器内部错误：{exc}"}, status=500)

        coqc = coqcheck.find_coqc()
        return self._send_json({
            "ok": True,
            "result": result,
            "coq_source": source,
            "coq_filename": "bailout_recovery_certificate.v",
            "coqc_available": coqc is not None,
            "coqc_version": coqcheck.coqc_version(coqc) if coqc else None,
            "summary": solver.scenario_summary(result),
        })

    def _handle_verify(self, payload):
        source = payload.get("source")
        if not isinstance(source, str) or not source.strip():
            return self._send_json({"ok": False, "error": "缺少 source"}, status=400)
        if len(source) > MAX_BODY:
            return self._send_json({"ok": False, "error": "证明源码过大"}, status=413)
        try:
            report = coqcheck.check_coq_source(source)
        except Exception as exc:  # pragma: no cover
            traceback.print_exc()
            return self._send_json({"ok": False, "error": f"Coq 校验失败：{exc}"}, status=500)
        return self._send_json({"ok": True, "report": report})

    # -- static files ------------------------------------------------------
    def _serve_static(self, rel: str):
        # Normalize and confine inside STATIC_DIR.
        rel = rel.lstrip("/")
        full = os.path.normpath(os.path.join(STATIC_DIR, rel))
        if not full.startswith(STATIC_DIR + os.sep) and full != STATIC_DIR:
            return self._send_json({"error": "forbidden"}, status=403)
        if not os.path.isfile(full):
            return self._send_json({"error": "not found"}, status=404)
        ext = os.path.splitext(full)[1].lower()
        try:
            with open(full, "rb") as fh:
                data = fh.read()
        except OSError as exc:
            return self._send_json({"error": str(exc)}, status=500)
        ctype = CONTENT_TYPES.get(ext, "application/octet-stream")
        cache = "public, max-age=300" if ext in (".js", ".css", ".svg") else "no-cache"
        self._send_bytes(data, ctype, cache=cache)


def main():
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8080"))
    server = ThreadingHTTPServer((host, port), Handler)
    sys.stderr.write(f"JIT recovery analyzer listening on http://{host}:{port}\n")
    sys.stderr.write(f"coqc: {coqcheck.find_coqc() or 'not found (proof download still available)'}\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
