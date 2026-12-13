"""Offline checks for the portable Agent Plugin surface at the repository root.

The root is one Agent Plugin (`plugin.json` + `skills/supersearch/SKILL.md`).
Claude Code, Codex CLI, Gemini CLI, and Pi manifests must all resolve that same
root skill. The Nous catalog packages its public-only skill in a separate
subdirectory. Root manifest identities and runner pins track pyproject.toml.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "supersearch" / "SKILL.md"
NOUS_PACKAGE = ROOT / "integrations" / "hermes-agent"
NOUS_SKILL = NOUS_PACKAGE / "skills" / "supersearch-public" / "SKILL.md"
DIRECTORY_SKILL = ROOT / "plugins/claude-code/skills/supersearch/SKILL.md"
PYPROJECT = ROOT / "pyproject.toml"


def _load(relative: str) -> dict:
    return json.loads((ROOT / relative).read_text(encoding="utf-8"))


def _pyproject(name: str) -> str:
    match = re.search(
        rf'^{re.escape(name)}\s*=\s*"([^"]+)"',
        PYPROJECT.read_text(encoding="utf-8"),
        flags=re.MULTILINE,
    )
    assert match, name
    return match.group(1)


def test_skill_files_belong_to_their_plugin_roots():
    found = {
        path
        for path in ROOT.rglob("SKILL.md")
        if not any(part in {".git", ".venv", "venv", "node_modules"} for part in path.parts)
    }
    assert found == {SKILL, NOUS_SKILL, DIRECTORY_SKILL}


def test_claude_directory_skill_reviews_only_pasted_coverage():
    from supersearch.product import available_sources

    bundle = ROOT / "plugins/claude-code"
    manifest = _load("plugins/claude-code/.claude-plugin/plugin.json")
    assert manifest["name"] == DIRECTORY_SKILL.parent.name == "supersearch"
    assert manifest["version"] == _pyproject("version")
    assert "mcpServers" not in manifest and "hooks" not in manifest
    assert {str(p.relative_to(bundle)) for p in bundle.rglob("*") if p.is_file()} == {
        ".claude-plugin/icon.png", ".claude-plugin/plugin.json", "LICENSE",
        "README.md", "skills/supersearch/SKILL.md",
    }
    text = DIRECTORY_SKILL.read_text(encoding="utf-8")
    readme = (bundle / "README.md").read_text(encoding="utf-8")
    assert "Do not call tools" in text
    for name in available_sources():
        assert re.search(rf"\b{re.escape(name)}\b", text)
    for token in ("install", "supersearch search", "supersearch batch", "uvx", "bash"):
        assert token not in (text + readme).lower()
    assert not re.search(r"https?://|@|\w+\.\w+", text)
    assert manifest["privacyPolicyUrl"] in readme
    assert (ROOT / "docs/CLAUDE-PRIVACY.md").is_file()


def test_claude_directory_example_matches_the_product_projection():
    from supersearch.product import SCHEMA_VERSION
    from supersearch.receipt_coverage import project_coverage

    readme = (ROOT / "plugins/claude-code/README.md").read_text(encoding="utf-8")
    example = json.loads(readme.split("```json", 1)[1].split("```", 1)[0])
    assert project_coverage({
        "schema_version": SCHEMA_VERSION,
        "status": "unavailable",
        "result_count": 0,
        "results": [],
        "sources": [
            {"name": "hn", "status": "completed", "result_count": 0},
            {"name": "github", "status": "timed_out", "result_count": 0},
        ],
    }) == example


def test_skill_frontmatter_name_matches_directory():
    text = SKILL.read_text(encoding="utf-8")
    assert text.startswith("---\n")
    frontmatter = text.split("---\n", 2)[1]
    assert re.search(r"^name: supersearch$", frontmatter, flags=re.MULTILINE)
    assert re.search(r"^description: .+", frontmatter, flags=re.MULTILINE)


def test_agent_plugins_manifest_shape():
    manifest = _load("plugin.json")
    assert manifest["$schema"] == "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
    allowed = {
        "$schema", "name", "version", "description", "author", "homepage",
        "repository", "license", "keywords", "extensions",
    }
    assert set(manifest) <= allowed
    assert re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", manifest["name"])


def test_all_host_manifests_share_identity_with_pyproject():
    version = _pyproject("version")
    portable = _load("plugin.json")
    claude = _load(".claude-plugin/plugin.json")
    gemini = _load("gemini-extension.json")
    for manifest in (portable, claude, gemini):
        assert manifest["name"] == "supersearch"
        assert manifest["version"] == version
        assert manifest["description"] == portable["description"]
    assert claude["license"] == portable["license"] == _pyproject("license")


def test_marketplaces_resolve_to_the_repository_root():
    claude = _load(".claude-plugin/marketplace.json")
    (entry,) = claude["plugins"]
    assert entry["name"] == "supersearch"
    assert "version" not in entry
    assert (ROOT / entry["source"]).resolve() == ROOT

    codex = _load(".agents/plugins/marketplace.json")
    (entry,) = codex["plugins"]
    assert entry["name"] == "supersearch"
    assert entry["source"]["source"] == "local"
    assert (ROOT / entry["source"]["path"]).resolve() == ROOT


def test_skill_pins_the_release_for_bounded_search_and_offline_coverage():
    text = SKILL.read_text(encoding="utf-8")
    version = _pyproject("version")
    specs = re.findall(r"hermes-supersearch==([0-9][^\s`\"']*)", text)
    assert specs and set(specs) == {version}
    assert not re.search(r"(?:uvx --from|pip install) hermes-supersearch(?!==)", text)
    assert f"/v{version}/docs/search-receipt-v1.schema.json" in text
    commands = set(re.findall(r"supersearch==[^\s]+ supersearch (\S+)", text))
    assert commands == {"search", "batch", "receipt-coverage"}
    for flag in ("--sources", "--max-per-source", "--deadline"):
        assert flag in text


def test_pi_package_ships_only_the_portable_skill():
    package = _load("package.json")
    portable = _load("plugin.json")
    assert package["name"] == "@hermes-labs/supersearch-pi"
    assert package["version"] == _pyproject("version")
    assert package["description"] == portable["description"]
    assert package["license"] == portable["license"]
    assert "pi-package" in package["keywords"]
    assert package["pi"] == {"skills": ["./skills/supersearch"]}
    assert package["files"] == ["skills/supersearch/SKILL.md"]
    assert package["publishConfig"] == {"access": "public"}
    assert not package.get("private")
    for executable in ("scripts", "bin", "main", "exports", "dependencies"):
        assert executable not in package


@pytest.mark.skipif(shutil.which("npm") is None, reason="npm is not installed")
def test_pi_package_archive_contains_only_the_skill_and_notices(tmp_path):
    result = subprocess.run(
        [shutil.which("npm"), "pack", "--dry-run", "--json", "--ignore-scripts"],
        cwd=ROOT,
        env={"PATH": os.environ["PATH"], "HOME": str(tmp_path),
             "npm_config_cache": str(tmp_path / "npm-cache"),
             "npm_config_update_notifier": "false"},
        capture_output=True,
        text=True,
        check=True,
    )
    (archive,) = json.loads(result.stdout)
    assert archive["name"] == "@hermes-labs/supersearch-pi"
    assert {entry["path"] for entry in archive["files"]} == {
        "LICENSE", "README.md", "package.json", "skills/supersearch/SKILL.md",
    }
