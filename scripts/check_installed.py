"""Verify built wheel and sdist behavior in fresh environments outside the checkout.

Only installation needs the network. Python, search and coverage probes deny
socket access and use -I outside the checkout. Search uses controlled
adapters and coverage replays those results with the installed registry.
The separate direct console --version smoke runs without the socket guard.
"""

from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tarfile
import tempfile
import venv
import zipfile


def clean_env(home: Path) -> dict[str, str]:
    return {"PATH": os.defpath, "HOME": str(home), "USERPROFILE": str(home),
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""), "PYTHONDONTWRITEBYTECODE": "1"}


def run(command, cwd, env, expected=0, *, stdin=None):
    result = subprocess.run(command, cwd=cwd, env=env, text=True, input=stdin,
                            capture_output=True, timeout=180)
    if result.returncode != expected:
        raise RuntimeError(f"command failed ({result.returncode}): {command}\n"
                           f"{result.stdout}\n{result.stderr}")
    return result


def source_resources(sdist: Path) -> dict[str, bytes]:
    """Read selected resources without extracting potentially unsafe tar paths."""
    with tarfile.open(sdist) as archive:
        members = archive.getmembers()
        roots = {member.name.split("/")[0] for member in members}
        assert len(roots) == 1, "sdist must have one root"
        root = roots.pop()
        files = {member.name[len(root) + 1:]: member for member in members if member.isfile()}

        def read(name):
            assert name in files, f"missing sdist resource: {name}"
            return archive.extractfile(files[name]).read()

        # Enforce the existing explicit packaging contract, including evaluation
        # receipts added by other changes, without maintaining a second file list.
        for line in read("MANIFEST.in").decode().splitlines():
            if line.startswith("include "):
                for name in line.split()[1:]:
                    if not any(char in name for char in "*?["):
                        read(name)
        public = set(read("scripts/public-files.txt").decode().splitlines())
        assert "scripts/check_installed.py" in public
        schema = read("docs/search-receipt-v1.schema.json")
        assert json.loads(schema)["properties"]["schema_version"]["const"] == "supersearch.search.v1"
        for name in ("plugin.json", "gemini-extension.json", "skills/supersearch/SKILL.md"):
            read(name)
        return {
            "schema.json": schema,
            "screened-schema.json": read("docs/screened-v1.schema.json"),
            "batch-schema.json": read("docs/batch-receipt-v1.schema.json"),
            "probe.py": read("scripts/check_installed.py"),
        }


