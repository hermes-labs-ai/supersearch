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


def _released_version() -> str:
    """The newest release. The plugins pin it, because code after it ("+dev") is not on PyPI."""
    return _pyproject("version").partition("+")[0]


def test_package_and_module_versions_agree():
    from supersearch import __version__

    assert __version__ == _pyproject("version")


def test_skill_files_belong_to_their_plugin_roots():
    found = {
        path
        for path in ROOT.rglob("SKILL.md")
        if not any(part in {".git", ".venv", "venv", "node_modules"} for part in path.parts)
    }
    assert found == {SKILL, NOUS_SKILL}


def test_skill_frontmatter_name_matches_directory():
    text = SKILL.read_text(encoding="utf-8")
    assert text.startswith("---\n")
    frontmatter = text.split("---\n", 2)[1]
    assert re.search(r"^name: supersearch$", frontmatter, flags=re.MULTILINE)
    assert re.search(r"^description: .+", frontmatter, flags=re.MULTILINE)


def test_nous_guides_use_the_qualified_plugin_command():
    # The CLI can expand a prefix, but an exact local skill takes precedence.
    plugin = json.loads((NOUS_PACKAGE / "plugin.json").read_text(encoding="utf-8"))
    skill = NOUS_SKILL.parent.name
    command = f"/{plugin['name']}:{skill}"
    for guide in (ROOT / "README.md", NOUS_PACKAGE / "README.md"):
        text = guide.read_text(encoding="utf-8")
        examples = re.findall(rf"^ *(/{re.escape(skill)}\S*) .+", text, re.MULTILINE)
        assert examples == [command], guide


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
    version = _released_version()
    portable = _load("plugin.json")
    claude = _load(".claude-plugin/plugin.json")
    gemini = _load("gemini-extension.json")
    for manifest in (portable, claude, gemini):
        assert manifest["name"] == "supersearch"
        assert manifest["version"] == version
        assert manifest["description"] == portable["description"]
    assert claude["license"] == portable["license"] == _pyproject("license")


def test_product_homepage_and_pypi_identity():
    homepage = _pyproject("Homepage")
    assert homepage == "https://hermes-labs.ai/supersearch"
    for path in ("plugin.json", ".claude-plugin/plugin.json"):
        assert _load(path)["homepage"] == homepage
    assert _load(".claude-plugin/marketplace.json")["plugins"][0]["homepage"] == homepage
    name = _pyproject("name")
    assert name == "hermes-supersearch"
    assert f"[`{name}`](https://pypi.org/project/{name}/)" in (ROOT / "README.md").read_text(encoding="utf-8")


def test_readme_file_links_work_outside_github():
    # PyPI and npm resolve relative links against their own project pages.
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    public_files = (ROOT / "scripts/public-files.txt").read_text(encoding="utf-8").splitlines()
    prefix = _pyproject("Repository") + "/blob/main/"
    for target in re.findall(r"\]\(([^\s)]+)\)", readme):
        assert target.startswith(("https://", "mailto:", "#")), target
        if target.startswith(prefix):
            path = target.removeprefix(prefix).partition("#")[0]
            assert path in public_files, target


def test_mcp_registry_entry_starts_the_released_server():
    server = _load("server.json")
    version = _released_version()
    (package,) = server["packages"]
    assert server["version"] == package["version"] == version
    assert package["identifier"] == _pyproject("name")
    assert len(server["description"]) <= 100  # The registry rejects more.
    # The registry looks for this line in the README on PyPI.
    assert f"<!-- mcp-name: {server['name']} -->" in (ROOT / "README.md").read_text(encoding="utf-8").splitlines()
    # A client runs: uvx --with 'hermes-supersearch[mcp]==VERSION' hermes-supersearch==VERSION mcp
    assert package["runtimeHint"] == "uvx"
    (extra,) = package["runtimeArguments"]
    assert (extra["name"], extra["value"]) == ("--with", f"{package['identifier']}[mcp]=={version}")
    assert [argument["value"] for argument in package["packageArguments"]] == ["mcp"]
    # uvx looks for a command with the name of the distribution.
    assert _pyproject("hermes-supersearch") == _pyproject("supersearch") == "supersearch.__main__:main"


