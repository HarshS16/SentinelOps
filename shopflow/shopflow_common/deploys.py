"""Per-service deployment ledger (sqlite). Records deploy events so the
Deployment Analyst has real history to correlate with incident onset.

FI-07 (deploy_regression) registers a bad deploy when enabled — matching the
SRD scenario where symptoms follow a recent deployment.
"""

import json
import os
import sqlite3
import time

from fastapi import FastAPI

_service_name = "unknown"
_conn: sqlite3.Connection | None = None


def set_service_name(name: str) -> None:
    global _service_name, _conn
    _service_name = name
    path = os.environ.get("DEPLOY_LEDGER_PATH", f"deploys_{name}.sqlite3")
    _conn = sqlite3.connect(path, check_same_thread=False)
    _conn.execute(
        "CREATE TABLE IF NOT EXISTS deploys ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, service TEXT, version TEXT, "
        "commit_hash TEXT, changed_files TEXT, author TEXT, deployed_at TEXT)"
    )
    _conn.commit()
    if _conn.execute("SELECT COUNT(*) FROM deploys").fetchone()[0] == 0:
        record_deploy("0.1.0", ["<service bootstrap>"], author="system", commit="init")


def record_deploy(version: str, changed_files: list[str], author: str = "system",
                  commit: str | None = None) -> dict:
    commit = commit or os.urandom(3).hex()
    ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    _conn.execute(
        "INSERT INTO deploys (service, version, commit_hash, changed_files, author, deployed_at) "
        "VALUES (?,?,?,?,?,?)",
        (_service_name, version, commit, json.dumps(changed_files), author, ts),
    )
    _conn.commit()
    return {"service": _service_name, "version": version, "commit": commit,
            "changed_files": changed_files, "author": author, "deployed_at": ts}


def recent(limit: int = 20) -> list[dict]:
    rows = _conn.execute(
        "SELECT service, version, commit_hash, changed_files, author, deployed_at "
        "FROM deploys ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()
    return [
        {"service": r[0], "version": r[1], "commit": r[2],
         "changed_files": json.loads(r[3]), "author": r[4], "deployed_at": r[5]}
        for r in rows
    ]


def add_deploy_endpoints(app: FastAPI) -> None:
    from pydantic import BaseModel

    class DeployRequest(BaseModel):
        version: str
        changed_files: list[str] = []
        author: str = "system"

    @app.get("/deployments", include_in_schema=False)
    def deployments(limit: int = 20):
        return {"service": _service_name, "deployments": recent(limit)}

    @app.post("/admin/deploy", include_in_schema=False)
    def deploy(payload: DeployRequest):
        return record_deploy(payload.version, payload.changed_files, author=payload.author)
