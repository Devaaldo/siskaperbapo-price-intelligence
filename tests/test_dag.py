# Uji struktur DAG Airflow 3 tanpa memerlukan paket apache-airflow di host.

from __future__ import annotations

import ast
import importlib.util
import sys
import types
from datetime import datetime
from pathlib import Path

DAG_PATH = Path(__file__).resolve().parent.parent / "dags" / "siskaperbapo_price_intelligence.py"


class _TaskNode:
    def __init__(self, name: str):
        self.name = name
        self.downstream: list[str] = []

    def __rshift__(self, other: _TaskNode) -> _TaskNode:
        self.downstream.append(other.name)
        return other


def _load_dag_with_stubs():
    captured_dags: list[dict] = []
    captured_tasks: dict[str, _TaskNode] = {}

    airflow_mod = types.ModuleType("airflow")
    sdk_mod = types.ModuleType("airflow.sdk")

    def dag(**kwargs):
        def deco(fn):
            captured_dags.append(kwargs)
            return fn

        return deco

    def task(fn=None, **_kwargs):
        def wrap(f):
            def runner(*_a, **_kw):
                node = _TaskNode(f.__name__)
                node.function = f
                captured_tasks[f.__name__] = node
                return node

            return runner

        return wrap(fn) if fn is not None else wrap

    sdk_mod.dag = dag
    sdk_mod.task = task
    airflow_mod.sdk = sdk_mod

    pendulum_mod = types.ModuleType("pendulum")
    pendulum_mod.datetime = lambda *a, **kw: datetime(*a)

    saved = {k: sys.modules.get(k) for k in ("airflow", "airflow.sdk", "pendulum")}
    sys.modules["airflow"] = airflow_mod
    sys.modules["airflow.sdk"] = sdk_mod
    sys.modules["pendulum"] = pendulum_mod
    try:
        spec = importlib.util.spec_from_file_location("dag_under_test", DAG_PATH)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        for k, v in saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v

    return captured_dags, captured_tasks


def test_dag_bebas_import_airflow_2_usang():
    tree = ast.parse(DAG_PATH.read_text(encoding="utf-8"))
    imports = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                imports.add(alias.name)

    assert "airflow.sdk" in imports
    for modul in imports:
        assert not modul.startswith("airflow.operators"), f"import lama ditemukan: {modul}"
        assert not modul.startswith("airflow.models"), f"import lama ditemukan: {modul}"


def test_dag_konfigurasi_dan_urutan_task():
    dags, tasks = _load_dag_with_stubs()
    assert len(dags) == 1
    meta = dags[0]
    assert meta["dag_id"] == "siskaperbapo_price_intelligence"
    assert meta["schedule"] == "0 1 * * *"
    assert meta["catchup"] is False
    assert meta["max_active_runs"] == 1

    urutan = [
        "tarik_data_splp",
        "cek_data_mentah",
        "bangun_clean_dan_anomali",
        "evaluasi_rolling",
        "jalankan_forecast",
        "buat_ringkasan_ai",
    ]
    assert list(tasks.keys()) == urutan
    for curr, nxt in zip(urutan, urutan[1:]):
        assert tasks[curr].downstream == [nxt]


def test_tarik_data_splp_skip_kalau_apikey_kosong(monkeypatch):
    from pipeline import db

    monkeypatch.setattr(db, "load_dotenv", lambda *_a, **_kw: None)
    monkeypatch.delenv("SISKAPERBAPO_APIKEY", raising=False)
    _, tasks = _load_dag_with_stubs()
    hasil = tasks["tarik_data_splp"].function()
    assert hasil["status"] == "skip"