def test_mcp_setup_commands_install_a_release_that_has_the_server():
    version = _released_version()
    for path in ("README.md", "llms.txt", "docs/AGENT-INTEGRATION.md"):
        text = (ROOT / path).read_text(encoding="utf-8")
        assert (
            "claude mcp add --scope user supersearch -- "
            f"uvx --from 'hermes-supersearch[mcp]=={version}' supersearch mcp"
        ) in text, path
        assert set(re.findall(r"hermes-supersearch\[\w+\]==([\w.+]+)", text)) == {version}, path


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
    version = _released_version()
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
    assert package["version"] == _released_version()
    assert package["description"] == portable["description"]
    assert package["license"] == portable["license"]
    assert package["funding"] == _pyproject("Funding") == "https://github.com/sponsors/hermes-labs-ai"
    assert "pi-package" in package["keywords"]
    assert package["pi"] == {"skills": ["./skills/supersearch"]}
    assert package["files"] == ["skills/supersearch/SKILL.md"]
    assert package["publishConfig"] == {"access": "public"}
    assert not package.get("private")
    for executable in ("scripts", "bin", "main", "exports", "dependencies"):
        assert executable not in package


def test_readme_names_no_npm_version():
    # npm is released separately and the README on PyPI cannot be corrected later.
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "@hermes-labs/supersearch-pi" in readme
    assert "supersearch-pi@" not in readme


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


def test_saved_receipt_examples_guard_against_legacy_search(monkeypatch, capsys):
    # An older CLI may dispatch an unknown subcommand as a public search.
    from supersearch import __main__ as cli

    monkeypatch.setattr(cli.sys, "argv", ["supersearch", "--help"])
    with pytest.raises(SystemExit) as exit_info:
        cli.main()
    marker = "supersearch receipt-coverage "
    assert exit_info.value.code == 0
    batch_marker = marker + "[--batch]"
    assert batch_marker in capsys.readouterr().out

    guard = f"supersearch --help | grep -Fq '{marker}' &&"
    for guide in (SKILL, ROOT / "README.md", ROOT / "docs/AGENT-INTEGRATION.md", ROOT / "llms.txt"):
        lines = guide.read_text(encoding="utf-8").splitlines()
        runs = [i for i, line in enumerate(lines) if line.strip().startswith(marker)]
        assert runs, guide
        for i in runs:
            expected = guard
            if "--batch" in lines[i]:
                expected = f"supersearch --help | grep -Fq '{batch_marker}' &&"
            assert i and lines[i - 1].strip() == expected, guide
    version = _released_version()
    fallback = f"uvx --offline --from hermes-supersearch=={version} supersearch receipt-coverage"
    assert fallback in SKILL.read_text(encoding="utf-8")


def test_install_examples_stop_before_using_an_incompatible_cli():
    import html

    guard = "supersearch --help | grep -Fq 'supersearch receipt-coverage ' &&"
    notes = (ROOT / "docs/DISTRIBUTION.md").read_text(encoding="utf-8")
    assert (
        "python -m pip install --upgrade 'hermes-supersearch==0.12.0' &&\n"
        f"  {guard}\n"
        "  supersearch receipt-coverage receipt.json"
    ) in notes

    # The demo ships on Pages, outside the Python source distribution.
    demo = ROOT / "public-demo/index.html"
    if demo.is_file():
        page = html.unescape(demo.read_text(encoding="utf-8"))
        version = _released_version()
        assert (
            f"python -m pip install hermes-supersearch=={version} &&\n"
            f"  {guard}\n"
            "  curl -fsSL https://raw.githubusercontent.com/hermes-labs-ai/supersearch/"
            "v0.13.0/product_evaluation/results/live-final/Q2.serial.json "
            "| supersearch receipt-coverage - &&\n"
            "  curl -fsSL https://raw.githubusercontent.com/hermes-labs-ai/supersearch/"
            "v0.13.0/product_evaluation/results/live-final/Q2.parallel.json "
            "| supersearch receipt-coverage -"
        ) in page
