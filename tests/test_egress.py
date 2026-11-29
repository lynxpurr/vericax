#!/usr/bin/env python3
"""Offline tests for the agent container's egress guard (2026-11-29).

No VM, no model, no docker: a fake docker client stands in for the runtime.
The guard itself (a docker network and an nftables allow-list) is installed
once by the owner; what is tested here is what the harness does around it:
the probe, the refusal of a capability run without the guard, the network the
agent container joins, the rule in the instruction footer, and the records.

    python3 tests/test_egress.py
"""
from __future__ import annotations

import io
import json
import shutil
import sys
import tempfile
import time
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from vericax import agent_runner, batch, cli, egress, lifecycle  # noqa: E402
from tests import test_repository_access as wiring  # noqa: E402

TASK_ID = wiring.TASK_ID
RESTRICTED, OPEN = wiring.RESTRICTED, wiring.OPEN
LINE = 'VERICAX_PROBE {"gateway": %s, "outside_address": %s, "outside_name": %s}\n'


class _ProbeContainer:
    def __init__(self, output: bytes):
        self.status, self._output = "running", output

    def wait(self, timeout=None):
        self.status = "exited"
        return {"StatusCode": 0}

    def logs(self, **kwargs):
        return self._output

    def remove(self, force=False):
        self.status = "removed"


def _fake_docker(container, calls, error=None):
    def run(*args, **kwargs):
        if error is not None:
            raise error
        calls.append((args[0], kwargs))
        return container
    client = types.SimpleNamespace(containers=types.SimpleNamespace(run=run))
    return types.SimpleNamespace(from_env=lambda timeout=None: client)


class ProbeTests(unittest.TestCase):
    def test_the_probe_joins_the_agent_network_with_the_stack_image(self):
        container = _ProbeContainer((LINE % ("true", "false", "false")).encode())
        calls: list = []
        with mock.patch.dict(sys.modules, {"docker": _fake_docker(container, calls)}), \
                mock.patch.dict("os.environ", {"VERICAX_AGENT_NETWORK": "vericax-agent"}):
            result = egress.probe("vericax-agent:phase2")
        self.assertEqual(len(calls), 1)
        image, kwargs = calls[0]
        self.assertEqual(image, "vericax-agent:phase2")
        self.assertEqual(kwargs["network"], "vericax-agent")
        self.assertEqual(kwargs["command"][:2], ["sh", "-c"])
        self.assertEqual(container.status, "removed")      # the throwaway container is gone
        self.assertTrue(result["restricted"])
        self.assertEqual((result["gateway_reachable"], result["outside_reachable"]), (True, False))
        self.assertEqual(result["detail"], "gateway reachable, outside blocked")

    def test_restricted_only_when_the_gateway_answers_and_nothing_else_does(self):
        cases = {
            ("true", "false", "false"): (True, "gateway reachable, outside blocked"),
            ("true", "true", "false"): (False, "gateway reachable, outside reachable"),
            ("true", "false", "true"): (False, "gateway reachable, outside reachable"),
            ("false", "false", "false"): (False, "gateway unreachable, outside blocked"),
        }
        for (gateway, address, name), (restricted, detail) in cases.items():
            with self.subTest(probe=(gateway, address, name)):
                container = _ProbeContainer((LINE % (gateway, address, name)).encode())
                with mock.patch.dict(sys.modules, {"docker": _fake_docker(container, [])}):
                    result = egress.probe("img")
                self.assertEqual((result["restricted"], result["detail"]), (restricted, detail))

    def test_a_probe_that_cannot_run_is_not_restricted(self):
        with mock.patch.dict(sys.modules, {"docker": _fake_docker(None, [], error=RuntimeError("no such image"))}):
            result = egress.probe("missing:image")
        self.assertFalse(result["restricted"])
        self.assertIn("RuntimeError", result["detail"])

    def test_no_docker_module_is_not_restricted(self):
        with mock.patch.dict(sys.modules, {"docker": None}):
            result = egress.probe("img")
        self.assertFalse(result["restricted"])
        self.assertIn("ModuleNotFoundError", result["detail"])

    def test_a_container_without_python_or_bash_says_so(self):
        container = _ProbeContainer(b'VERICAX_PROBE {"tool": "none"}\n')
        with mock.patch.dict(sys.modules, {"docker": _fake_docker(container, [])}):
            result = egress.probe("img")
        self.assertFalse(result["restricted"])
        self.assertIn("neither python3 nor bash", result["detail"])

    def test_the_last_probe_line_is_the_result(self):
        text = "noise\n" + (LINE % ("true", "true", "true")) + (LINE % ("true", "false", "false"))
        self.assertEqual(egress.parse_probe(text)["outside_address"], False)
        self.assertEqual(egress.parse_probe("nothing"), {})

    def test_the_names_are_configuration(self):
        with mock.patch.dict("os.environ", {"VERICAX_AGENT_NETWORK": "other-net",
                                            "VERICAX_EGRESS_HOSTS": "a.example, b.example",
                                            "VERICAX_EGRESS_PROBE_ADDRESS": "203.0.113.1",
                                            "VERICAX_EGRESS_PROBE_NAME": "example.org"}):
            status = egress.status()
        self.assertEqual(status["network"], "other-net")
        self.assertEqual(status["gateway_hosts"], ["a.example", "b.example"])
        self.assertEqual(status["outside_targets"], ["203.0.113.1", "example.org"])
        self.assertIn("deploy/egress-guard/install.sh", status["install_hint"])


