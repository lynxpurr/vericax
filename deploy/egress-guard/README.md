# Egress guard for agent containers

The sandbox VM and the scoring instance of an episode are network-isolated.
The agent's own container was not: it has to reach the model gateway, and on
docker's default bridge it could reach anything else as well, the benchmark's
public repository included. The repository publishes every task with its
verifier source. In the B2R run of 2026-11-28/29, five scored episodes (all at
1.000) fetched their own task's verifier from it during the episode.

This guard gives agent containers a docker network of their own and lets that
network reach the model gateway on port 443 and nothing else. The harness
does not install it (it needs root once) and does not trust the
configuration: before an episode it starts one throwaway container on the
network and looks at what that container can reach. A capability run does not
start unless the probe shows the gateway reachable and everything else not
(spec/09 section 5). An episode whose agent nevertheless reads its task's
files is void and is retried (spec/08 section 8).

## What it is

| Piece | Where | What it does |
|---|---|---|
| docker network | `vericax-agent`, `10.254.253.0/24`, bridge interface `br-vcx-agent` | the network every agent container joins while the guard is active |
| nftables table | `/etc/vericax/egress.nft`, table `inet vericax_egress` | from that bridge: accept to the addresses in the set `gateways` on 443, drop everything else that is forwarded, drop everything to the host itself |
| gateway set | refreshed from `/etc/vericax/egress-hosts` | the resolved addresses of the model gateway, each with a lifetime of 15 minutes |
| `vericax-egress-guard.service` | oneshot, after docker | loads the rules at boot and after every docker restart, then fills the set; the rules file is in the reload form (declare the table and the chains, flush the chains, add the rules), so loading it again replaces the rules without a gap and keeps the set |
| `vericax-egress-refresh.timer` | every five minutes | re-adds the gateway's addresses with a fresh lifetime |

Containers on any other docker network are not matched: every rule names the
bridge interface of the agent network. The table runs before docker's own
filter chains and accepts by default, so it changes nothing for any other
network. `scripts/harden_host_input.sh` (the R1 rule on `docker0`) keeps its
meaning for the default bridge; on the agent network the `input` drop here is
the stronger form of the same rule.

The harness side is `vericax/egress.py`: it reads the same names from the
environment (`VERICAX_AGENT_NETWORK`, `VERICAX_EGRESS_HOSTS`) and runs the
probe with the stack's own agent image, so the image is proven, not assumed.

## Install (once, as root)

```bash
sudo deploy/egress-guard/install.sh
```

It creates the network if it is missing (it refuses a subnet that overlaps a
host route or another docker network, and a network of the same name that it
did not create), installs the files, enables the two units and prints the
table with its counters. Keep `/etc/vericax/egress-hosts` in step with the
stacks' profiles when the gateway changes.

Prove it from inside the network (this starts one throwaway container):

```bash
bin/vericax egress --probe vericax-agent:phase2
```

`restricted: true` means the gateway answered on 443 and neither an address
nor a name outside the allow-list did. The same line is the first thing every
`vericax batch` does; a capability batch stops with a message when the probe
does not say so. `vericax run --kind capability` does the same for one
episode.

## Test it without root

```bash
deploy/egress-guard/test-offline.sh
```

runs the three scripts end to end against stub `nft`, `docker`, `systemctl`, `id`,
`ip` and `getent` under a temporary `DESTDIR`, and checks the order of the
calls and the exact arguments of every `nft` command.
`deploy/egress-guard/test-offline-mutations.py` puts known bugs back and
requires the test to fail for each.

Both exist because the first two real installs failed on bugs `bash -n`
cannot see: the first version of `vericax-egress-guard` read
`TABLE=inet vericax_egress`, which bash takes as a command; the refresh script
built its element list with a reused `printf` format, which pairs addresses and
lifetimes wrongly as soon as a host has two addresses (the gateway has two).
The second real install proved that `nft` accepts the rules file; the first
proved nothing else.

## Check, repair, remove

```bash
sudo deploy/egress-guard/install.sh --status    # the table, the set, the network, the units
sudo deploy/egress-guard status                 # the same, once installed
sudo deploy/egress-guard load                   # reload the table after editing /etc/vericax/egress.nft
sudo vericax-egress-refresh                     # fill the set now
sudo deploy/egress-guard/install.sh --remove    # stop, unload; the network and /etc/vericax stay
```

## What it does not do

- It does not see DNS: docker's embedded resolver answers the container from
  the host's side, so a lookup still leaves the host. A lookup alone gives the
  agent nothing of its task.
- It does not stop an agent from reading what is already inside its own
  container. Nothing of the task package is put there.
- A gateway that changes its addresses faster than the refresh runs is
  unreachable until the next refresh; the episodes then end as infra, which is
  the safe side.
- On a host outside mainland China the probe's default address target
  (`223.5.5.5`, which answers on 443 from there where `1.1.1.1` does not) may
  be replaced with `VERICAX_EGRESS_PROBE_ADDRESS`.
