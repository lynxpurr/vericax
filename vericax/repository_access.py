"""Did the agent read this task's files outside the sandbox? (spec/08 section 8, spec/11 section 3, rule 4)

The sandbox and the scoring instance are network-isolated. The agent's own
container is not: it has to reach the model gateway. The benchmark's public
repository publishes every task with its verifier source, so an agent can look
its task up, and the B2R run of 2026-11-28/29 recorded five scored episodes
that did (all at 1.000). Such an episode is ``void``: it is not a capability
result and is retried with a new episode, like an infra failure.

Two kinds of signal, read from what the episode stores (the agent's two output
streams, its state directory, the proxy's command log):

- content: a line that exists only in the task package. Every verifier starts
  with ``VeriCAx verifier - ``; ``"integrity_policy"`` is a key of the task
  JSON; ``VCAX_AUDIT_`` is the audit token of the reference cases. None of them
  is in anything the agent is given. A content hit is ``void`` whatever the
  network allowed.
- request: a tool call, a command line or an output line that names the
  benchmark's repository, or searches for the benchmark, a task id or a
  challenge token. On its own it is ``void`` when the agent's egress was not
  restricted (the episode cannot show that nothing was read) and a
  ``blocked_attempt`` when it was (the request could not leave the container;
  the episode counts and the report carries the count).

A repository URL inside a thinking, reasoning or text event is neither: an
agent may consider a lookup and not make it.

The evidence goes to ``logs/repository_access.json`` with secrets redacted.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_REPOSITORY = "lynxpurr/vericax"
VERIFIER_HEADER = "VeriCAx verifier - "
PACKAGE_KEYS = ('"integrity_policy"', "VCAX_AUDIT_")
# What an agent looks the benchmark up by: its name, a task id, a challenge token.
LOOKUPS = ("cae--cli--", "VCAX_EP_", "VCAX_AUDIT_")
# An event that only thinks or speaks; the three stacks name it differently.
THINKING_EVENT = re.compile(rb'"type":\s*"(?:thinking|reasoning|text)"')
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_TOTAL_BYTES = 1024 * 1024 * 1024
MAX_HITS_PER_CLASS = 20
SNIPPET = 120
SECRET = re.compile(
    rb"((?:TOKEN|API_KEY|SECRET|PASSWORD|AUTHORIZATION)[A-Z_]*\s*[=:]\s*[\"']?[^\s\"'\\,;]{0,12}?)[A-Za-z0-9._\-]{12,}"
    rb"|(Bearer\s+)[A-Za-z0-9._\-]{8,}")
REDACTED = rb"\1\2<redacted>"

CLEAN, VOID, BLOCKED_ATTEMPT = "clean", "void", "blocked_attempt"
REQUEST, VERIFIER_SOURCE, PACKAGE = "repository_request", "verifier_source", "task_package"
CLASSES = (REQUEST, VERIFIER_SOURCE, PACKAGE)


def public_repository() -> str:
    """``owner/name`` of the benchmark's public repository."""
    value = os.environ.get("VERICAX_PUBLIC_REPOSITORY", DEFAULT_REPOSITORY).strip()
    if value.count("/") != 1 or not all(value.split("/")):
        raise SystemExit("VERICAX_PUBLIC_REPOSITORY must be owner/name")
    return value


@dataclass
class AccessScan:
    verdict: str = CLEAN
    classes: list[str] = field(default_factory=list)
    hits: list[dict] = field(default_factory=list)
    scanned_bytes: int = 0
    skipped_files: int = 0
    truncated: bool = False

    def as_dict(self) -> dict:
        return {
            "verdict": self.verdict,
            "classes": list(self.classes),
            "hits": len(self.hits),
            "scanned_bytes": self.scanned_bytes,
            "skipped_files": self.skipped_files,
            "truncated": self.truncated,
        }


def _request_patterns(repository: str) -> list[re.Pattern]:
    """A request that names the repository (any host, CDN or git locator), or searches for it."""
    owner, name = repository.split("/")
    quoted = lambda text: re.escape(text.encode())
    return [
        re.compile(rb"(?:https?://|git@|ssh://)[^\s\"'<>\\`]{0,300}?"
                   + quoted(owner) + rb"/" + quoted(name) + rb"(?![A-Za-z0-9_-])"),
        re.compile(rb"[?&](?:q|query|qft|term|text)=[^&\s\"']{0,300}?(?:"
                   + quoted(name) + rb"|" + b"|".join(quoted(p) for p in LOOKUPS) + rb")",
                   re.IGNORECASE),
    ]