class EstablishTests(unittest.TestCase):
    def test_an_active_guard_puts_the_agent_on_its_network(self):
        probed = {**RESTRICTED, "probed_at": "2026-11-29T00:00:00Z"}
        with mock.patch.object(egress, "probe", return_value=dict(probed)):
            result = egress.establish("img", kind="capability")
        self.assertEqual((result["mode"], result["container_network"]), ("gateway_only", "vericax-agent"))

    def test_a_capability_run_does_not_start_without_the_guard(self):
        for kind in ("capability",):
            with mock.patch.object(egress, "probe", return_value=dict(OPEN)):
                with self.assertRaises(SystemExit) as caught:
                    egress.establish("img", kind=kind)
        self.assertIn("egress guard for the agent container is not active", str(caught.exception))
        self.assertIn("--allow-open-egress", str(caught.exception))

    def test_the_override_and_other_kinds_fall_back_to_the_bridge_and_say_so(self):
        for kind, allow in (("capability", True), ("test", False), ("debug", False)):
            with self.subTest(kind=kind, allow=allow):
                err = io.StringIO()
                with mock.patch.object(egress, "probe", return_value=dict(OPEN)), redirect_stderr(err):
                    result = egress.establish("img", kind=kind, allow_open_egress=allow)
                self.assertEqual((result["mode"], result["container_network"]), ("open", "bridge"))
                self.assertIn("WARNING - the agent container joins the default bridge", err.getvalue())


class FooterTests(unittest.TestCase):
    TASK = {"instruction": "Solve the plate."}
    PATHS = ["/home/user/Desktop/summary.txt"]

    def test_the_closed_book_rule_is_always_stated(self):
        text = lifecycle.instruction_text(self.TASK, self.PATHS, 0)
        self.assertIn("Do not look for this task, its files, its solution or", text)
        self.assertIn("an episode that", text)
        self.assertNotIn("reaches the model gateway only", text)   # not claimed when not established

    def test_the_gateway_line_is_stated_only_when_the_guard_is_active(self):
        text = lifecycle.instruction_text(self.TASK, self.PATHS, 0, egress_restricted=True)
        self.assertIn("- Your container reaches the model gateway only.", text)
        self.assertIn("Do not look for this task", text)


