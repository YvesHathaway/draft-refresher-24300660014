import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def frontmatter(path):
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n"), path
    _, metadata, _ = text.split("---", 2)
    return yaml.safe_load(metadata)


def test_plugin_manifest_paths_and_identity():
    manifest = json.loads((ROOT / "kimi.plugin.json").read_text())
    assert manifest["name"] == "dr"
    assert manifest["version"] == "0.1.0"
    for key in ("commands", "skills", "agents"):
        assert (ROOT / manifest[key]).is_dir(), manifest[key]


def test_skill_frontmatter_is_complete():
    for path in (ROOT / "skills").rglob("SKILL.md"):
        metadata = frontmatter(path)
        assert metadata["name"]
        assert metadata["description"]
        assert metadata.get("type", "prompt") in {"prompt", "inline", "flow"}


def test_agent_frontmatter_is_complete_and_scoped():
    for path in (ROOT / "agents").glob("*.md"):
        metadata = frontmatter(path)
        assert metadata["description"]
        assert "subagents" in metadata
        if path.name in {"dr-generator.md", "dr-critic.md"}:
            assert metadata["subagents"] == "*"
        else:
            assert metadata["subagents"] == []


def test_command_frontmatter_has_descriptions():
    for path in (ROOT / "commands").glob("*.md"):
        assert frontmatter(path)["description"]