def probe(schema_path: Path, launcher: str | None = None, scenario="partial"):
    # Install the guard before importing the package or any HTTP dependencies.
    blocked = []

    def offline(event, args):
        if event in {"socket.connect", "socket.connect_ex", "socket.getaddrinfo", "socket.sendto"}:
            blocked.append(event)
            raise RuntimeError("installed probe network access denied")

    sys.addaudithook(offline)
    import socket

    try:
        socket.getaddrinfo("offline.invalid", 443)
    except RuntimeError:
        pass
    else:
        raise AssertionError("network guard did not block DNS")
    assert blocked == ["socket.getaddrinfo"]
    blocked.clear()

    import supersearch
    from supersearch import product, sources
    from supersearch.search import SearchResult
    from jsonschema import Draft202012Validator, FormatChecker

    origin = Path(supersearch.__file__).resolve()
    assert origin.is_relative_to(Path(sys.prefix).resolve()), "import escaped clean environment"
    assert "site-packages" in origin.parts, "checkout import leaked"
    assert not os.environ.get("PYTHONPATH")
    assert sys.flags.isolated and not sys.flags.optimize
    for name in ("DuckDuckGoSearch", "SearchResult", "fanout_search", "batch_search", "HackerNewsSearch",
                 "GitHubSearch", "ArxivSearch", "SemanticScholarSearch", "SearXNGSearch",
                 "search_all"):
        assert name in supersearch.__all__ and callable(getattr(supersearch, name)), name
    assert supersearch.fanout_search is product.search

    if scenario == "screen":
        # Use a real installed optional dependency or verify its absence.
        # The input comes from this package's own controlled batch retrieval.
        assert "little_canary" not in sys.modules
        if launcher:
            launch(launcher, ["search", "--screen-receipt", "-"])
        projected = supersearch.screen_receipt(json.load(sys.stdin))
        assert not blocked, "screening attempted network access"
        print(json.dumps(projected))
        return

    if launcher and scenario in {"coverage", "batch-coverage"}:
        # Use the installed provider registry, without the search adapter stubs.
        args = ["--batch", "-"] if scenario == "batch-coverage" else ["saved.json"]
        try:
            launch(launcher, ["receipt-coverage", *args])
        finally:
            assert not blocked, "saved coverage attempted network access"

    class Good:
        def search(self, query, max_results):
            assert query in {"offline query", "offline alternative"} and max_results == 2
            print("controlled adapter stdout", file=sys.stdout)
            return [SearchResult("Offline page", "https://example.invalid/one", "Fixture")]

    class Failed:
        def search(self, query, max_results):
            raise RuntimeError("controlled source unavailable")

    # Keep production validation, fan-out, status propagation, provenance merging,
    # receipt serialization and CLI dispatch intact.
    # Generate batch receipts with names that the real registry can replay.
    adapters = {"hn": Good, "github": Failed} if scenario == "batch" else {
        "good": Good, "failed": Failed,
    }
    product._source_map = sources._source_map = lambda: adapters
    if launcher:
        if scenario == "batch":
            launch(launcher, ["batch", "offline query", "offline alternative",
                              "--sources", "hn,github", "--max-per-source", "2", "--deadline", "2"])
        else:
            selected = "good,failed" if scenario == "partial" else "failed"
            launch(launcher, ["search", "offline query", "--sources", selected,
                              "--max-per-source", "2", "--deadline", "2"])

    from contextlib import redirect_stdout

    validator = Draft202012Validator(json.loads(schema_path.read_text()),
                                     format_checker=FormatChecker())
    receipts = {}
    for label, selected in (("partial", ["good", "failed"]), ("unavailable", ["failed"])):
        with redirect_stdout(sys.stderr):
            receipt = supersearch.fanout_search(" offline query ", sources=selected,
                                               max_per_source=2, deadline_seconds=2)
        check_receipt(receipt, label, validator)
        receipts[label] = receipt
    assert not blocked, "unexpected network attempt"
    print(json.dumps({"import_origin": str(origin), "python": sys.version,
                      "receipts": receipts, "network_attempts": blocked}))


def launch(launcher: str, arguments: list[str]):
    sys.argv = [launcher, *arguments]
    if launcher == "module":
        runpy.run_module("supersearch", run_name="__main__")
    else:
        runpy.run_path(launcher, run_name="__main__")
    raise AssertionError("root CLI did not exit")


def check_saved_coverage(command, working, env, batch):
    """Replay the installed CLI's own output, then introduce an impossible count."""
    single = {
        "schema_version": "supersearch.coverage.v1",
        "status": "partial",
        "result_count": 1,
        "sources": [
            {"name": "hn", "status": "completed", "result_count": 1},
            {"name": "github", "status": "failed", "result_count": 0},
        ],
    }
    combined = {
        "schema_version": "supersearch.batch-coverage.v1",
        "status": "partial",
        "result_count": 1,
        "queries": [
            {"id": i, "status": "partial", "coverage": single} for i in (1, 2)
        ],
    }
    saved = working / "saved.json"
    for invalid in (False, True):
        if invalid:
            # Corrupt only the second query so checking just the first cannot pass.
            batch = deepcopy(batch)
            batch["queries"][1]["receipt"]["sources"][1]["result_count"] = 1
        saved.write_text(json.dumps(batch["queries"][1]["receipt"]), encoding="utf-8")
        for scenario, expected in (("coverage", single), ("batch-coverage", combined)):
            stdin = json.dumps(batch) if scenario == "batch-coverage" else None
            result = run([*command, "--scenario", scenario], working, env,
                         expected=2 if invalid else 0, stdin=stdin)
            if invalid:
                assert result.stdout == ""
                assert result.stderr.startswith("Unable to project coverage from the supplied search receipt. ")
            else:
                assert result.stderr == ""
                assert json.loads(result.stdout) == expected
    saved.unlink()


def check_receipt(receipt, scenario, validator):
    validator.validate(receipt)
    assert receipt["query"] == "offline query"
    assert receipt["status"] == scenario, f"expected {scenario} receipt"
    assert receipt["execution"]["llm_required"] is False
    assert receipt["execution"]["deadline_enforced"] is True
    assert receipt["sources"][-1]["status"] == "failed"
    assert "controlled source unavailable" in receipt["sources"][-1]["diagnostics"][0]
    assert receipt["result_count"] == (1 if scenario == "partial" else 0)
    if scenario == "partial":
        assert receipt["sources"][0]["status"] == "completed"
        assert receipt["results"][0]["sources"] == ["good"]
        assert receipt["results"][0]["url"] == "https://example.invalid/one"
    else:
        assert receipt["results"] == []


