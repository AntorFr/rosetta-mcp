"""Le portage sur mcp 2.x : plancher sans plafond, serveur MCPServer, transport donné par le hub."""

import re
import tomllib
from pathlib import Path

from starlette.testclient import TestClient

from rosetta.addons._common import new_server
from rosetta.main import create_app

ROOT = Path(__file__).resolve().parent.parent


def test_mcp_plancher_2_sans_plafond():
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["dependencies"]
    (spec,) = [d for d in deps if re.match(r"mcp\b", d)]
    assert re.fullmatch(r"mcp>=2(\.\d+)*", spec), spec
    assert "<" not in spec


def test_new_server_rend_un_mcpserver():
    from mcp.server.mcpserver import MCPServer

    assert isinstance(new_server("x"), MCPServer)


def test_montage_sert_a_la_racine_sans_session_ni_garde_host(monkeypatch):
    monkeypatch.setenv("ROSETTA_AUTH", "off")
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    hdrs = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json",
            "Host": "rosetta.exemple.org"}
    with TestClient(create_app()) as client:
        r = client.post("/meteo/", json=body, headers=hdrs)
    assert r.status_code == 200, r.text  # ni 421 (DNS-rebinding), ni 404 (chemin), ni 400 (session)
    assert "Mcp-Session-Id" not in r.headers and "mcp-session-id" not in r.headers
    assert "tools" in r.text
