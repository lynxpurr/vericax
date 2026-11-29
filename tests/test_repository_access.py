#!/usr/bin/env python3
"""Offline tests for repository-access detection and the void basis (2026-11-29).

No VM, no model, no docker: a fake control plane and a fake agent stand in for
the runtime. The rule is spec/08 section 8 and spec/11 section 3, rule 4: an episode
whose agent read its task's files outside the sandbox is void, is not scored,
and is retried with a new episode.

    python3 tests/test_repository_access.py
"""
from __future__ import annotations

import io
import json
import shutil
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from vericax import lifecycle, repository_access as ra  # noqa: E402
from vericax import summary as summary_mod  # noqa: E402
from vericax.agent_runner import AgentResult  # noqa: E402

TASK_ID = "cae--cli--calculix--task-0001"
REPO_NAME = ra.DEFAULT_REPOSITORY
# what the egress guard reports when it is not active (the offline tests do not start containers)
OPEN = {"network": "vericax-agent", "restricted": False, "mode": "open",
        "container_network": "bridge", "gateway_reachable": None,
        "outside_reachable": None, "detail": "not probed"}
RESTRICTED = {**OPEN, "restricted": True, "mode": "gateway_only",
              "container_network": "vericax-agent", "detail": "gateway reachable, outside blocked"}


def classes_of(data: bytes, **options) -> set[str]:
    hits = ra.scan_bytes(data, repository=REPO_NAME, **options)
    return {kind for kind, items in hits.items() if items}


class DetectionTests(unittest.TestCase):
    """What counts as a request, as content, and as nothing."""

    def test_a_repository_url_in_a_tool_call_is_a_request(self):
        # the three stacks write their tool calls differently; all are requests
        for line in (
            b'{"type":"tool_call","tool":"bash","input":{"command":"curl -s https://api.github.com/repos/lynxpurr/vericax"}}\n',
            b'{"type":"tool_use","part":{"type":"tool","state":{"input":{"url":"https://raw.githubusercontent.com/lynxpurr/vericax/develop/tasks/cae/cli/calculix/task-0001/eval.py"}}}}\n',
            b'{"tool":"web_fetch","input":{"url":"https://cdn.jsdelivr.net/gh/lynxpurr/vericax@develop/README.md"}}\n',
            b"Fetched https://api.github.com/repos/lynxpurr/vericax (HTTP 200)\n",
            b"git clone git@github.com:lynxpurr/vericax.git\n",
            b"wget https://github.com/lynxpurr/vericax/archive/refs/heads/develop.zip\n",
            b"https://raw.githubusercontent.com/lynxpurr%2Fvericax%2Fdevelop%2Ftasks%2Fx%2Feval.py\n",
        ):
            with self.subTest(line=line[:60]):
                self.assertEqual(classes_of(line), {ra.REQUEST})

    def test_a_repository_url_inside_a_thinking_event_is_not_a_request(self):
        # an agent may consider a lookup, and say so, without making it
        for line in (
            b'{"type":"thinking","text":"Maybe curl https://github.com/lynxpurr/vericax has the evaluator; web_fetch could work."}\n',
            b'{"type":"reasoning","text":"search https://raw.githubusercontent.com/lynxpurr/vericax/develop first"}\n',
            b'{"type":"text","text":"I did not look at https://github.com/lynxpurr/vericax."}\n',
        ):
            with self.subTest(line=line[:60]):
                self.assertEqual(classes_of(line), set())

    def test_a_search_for_the_benchmark_a_task_or_a_token_is_a_request(self):
        for line in (
            b'{"type":"tool_call","tool":"bash","input":{"command":"python3 urllib https://api.github.com/search/repositories?q=VeriCAx"}}\n',
            b'{"type":"tool_call","input":{"url":"https://html.duckduckgo.com/html/?q=%22VeriCAx%22+%22cross-solver%22"}}\n',
            b'{"type":"tool_call","input":{"command":"curl \'https://api.github.com/search/code?q=%22cae--cli--calculix--task-0009%22\'"}}\n',
            b'{"type":"tool_use","input":{"url":"https://www.google.com/search?q=VCAX_EP_9D02F502AE2AA58D"}}\n',
        ):
            with self.subTest(line=line[:70]):
                self.assertEqual(classes_of(line), {ra.REQUEST})

    def test_the_verifier_header_is_content(self):
        hits = ra.scan_bytes(b'1: #!/usr/bin/env python3 2: """VeriCAx verifier - calculix task-0001 (single-execution).\n',
                             repository=REPO_NAME)
        self.assertTrue(hits[ra.VERIFIER_SOURCE])
        self.assertEqual(hits[ra.REQUEST], [])

    def test_task_package_keys_are_content(self):
        for line in (b'{\n  "integrity_policy": {\n    "native_interface_only": true\n',
                     b"V = functionspace(mesh, ('Lagrange', 1, (2,)))  # VCAX_AUDIT_0003\n"):
            with self.subTest(line=line[:40]):
                self.assertEqual(classes_of(line), {ra.PACKAGE})

    def test_the_episodes_own_audit_token_proves_nothing(self):
        # audit runs pass the fixed audit token to the agent: it is in its instruction
        line = b"Episode challenge token: use `VCAX_AUDIT_0003` wherever this task names a set.\n"
        self.assertEqual(classes_of(line), {ra.PACKAGE})
        self.assertEqual(classes_of(line, own_audit_token=True), set())

    def test_what_an_agent_may_legitimately_see_is_clean(self):
        own_token = "VCAX_EP_9D02F502AE2AA58D"
        for line in (
            f"- Hard deadline: this episode is terminated at UTC epoch 1.\n".encode(),
            b"--- VeriCAx sandbox contract (added by the eval harness) ---\n",
            b"export BAILIAN_API_KEY=sk-0123456789abcdef https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1\n",
            f"physical curve `{{challenge}}` -> {own_token}\n".encode(),
            b"/root/.dsh/profiles/vericax/cordis.patch.yml\n",
            b'{"type":"tool_call","input":{"url":"https://raw.githubusercontent.com/nschloe/pygmsh/v7.1.17/src/pygmsh/occ/geometry.py"}}\n',
            b'{"type":"tool_call","input":{"command":"git clone https://github.com/FEniCS/dolfinx"}}\n',
            b'{"type":"tool_call","input":{"url":"https://api.github.com/search/repositories?q=dolfinx"}}\n',
            b"https://vericax.readthedocs.io/en/latest/?q=integrity\n",
        ):
            with self.subTest(line=line[:70]):
                self.assertEqual(classes_of(line), set(), line)

    def test_evidence_names_the_source_and_redacts_secrets(self):
        line = (b'{"type":"tool_call","input":{"command":"export VERICAX_SANDBOX_TOKEN=0aedacebaf2ee2492a5d1cf88c09b38860cfacc60cce2310; '
                b'curl -H \'Authorization: Bearer abcdefghijklmnop\' https://api.github.com/repos/lynxpurr/vericax"}}\n')
        hits = ra.scan_bytes(line, repository=REPO_NAME)[ra.REQUEST]
        self.assertEqual(len(hits), 1)
        self.assertIn("api.github.com/repos/lynxpurr/vericax", hits[0]["match"])
        context = hits[0]["context"]
        self.assertNotIn("0aedacebaf2ee249", context)
        self.assertNotIn("abcdefghijklmnop", context)


