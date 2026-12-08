from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCAN_DIRS = [ROOT / "app", ROOT / "static", ROOT / "main.py"]
BANNED = [
    "api.openai.com",
    "api.deepseek.com",
    "api.anthropic.com",
    "generativelanguage.googleapis.com",
    "chat/completions",
]


def test_source_has_no_model_endpoints():
    files = []
    for entry in SCAN_DIRS:
        if entry.is_file():
            files.append(entry)
        else:
            files.extend(
                path
                for path in entry.rglob("*")
                if path.is_file() and "__pycache__" not in path.parts and path.suffix in {".py", ".js", ".css", ".html", ".md"}
            )
    blob = "\n".join(path.read_text(encoding="utf-8") for path in files)
    for token in BANNED:
        assert token not in blob
    assert "llm" in blob
