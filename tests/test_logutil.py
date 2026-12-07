import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "evals"))
import logutil  # noqa: E402


def test_redacts_passwords_and_keys():
    assert logutil.redact("mssql://sa:Hunter2!@host/db") == "mssql://sa:***@host/db"
    assert logutil.redact("x?driver=y&PWD=abc123&trusted=yes") == "x?driver=y&PWD=***&trusted=yes"
    assert logutil.redact("--api_key=AIzaSyXYZ other") == "--api_key=*** other"
    assert logutil.redact("plain text 123") == "plain text 123"


def test_tee_writes_output_and_command_to_a_log_without_secrets(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["run_live.py", "--db-url", "mssql://sa:secret@h/AgenticEval"])
    out, err = sys.stdout, sys.stderr
    try:
        path = logutil.tee_to_log("unit", tmp_path)
        print("hello log")
        print("oops", file=sys.stderr)
        sys.stdout.flush()
    finally:
        sys.stdout, sys.stderr = out, err
    text = path.read_text(encoding="utf-8")
    assert path.parent == tmp_path and path.name.endswith("_unit.log")
    assert "hello log" in text and "oops" in text and "sa:***@h" in text and "secret" not in text
