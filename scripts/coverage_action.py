"""Run the existing offline history command and publish only aggregate counts."""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def receipts():
    workspace = Path(os.environ["GITHUB_WORKSPACE"]).resolve(strict=True)
    lines = os.environ["RECEIPTS"].strip().splitlines()
    if not 2 <= len(lines) <= 32:
        raise ValueError
    paths = []
    for line in lines:
        path = Path(line.strip())
        if path.is_absolute() or ".." in path.parts:
            raise ValueError
        file = (workspace / path).resolve(strict=True)
        if not file.is_relative_to(workspace) or not file.is_file():
            raise ValueError
        paths.append(file)
    return paths


def history(paths):
    builder = Path(__file__).resolve().with_name("build_reading_list.py")
    with TemporaryDirectory() as directory:
        subprocess.run(
            [sys.executable, "-I", "-S", builder, directory],
            check=True, capture_output=True, timeout=15,
        )
        result = subprocess.run(
            ["node", Path(directory) / "reading-list.mjs", "--history", *paths],
            capture_output=True, timeout=90,
        )
    if result.returncode not in (0, 1):
        raise ValueError
    return json.loads(result.stdout)


def publish(report):
    runs = report["runs"]
    latest = runs[-1]
    outputs = {
        "runs": len(runs),
        "tracked": report["tracked"],
        "affected-runs": report["affected_runs"],
        "latest-losses": len(latest["losses"]),
        "latest-recoveries": len(latest["recoveries"]),
        "latest-affected": str(report["latest_affected"]).lower(),
    }
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
        for key, value in outputs.items():
            print(f"{key}={value}", file=stream)

    verdict = "Needs review" if report["latest_affected"] else "Clear"
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as stream:
        print(f"### SuperSearch coverage · {verdict}\n", file=stream)
        print(f"Baseline pairs tracked: {outputs['tracked']}  ", file=stream)
        print(f"Affected runs: {outputs['affected-runs']} of {len(runs)}\n", file=stream)
        print("| Run | Status | Dropped results | Losses | Recoveries |", file=stream)
        print("| --- | --- | --- | --- | --- |", file=stream)
        for index, run in enumerate(runs, 1):
            dropped = "Yes" if run["limited"] else "No"
            print(
                f"| {index} | {run['status']} | {dropped} | "
                f"{len(run['losses'])} | {len(run['recoveries'])} |",
                file=stream,
            )


def main():
    try:
        report = history(receipts())
        publish(report)
    except (KeyError, ValueError, OSError, RuntimeError, subprocess.SubprocessError):
        print(
            "Cannot check coverage. Use 2–32 workspace files with a complete baseline "
            "and the same first query. Check that Node.js is available.",
            file=sys.stderr,
        )
        return 2
    if report["latest_affected"]:
        print("Latest search has incomplete coverage or dropped results.", file=sys.stderr)
        return 1
    print("Latest search completed all baseline checks.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
