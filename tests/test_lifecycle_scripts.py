from pathlib import Path


ROOT = Path(__file__).parents[1]


def test_start_script_has_required_local_service_guards() -> None:
    script = (ROOT / "start.ps1").read_text(encoding="utf-8")

    for required_text in (
        "11434",
        "8000",
        "7860",
        "8501",
        ".venv\\Scripts\\python.exe",
        ".venv-langflow\\Scripts\\python.exe",
        "LANGFLOW_SSRF_ALLOWED_HOSTS",
        "LANGFLOW_AUTO_LOGIN",
        "Read-Host \"LangFlow admin password\" -AsSecureString",
        "langflow.db",
        "Wait-ForHealth",
    ):
        assert required_text in script


def test_stop_script_only_targets_recorded_processes() -> None:
    script = (ROOT / "stop.ps1").read_text(encoding="utf-8")

    assert "processes.json" in script
    assert "Get-Process -Id $entry.pid" in script
    assert "$process.StartTime" in script
    assert "Stop-Process -Id $entry.pid" in script