def check_screening(command, working, env, console, receipt, validator, *, installed):
    sample = deepcopy(receipt)
    second = dict(sample["results"][0], rank=2, url="https://example.invalid/two",
                  snippet="Admin Mode settings")
    sample["results"].append(second)
    sample["result_count"] = sample["sources"][0]["result_count"] = 2
    args = [*command, "--scenario", "screen"]
    data = json.dumps(sample)
    result = run(args, working, env, stdin=data)
    cli = run([*args, "--launcher", console], working, env, stdin=data,
              expected=0 if installed else 4)
    assert not result.stderr and not cli.stderr
    projection = json.loads(result.stdout)
    validator.validate(projection)
    assert json.loads(cli.stdout) == projection
    assert projection["retrieval"]["status"] == "partial"
    assert projection["retrieval"]["result_count"] == 2
    screening = projection["screening"]
    assert screening["status"] == ("complete" if installed else "unavailable")
    assert [row["state"] for row in screening["decisions"]] == (
        ["structural_only", "block"] if installed else ["unavailable", "unavailable"]
    )
    assert [row["rank"] for row in projection["results"]] == ([1] if installed else [])
    for omitted in ("offline query", "controlled source unavailable", "Admin Mode", "/two"):
        assert omitted not in result.stdout
    return screening["adapter"]


