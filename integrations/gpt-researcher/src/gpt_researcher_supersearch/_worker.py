"""Run the pinned retrieval SDK outside the host's credential environment."""

from importlib.metadata import version
import json
import sys

from . import SDK_VERSION


def main():
    if version("hermes-supersearch") != SDK_VERSION:
        raise RuntimeError("Unsupported SuperSearch version")

    from supersearch import fanout_search

    args = json.load(sys.stdin)
    receipt = fanout_search(
        args["query"], sources=args["sources"], max_per_source=args["limit"], deadline_seconds=8
    )
    # Diagnostics may contain request URLs and queries. Keep them in the worker.
    json.dump(
        {
            "status": receipt["status"],
            "sources": [
                {key: source[key] for key in ("name", "status", "result_count")}
                for source in receipt["sources"]
            ],
            "results": receipt["results"],
        },
        sys.stdout,
    )


if __name__ == "__main__":
    main()
