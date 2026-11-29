#!/usr/bin/env bash
# Runs install.sh, vericax-egress-guard and vericax-egress-refresh end to end against stub
# nft / docker / systemctl / id / ip binaries and a temporary DESTDIR, without root.
#
# It checks the order of the calls and the exact arguments of every nft command. That is
# the class of bug `bash -n` cannot see: the first version of vericax-egress-guard read
# `TABLE=inet vericax_egress`, which bash takes as a command, and failed on the host.
#
#   deploy/egress-guard/test-offline.sh
#
# What it cannot check: whether nft accepts the rules file (nft needs root even for
# --check). The first real load is the owner's install.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
T="$(mktemp -d)"
# TEST_KEEP=1 leaves the directory (its path on stderr) to read a case's output
trap 'if [ "${TEST_KEEP:-0}" = 1 ]; then echo "kept $T" >&2; else rm -rf "$T"; fi' EXIT
PREFIX="$T/p"
export STUB_LOG="$T/log/calls" STUB_STATE="$T/state"
mkdir -p "$T/bin" "$T/log" "$T/state" "$PREFIX"
: > "$STUB_LOG"

cat > "$T/bin/nft" <<'EOF'
#!/usr/bin/env bash
# stub nft: records argv; the table "exists" once a file says so; -f FILE keeps the file
set -u
echo "nft $*" >> "$STUB_LOG"
case "${1:-} ${2:-}" in
  "list table") [ -f "$STUB_STATE/table-$4" ] || exit 1; echo "table $3 $4 { }" ;;
  "delete table") rm -f "$STUB_STATE/table-$4" ;;
  "add element") printf '%s\n' "$*" > "$STUB_STATE/last-add-element" ;;
esac
if [ "${1:-}" = "-f" ]; then
  grep -v '^#' "$2" | sed '/^[[:space:]]*$/d' > "$STUB_STATE/last-load"
  touch "$STUB_STATE/table-vericax_egress"      # the staged file always defines this table
fi
exit 0
EOF

cat > "$T/bin/docker" <<'EOF'
#!/usr/bin/env bash
# stub docker: the network "exists" once install.sh's create was logged or the test says so
set -u
echo "docker $*" >> "$STUB_LOG"
exists=0
[ -f "$STUB_STATE/network" ] && exists=1
[ "${STUB_NETWORK_EXISTS:-0}" = 1 ] && exists=1
case "${1:-} ${2:-}" in
  "network inspect")
    [ "$exists" = 1 ] || exit 1
    case "$*" in
      *"{{.Name}}"*)            # the guard's status line (it names the bridge too): every placeholder filled
        fmt="${*: -1}"         # the guard passes: network inspect NAME --format TEMPLATE
        echo "${fmt//\{\{.Name\}\}/vericax-agent}" \
          | sed -e 's/{{range .IPAM.Config}}{{.Subnet}} {{end}}/172.17.0.0\/16 /' -e 's/{{index .Options "com.docker.network.bridge.name"}}/br-vcx-agent/' -e 's/{{len .Containers}}/0/' ;;
      *bridge.name*) echo "${STUB_BRIDGE:-br-vcx-agent}" ;;
      *IPAM.Config*) echo "172.17.0.0/16 " ;;
    esac ;;
  "network ls") echo netid ;;
  "network create") touch "$STUB_STATE/network" ;;
esac
exit 0
EOF

cat > "$T/bin/systemctl" <<'EOF'
#!/usr/bin/env bash
set -u
echo "systemctl $*" >> "$STUB_LOG"
case "${1:-}" in
  is-enabled) echo enabled ;;
  is-active) echo active ;;
esac
exit 0
EOF

cat > "$T/bin/id" <<'EOF'
#!/usr/bin/env bash
[ "${1:-}" = -u ] && { echo 0; exit 0; }
exec /usr/bin/id "$@"
EOF

cat > "$T/bin/getent" <<'EOF'
#!/usr/bin/env bash
# stub getent: two.example has two addresses, like the real gateway; everything else is real
if [ "${1:-}" = ahostsv4 ] && [ "${2:-}" = two.example ]; then
  printf '192.0.2.1 STREAM two.example 192.0.2.1\n192.0.2.1 DGRAM\n192.0.2.1 RAW\n'
  printf '192.0.2.2 STREAM two.example 192.0.2.2\n192.0.2.2 DGRAM\n192.0.2.2 RAW\n'
  exit 0