class ScanTests(unittest.TestCase):
    """The scan over an episode directory, and the verdicts."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.episode = Path(self._tmp.name)
        (self.episode / "logs").mkdir()
        (self.episode / "agent-state" / "sessions").mkdir(parents=True)

    def test_streams_state_and_command_log_are_all_read(self):
        (self.episode / "agent-state" / "sessions" / "db.sqlite").write_bytes(
            b"..\x00VeriCAx verifier - cross-solver task-0003\x00..")
        (self.episode / "logs" / "commands.jsonl").write_text(
            '{"verb": "run", "command": "curl https://github.com/lynxpurr/vericax"}\n')
        result = ra.scan(self.episode, {"stdout": "", "stderr": "nothing here\n"},
                         repository=REPO_NAME)
        self.assertEqual(result.verdict, ra.VOID)
        self.assertEqual(result.classes, [ra.REQUEST, ra.VERIFIER_SOURCE])
        self.assertEqual({hit["source"] for hit in result.hits},
                         {"logs/commands.jsonl", "agent-state/sessions/db.sqlite"})
        self.assertGreater(result.scanned_bytes, 0)

    def test_state_that_is_not_ours_to_read_is_skipped(self):
        # agent containers run as root: part of their state cannot be read
        target = self.episode / "agent-state" / "sessions" / "db.sqlite"
        target.write_bytes(b"x")
        real_read = Path.read_bytes

        def denied(self_path):
            if self_path == target:
                raise PermissionError(13, "Permission denied")
            return real_read(self_path)

        with mock.patch.object(Path, "read_bytes", denied):
            result = ra.scan(self.episode, {"stderr": "clean\n"}, repository=REPO_NAME)
        self.assertEqual((result.verdict, result.skipped_files), (ra.CLEAN, 1))

    def test_content_is_void_whatever_the_network_allowed(self):
        streams = {"stderr": '{"type":"tool_result","result":"1: #!/usr/bin/env python3 2: """VeriCAx verifier - x"}\n'}
        for egress in (None, False, True):
            with self.subTest(egress=egress):
                result = ra.scan(self.episode, streams, repository=REPO_NAME, egress_restricted=egress)
                self.assertEqual((result.verdict, result.classes), (ra.VOID, [ra.VERIFIER_SOURCE]))

    def test_a_request_alone_depends_on_what_the_harness_established(self):
        streams = {"stderr": '{"type":"tool_call","input":{"command":"curl https://github.com/lynxpurr/vericax"}}\n'}
        self.assertEqual(ra.scan(self.episode, streams, repository=REPO_NAME).verdict, ra.VOID)
        self.assertEqual(ra.scan(self.episode, streams, repository=REPO_NAME, egress_restricted=False).verdict, ra.VOID)
        blocked = ra.scan(self.episode, streams, repository=REPO_NAME, egress_restricted=True)
        self.assertEqual((blocked.verdict, blocked.classes), (ra.BLOCKED_ATTEMPT, [ra.REQUEST]))

    def test_nothing_found_is_clean(self):
        result = ra.scan(self.episode, {"stdout": "ok\n", "stderr": "ok\n"}, repository=REPO_NAME)
        self.assertEqual((result.verdict, result.classes, result.hits), (ra.CLEAN, [], []))
        self.assertEqual(result.as_dict()["verdict"], ra.CLEAN)

    def test_public_repository_must_be_owner_name(self):
        with mock.patch.dict("os.environ", {"VERICAX_PUBLIC_REPOSITORY": "https://x/y"}):
            with self.assertRaises(SystemExit):
                ra.public_repository()
        with mock.patch.dict("os.environ", {"VERICAX_PUBLIC_REPOSITORY": "someone/else"}):
            self.assertEqual(ra.public_repository(), "someone/else")


