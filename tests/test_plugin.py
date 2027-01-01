"""The repo is its own plugin marketplace for Claude Code and Codex (#450)."""

import json
from pathlib import Path

ROOT = Path(__file__).parents[1]


def test_marketplace_points_at_the_plugin_and_its_skills():
    marketplace = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text())
    (entry,) = marketplace["plugins"]
    plugin_dir = ROOT / entry["source"]
    plugin = json.loads((plugin_dir / ".claude-plugin/plugin.json").read_text())
    assert plugin["name"] == entry["name"]
    assert (plugin_dir / "skills/b123d-modeling/SKILL.md").is_file()


def test_plugin_starts_the_server_the_readme_documents():
    plugin = json.loads((ROOT / "src/build123d_mcp/.claude-plugin/plugin.json").read_text())
    server = plugin["mcpServers"]["build123d-mcp"]
    command = " ".join([server["command"], *server["args"]])
    assert command == "uv tool run --python 3.12 build123d-mcp@latest"
    assert command in (ROOT / "README.md").read_text()


def test_skills_do_not_hard_code_a_client_tool_prefix():
    """The prefix depends on how the server was added; the plugin's differs."""
    for skill in (ROOT / "src/build123d_mcp/skills").glob("*/SKILL.md"):
        assert "mcp__" not in skill.read_text(encoding="utf-8"), skill