class EpisodeWiringTests(unittest.TestCase):
    def setUp(self):
        self.episode_dirs: list[Path] = []
        self.addCleanup(
            lambda: [shutil.rmtree(path, ignore_errors=True) for path in self.episode_dirs])

    def _run(self, egress_result, **kwargs):
        seen: dict = {}

        def agent(**options):
            seen.update(options)
            return wiring._agent('{"type":"text","text":"done"}\n')(**options)

        scorer = mock.Mock(return_value=wiring._scored())
        with mock.patch.object(lifecycle, "SandboxVM", wiring._FakeSandboxVM), \
                mock.patch.object(lifecycle, "ProxyServer", wiring._FakeProxy), \
                mock.patch.object(lifecycle, "run_agent", agent), \
                mock.patch.object(lifecycle, "cleanup_container", lambda name: None), \
                mock.patch.object(lifecycle.config, "image_path",
                                  lambda *args, **options: Path("/nonexistent.qcow2")), \
                mock.patch.object(lifecycle.config, "image_sha256",
                                  lambda *args, **options: "sha256:x"), \
                mock.patch.object(lifecycle.freeze, "freeze", mock.Mock(return_value={"files": []})), \
                mock.patch.object(lifecycle.scoring, "run_scoring", scorer), \
                redirect_stdout(io.StringIO()):
            summary, episode_dir = lifecycle.run_episode(
                TASK_ID, "fake", egress=egress_result, **kwargs)
        self.episode_dirs.append(episode_dir)
        return summary, episode_dir, seen

    def test_the_agent_container_joins_the_agent_network_and_the_records_say_so(self):
        with mock.patch.object(lifecycle.egress_mod, "establish") as establish:
            summary, episode_dir, seen = self._run(dict(RESTRICTED))
        establish.assert_not_called()                      # the caller probed
        self.assertEqual(seen["network"], "vericax-agent")
        self.assertEqual(summary["network_isolation"]["agent_egress"], "gateway_only")
        self.assertIn("- Your container reaches the model gateway only.",
                      (episode_dir / "instruction.md").read_text())
        recorded = json.loads((episode_dir / "logs" / "network_isolation.json").read_text())
        self.assertTrue(recorded["agent_egress"]["restricted"])

    def test_without_a_guard_the_container_joins_the_default_bridge_and_the_record_says_so(self):
        summary, _episode_dir, seen = self._run(dict(OPEN))
        self.assertEqual(seen["network"], "bridge")
        self.assertEqual(summary["network_isolation"]["agent_egress"], "open")

    def test_a_capability_episode_refuses_to_start_before_anything_is_created(self):
        agent = mock.Mock()
        with mock.patch.object(lifecycle, "run_agent", agent), \
                mock.patch.object(lifecycle.egress_mod, "establish",
                                  mock.Mock(side_effect=SystemExit("guard not active"))):
            with self.assertRaises(SystemExit):
                lifecycle.run_episode(TASK_ID, "fake", kind="capability")
        agent.assert_not_called()
        self.assertEqual(self.episode_dirs, [])

    def test_an_episode_that_probes_itself_passes_the_result_down(self):
        with mock.patch.object(lifecycle.egress_mod, "establish", return_value=dict(RESTRICTED)) as establish:
            summary, _episode_dir, seen = self._run(None, kind="test")
        establish.assert_called_once_with("vericax-agent:fakeslim", kind="test", allow_open_egress=False)
        self.assertEqual(seen["network"], "vericax-agent")


