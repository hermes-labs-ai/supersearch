"""Exercise the offline coverage action from a separate consumer workspace."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
RECORDINGS = ROOT / "product_evaluation/results/live-final"
BASE = "saved runs/PRIVATE complete.json"
LOSS = "saved runs/PRIVATE partial.json"
pytestmark = [
    pytest.mark.skipif(
        not (ROOT / "public-demo/compare.html").is_file(), reason="Pages excluded from the sdist"
    ),
    pytest.mark.skipif(not shutil.which("node"), reason="requires Node.js"),
]


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path / "consumer checkout"
    (root / "saved runs").mkdir(parents=True)
    shutil.copyfile(RECORDINGS / "Q2.parallel.json", root / BASE)
    shutil.copyfile(RECORDINGS / "Q2.serial.json", root / LOSS)
    return root


def invoke(workspace, paths, status):
    output = workspace.parent / "outputs"
    summary = workspace.parent / "summary"
    output.touch()
    summary.touch()
    result = subprocess.run(
        [sys.executable, "-I", "-S", ROOT / "scripts/coverage_action.py"],
        cwd=workspace,
        env={
            "PATH": os.environ["PATH"],
            "TMPDIR": str(workspace.parent),
            "GITHUB_WORKSPACE": str(workspace),
            "RECEIPTS": "\r\n".join(paths) + "\r\n",
            "GITHUB_OUTPUT": str(output),
            "GITHUB_STEP_SUMMARY": str(summary),
        },
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    report = summary.read_text(encoding="utf-8")
    fields = output.read_text(encoding="utf-8")
    visible = (result.stdout + result.stderr + report + fields).lower()
    for token in ("private", "sqlite", "alexgarcia.xyz", "arxiv", "q0", "consumer checkout"):
        assert token not in visible
    assert "traceback" not in visible
    assert result.returncode == status, result.stderr
    return fields.splitlines(), report


@pytest.mark.parametrize(
    ("paths", "affected", "losses", "recoveries"),
    [
        ([BASE, LOSS], 1, 1, 0),
        ([BASE, LOSS, LOSS, BASE], 2, 0, 1),
        ([BASE] * 32, 0, 0, 0),
    ],
)
def test_recorded_history_counts_only(workspace, paths, affected, losses, recoveries):
    fields, summary = invoke(workspace, paths, status=int(bool(losses)))
    assert f"Affected runs: {affected} of {len(paths)}" in summary
    assert ("Needs review" if losses else "Clear") in summary
    assert summary.rstrip().endswith(f"| {losses} | {recoveries} |")
    assert sorted(fields) == sorted(
        [
            f"runs={len(paths)}",
            "tracked=4",
            f"affected-runs={affected}",
            f"latest-losses={losses}",
            f"latest-recoveries={recoveries}",
            f"latest-affected={str(bool(losses)).lower()}",
        ]
    )


@pytest.mark.parametrize(
    "paths",
    [[], [BASE], [BASE] * 33, [LOSS, BASE], [BASE, "PRIVATE bad.json"]],
    ids=["empty", "single", "too-many", "partial-baseline", "malformed"],
)
def test_invalid_history_has_no_outputs(workspace, paths):
    (workspace / "PRIVATE bad.json").write_text("{PRIVATE invalid", encoding="utf-8")
    fields, _ = invoke(workspace, paths, status=2)
    assert fields == []


def test_different_first_query_has_no_outputs(workspace):
    path = workspace / LOSS
    receipt = json.loads(path.read_bytes())
    receipt["query"] = "PRIVATE unrelated search"
    path.write_text(json.dumps(receipt), encoding="utf-8")
    fields, _ = invoke(workspace, [BASE, LOSS], status=2)
    assert fields == []


@pytest.mark.parametrize("kind", ["absolute", "parent", "symlink"])
def test_rejects_paths_outside_workspace_contract(workspace, kind):
    outside = workspace.parent / "PRIVATE outside.json"
    shutil.copyfile(workspace / LOSS, outside)
    path = str(workspace / LOSS) if kind == "absolute" else f"../{outside.name}"
    if kind == "symlink":
        path = "PRIVATE link.json"
        try:
            (workspace / path).symlink_to(outside)
        except OSError:
            pytest.skip("symlinks unavailable")
    fields, _ = invoke(workspace, [BASE, path], status=2)
    assert fields == []


def test_ok_run_missing_a_baseline_provider_still_needs_review(workspace):
    path = workspace / LOSS
    receipt = json.loads(path.read_bytes())
    receipt["sources"] = [s for s in receipt["sources"] if s["name"] != "arxiv"]
    receipt["status"] = "ok"
    path.write_text(json.dumps(receipt), encoding="utf-8")

    fields, summary = invoke(workspace, [BASE, LOSS], status=1)
    assert "latest-affected=true" in fields and "latest-losses=1" in fields
    assert "Needs review" in summary
    assert "| 1 | ok | No | 0 | 0 |" in summary
    assert "| 2 | ok | No | 1 | 0 |" in summary
