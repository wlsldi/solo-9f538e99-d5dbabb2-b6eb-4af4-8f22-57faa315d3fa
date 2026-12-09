"""Optional runtime verification of generated Coq certificates with ``coqc``.

When a ``coqc`` binary is available (the Docker image installs the Debian
``coq`` package), the server compiles each generated certificate in a temporary
directory and inspects the ``Print Assumptions`` output.  The certificate is
always offered as a downloadable ``.v`` file so it can be checked independently
on any Coq installation.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from typing import Any, Dict, Optional


def find_coqc() -> Optional[str]:
    env = os.environ.get("COQC")
    if env and os.path.isfile(env) and os.access(env, os.X_OK):
        return env
    found = shutil.which("coqc")
    return found


def coqc_version(coqc: str) -> str:
    try:
        proc = subprocess.run([coqc, "--version"], capture_output=True,
                              text=True, timeout=30)
        text = (proc.stdout or "") + (proc.stderr or "")
        return text.strip().splitlines()[0] if text.strip() else "unknown"
    except Exception as exc:  # pragma: no cover - environment dependent
        return f"version query failed: {exc}"


def check_coq_source(source: str, timeout: int = 240) -> Dict[str, Any]:
    coqc = find_coqc()
    if not coqc:
        return {
            "available": False,
            "ok": None,
            "version": None,
            "returncode": None,
            "output": "",
            "axiom_free": None,
            "message": "未在 PATH 中找到 coqc；可下载 .v 文件后用 `coqc certificate.v` 独立校验。"
                       "Docker Compose 镜像内置 Coq，会在分析时自动校验。",
        }

    with tempfile.TemporaryDirectory(prefix="coqcert_") as tmp:
        vpath = os.path.join(tmp, "certificate.v")
        with open(vpath, "w", encoding="utf-8") as fh:
            fh.write(source)
        try:
            proc = subprocess.run(
                [coqc, "certificate.v"],
                cwd=tmp, capture_output=True, text=True, timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return {
                "available": True, "ok": False, "version": coqc_version(coqc),
                "returncode": None, "output": f"coqc 超时（>{timeout}s）",
                "axiom_free": False, "message": "Coq 校验超时",
            }
        output = (proc.stdout or "") + (proc.stderr or "")

    axiom_free = proc.returncode == 0 and (
        "Closed under the global context" in output
        or "depends on no axioms" in output
    )
    axiom_lines = [
        line.strip() for line in output.splitlines()
        if re.search(r"\bAxiom\b|depends on axioms|uses axioms", line, re.IGNORECASE)
    ]
    if proc.returncode == 0 and axiom_lines:
        # Print Assumptions listing a named axiom would look like this.
        axiom_free = False

    return {
        "available": True,
        "ok": proc.returncode == 0,
        "version": coqc_version(coqc),
        "returncode": proc.returncode,
        "output": output[-6000:],
        "axiom_free": bool(axiom_free),
        "axiom_lines": axiom_lines,
        "message": (
            "coqc 编译通过，所有 Print Assumptions 均为无公理（Closed under the global context）。"
            if axiom_free else
            ("coqc 编译失败，见输出。" if proc.returncode != 0
             else "coqc 编译完成，但未能确认无公理声明，见输出。")
        ),
    }