fi
exec /usr/bin/getent "$@"
EOF

cat > "$T/bin/ip" <<'EOF'
#!/usr/bin/env bash
[ "${1:-} ${2:-}" = "-4 route" ] && { printf 'default via 192.168.1.1 dev eno1\n192.168.1.0/24 dev eno1\n172.17.0.0/16 dev docker0\n'; }
exit 0
EOF
chmod +x "$T/bin"/*

STUB_PATH="$T/bin:$PATH"
failures=0
cursor=0
pass() { echo "ok   $*"; }
fail() { echo "BAD  $*" >&2; failures=$((failures + 1)); }

# the next logged line at or after the cursor that contains the text; the cursor moves to it
expect() {
  local text="$1" line
  line=$(tail -n +"$((cursor + 1))" "$STUB_LOG" | grep -n -F -- "$text" | head -1 | cut -d: -f1 || true)
  if [ -n "$line" ]; then cursor=$((cursor + line)); pass "call: $text"; else fail "call not found after line $cursor: $text"; fi
}
# no logged line from the mark on contains the text
expect_not() {
  local mark="$1" text="$2"
  if tail -n +"$((mark + 1))" "$STUB_LOG" | grep -q -F -- "$text"; then fail "unexpected call since line $mark: $text"; else pass "absent: $text"; fi
}
mark() { wc -l < "$STUB_LOG"; }     # the log length now: expect_not looks at everything after it
has() { if grep -q -F -- "$2" "$1"; then pass "file $1 has: $2"; else fail "file $1 lacks: $2"; failures=$((failures + 1)); fi; }

run() { # run <log name> <command...>: records exit code and output
  local name="$1"; shift
  set +e
  PATH="$STUB_PATH" DESTDIR="$PREFIX" "$@" > "$T/log/$name.out" 2>&1
  echo "$?" > "$T/log/$name.rc"
  set -e
}
code() { cat "$T/log/$1.rc"; }
run_as_user() { # run_as_user <log name> <command...>: the real PATH, so id -u is not 0
  local name="$1"; shift
  set +e
  "$@" > "$T/log/$name.out" 2>&1
  echo "$?" > "$T/log/$name.rc"
  set -e
}

echo "== install.sh, first run: no network, no table =="
m=$(mark)
run install1 bash "$HERE/install.sh"
[ "$(code install1)" = 0 ] && pass "exit 0" || { fail "install.sh exit $(code install1)"; sed 's/^/     /' "$T/log/install1.out"; }
expect "docker network inspect vericax-agent"
expect "docker network ls -q"
expect "docker network inspect --format {{range .IPAM.Config}}{{.Subnet}} {{end}} netid"
expect "docker network create --driver bridge --subnet 10.254.253.0/24 --opt com.docker.network.bridge.name=br-vcx-agent --label vericax.role=egress-guard vericax-agent"
expect "systemctl daemon-reload"
expect "systemctl enable --now vericax-egress-guard.service"
expect "systemctl enable --now vericax-egress-refresh.timer"
expect "nft list table inet vericax_egress"
expect "docker network inspect vericax-agent --format network {{.Name}}: subnet"
for f in etc/vericax/egress.nft etc/vericax/egress-hosts usr/local/sbin/vericax-egress-guard \
         usr/local/sbin/vericax-egress-refresh etc/systemd/system/vericax-egress-guard.service \
         etc/systemd/system/vericax-egress-refresh.service etc/systemd/system/vericax-egress-refresh.timer \
         usr/local/share/doc/vericax-egress-guard/README.md; do
  [ -f "$PREFIX/$f" ] && pass "installed: $f" || fail "missing: $f"
done
[ -x "$PREFIX/usr/local/sbin/vericax-egress-guard" ] && pass "guard script is executable" || fail "guard script not executable"
has "$PREFIX/etc/vericax/egress.nft" 'iifname "br-vcx-agent" ip daddr @gateways tcp dport 443 accept'
if grep -q -F '@BRIDGE@' "$PREFIX/etc/vericax/egress.nft"; then fail "placeholder @BRIDGE@ left in the rules"; else pass "bridge name rendered"; fi

echo "== install.sh, second run: the network exists, the hosts file is kept =="
echo "# a local addition" >> "$PREFIX/etc/vericax/egress-hosts"
m=$(mark)
run install2 env STUB_NETWORK_EXISTS=1 bash "$HERE/install.sh"
[ "$(code install2)" = 0 ] && pass "exit 0" || { fail "second install exit $(code install2)"; sed 's/^/     /' "$T/log/install2.out"; }
expect "docker network inspect vericax-agent"
expect "systemctl enable --now vericax-egress-guard.service"
expect_not "$m" "docker network create"
has "$PREFIX/etc/vericax/egress-hosts" "# a local addition"

echo "== install.sh refuses a same-named network with another bridge interface =="
m=$(mark)
run install3 env STUB_NETWORK_EXISTS=1 STUB_BRIDGE=br-somebody-else bash "$HERE/install.sh"
[ "$(code install3)" = 1 ] && pass "exit 1" || fail "mismatched bridge: exit $(code install3)"
grep -q "was not created by this script" "$T/log/install3.out" && pass "says why" || fail "no reason given"
expect_not "$m" "docker network create"

echo "== install.sh refuses a subnet that overlaps a host route =="
rm -f "$STUB_STATE/network"                # a fresh host: the network does not exist yet
m=$(mark)
run install4 env VERICAX_AGENT_SUBNET=192.168.1.128/25 bash "$HERE/install.sh"
[ "$(code install4)" = 1 ] && pass "exit 1" || fail "overlap: exit $(code install4)"
grep -q "overlaps" "$T/log/install4.out" && pass "says which" || fail "no overlap message"
expect_not "$m" "docker network create"

echo "== vericax-egress-guard load: the same transaction for a first load and for a reload =="
GUARD="$PREFIX/usr/local/sbin/vericax-egress-guard"
REFRESH="$PREFIX/usr/local/sbin/vericax-egress-refresh"
m=$(mark)
run load1 env VERICAX_EGRESS_RULES="$PREFIX/etc/vericax/egress.nft" bash "$GUARD" load
[ "$(code load1)" = 0 ] && pass "exit 0" || { fail "load exit $(code load1)"; sed 's/^/     /' "$T/log/load1.out"; }
expect "nft -f "                           # the first nft call is the load itself: no look before the leap
expect "nft list table inet vericax_egress"   # then the confirmation that the table is there
if grep -q "^delete table" "$STUB_STATE/last-load"; then fail "the load deletes the table"; else pass "the load never deletes the table"; fi
has "$STUB_STATE/last-load" "flush chain inet vericax_egress forward"
has "$STUB_STATE/last-load" "flush chain inet vericax_egress input"
if [ "$(grep -c '^table inet vericax_egress {' "$STUB_STATE/last-load")" = 2 ]; then pass "declare, flush the chains, add the rules"; else fail "the staged file does not have the two table blocks"; fi
if [ "$(grep -n '^flush chain' "$STUB_STATE/last-load" | head -1 | cut -d: -f1)" -lt "$(grep -n 'ip daddr @gateways' "$STUB_STATE/last-load" | cut -d: -f1)" ]; then
  pass "the flush comes before the rules"; else fail "rules before the flush"; fi
cp "$STUB_STATE/last-load" "$T/first-load"
run load2 env VERICAX_EGRESS_RULES="$PREFIX/etc/vericax/egress.nft" bash "$GUARD" load
[ "$(code load2)" = 0 ] && pass "exit 0" || fail "second load exit $(code load2)"
if cmp -s "$T/first-load" "$STUB_STATE/last-load"; then pass "a reload passes the same transaction"; else fail "a reload staged something else"; fi
run load3 env VERICAX_EGRESS_RULES=/nonexistent bash "$GUARD" load
[ "$(code load3)" = 1 ] && pass "missing rules file: exit 1" || fail "missing rules: exit $(code load3)"
m=$(mark)
run_as_user load4 bash "$GUARD" load   # the real id: not root
[ "$(code load4)" = 1 ] && pass "not root: exit 1" || fail "not root: exit $(code load4)"
grep -q "run as root" "$T/log/load4.out" && pass "says so" || fail "silent refusal"
expect_not "$m" "nft -f"
run usage bash "$GUARD" nonsense
[ "$(code usage)" = 2 ] && pass "unknown verb: exit 2" || fail "unknown verb: exit $(code usage)"

echo "== vericax-egress-refresh: adds with a lifetime, keeps the set when nothing resolves =="
printf '# comment\n\n   \nlocalhost   # the harness host\n' > "$T/hosts"
m=$(mark)
run refresh1 env VERICAX_EGRESS_HOSTS_FILE="$T/hosts" bash "$REFRESH"
[ "$(code refresh1)" = 0 ] && pass "exit 0" || { fail "refresh exit $(code refresh1)"; sed 's/^/     /' "$T/log/refresh1.out"; }
expect "nft add element inet vericax_egress gateways { 127.0.0.1 timeout 15m }"
printf 'no-such-host.invalid\n' > "$T/hosts-bad"
m=$(mark)
run refresh2 env VERICAX_EGRESS_HOSTS_FILE="$T/hosts-bad" bash "$REFRESH"
[ "$(code refresh2)" = 1 ] && pass "nothing resolves: exit 1" || fail "refresh exit $(code refresh2)"
expect_not "$m" "nft add element"
run refresh3 env VERICAX_EGRESS_HOSTS_FILE=/nonexistent bash "$REFRESH"
[ "$(code refresh3)" = 1 ] && pass "missing hosts file: exit 1" || fail "missing hosts: exit $(code refresh3)"

echo "== vericax-egress-refresh with a host that has two addresses (the second real install failed here) =="
m=$(mark)
printf '# the gateway\ntwo.example\n' > "$T/hosts-two"
run refresh4 env VERICAX_EGRESS_HOSTS_FILE="$T/hosts-two" bash "$REFRESH"
[ "$(code refresh4)" = 0 ] && pass "exit 0" || { fail "refresh exit $(code refresh4)"; sed 's/^/     /' "$T/log/refresh4.out"; }
expect "nft add element inet vericax_egress gateways { 192.0.2.1 timeout 15m, 192.0.2.2 timeout 15m }"
printf 'two.example\nlocalhost\nno-such-host.invalid\n' > "$T/hosts-mixed"
m=$(mark)
run refresh5 env VERICAX_EGRESS_HOSTS_FILE="$T/hosts-mixed" VERICAX_EGRESS_LIFETIME=1h bash "$REFRESH"
[ "$(code refresh5)" = 0 ] && pass "exit 0 with one host unresolved" || { fail "refresh exit $(code refresh5)"; sed 's/^/     /' "$T/log/refresh5.out"; }
expect "nft add element inet vericax_egress gateways { 192.0.2.1 timeout 1h, 192.0.2.2 timeout 1h, 127.0.0.1 timeout 1h }"
grep -q "no address for no-such-host.invalid" "$T/log/refresh5.out" && pass "names the host without an address" || fail "silent about the unresolved host"

echo "== status and flush =="
touch "$STUB_STATE/network"                # the overlap case left a host without the network
run status bash "$GUARD" status
[ "$(code status)" = 0 ] && pass "exit 0" || fail "status exit $(code status)"
grep -q "network vericax-agent: subnet" "$T/log/status.out" && pass "status shows the network" || fail "status lacks the network line"
run flush1 bash "$GUARD" flush
[ "$(code flush1)" = 0 ] && pass "exit 0" || fail "flush exit $(code flush1)"
expect "nft delete table inet vericax_egress"
run flush2 bash "$GUARD" flush
[ "$(code flush2)" = 0 ] && pass "nothing to flush: exit 0" || fail "second flush exit $(code flush2)"
grep -q "is not loaded" "$T/log/flush2.out" && pass "says the table is not loaded" || fail "second flush silent"

echo "== install.sh --status and --remove =="
run istatus bash "$HERE/install.sh" --status
[ "$(code istatus)" = 0 ] && pass "exit 0" || fail "--status exit $(code istatus)"
expect "docker network inspect vericax-agent --format"
m=$(mark)
run iremove bash "$HERE/install.sh" --remove
[ "$(code iremove)" = 0 ] && pass "exit 0" || fail "--remove exit $(code iremove)"
expect "systemctl disable --now vericax-egress-refresh.timer vericax-egress-guard.service"
expect "nft list table inet vericax_egress"
expect "systemctl daemon-reload"
for f in vericax-egress-guard.service vericax-egress-refresh.service vericax-egress-refresh.timer; do
  [ -f "$PREFIX/etc/systemd/system/$f" ] && fail "unit still installed: $f" || pass "unit removed: $f"
done

echo
if [ "$failures" -eq 0 ]; then echo "egress-guard offline test: PASS"; else echo "egress-guard offline test: $failures FAILED" >&2; exit 1; fi
