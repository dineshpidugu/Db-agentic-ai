"""Read-only access to evaluation result files (evals/results/*.json) for the /evals dashboard."""
import json
import re
from pathlib import Path

RESULTS_DIR = Path(__file__).resolve().parent.parent / "evals" / "results"
SAFE_NAME = re.compile(r"^[\w.\-]+\.json$")


def _summary(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    results = data.get("results")
    if not isinstance(results, list):
        return None
    counts = {"pass": 0, "fail": 0, "unscored": 0}
    for r in results:
        counts[r.get("status", "unscored")] = counts.get(r.get("status", "unscored"), 0) + 1
    judged = sum(1 for r in results if r.get("deepeval"))
    return {
        "name": path.name,
        "provider": data.get("provider"),
        "model": data.get("model"),
        "date": data.get("date"),
        "mode": data.get("mode", "sample"),
        "complete": data.get("complete", True),
        "cases": len(results),
        "total_cases": data.get("total_cases", len(results)),
        "pass": counts["pass"],
        "fail": counts["fail"],
        "unscored": counts["unscored"],
        "has_transcripts": any("events" in r for r in results),
        "deepeval_judged": judged,
        "judge": data.get("judge"),
        "modified": path.stat().st_mtime,
    }


def list_runs(directory: Path = RESULTS_DIR) -> list[dict]:
    if not directory.is_dir():
        return []
    runs = [s for p in directory.glob("*.json") if SAFE_NAME.match(p.name) and (s := _summary(p))]
    return sorted(runs, key=lambda r: r["modified"], reverse=True)


def load_run(name: str, directory: Path = RESULTS_DIR) -> dict | None:
    """The whole result file, or None. The name must be a plain file name that exists in the directory."""
    if not SAFE_NAME.match(name):
        return None
    path = directory / name
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
