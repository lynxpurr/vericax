#!/usr/bin/env bash
# Egress guard for VeriCAx agent containers: install once, with sudo (spec/09 section 5).
#
#   sudo deploy/egress-guard/install.sh             # install or repair, start, show the status
#   sudo deploy/egress-guard/install.sh --status    # show the status
#   sudo deploy/egress-guard/install.sh --remove    # stop and unload the guard
#
# What it does on this host, and nothing else:
#   1. a docker network of its own for agent containers (default vericax-agent,
#      10.254.253.0/24, bridge interface br-vcx-agent);
#   2. an nftables table that lets that network reach the model gateway on 443
#      and nothing else, loaded at boot and after every docker restart;
#   3. a timer that refreshes the gateway's addresses from DNS every five minutes.
# Containers on any other docker network are not matched.
#
# Names can be overridden in the environment: VERICAX_AGENT_NETWORK,
# VERICAX_AGENT_SUBNET, VERICAX_AGENT_BRIDGE (at most 15 characters; the
# harness reads the same VERICAX_AGENT_NETWORK). DESTDIR puts every installed
# path under a prefix; only test-offline.sh uses it.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PREFIX="${DESTDIR:-}"
NETWORK="${VERICAX_AGENT_NETWORK:-vericax-agent}"
SUBNET="${VERICAX_AGENT_SUBNET:-10.254.253.0/24}"
BRIDGE="${VERICAX_AGENT_BRIDGE:-br-vcx-agent}"
SBIN="$PREFIX/usr/local/sbin"
ETC="$PREFIX/etc/vericax"
UNITS="$PREFIX/etc/systemd/system"
DOC="$PREFIX/usr/local/share/doc/vericax-egress-guard"

if [ -z "$PREFIX" ]; then
  [ "$(id -u)" = 0 ] || { echo "run as root: sudo $0" >&2; exit 1; }
fi

case "${1:-}" in
  --status)
    for tool in docker nft systemctl; do command -v "$tool" >/dev/null || { echo "missing: $tool" >&2; exit 1; }; done
    "$SBIN/vericax-egress-guard" status
    exit 0
    ;;
  --remove)
    systemctl disable --now vericax-egress-refresh.timer vericax-egress-guard.service 2>/dev/null || true
    "$SBIN/vericax-egress-guard" flush 2>/dev/null || true
    rm -f "$UNITS/vericax-egress-guard.service" \
          "$UNITS/vericax-egress-refresh.service" "$UNITS/vericax-egress-refresh.timer"
    systemctl daemon-reload
    echo "guard stopped and removed. The network $NETWORK and /etc/vericax are kept;"
    echo "remove them by hand when nothing uses them: docker network rm $NETWORK; rm -rf /etc/vericax"
    exit 0
    ;;
  "")
    ;;
  *)
    echo "usage: sudo $0 [--status|--remove]" >&2
    exit 2
    ;;
esac

for tool in docker nft getent systemctl install python3 ip; do
  command -v "$tool" >/dev/null || { echo "missing: $tool" >&2; exit 1; }
done
[ "${#BRIDGE}" -le 15 ] || { echo "VERICAX_AGENT_BRIDGE is longer than 15 characters: $BRIDGE" >&2; exit 1; }

# ---- 1. the network
if docker network inspect "$NETWORK" >/dev/null 2>&1; then
  existing="$(docker network inspect "$NETWORK" --format '{{index .Options "com.docker.network.bridge.name"}}')"
  if [ "$existing" != "$BRIDGE" ]; then
    echo "network $NETWORK exists but was not created by this script (bridge interface '$existing');" >&2
    echo "remove it, or set VERICAX_AGENT_BRIDGE=$existing" >&2
    exit 1
  fi
  echo "network $NETWORK exists"
else
  # The subnet must not overlap a host route or another docker network.
  python3 - "$SUBNET" <<'PY' || exit 1
import ipaddress
import subprocess
import sys

network = ipaddress.ip_network(sys.argv[1], strict=False)
taken = [line.split()[0] for line in subprocess.run(
    ["ip", "-4", "route"], capture_output=True, text=True).stdout.splitlines()
    if line.split() and line.split()[0] != "default"]
ids = subprocess.run(["docker", "network", "ls", "-q"], capture_output=True, text=True).stdout.split()
if ids:
    subnets = subprocess.run(
        ["docker", "network", "inspect", "--format",
         "{{range .IPAM.Config}}{{.Subnet}} {{end}}", *ids],
        capture_output=True, text=True).stdout
    taken += subnets.split()
clashes = [other for other in taken if network.overlaps(ipaddress.ip_network(other, strict=False))]
if clashes:
    print(f"subnet {network} overlaps {', '.join(sorted(set(clashes)))}; "
          "choose another with VERICAX_AGENT_SUBNET", file=sys.stderr)
    sys.exit(1)
PY
  docker network create --driver bridge --subnet "$SUBNET" \
    --opt "com.docker.network.bridge.name=$BRIDGE" --label vericax.role=egress-guard "$NETWORK" >/dev/null
  echo "network $NETWORK created ($SUBNET, bridge interface $BRIDGE)"
fi

# ---- 2. the files
install -d -m 0755 "$ETC" "$DOC" "$SBIN" "$UNITS"
sed "s/@BRIDGE@/$BRIDGE/g" "$HERE/vericax-egress.nft" > "$ETC/egress.nft"
if [ -f "$ETC/egress-hosts" ]; then
  echo "keeping $ETC/egress-hosts"
else
  install -m 0644 "$HERE/egress-hosts" "$ETC/egress-hosts"
fi
install -m 0755 "$HERE/vericax-egress-guard" "$HERE/vericax-egress-refresh" "$SBIN/"
install -m 0644 "$HERE/vericax-egress-guard.service" "$HERE/vericax-egress-refresh.service" \
  "$HERE/vericax-egress-refresh.timer" "$UNITS/"
install -m 0644 "$HERE/README.md" "$DOC/"

# ---- 3. the units: the table now and at boot, the addresses every five minutes
systemctl daemon-reload
systemctl enable --now vericax-egress-guard.service
systemctl enable --now vericax-egress-refresh.timer

# ---- 4. what is now in place
"$SBIN/vericax-egress-guard" status
cat <<MSG

The guard is installed. To prove it from inside the agent network, start the probe once
(it runs a throwaway container with an agent image):

    bin/vericax egress --probe vericax-agent:phase2

It prints restricted: true when the gateway answers and nothing else does.
MSG