class BatchGuardTests(unittest.TestCase):
    """The batch probes once, before any job, and records it."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.episodes: list[dict] = []
        no_vms = {"ok": True, "containers": [], "error": None}
        patches = [
            mock.patch.object(batch.lifecycle, "run_episode", self._run_episode),
            mock.patch.object(batch, "preflight", return_value={
                "adapter": "fake", "images": {}, "container_image": "vericax-agent:phase2"}),
            mock.patch.object(batch, "_snapshot_for", return_value="CalculiX-2.21"),
            mock.patch.object(batch.host, "vericax_vm_containers", return_value=no_vms),
            mock.patch.object(batch.config, "REPO", self.root),
        ]
        self._patches = patches
        for item in patches:
            item.start()

    def tearDown(self):
        for item in reversed(self._patches):
            item.stop()
        self._tmp.cleanup()

    def _run_episode(self, *, task_id, run_index, **kwargs):
        self.episodes.append(kwargs)
        return ({"episode_id": f"ep-{run_index}", "score": 1.0, "scoring_basis": "native_evaluator",
                 "error_category": None, "error": None, "result_dir": "/tmp/ep"},
                self.root / f"ep-{run_index}")

    def _batch(self, **kwargs):
        kwargs.setdefault("retry_cooldown", 0)
        kwargs.setdefault("min_free_mb", 0)
        with redirect_stdout(io.StringIO()):
            return batch.run_batch([TASK_ID], "fake", runs=2, parallel=1, **kwargs)

    def test_the_batch_probes_once_and_records_the_guard(self):
        with mock.patch.object(batch.egress_mod, "establish", return_value=dict(RESTRICTED)) as establish:
            payload = self._batch()
        establish.assert_called_once_with("vericax-agent:phase2", kind="capability",
                                          allow_open_egress=False)
        self.assertTrue(payload["egress_guard"]["restricted"])
        self.assertTrue(all(episode["egress"]["restricted"] for episode in self.episodes))

    def test_a_capability_batch_does_not_start_without_the_guard(self):
        with mock.patch.object(batch.egress_mod, "establish",
                               mock.Mock(side_effect=SystemExit("guard not active"))):
            with self.assertRaises(SystemExit):
                self._batch()
        self.assertEqual(self.episodes, [])

    def test_the_override_reaches_the_probe(self):
        with mock.patch.object(batch.egress_mod, "establish", return_value=dict(OPEN)) as establish:
            self._batch(allow_open_egress=True)
        self.assertTrue(establish.call_args.kwargs["allow_open_egress"])


class AgentNetworkTests(unittest.TestCase):
    def test_the_agent_container_joins_the_network_it_is_given(self):
        for network, expected in (("vericax-agent", "vericax-agent"), (None, "bridge")):
            with self.subTest(network=network):
                container = _AgentContainer()
                calls: list = []
                options = {"network": network} if network else {}
                with mock.patch.dict(sys.modules, {"docker": _fake_docker(container, calls)}):
                    agent_runner.run_agent(image="img", command=["true"], env={}, mounts={},
                                           container_name="vericax-agent-test",
                                           deadline_epoch=time.time() + 60,
                                           grace_seconds=1, **options)
                self.assertEqual(calls[0][1]["network"], expected)


class _AgentContainer(_ProbeContainer):
    """An agent container that has already exited."""

    def __init__(self):
        super().__init__(b"")
        self.name, self.status = "vericax-agent-test", "exited"

    def reload(self):
        pass

    def kill(self):
        self.status = "exited"


class CommandLineTests(unittest.TestCase):
    def test_egress_without_a_probe_starts_nothing(self):
        out = io.StringIO()
        with mock.patch.object(egress, "probe") as probe, redirect_stdout(out):
            code = cli.main(["egress"])
        probe.assert_not_called()
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out.getvalue())["network"], "vericax-agent")

    def test_egress_with_a_probe_reports_the_guard(self):
        for restricted, expected in ((True, 0), (False, 4)):
            with self.subTest(restricted=restricted):
                out = io.StringIO()
                with mock.patch.object(egress, "probe", return_value={**(RESTRICTED if restricted else OPEN)}), \
                        redirect_stdout(out):
                    code = cli.main(["egress", "--probe", "vericax-agent:phase2"])
                self.assertEqual(code, expected)
                self.assertEqual(json.loads(out.getvalue())["probe"]["restricted"], restricted)


if __name__ == "__main__":
    unittest.main()