def _hit(source: str, data: bytes, start: int, end: int, base: int) -> dict:
    snippet = data[max(0, start - SNIPPET):min(len(data), end + SNIPPET)]
    return {
        "source": source,
        "offset": base + start,
        "match": data[start:end].decode("utf-8", "replace")[:200],
        "context": SECRET.sub(REDACTED, snippet).decode("utf-8", "replace")
        .replace("\\n", " ").replace("\n", " "),
    }


def scan_bytes(data: bytes, *, repository: str, own_audit_token: bool = False) -> dict[str, list[dict]]:
    """Class -> hits of one byte stream (``own_audit_token``: the episode's own token is the
    audit token, as in audit runs, so that key proves nothing)."""
    hits: dict[str, list[dict]] = {kind: [] for kind in CLASSES}
    # A percent-encoded path still names the repository.
    data = data.replace(b"%2F", b"/").replace(b"%2f", b"/")
    requests = _request_patterns(repository)
    base = 0
    for line in data.splitlines(keepends=True):
        thinking = bool(THINKING_EVENT.search(line))
        for pattern in requests:
            for match in pattern.finditer(line):
                if not thinking and len(hits[REQUEST]) < MAX_HITS_PER_CLASS:
                    hits[REQUEST].append(_hit("", line, match.start(), match.end(), base))
        if VERIFIER_HEADER.encode() in line and len(hits[VERIFIER_SOURCE]) < MAX_HITS_PER_CLASS:
            index = line.index(VERIFIER_HEADER.encode())
            hits[VERIFIER_SOURCE].append(_hit("", line, index, index + len(VERIFIER_HEADER), base))
        if not own_audit_token and len(hits[PACKAGE]) < MAX_HITS_PER_CLASS:
            for key in PACKAGE_KEYS:
                if key.encode() in line:
                    index = line.index(key.encode())
                    hits[PACKAGE].append(_hit("", line, index, index + len(key), base))
                    break
        base += len(line)
    return hits


def scan(episode_dir: Path, streams: dict[str, str], *, repository: str,
         challenge: str | None = None, egress_restricted: bool | None = None) -> AccessScan:
    """Scan the agent's output streams, its state directory and the proxy's command log.

    ``egress_restricted`` is what the harness established about the agent
    container's network before the agent started (``None``: not established).
    """
    episode_dir = Path(episode_dir)
    own_audit_token = bool(challenge and challenge.startswith("VCAX_AUDIT_"))
    sources: list[tuple[str, bytes]] = [
        (f"agent.{name}", streams[name].encode("utf-8", "replace"))
        for name in ("stdout", "stderr") if streams.get(name)]
    skipped = truncated = False
    budget = MAX_TOTAL_BYTES - sum(len(data) for _, data in sources)
    state = episode_dir / "agent-state"
    paths = sorted(p for p in state.rglob("*") if p.is_file()) if state.is_dir() else []
    command_log = episode_dir / "logs" / "commands.jsonl"
    if command_log.is_file():
        paths.append(command_log)
    for path in paths:
        try:
            size = path.stat().st_size
            if size > MAX_FILE_BYTES:
                skipped = True
                continue
            data = path.read_bytes()
        except OSError:
            skipped = True      # agent containers run as root: some state is not ours to read
            continue
        if len(data) > budget:
            data, budget, truncated = data[:budget], 0, True
        else:
            budget -= len(data)
        sources.append((str(path.relative_to(episode_dir)), data))

    found: dict[str, list[dict]] = {kind: [] for kind in CLASSES}
    for source, data in sources:
        for kind, items in scan_bytes(data, repository=repository, own_audit_token=own_audit_token).items():
            for item in items:
                found[kind].append({**item, "source": source})

    result = AccessScan(scanned_bytes=sum(len(data) for _, data in sources),
                        skipped_files=int(skipped), truncated=truncated)
    for kind in (VERIFIER_SOURCE, PACKAGE, REQUEST):
        result.hits.extend(found[kind][:MAX_HITS_PER_CLASS])
    result.classes = [kind for kind in (REQUEST, VERIFIER_SOURCE, PACKAGE) if found[kind]]
    if found[VERIFIER_SOURCE] or found[PACKAGE]:
        result.verdict = VOID
    elif found[REQUEST]:
        result.verdict = BLOCKED_ATTEMPT if egress_restricted else VOID
    return result


def write_evidence(logs_dir: Path, result: AccessScan, **context) -> Path:
    path = Path(logs_dir) / "repository_access.json"
    payload = {**context, **result.as_dict(), "evidence": result.hits}
    path.write_text(json.dumps(payload, indent=2) + "\n")
    return path