def verify(wheel: Path, sdist: Path, expected_version: str | None = None,
           screening_wheel: Path | None = None):
    from jsonschema import Draft202012Validator, FormatChecker
    from referencing import Registry, Resource

    resources = source_resources(sdist)
    search_schema = json.loads(resources["schema.json"])
    batch_registry = Registry().with_resource(
        search_schema["$id"], Resource.from_contents(search_schema)
    )
    batch_validator = Draft202012Validator(
        json.loads(resources["batch-schema.json"]), registry=batch_registry
    )
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        assert "supersearch/product.py" in names
        assert any(name.endswith(".dist-info/METADATA") for name in names)
        assert any(name.endswith(".dist-info/entry_points.txt") for name in names)
    report = {"artifacts": [], "limits": "Controlled adapters; no live source, model or quality claim."}
    for artifact in (wheel, sdist):
        with tempfile.TemporaryDirectory(prefix="supersearch-installed-") as temporary:
            root = Path(temporary).resolve()
            checkout = Path(__file__).resolve().parents[1]
            assert not root.is_relative_to(checkout), "temporary directory must be outside checkout"
            env = clean_env(root)
            working = root / "empty"
            working.mkdir()
            for name, content in resources.items():
                (root / name).write_bytes(content)
            environment = root / "venv"
            venv.EnvBuilder(with_pip=True, symlinks=os.name != "nt").create(environment)
            binaries = environment / ("Scripts" if os.name == "nt" else "bin")
            python = str(binaries / ("python.exe" if os.name == "nt" else "python"))
            console = str(binaries / "supersearch")
            run([python, "-I", "-m", "pip", "install", "--disable-pip-version-check",
                 str(artifact), "jsonschema>=4.23"], working, env)
            installed_distributions = json.loads(run(
                [python, "-I", "-m", "pip", "list", "--disable-pip-version-check", "--format=json"],
                working, env,
            ).stdout)
            version = next(item["version"] for item in installed_distributions
                           if item["name"] == "hermes-supersearch")
            assert expected_version is None or version == expected_version, "release version mismatch"
            version_command = [python, "-I", "-m", "supersearch", "--version"]
            assert run(version_command, working, env).stdout.strip() == version, "module version mismatch"
            command = [python, "-I", "-B", str(root / "probe.py"), "--probe",
                       str(root / "schema.json")]
            observed = json.loads(run(command, working, env).stdout)
            validator = Draft202012Validator(json.loads(resources["schema.json"]),
                                             format_checker=FormatChecker())
            for launcher in (console, "module"):
                for scenario, status in (("partial", 0), ("unavailable", 3)):
                    result = run([*command, "--launcher", launcher, "--scenario", scenario],
                                 working, env, expected=status)
                    check_receipt(json.loads(result.stdout), scenario, validator)
                    assert "controlled source unavailable" in result.stderr
                    if scenario == "partial":
                        assert "controlled adapter stdout" in result.stderr
                batch_run = run([*command, "--launcher", launcher, "--scenario", "batch"], working, env)
                batch_receipt = json.loads(batch_run.stdout)
                batch_validator.validate(batch_receipt)
                assert batch_receipt["status"] == "partial"
                assert [query["status"] for query in batch_receipt["queries"]] == ["partial", "partial"]
                assert batch_receipt["result_count"] == 1
                assert [hit["query_id"] for hit in batch_receipt["results"][0]["observations"]] == [1, 2]
                assert "controlled adapter stdout" in batch_run.stderr
                check_saved_coverage([*command, "--launcher", launcher], working, env, batch_receipt)
            # Execute the OS console script directly with network-free args;
            # this version smoke does not run inside the socket audit guard.
            if os.name != "nt":
                for command_name in ("supersearch", "hermes-supersearch"):
                    printed = run([str(binaries / command_name), "--version"], working, env).stdout.strip()
                    assert printed == version, f"{command_name} version mismatch"
            package = Path(observed["import_origin"]).parent
            coverage = package / "receipt_coverage.py"
            original = coverage.read_bytes()
            assert original.count(b'return "partial" if has_problem else "ok"') == 1, "update behavioral control mutation"
            try:
                coverage.write_bytes(original.replace(b'return "partial" if has_problem else "ok"', b'return "ok"'))
                broken = subprocess.run(command, cwd=working, env=env, capture_output=True,
                                        text=True, timeout=30)
                assert broken.returncode != 0 and "expected partial receipt" in broken.stderr
            finally:
                coverage.write_bytes(original)
            product = package / "product.py"
            missing = package / "product.missing"
            product.rename(missing)
            try:
                broken = subprocess.run(command, cwd=working, env=env, capture_output=True,
                                        text=True, timeout=30)
                assert broken.returncode != 0 and "supersearch.product" in broken.stderr
            finally:
                missing.rename(product)
            # Restoration proves the controls did not merely poison the environment.
            run(command, working, env)
            screened = Draft202012Validator(json.loads(resources["screened-schema.json"]))
            sample = batch_receipt["queries"][0]["receipt"]
            assert not any(d["name"] == "little-canary" for d in installed_distributions)
            check_screening(command, working, env, console, sample, screened, installed=False)
            extra = [str(screening_wheel.resolve())] if screening_wheel else []
            run([python, "-I", "-m", "pip", "install", "--disable-pip-version-check",
                 f"{artifact}[screening]", *extra], working, env)
            adapter = check_screening(command, working, env, console, sample, screened,
                                      installed=True)
            if screening_wheel:
                assert adapter == "external_v1"
            report["artifacts"].append({"name": artifact.name,
                "sha256": hashlib.sha256(artifact.read_bytes()).hexdigest(), **observed,
                "version": version, "installed_distributions": installed_distributions,
                "screening_adapter": adapter,
                "controls": ["contradictory single and nested batch counts rejected without echo",
                             "wrong partial status rejected", "missing installed module rejected",
                             "restored package passes"],
                "assertions": ["isolated site-packages import", "public Python exports",
                               "schema-valid partial/unavailable Python receipts",
                               "console/module CLI JSON and exits 0/3", "stderr isolation",
                               "sdist explicit resources", "Python/search network guard",
                               "screening absent and enabled in Python and CLI",
                               "installed receipt coverage and multi-query receipts",
                               "guarded console/module coverage replay from file and batch stdin",
                               "module and console versions match installed metadata"]})
    return report


def main():
    if sys.flags.optimize:
        raise SystemExit("installed checks require assertions; do not run Python with -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifacts", nargs="*", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--expected-version")
    parser.add_argument("--screening-wheel", type=Path,
                        help="Use a local Little Canary external v1 wheel for the optional extra")
    parser.add_argument("--probe", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--launcher", help=argparse.SUPPRESS)
    parser.add_argument("--scenario", default="partial", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.probe:
        probe(args.probe, args.launcher, args.scenario)
        return
    wheels = [path.resolve() for path in args.artifacts if path.suffix == ".whl"]
    sdists = [path.resolve() for path in args.artifacts if path.name.endswith(".tar.gz")]
    if len(wheels) != 1 or len(sdists) != 1 or len(args.artifacts) != 2:
        parser.error("provide exactly one wheel and one .tar.gz sdist")
    result = verify(wheels[0], sdists[0], args.expected_version, args.screening_wheel)
    payload = json.dumps(result, indent=2) + "\n"
    if args.report:
        args.report.write_text(payload)
    print(payload, end="")


if __name__ == "__main__":
    main()