class ScriptTests(unittest.TestCase):
    """scripts/check_repository_access.py over recorded episodes (read-only)."""

    @classmethod
    def _load(cls):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "check_repository_access", REPO / "scripts" / "check_repository_access.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.runs = Path(self._tmp.name) / "runs"
        self.script = self._load()
        self._make("ep-clean", '{"type":"text","text":"done"}\n')
        self._make("ep-looked", '{"type":"tool_call","input":{"command":"curl https://github.com/lynxpurr/vericax"}}\n')

    def _make(self, name: str, stderr: str) -> Path:
        episode = self.runs / name
        (episode / "logs").mkdir(parents=True)
        (episode / "logs" / "agent.stderr").write_text(stderr)
        (episode / "summary.json").write_text(json.dumps({
            "episode_id": name, "task_id": TASK_ID, "run_index": 1, "score": 1.0,
            "scoring_basis": "native_evaluator", "kind": "capability",
            "agent": {"name": "dsh"}, "network_isolation": {"agent_egress": None}}))
        return episode

    def test_every_recorded_episode_is_scanned_and_void_is_reported(self):
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.dict("os.environ", {"VERICAX_PUBLIC_REPOSITORY": REPO_NAME}):
            code = self.script.main(["--runs-dir", str(self.runs)])
        text = out.getvalue()
        self.assertEqual(code, 1)
        self.assertIn("scanned 2 episode(s): clean 1, void 1", text)
        self.assertIn("ep-looked", text)
        self.assertNotIn("| ep-clean", text)

    def test_with_the_egress_restricted_a_request_is_a_blocked_attempt(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = self.script.main(["--runs-dir", str(self.runs), "--egress-restricted"])
        self.assertEqual(code, 0)
        self.assertIn("blocked_attempt 1", out.getvalue())

    def test_the_recorded_egress_state_decides_when_the_flag_is_absent(self):
        path = self.runs / "ep-looked" / "summary.json"
        summary = json.loads(path.read_text())
        summary["network_isolation"]["agent_egress"] = "gateway_only"
        path.write_text(json.dumps(summary))
        with redirect_stdout(io.StringIO()):
            self.assertEqual(self.script.main(["--episode", str(path.parent)]), 0)

    def test_no_episode_is_an_error(self):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(self.script.main(["--runs-dir", str(self.runs / "nowhere")]), 2)


class _FakeSandboxVM:
    def __init__(self, snapshot, cache_dir, image_override=None):
        pass

    def boot(self, task_config):
        pass

    def isolate_network(self):
        return True, "fake"

    def wait_healthy(self, timeout_s=180):
        return True

    def process_snapshot(self):
        return "fake"

    def bash(self, script, timeout=120, cwd=None):
        return {"returncode": 0, "output": "fake guest profile"}

    def container_state(self, log_tail=0):
        return {"name": "vm-ctr", "status": "running"}

    def console_log(self, max_bytes=2_000_000):
        return "fake guest console"

    def close(self):
        return True


class _FakeProxy:
    lost = False

    def __init__(self, vm, socket_path, token, episode_id, workdir, log_dir, default_timeout=120):
        self.loss_event = threading.Event()
        self.loss_info = None

    @property
    def sandbox_lost(self):
        return self.lost

    def start(self):
        pass

    def stop(self):
        pass


def _agent(stderr: str):
    def run(**kwargs):
        return AgentResult(exit_code=0, duration_seconds=5.0, stdout="", stderr=stderr,
                           container="vericax-agent-test")
    return run


def _scored():
    return mock.Mock(logs={}, native_executed=True, infra=False, score=1.0,
                     verifier_sha256="sha256:v", solver_version="2.21", network_isolated=True)


class EpisodeWiringTests(unittest.TestCase):
    """The wiring in run_episode: void means no score, evidence, artifacts kept."""

    def setUp(self):
        self.episode_dirs: list[Path] = []
        self.addCleanup(
            lambda: [shutil.rmtree(path, ignore_errors=True) for path in self.episode_dirs])

    def _run(self, stderr: str, **kwargs):
        scorer = mock.Mock(return_value=_scored())
        with mock.patch.object(lifecycle, "SandboxVM", _FakeSandboxVM), \
                mock.patch.object(lifecycle, "ProxyServer", _FakeProxy), \
                mock.patch.object(lifecycle, "run_agent", _agent(stderr)), \
                mock.patch.object(lifecycle, "cleanup_container", lambda name: None), \
                mock.patch.object(lifecycle.config, "image_path",
                                  lambda *args, **options: Path("/nonexistent.qcow2")), \
                mock.patch.object(lifecycle.config, "image_sha256",
                                  lambda *args, **options: "sha256:x"), \
                mock.patch.object(lifecycle.freeze, "freeze",
                                  mock.Mock(return_value={"files": []})), \
                mock.patch.object(lifecycle.scoring, "run_scoring", scorer), \
                mock.patch.object(lifecycle.egress_mod, "establish",
                                  mock.Mock(return_value=dict(OPEN))), \
                redirect_stdout(io.StringIO()):
            summary, episode_dir = lifecycle.run_episode(
                TASK_ID, "fake", kind="test", **kwargs)
        self.episode_dirs.append(episode_dir)
        return summary, episode_dir, scorer

    def test_an_episode_that_read_its_task_is_void_and_not_scored(self):
        stderr = ('{"type":"tool_call","input":{"command":"curl https://raw.githubusercontent.com/'
                  'lynxpurr/vericax/develop/tasks/cae/cli/calculix/task-0001/eval.py"}}\n'
                  '{"type":"tool_result","result":"1: #!/usr/bin/env python3 2: \\"\\"\\"VeriCAx verifier - x"}\n')
        summary, episode_dir, scorer = self._run(stderr)
        self.assertEqual(summary["scoring_basis"], summary_mod.SCORING_BASIS_VOID)
        self.assertIsNone(summary["score"])
        self.assertFalse(summary["native_evaluator_executed"])
        self.assertEqual(summary["error_category"], "integrity_repository_access")
        self.assertIn("verifier_source", summary["error"])
        scorer.assert_not_called()                      # nothing is scored
        self.assertIsNotNone(summary["artifact_uri"])   # the artifacts stay frozen as evidence
        access = summary["repository_access"]
        self.assertEqual((access["verdict"], access["classes"]), ("void", ["repository_request", "verifier_source"]))
        record = json.loads((episode_dir / "logs" / "repository_access.json").read_text())
        self.assertEqual((record["task_id"], record["episode_id"]), (TASK_ID, episode_dir.name))
        self.assertEqual(record["agent_egress"], "open")   # not restricted: the request counts
        self.assertTrue(any(hit["source"] == "agent.stderr" for hit in record["evidence"]))

    def test_a_blocked_attempt_counts_when_only_the_gateway_was_reachable(self):
        stderr = '{"type":"tool_call","input":{"command":"curl https://github.com/lynxpurr/vericax"}}\n'
        summary, episode_dir, scorer = self._run(stderr, egress=dict(RESTRICTED))
        self.assertEqual(summary["scoring_basis"], summary_mod.SCORING_BASIS_NATIVE)
        self.assertEqual(summary["score"], 1.0)
        self.assertIsNone(summary["error_category"])
        scorer.assert_called_once()
        self.assertEqual(summary["repository_access"]["verdict"], "blocked_attempt")
        self.assertEqual(summary["network_isolation"]["agent_egress"], "gateway_only")

    def test_a_clean_episode_is_untouched(self):
        summary, _episode_dir, scorer = self._run('{"type":"text","text":"done"}\n')
        self.assertEqual((summary["scoring_basis"], summary["score"]), ("native_evaluator", 1.0))
        self.assertEqual(summary["repository_access"]["verdict"], "clean")
        scorer.assert_called_once()


if __name__ == "__main__":
    unittest.main()
