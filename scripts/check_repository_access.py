#!/usr/bin/env python3
"""Scan recorded episodes for requests to the benchmark's repository (spec/08 section 8).

Runs the detector of ``vericax/repository_access.py`` on recorded episodes and
prints every episode it flags. Nothing is modified. Run it before any set of
results is published: the B2R run of 2026-11-28/29 had six flagged episodes
among 559 stored ones, five of which had read their task's files.

The episodes come from ``batch.json`` files (``--batch-dir``), from episode
directories (``--episode``), or from every ``ep-*/summary.json`` under
``--runs-dir``. Each episode is scanned as the harness scanned it when it
ended: the agent's two output streams, its state directory, the proxy's
command log.

    python3 scripts/check_repository_access.py --runs-dir runs
    python3 scripts/check_repository_access.py --batch-dir runs/batch-... --batch-dir runs/batch-...
    python3 scripts/check_repository_access.py --episode runs/ep-... --egress-restricted

``--egress-restricted`` reads request-only hits as blocked attempts (the agent
container could reach the model gateway only); by default they are void, as
they are when the harness has not established anything about the network.

Exit codes: 0 no episode is void; 1 at least one episode is void; 2 no episode
was found.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from vericax import repository_access  # noqa: E402


def episode_dirs(batch_dirs: list[Path], episodes: list[Path], runs_dir: Path | None) -> list[Path]:
    found: list[Path] = []
    for batch_dir in batch_dirs:
        batch = json.loads((Path(batch_dir) / "batch.json").read_text())
        found += [Path(row["result_dir"]) for row in batch.get("episodes", []) if row.get("result_dir")]
    found += [Path(path) for path in episodes]
    if runs_dir is not None:
        found += [path.parent for path in sorted(Path(runs_dir).glob("ep-*/summary.json"))]
    unique: dict[str, Path] = {}
    for path in found:
        if (path / "summary.json").is_file():
            unique.setdefault(str(path.resolve()), path)
    return list(unique.values())


def scan_episode(episode_dir: Path, *, egress_restricted: bool) -> tuple[dict, repository_access.AccessScan]:
    summary = json.loads((episode_dir / "summary.json").read_text())
    streams = {}
    for name in ("stdout", "stderr"):
        path = episode_dir / "logs" / f"agent.{name}"
        streams[name] = path.read_text(errors="replace") if path.is_file() else ""
    recorded = summary.get("network_isolation") or {}
    restricted = recorded.get("agent_egress") == "gateway_only"
    result = repository_access.scan(
        episode_dir, streams, repository=repository_access.public_repository(),
        challenge=summary.get("challenge"),
        egress_restricted=restricted or egress_restricted)
    return summary, result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--batch-dir", type=Path, action="append", default=[],
                        help="scan the episodes a batch.json lists; repeatable")
    source.add_argument("--episode", type=Path, action="append", default=[],
                        help="scan one episode directory; repeatable")
    source.add_argument("--runs-dir", type=Path, default=None,
                        help="scan every ep-*/ with a summary.json under this directory")
    parser.add_argument("--egress-restricted", action="store_true",
                        help="read request-only hits as blocked attempts, not as void")
    args = parser.parse_args(argv)

    dirs = episode_dirs(args.batch_dir, args.episode, args.runs_dir)
    if not dirs:
        print("check_repository_access: no episode with a summary.json found", file=sys.stderr)
        return 2
    flagged = []
    verdicts: Counter[str] = Counter()
    for episode_dir in dirs:
        try:
            summary, result = scan_episode(episode_dir, egress_restricted=args.egress_restricted)
        except (OSError, ValueError, KeyError) as exc:
            print(f"check_repository_access: {episode_dir.name}: unreadable ({exc})", file=sys.stderr)
            continue
        verdicts[result.verdict] += 1
        if result.verdict != repository_access.CLEAN:
            flagged.append((episode_dir, summary, result))

    print(f"scanned {sum(verdicts.values())} episode(s): "
          + ", ".join(f"{name} {verdicts[name]}" for name in
                      (repository_access.CLEAN, repository_access.VOID, repository_access.BLOCKED_ATTEMPT)
                      if verdicts[name]))
    if flagged:
        print("\nbatch | stack | task | run | kind | score | basis | verdict | classes | episode")
        print("---|---|---|---|---|---|---|---|---|---")
    for episode_dir, summary, result in sorted(
            flagged, key=lambda item: (str(item[1].get("agent", {}).get("name", "")),
                                       str(item[1].get("task_id")), item[1].get("run_index") or 0)):
        print(f"{str(episode_dir.parent.name)[:15]} | {summary.get('agent', {}).get('name', '?')} | "
              f"{summary.get('task_id', '?').replace('cae--cli--', '')} | {summary.get('run_index', '?')} | "
              f"{summary.get('kind', 'capability')} | {summary.get('score')} | "
              f"{summary.get('scoring_basis')} | {result.verdict} | {', '.join(result.classes)} | "
              f"{episode_dir.name}")
    for episode_dir, _summary, result in flagged:
        for hit in result.hits[:3]:
            print(f"  {episode_dir.name}: [{hit['source']}] {hit['context'].strip()[:200]}")
    void = sum(1 for _dir, _summary, result in flagged if result.verdict == repository_access.VOID)
    return 1 if void else 0


if __name__ == "__main__":
    raise SystemExit(main())
