"""The agent container's egress guard (spec/09 section 5).

The agent's own container has to reach the model gateway and nothing else. The
sandbox and the scoring instance are isolated; the container was not: on the
default docker bridge it could reach the public repository, and in the B2R run
five scored episodes read their task's verifier there.

The guard itself is host-level and is installed once by the owner
(``deploy/egress-guard``): a docker network of its own, ``vericax-agent``, and
an nftables allow-list that passes the gateway's addresses on 443 and drops
everything else from that network. This module does not install it. Before an
episode starts it establishes whether the guard is active, and a capability
run refuses to start when it is not: the probe is the proof, not the
configuration.

The probe runs one throwaway container on the agent network with the stack's
own image. It must reach the gateway on 443, and it must reach neither of two
targets outside the allow-list: one by bare address (no DNS needed) and one by
name (so that a broken allow-list that still lets TCP through is caught too).
The defaults suit a host in mainland China, where 1.1.1.1 and 8.8.8.8 do not
answer on 443; the three names are environment variables.
"""
from __future__ import annotations

import json
import os
import sys
import time

DEFAULT_NETWORK = "vericax-agent"
DEFAULT_HOSTS = ("token-plan.cn-beijing.maas.aliyuncs.com",)
GATEWAY_PORT = 443
DEFAULT_OUTSIDE_ADDRESS = "223.5.5.5"      # answers on 443 from mainland China; 1.1.1.1 does not
DEFAULT_OUTSIDE_NAME = "github.com"
PROBE_TIMEOUT = 90
INSTALL_HINT = "deploy/egress-guard/install.sh (sudo, once); or pass --allow-open-egress " \
               "for a capability run whose results then say that egress was open"

_PY_PROBE = r'''
import json, socket, sys
def reach(target, timeout):
    try:
        socket.create_connection((target, 443), timeout).close()
        return True
    except OSError:
        return False
gateway, address, name = sys.argv[1:4]
print("VERICAX_PROBE " + json.dumps({
    "gateway": reach(gateway, 10),
    "outside_address": reach(address, 8),
    "outside_name": reach(name, 8)}))
'''
_SH_PROBE = r'''
reach() { timeout "$2" bash -c "exec 3<>/dev/tcp/$1/443" 2>/dev/null; }
g=false; a=false; n=false
reach "$1" 10 && g=true
reach "$2" 8 && a=true
reach "$3" 8 && n=true
echo "VERICAX_PROBE {\"gateway\": $g, \"outside_address\": $a, \"outside_name\": $n}"
'''
# $1..$3 for the probes: gateway host, outside address, outside name
_WRAPPER = (
    'if command -v python3 >/dev/null 2>&1; then exec python3 -c "$1" "$2" "$3" "$4"; '
    'elif command -v bash >/dev/null 2>&1; then exec bash -c "$5" probe "$2" "$3" "$4"; '
    'else echo "VERICAX_PROBE {\\"tool\\": \\"none\\"}"; fi'
)


def agent_network() -> str:
    return os.environ.get("VERICAX_AGENT_NETWORK", DEFAULT_NETWORK).strip() or DEFAULT_NETWORK


def gateway_hosts() -> tuple[str, ...]:
    value = os.environ.get("VERICAX_EGRESS_HOSTS", "").strip()
    return tuple(host.strip() for host in value.split(",") if host.strip()) or DEFAULT_HOSTS


def outside_targets() -> tuple[str, str]:
    return (os.environ.get("VERICAX_EGRESS_PROBE_ADDRESS", DEFAULT_OUTSIDE_ADDRESS).strip()
            or DEFAULT_OUTSIDE_ADDRESS,
            os.environ.get("VERICAX_EGRESS_PROBE_NAME", DEFAULT_OUTSIDE_NAME).strip()
            or DEFAULT_OUTSIDE_NAME)


