"""Tests for the top-level `run.py` launcher.

No server is started. Every subprocess call is mocked; the network probe
is mocked too. Tests cover the unit-testable helpers — argparse, URL
builders, `.env` bootstrap (read / write / replace / append / copy from
example), missing-dependency detection, and the subprocess command
shapes for `start_api` / `start_ui`.
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# run.py lives at the repo root, not under code/, so it isn't on the
# pyproject `pythonpath`. Inject the repo root here.
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import run  # noqa: E402

# ------------------------------------------------------------ URL helpers


def test_health_url_default_port():
    assert run.health_url(8000) == "http://localhost:8000/health"


def test_health_url_custom_port():
    assert run.health_url(9000) == "http://localhost:9000/health"


def test_ui_url_default():
    assert run.ui_url(8501) == "http://localhost:8501"


def test_ui_url_custom():
    assert run.ui_url(9090) == "http://localhost:9090"


# --------------------------------------------------------------- argparse


def test_parser_defaults():
    args = run.build_parser().parse_args([])
    assert args.install   is False
    assert args.rebuild   is False
    assert args.no_browser is False
    assert args.api_port == 8000
    assert args.ui_port  == 8501


def test_parser_flags_all_set():
    args = run.build_parser().parse_args([
        "--install", "--rebuild", "--no-browser",
        "--api-port", "9000", "--ui-port", "9501",
    ])
    assert args.install     is True
    assert args.rebuild     is True
    assert args.no_browser  is True
    assert args.api_port == 9000
    assert args.ui_port  == 9501


# -------------------------------------------------- .env read / write


def test_read_env_value_returns_empty_string_when_file_missing(tmp_path):
    assert run._read_env_value("OPENAI_API_KEY",
                                env_file=tmp_path / ".env") == ""


def test_read_env_value_returns_set_value(tmp_path):
    env = tmp_path / ".env"
    env.write_text("OTHER=x\nOPENAI_API_KEY=sk-test-123\n")
    assert run._read_env_value("OPENAI_API_KEY", env_file=env) == "sk-test-123"


def test_read_env_value_returns_empty_for_blank_value(tmp_path):
    env = tmp_path / ".env"
    env.write_text("OPENAI_API_KEY=\n")
    assert run._read_env_value("OPENAI_API_KEY", env_file=env) == ""


def test_write_env_value_replaces_existing(tmp_path):
    env = tmp_path / ".env"
    env.write_text("OPENAI_API_KEY=old\nKEEP=untouched\n")
    run._write_env_value("OPENAI_API_KEY", "new", env_file=env)
    text = env.read_text()
    assert "OPENAI_API_KEY=new" in text
    assert "OPENAI_API_KEY=old" not in text
    assert "KEEP=untouched" in text


def test_write_env_value_appends_when_key_missing(tmp_path):
    env = tmp_path / ".env"
    env.write_text("OTHER=x\n")
    run._write_env_value("NEW_KEY", "v", env_file=env)
    text = env.read_text()
    assert "NEW_KEY=v" in text
    assert "OTHER=x"   in text


# --------------------------------------------------- bootstrap_env


def test_bootstrap_env_copies_from_example_when_env_missing(tmp_path):
    example = tmp_path / ".env.example"
    example.write_text("OPENAI_API_KEY=\n")
    env = tmp_path / ".env"
    assert not env.exists()

    has_key = run.bootstrap_env(
        env_file=env, env_example=example, interactive=False,
    )
    assert env.exists()
    assert env.read_text() == example.read_text()
    assert has_key is False  # the example had an empty key


def test_bootstrap_env_creates_empty_when_no_example(tmp_path):
    env = tmp_path / ".env"
    example = tmp_path / ".env.example"  # does not exist
    has_key = run.bootstrap_env(
        env_file=env, env_example=example, interactive=False,
    )
    assert env.exists()
    assert "OPENAI_API_KEY=" in env.read_text()
    assert has_key is False


def test_bootstrap_env_reports_true_when_key_already_set(tmp_path):
    env = tmp_path / ".env"
    env.write_text("OPENAI_API_KEY=sk-existing-123\n")
    has_key = run.bootstrap_env(
        env_file=env, env_example=tmp_path / "missing",
        interactive=False,
    )
    assert has_key is True
    # File untouched.
    assert env.read_text() == "OPENAI_API_KEY=sk-existing-123\n"


def test_bootstrap_env_writes_pasted_key_via_interactive_input(tmp_path):
    example = tmp_path / ".env.example"
    example.write_text("OPENAI_API_KEY=\n")
    env = tmp_path / ".env"
    has_key = run.bootstrap_env(
        env_file=env, env_example=example,
        interactive=True,
        input_fn=lambda _prompt: "sk-pasted",
    )
    assert has_key is True
    assert "OPENAI_API_KEY=sk-pasted" in env.read_text()


def test_bootstrap_env_returns_false_when_user_skips(tmp_path):
    example = tmp_path / ".env.example"
    example.write_text("OPENAI_API_KEY=\n")
    env = tmp_path / ".env"
    has_key = run.bootstrap_env(
        env_file=env, env_example=example,
        interactive=True,
        input_fn=lambda _prompt: "",
    )
    assert has_key is False


# ------------------------------------------------ check_required_modules


def test_check_required_modules_passes_when_all_present():
    # `sys` and `os` definitely import.
    run.check_required_modules([("sys", "sys"), ("os", "os")])


def test_check_required_modules_exits_when_missing(capsys):
    with pytest.raises(SystemExit) as excinfo:
        run.check_required_modules([
            ("definitely_not_a_real_module_12345", "fake-pkg"),
        ])
    assert excinfo.value.code == 2
    err = capsys.readouterr().err
    assert "fake-pkg" in err
    assert "python run.py --install" in err


# ------------------------------------------------------ start_api / start_ui

def test_start_api_invokes_uvicorn_with_correct_args(tmp_path):
    fake_popen = MagicMock()
    run.start_api(api_port=9000, repo_root=tmp_path, popen=fake_popen)
    cmd = fake_popen.call_args[0][0]
    assert cmd[0] == sys.executable
    assert cmd[1:4] == ["-m", "uvicorn", "api.app:app"]
    assert "--port" in cmd
    assert "9000" in cmd
    env = fake_popen.call_args[1]["env"]
    assert env["PYTHONPATH"] == str(tmp_path / "code")


def test_start_ui_invokes_streamlit_with_api_base_url(tmp_path):
    fake_popen = MagicMock()
    run.start_ui(ui_port=9501, api_port=9000,
                 repo_root=tmp_path, popen=fake_popen)
    cmd = fake_popen.call_args[0][0]
    assert cmd[0] == sys.executable
    assert cmd[1:3] == ["-m", "streamlit"]
    assert "code/ui/app.py" in cmd
    assert "9501" in cmd
    env = fake_popen.call_args[1]["env"]
    assert env["API_BASE_URL"] == "http://localhost:9000"
    assert env["PYTHONPATH"]    == str(tmp_path / "code")


# ------------------------------------------------------ wait_for_health

@patch("run.urllib.request.urlopen")
def test_wait_for_health_returns_true_on_200(mock_urlopen):
    resp = MagicMock()
    resp.status = 200
    resp.__enter__ = MagicMock(return_value=resp)
    resp.__exit__  = MagicMock(return_value=None)
    mock_urlopen.return_value = resp
    assert run.wait_for_health("http://localhost:8000/health", timeout=2) is True


@patch("run.urllib.request.urlopen")
def test_wait_for_health_returns_false_on_persistent_failure(mock_urlopen):
    mock_urlopen.side_effect = ConnectionRefusedError("nope")
    assert run.wait_for_health(
        "http://localhost:8000/health", timeout=1,
    ) is False
