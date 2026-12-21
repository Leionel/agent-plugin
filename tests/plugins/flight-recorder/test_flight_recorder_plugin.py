"""Behavior tests for flight-recorder plugin (manifest, graceful degradation, kill switches)."""
from __future__ import annotations

import asyncio
import builtins
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
PLUGIN_DIR = REPO_ROOT / "plugins" / "flight-recorder"


def _load_module(name: str, rel_path: str):
    path = PLUGIN_DIR / rel_path
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_manifest_and_skills_match() -> None:
    manifest = json.loads((PLUGIN_DIR / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["id"] == "flight-recorder"
    assert manifest["package_type"] == "plugin"
    assert manifest["default_init_input"] == manifest["quick_inputs"][0]
    assert len(manifest["tags"]) == 3
    assert len(manifest["quick_inputs"]) == 3
    for sk in manifest["skills"]:
        sk_md = PLUGIN_DIR / sk["dir"].lstrip("./") / "SKILL.md"
        assert sk_md.is_file()
        text = sk_md.read_text(encoding="utf-8")
        assert f"name: {sk_md.parent.name}" in text


def test_tools_degrade_gracefully_without_agentbisect(monkeypatch: pytest.MonkeyPatch) -> None:
    oj = pytest.importorskip("openjiuwen")
    assert oj is not None

    real_import = builtins.__import__

    def fake_import(name: str, globals: Any = None, locals: Any = None, fromlist: Any = (), level: int = 0):
        if name == "agentbisect" or name.startswith("agentbisect."):
            raise ImportError("simulated missing agentbisect")
        return real_import(name, globals, locals, fromlist, level)

    for k in [k for k in list(sys.modules) if k == "agentbisect" or k.startswith("agentbisect.")]:
        monkeypatch.delitem(sys.modules, k, raising=False)
    monkeypatch.setattr(builtins, "__import__", fake_import)

    diff_mod = _load_module("fr_test_diff", "tools/diff_runs_tool.py")
    check_mod = _load_module("fr_test_check", "tools/check_delivery_tool.py")
    sql_mod = _load_module("fr_test_sql", "tools/sqlite_readback_tool.py")

    r1 = asyncio.run(diff_mod.RecorderDiffRunsTool().invoke({"left_run_id": "a" * 32, "right_run_id": "b" * 32}))
    r2 = asyncio.run(check_mod.RecorderCheckDeliveryTool().invoke({"file_path": "demo.pptx"}))
    r3 = asyncio.run(sql_mod.RecorderSqliteReadbackTool().invoke({"db_path": "demo.db"}))

    for res in (r1, r2, r3):
        assert res["success"] is False
        assert "agentbisect" in res["error"]


def test_tools_reject_missing_required_inputs() -> None:
    pytest.importorskip("openjiuwen")
    diff_mod = _load_module("fr_test_diff_req", "tools/diff_runs_tool.py")
    check_mod = _load_module("fr_test_check_req", "tools/check_delivery_tool.py")
    sql_mod = _load_module("fr_test_sql_req", "tools/sqlite_readback_tool.py")

    assert asyncio.run(diff_mod.RecorderDiffRunsTool().invoke({}))["success"] is False
    assert asyncio.run(check_mod.RecorderCheckDeliveryTool().invoke({}))["success"] is False
    assert asyncio.run(sql_mod.RecorderSqliteReadbackTool().invoke({}))["success"] is False


def test_rails_kill_switches_and_missing_dep_degradation(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("openjiuwen")
    fr_mod = _load_module("fr_test_rail", "rails/flight_recorder_rail.py")
    eg_mod = _load_module("fr_test_gate", "rails/evolution_gate_rail.py")

    monkeypatch.setenv("FLIGHT_RECORDER", "0")
    monkeypatch.setenv("EVOLUTION_GATE", "0")
    assert fr_mod.FlightRecorderRail()._ensure_inner() is None
    skipped = eg_mod.FlightEvolutionGateRail().verify_pending(object())
    assert skipped["allow_write"] is True and skipped["skipped"] is True

    monkeypatch.setenv("FLIGHT_RECORDER", "1")
    monkeypatch.setenv("EVOLUTION_GATE", "1")
    real_import = builtins.__import__

    def fake_import(name: str, globals: Any = None, locals: Any = None, fromlist: Any = (), level: int = 0):
        if name == "agentbisect" or name.startswith("agentbisect."):
            raise ImportError("simulated missing agentbisect")
        return real_import(name, globals, locals, fromlist, level)

    for k in [k for k in list(sys.modules) if k == "agentbisect" or k.startswith("agentbisect.")]:
        monkeypatch.delitem(sys.modules, k, raising=False)
    monkeypatch.setattr(builtins, "__import__", fake_import)

    assert fr_mod.FlightRecorderRail()._ensure_inner() is None
    verdict = eg_mod.FlightEvolutionGateRail().verify_pending(object())
    assert verdict["allow_write"] is False
    assert verdict["reason"] == "missing_dependency:agentbisect"