def parse_probe(stdout: str) -> dict:
    """The last ``VERICAX_PROBE {...}`` line of the probe's output."""
    for line in reversed(stdout.splitlines()):
        if line.startswith("VERICAX_PROBE "):
            return json.loads(line[len("VERICAX_PROBE "):])
    return {}


def probe(image: str, network: str | None = None, host: str | None = None) -> dict:
    """Run the throwaway probe container; never raises for an inactive guard.

    ``restricted`` is True only when the gateway was reached and both outside
    targets were not. Anything else, including a probe that could not run,
    is reported and counts as not restricted.
    """
    network = network or agent_network()
    host = host or gateway_hosts()[0]
    address, name = outside_targets()
    result = {"network": network, "gateway_host": host, "restricted": False,
              "gateway_reachable": None, "outside_reachable": None, "detail": None,
              "probed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    container = None
    try:
        import docker  # provided by the runtime venv

        client = docker.from_env(timeout=PROBE_TIMEOUT)
    except Exception as exc:  # noqa: BLE001 - no runtime here: nothing is restricted
        result["detail"] = f"{type(exc).__name__}: {str(exc)[:300]}"
        return result
    try:
        container = client.containers.run(
            image,
            command=["sh", "-c", _WRAPPER, "probe", _PY_PROBE, host, address, name, _SH_PROBE],
            network=network,
            working_dir="/",
            detach=True,
            labels={"vericax.role": "egress-probe"},
        )
        try:
            container.wait(timeout=PROBE_TIMEOUT)
        except Exception:  # noqa: BLE001 - reported below as an inactive guard
            pass
        output = container.logs(stdout=True, stderr=False).decode("utf-8", "replace")
        report = parse_probe(output)
        if report.get("tool") == "none":
            raise ValueError(f"{image} has neither python3 nor bash")
        if not report:
            raise ValueError("the probe printed no result: " + " ".join(output.split())[:200])
        result["gateway_reachable"] = bool(report["gateway"])
        result["outside_reachable"] = bool(report["outside_address"] or report["outside_name"])
        result["restricted"] = result["gateway_reachable"] and not result["outside_reachable"]
        result["detail"] = ("gateway reachable, outside blocked" if result["restricted"] else
                            "gateway " + ("reachable" if result["gateway_reachable"] else "unreachable")
                            + ", outside " + ("reachable" if result["outside_reachable"] else "blocked"))
    except Exception as exc:  # noqa: BLE001 - an inactive guard is a condition, not a crash
        result["restricted"] = False
        result["detail"] = f"{type(exc).__name__}: {str(exc)[:300]}"
    finally:
        if container is not None:
            try:
                container.remove(force=True)
            except Exception:  # noqa: BLE001
                pass
    return result


def establish(image: str, *, kind: str, allow_open_egress: bool = False,
              network: str | None = None) -> dict:
    """The network an episode's agent container will join, and what is known about it.

    A capability run needs the guard: without it nothing starts. Other kinds
    fall back to the default bridge and say so; ``allow_open_egress`` records
    the same fallback for a capability run, on the caller's responsibility.
    The result goes into the episode's records either way.
    """
    result = probe(image, network)
    if result["restricted"]:
        result["mode"] = "gateway_only"
        result["container_network"] = result["network"]
        return result
    result["mode"] = "open"
    result["container_network"] = "bridge"
    if kind == "capability" and not allow_open_egress:
        raise SystemExit(
            "the egress guard for the agent container is not active "
            f"({result['detail']}); a capability run does not start without it. "
            f"Install it with {INSTALL_HINT}.")
    print(f"run: WARNING - the agent container joins the default bridge: its egress is not "
          f"restricted ({result['detail']})", file=sys.stderr)
    return result


def status() -> dict:
    """The configured names, for people; no container is started."""
    address, name = outside_targets()
    return {"network": agent_network(), "gateway_hosts": list(gateway_hosts()),
            "outside_targets": [address, name], "install_hint": INSTALL_HINT}


if __name__ == "__main__":
    print(json.dumps(status(), indent=2))
