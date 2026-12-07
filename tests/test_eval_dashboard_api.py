import json

import pytest
from fastapi.testclient import TestClient

from app import eval_results
from app.auth import Principal, get_principal
from app.main import app


def write_run(directory, name, results, **extra):
    (directory / name).write_text(json.dumps({"provider": "ollama", "model": "m", "date": "2026-12-03",
                                              "results": results, **extra}), encoding="utf-8")


@pytest.fixture
def results_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(eval_results, "RESULTS_DIR", tmp_path)
    write_run(tmp_path, "a.json", [{"id": "x1", "status": "pass", "events": []},
                                   {"id": "x2", "status": "fail", "deepeval": {"metrics": {}}},
                                   {"id": "x3", "status": "unscored"}], mode="full", complete=True, total_cases=3)
    (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")
    (tmp_path / "other.json").write_text(json.dumps({"no": "results"}), encoding="utf-8")
    (tmp_path / "notes.txt").write_text("ignored", encoding="utf-8")
    return tmp_path


def client(role):
    app.dependency_overrides[get_principal] = lambda: Principal(role, "u")
    return TestClient(app)


@pytest.fixture(autouse=True)
def _clear():
    yield
    app.dependency_overrides.clear()


def test_runs_listing_summarises_and_skips_unreadable_files(results_dir):
    runs = client("admin").get("/evals/runs").json()
    assert [r["name"] for r in runs] == ["a.json"]
    r = runs[0]
    assert (r["pass"], r["fail"], r["unscored"], r["cases"], r["mode"]) == (1, 1, 1, 3, "full")
    assert r["has_transcripts"] is True and r["deepeval_judged"] == 1


def test_run_download_and_not_found(results_dir):
    c = client("admin")
    assert c.get("/evals/runs/a.json").json()["results"][0]["id"] == "x1"
    assert c.get("/evals/runs/missing.json").status_code == 404


def test_only_admin_can_read_results(results_dir):
    for role in ("viewer", "analyst"):
        c = client(role)
        assert c.get("/evals/runs").status_code == 403
        assert c.get("/evals/runs/a.json").status_code == 403


def test_names_cannot_escape_the_results_directory(results_dir, tmp_path_factory):
    secret = results_dir.parent / "secret.json"
    secret.write_text(json.dumps({"results": [{"id": "leak"}]}), encoding="utf-8")
    assert eval_results.load_run("../secret.json", results_dir) is None
    assert eval_results.load_run("..\\secret.json", results_dir) is None
    assert eval_results.load_run("sub/a.json", results_dir) is None
    assert client("admin").get("/evals/runs/..%2Fsecret.json").status_code in (404, 422)


def test_missing_directory_means_no_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(eval_results, "RESULTS_DIR", tmp_path / "nope")
    assert client("admin").get("/evals/runs").json() == []


def test_dashboard_page_is_served_without_data():
    r = TestClient(app).get("/evals")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
