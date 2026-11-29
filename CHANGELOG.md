# Changelog

All notable changes are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.3.2-alpha] - 2026-11-29

A measurement-validity release. The sandbox and the scoring instance of an
episode are network-isolated; the agent's own container was not, and the
public repository publishes every task with its verifier source. Five scored
episodes of the B2R run had read their task's verifier there during the
episode. This release closes that channel, records an episode whose agent
nevertheless reads its task's files as void, and states the closed-book rule
in the instruction. The suite stays at 31 packages, unchanged from
v0.3.1-alpha, and no new capability number is published with it: the two
cells whose episodes had reached the repository are measured again on this
release and reported as an update of the B2R results document.

### Added
- Episodes whose agent read its task's files outside the sandbox are `void`
  (spec/08 section 8, spec/11 section 3 rule 4). The sandbox and the scoring
  instance are network-isolated; the agent's own container is not, because it
  has to reach the model gateway, and the public repository publishes every
  task with its verifier source. In the B2R run five scored episodes (all at
  1.000) had read their task's verifier there. After every episode the harness
  now scans what the agent left (its two output streams, its state directory,
  the proxy's command log) for content that exists only in the task package and
  for requests to the repository; a hit is recorded with its evidence in
  `logs/repository_access.json` and in `summary.json` under
  `repository_access`. A void episode has no score, is never aggregated, and
  `vericax batch` retries its job with a new episode like an infra failure,
  without tripping the infra breaker (`void_attempts`, `void_failures` in
  `batch.json`). The report matrix has a `void` column.
- `scripts/check_repository_access.py` scans recorded episodes with the same
  detector and lists what it flags; run it before publishing a set of results.
- The egress guard for the agent container (spec/09 section 5,
  `deploy/egress-guard`): a docker network of its own and an nftables
  allow-list for the model gateway, installed once with
  `sudo deploy/egress-guard/install.sh`. Before an episode the harness probes
  the network with a throwaway container running the stack's own image; a
  capability run (`vericax run --kind capability`, `vericax batch`) does not
  start unless the gateway answers and nothing else does, unless
  `--allow-open-egress` is given. The result is recorded in `batch.json`
  (`egress_guard`) and in every episode (`network_isolation.agent_egress`).
  `vericax egress [--probe IMAGE]` shows the configuration and runs the probe.
  The instruction footer states the closed-book rule, and says that the
  container reaches the model gateway only when the guard is active.
  `deploy/egress-guard/test-offline.sh` runs the install, guard and refresh
  scripts against stub `nft`/`docker`/`systemctl`/`getent` without root (in the
  workflow and the local gate), and `test-offline-mutations.py` requires it to
  fail for each known bug put back. The first two real installs failed on bugs
  `bash -n` cannot see: a table name that bash read as a command, and an
  element list that paired addresses with lifetimes wrongly for a host with
  two addresses.
- `tests/test_repository_access.py` (21) and `tests/test_egress.py` (22):
  offline tests.

**Upgrade notes.** A capability run (`vericax run --kind capability`,
`vericax batch`) does not start until the egress guard is installed and the
probe passes: `sudo deploy/egress-guard/install.sh`, once, on the host that
runs the agent containers. Test and debug runs fall back to the default
bridge with a warning. The 31 task trees and the VM images are those of
v0.3.1-alpha; the change is in the harness and in the instruction footer,
which is harness-level text and changes no tree.

## [0.3.1-alpha] - 2026-11-29

A measurement-validity patch release. Two defects that the corrected rerun
of B2 found are fixed; the suite stays at 31 packages. It publishes no new
capability number: the cells of the two tasks are measured again on this
release and reported in a separate results document.

### Fixed
- `cross-solver/task-0003`: the instruction prescribed P2 Lagrange elements
  and a checkpoint written with `write_function`; the reference solution and
  the verifier use P1, and dolfinx 0.10 cannot write a P2 field on a P1 mesh.
  A participant who followed the instruction could deliver only the vertex
  values of a P2 solution, about 1e-3 from the re-solve against a tolerance
  of 1e-4. The instruction and the brief now prescribe P1; `solve.py`, which
  the instruction names as a deliverable, is collected and the reference
  solution delivers it.
- `calculix/task-0004`: the verifier rejected an eighth legal deck spelling,
  a pressure on an element surface (`*Surface, Type=ELEMENT`) that a
  `*DSLOAD` row names. It is read in this verifier only, so the tree of this
  task is the only one that changes. `scripts/deck_variants.py` has the
  eighth mechanical re-spelling, the audit of the task has case A5, and
  `tests/test_deck_spellings.py` has a test for the spellings a participant
  may write around the card and for the decks that must stay rejected.

### Changed
- `docs/lessons-2026-11-27-sandbox-loss.md` §8: the CPU feature that lets the
  guest kernel arm shadow stacks reaches the guest only when the launcher
  passes `migratable=no`; the fault is reproduced on the unmodified cloud
  image, and `clearcpuid=519` holds there too.

The `tree_version` of the two tasks changes; episodes recorded before this
release are off-tree for them.

## [0.3.0-alpha] - 2026-11-28

A measurement-validity release. Five tasks join the suite and the fifteen
CalculiX deck verifiers accept every legal deck spelling. It publishes no new
capability number: the B2 table keeps its trees, and a rerun on the hardened
verifiers follows.

### Added
- Five calibrated tasks in `v0.2-cae-cli-25` (18 to 23 tasks; 26 to 31
  packages): `calculix/task-0013` (three static steps in one deck),
  `calculix/task-0014` (frequency, static and buckling steps in one deck),
  `fenics/task-0017` (thermo-elastic two-stage analysis), `fenics/task-0019`
  (a plate with two holes read from an SVG drawing) and `fenics/task-0020`
  (an elliptical hole under two load cases). Each was calibrated with three
  stacks and n=3; the record is in the commit message. None of them separates
  dsh from opencode-bailian on correctness.
- `scripts/deck_canonical.py`, `scripts/deck_variants.py`,
  `scripts/inject_deck_canonical.py` and `tests/test_deck_spellings.py`: a
  deck normaliser that turns the spellings agents write into the ones a
  verifier reads, seven mechanical re-spellings of every gold deck, and a
  test that requires every deck verifier to accept each one.
- `tests/test_adapter_profiles.py`: one set of model limits per model id
  across the adapter profiles (spec/08 rule A5).
- The cost record carries `max_output_tokens` and `truncated_replies`; an
  adapter declares with `output.cost_granularity` whether one usage event is
  a call or the whole session (openclaw: the session, so both stay `null`).

### Fixed
- The fifteen CalculiX deck verifiers rejected correct decks on their
  spelling: `GENERATE` sets, a `*BOUNDARY` row on a node set or without its
  default value, a set declared on the `*NODE` card, an element number in
  `*DLOAD`, a load rounded after a division, a node line with two
  coordinates, `*DSLOAD`. 34 of the 43 zeros in the CalculiX and
  software-selection cells of B2 were such rejections. Every verifier now
  normalises the deck before its checks, and every audit has an "every
  spelling at once" case. The fifteen `tree_version` values change.
- An episode that used up its active time budget is a scored zero and now
  counts in `scripts/calibration_report.py` and
  `scripts/capability_report.py`; one script counted it as infra, the other
  counted it nowhere.
- The openclaw and opencode adapter profiles declare the model limits dsh
  declares (131072 context, 32768 output). openclaw had been cutting a reply
  at its 8192 default; nine of eleven openclaw zeros in the T1 and T2
  calibrations ended after such a reply.

### Changed
- `docs/results/2026-11-24-b2.md`: third correction. The nineteen affected
  cells are lower bounds until the rerun; four observations that rested on
  them are withdrawn; the output limit of the run differed between stacks.
- `docs/lessons-2026-11-21-phase2.md` §17; spec/02 §5 (the copied normaliser
  and the two CalculiX verifiers are length exceptions), spec/08 rule A5,
  spec/10 (five tasks, counts per capability), spec/11 (calibration report).

## [0.2.4-alpha] - 2026-11-28

Tooling and documentation release; the task suite is unchanged (same
packages, trees and images as v0.2.3-alpha).

### Fixed
- A first L0 reference self-check that fails no longer blocks the next
  attempt. Without a manifest, `vericax audit` now refuses only when a
  passing L0 record exists; a failed record used to block `vericax audit`
  and `pack_task.py` until it was deleted by hand.
- `scripts/audit_suite.py` picks its step order from the package's state: a
  package without a passing L0 record runs L0 before the first pack and
  again after it, so the record carries the final `tree_version`.
- Verifier resource failures are no longer scored as capability zeros. The
  scoring VM has 16 GB of guest RAM by default (`VERICAX_SCORING_RAM`
  overrides; the agent sandbox keeps 4 GB), and a zero that the verifier
  printed after an out-of-memory report or a PETSc error code is recorded as
  infra. Two native zeros of the published B2 run were such failures:
  `docs/results/2026-11-24-b2.md` is corrected.

### Added
- `scripts/calibration_report.py`: per-episode table and task x stack matrix
  for small calibration batches. With `--worktree`, episodes of a superseded
  `tree_version` are listed as excluded and left out of the matrix.

### Changed
- `docs/lessons-2026-11-27-sandbox-loss.md`: the root cause of the sandbox
  loss, found from inside an untreated guest. `fwupd-refresh.timer` runs
  fwupd's `fwupd-detect-cet` helper with a shadow stack enabled by the
  kernel; on a CPU that advertises shadow stacks without the XSAVE state for
  them the kernel cannot switch the CET user registers between tasks, so the
  next process on that CPU faults. `clearcpuid=519` makes the kernel refuse
  shadow stacks altogether.
- `docs/results/2026-11-24-b2.md`: dsh FEniCS single-execution 0.667 to
  1.000 and opencode-bailian FEniCS design-optimization 0.912 to 0.994, from
  a re-score of the stored artifacts with the byte-identical verifier in a
  16 GB scoring instance, confirmed by a rerun of both cells.

## [0.2.3-alpha] - 2026-11-27

Image fix release. The three self-built VM images hide the shadow-stack CPU
feature from the guest kernel (`clearcpuid=519` on the kernel command line).
Without it the guest's PID 1 died on a shadow-stack page fault and the guest
panicked; that was the cause of the "infra" sandbox losses. The task suite is
unchanged in content; all 26 packages were re-audited on the rebuilt images.

### Fixed
- Guest kernel panic in the self-built images. The guest console showed
  `systemd[1]: segfault at ... error 44` (hexadecimal 0x44/0x46: a user-mode
  shadow-stack access to a page that is not present) and then
  `Attempted to kill init!`. Idle VMs reproduced it 3 to 53 minutes after
  boot, and the loss rate rose with episode length (about 40 % per
  30-minute episode). The Linux guest arms CET whenever the CPU advertises
  SHSTK, although nothing in the guest uses shadow stacks. The image recipes
  (`containers/images/*/provision.sh`) append `clearcpuid=519` through a grub
  drop-in and fail the build when `update-grub` does not carry it. With the
  parameter, 6 VMs (3 FEniCS, 3 CalculiX) idled 90 minutes without a panic,
  against 4 of 21 untreated idle VMs passing 90 minutes; an 8-hour idle hold
  on 6 VMs with the parameter ended without a panic, and the rebuilt images
  passed 2-hour idle soaks (9 VMs) and the model-free acceptance episodes.
  Cause, method and evidence: `docs/lessons-2026-11-27-sandbox-loss.md`.
- Known limitation: the shadow-stack state the guest faults on is not set by
  the guest (a kernel module watched `IA32_U_CET` go from 0 to 1 on one CPU
  170 ms before PID 1 died). Where it comes from is not known, nor why a
  reference image on the same host is not affected. The parameter makes the
  guest insensitive to that state; it does not remove it.

### Changed
- Rebuilt images with new SHA-256: CalculiX-2.21
  `822915ce…7d44a`, FEniCS `ff6d3b5e…0dad0`, VeriCAx-merged
  `98bf5ce7…cec33` (spec/10 section 3). The recorded package versions are
  identical to the previous builds. All 26 packages were re-audited on them
  (audit, robustness 10/10, L0, pack): gold summaries and pinned reference
  values are unchanged; `audit.md`, the manifests and the L0 records carry
  the new date and `image_sha256`. B2 capability results stay as measured on
  the previous images.
- `docs/spec/04`: the kernel command line is part of the image specification;
  a deployment-pitfall row for the shadow-stack fault.

## [0.2.2-alpha] - 2026-11-27

Tooling patch release; the 26-package task suite is unchanged. `vericax batch`
now survives sandbox losses (fail-fast, retry, breaker), cost accounting reads
every stack and the cache reads, and the published B2 tables are corrected
(infra 19/217 = 8.8 %, the openclaw token column, a cache-read column).

### Added
- Cache-read and cache-write tokens are recorded in the cost record
  (`cache_read_tokens`, `cache_write_tokens`; spec/03) and shown per task in
  the capability report. token/task stays prompt + completion. In B2, cache
  reads were 77 % of what the gateway served to dsh and 88 % for openclaw
  (opencode reports none), so token/task showed about a fifth of the usage.
- Sandbox-loss fail-fast (spec/09 section 9): when a controller call gives up
  on the sandbox, the proxy waits out the runtime's fast-fail window and probes
  once. On confirmation the agent container is stopped (about a minute after
  the first error, instead of at the deadline) and the episode is recorded as
  infra. `logs/sandbox-loss.json` then holds the host memory, load and
  pressure-stall figures, the VM process tree with its peak memory, and the
  VM container's state and log tail.
- Every episode keeps the sandbox guest's console log
  (`logs/vm-console.log`) and a guest baseline (`logs/guest-profile.txt`: OS,
  kernel, init, memory and active timers). The guest console is the only place
  a guest-side crash shows: two VMs left over from a B2-era batch had died in
  a kernel panic (PID 1, systemd, segfaulted) about 35 minutes after boot.
- `vericax batch` retries infra jobs with a new episode once the pass has
  drained (`--infra-retries`, default 2; spec/11 section 3.4) and stops after
  three infra results in a row (`--infra-breaker`). Every attempt is recorded
  in `batch.json` with its attempt number; the verdict is `pass_after_retry`
  when a retry succeeded.
- `vericax batch` checks every task offline before the first VM boots, reports
  VeriCAx VM containers left over from earlier episodes, and waits for free
  memory before each launch (`--min-free-mb`, `--memory-wait`).
- A sandbox that never answers after network isolation now fails the episode
  before the agent starts.
- `capability_report.py --reextract-cost [missing|all]` re-derives cost from
  the stored agent streams: `missing` fills episodes without a cost record,
  `all` re-derives every episode and reports how many recorded token totals
  differ. Used to re-score B2's openclaw tokens and the cache-read column; no
  `summary.json` was changed.
- `tests/test_runtime_reliability.py`: 31 offline tests for the loss check,
  the agent abort, the episode wiring, batch retries and breaker, container
  release and the VM inventory.

### Fixed
- `SandboxVM.close()` retries and verifies the removal of the VM container. A
  transient docker API error used to skip the removal silently and leave a VM
  running; an unverifiable removal now writes `logs/leak.json`.
- A control-channel loss at freeze is classified as `infra_incomplete` with its
  cause; it used to surface as `unexpected: SandboxUnavailable`.
- A harness or configuration error inside a batch job (a stale manifest, for
  example) stops the batch instead of being recorded as infra and retried.
- The proxy closes every accepted connection.
- GitHub Actions runs `tests.test_capability_report`; it was only in the local
  gate.
- Openclaw token usage is read. `openclaw --json` prints one indented JSON
  envelope after a few plain log lines on stderr; the cost extractor only
  parsed whole-line JSON events or an entire-output envelope, so every openclaw
  episode recorded `cost: null`. Re-running the extractor on the 68
  native-scored openclaw episodes of B2 reads usage for all of them. The
  published B2 table carries the re-extracted column since 2026-11-27.
- The pre-batch VM inventory recognises symlinked suite images. It resolved a
  container's image path before comparing it with the images directory, and a
  suite directory links to images stored elsewhere, so every image but the
  batch's own looked foreign and its VM went unreported.
- The proxy's `sandbox_error` record was mislabelled: a field of the same name
  overwrote the record's label in `commands.jsonl`. The loss event is now set
  only after the `sandbox_lost` record is written.

### Known limitations
- The sandbox losses seen in B2 are guest kernel panics. In the self-built
  images PID 1 (systemd 255.4-1ubuntu8.18, kernel 6.8.0-147-generic) dies when
  its main thread faults on return from a system call (`epoll_wait`,
  `clone3`), and a dead PID 1 is a kernel panic. It happens without any agent
  activity: an untouched VM panicked 41 minutes after boot, and VMs with an
  agent at 3.4 and 7 minutes. Host pressure and guest memory were ruled out
  for the captured cases. The trigger is not known. `vericax batch` detects
  the loss about a minute after the first error, records the episode as infra
  and retries it with a new VM; `logs/vm-console.log` and
  `logs/sandbox-loss.json` hold the evidence.

## [0.2.1-alpha] - 2026-11-26

Patch release of the tooling: the per-episode proxy socket fix, the Bailian
adapter variants, the n>=3 capability report tool and the published B2
results. The 26-package task suite is unchanged from v0.2.0-alpha (same
task `tree_version`s).

### Added
- `docs/spec/11-capability-runs.md`: the n>=3 capability-run protocol, batch
  plan (B0–B3), go/no-go gates and the reporting contract.
- `scripts/capability_report.py`: capability x solver x stack matrix with n,
  mean/range, infra count, cost per task, median active time and error
  categories; 9 offline tests, wired into `scripts/ci_local.sh`.
- `adapters/opencode-bailian.toml` and `adapters/openclaw-bailian.toml` with
  their profiles: the same headless contracts on the Aliyun Bailian Token Plan
  gateway; credentials stay in `BAILIAN_API_KEY` via `env_from`.
- v0.2 B2 capability results: 22 tasks × 3 stacks × n=3 on the v0.2.0-alpha
  suite (198 native-scored episodes), published in
  `docs/results/2026-11-24-b2.md`.

### Fixed
- `capability_report.py` now reads `active_duration_seconds` (the previous
  field name left the active-time coverage at 0), reports token/task alongside
  $/task (subscription gateways have no USD estimate), and includes the split
  version per task; unknown token counts render as `-` rather than 0.
- The per-episode proxy socket now lives in a short private `/tmp` directory
  instead of the episode directory. Long adapter names (e.g.
  `opencode-bailian`) pushed the AF_UNIX path over the 108-byte limit and
  failed the episode as `infra_incomplete`; the temp directory is removed when
  the proxy stops.
- `vericax --version` reported `0.1.0` on both release branches; `__version__`
  now tracks the release tag.

### Known limitations
- B2 infra failures were all sandbox control-channel losses; `vericax batch`
  records them but does not retry them automatically yet.
- The openclaw and hermes adapters do not read token usage; their cost is
  reported as `n/a`.

## [0.2.0-alpha] - 2026-11-22

Alpha release of the 26-package suite on the three self-built VM images.
Conformance for the three new stacks is n=1; leaderboard-style comparisons
require n>=3 runs.

### Added
- `vericax batch --parallel 2` (P4): concurrent episodes with per-episode
  overlay/container/proxy/cache/scoring, `--payload-dir-map` and
  `--image SNAPSHOT=PATH` for mixed task sets. Two fake episodes scored 1.0
  each in 423 s wall (841 s serial).
- Per-episode L6 challenge binding (P4): `{challenge}` instruction placeholder,
  `VERICAX_CHALLENGE` in the agent container, `VERICAX_CHALLENGE` +
  `VERICAX_TOOL` in the scoring instance. Replayed audit-token artifact is
  rejected (1.0 dynamic vs 0.0 replay).
- Adapters and phase-2 agent image for `opencode 1.19.5`, `hermes 0.21.6`,
  `openclaw 2026.9.9` (P5); n=1 conformance on task-0001 is 1.0 for all three.
- `scripts/ci_local.sh` (CI replica + offline tests), wired into the pre-push
  hook; `docs/ci.md` records the account-level CI blocker (E), resolved by the
  public repository.
- `scripts/audit_suite.py`: audit → pack → L0 → pack-check for every package,
  two tasks in flight; used for the default-image switch.
- Self-built default images: all 26 packages re-audited on CalculiX
  `91b1d6c8…`, FEniCS `b0e2f239…` and merged `e6514410…` (2026-11-22).
- task-0014/0016 wheelhouses include `scipy 1.13.1`, the runtime dependency of
  scikit-fem/trimesh that the self-built FEniCS image does not ship.
- `vericax audit --task <id> --group reference`: the L0 benchmark-validity gate.
  It replays the reference case, compares the produced summary with the shipped
  GT summary, runs the verifier, and writes
  `ground_truth/reference_selfcheck.json` (excluded from `resources.sha256`).
- `summary.json` provenance: `run_mode`, `tree_version`, `reference_selfcheck`
  and `kind`. `vericax report` groups by tree/run mode and excludes test/debug
  episodes by default.
- Adapter `output.cost_event_types`; pi uses `message_end` at `message.usage`,
  so streamed `message_update` events are no longer counted as LLM calls.
- `tests/test_audit_tooling.py`: offline tests for verdict expectations, the
  rejection margin and the per-case workspace restore. `scripts/ci_local.sh`
  and the GitHub workflow run 29 tests in total.

### Changed
- `run_episode` now closes the sandbox before booting the scoring instance
  (spec/09 E5), so N parallel episodes hold at most N VMs.
- L6 task instructions use `{challenge}`; `provenance.challenge` remains the
  fixed audit token. Verifiers read `VERICAX_CHALLENGE`/`VERICAX_TOOL` with
  audit-safe defaults.
- Spec calibration from the 2026-11-18/19 EngiWorld audit: L0 GT self-check
  (`02`), `run_mode`/`tree_version`/`reference_selfcheck` (`03`), tolerant
  verifier parsing, CLI artifact-write policy (`04`/`08`/`09`), and the
  benchmark-validity gate (`05`/`10`). Provenance updated.
- Added `docs/lessons-2026-11-19.md` with the audit-calibration rationale.
- `scripts/audit_task.py` snapshots the Desktop after VM reset and restores it
  before every case, and removes regular files created in `/tmp` by the previous
  case. Declared artifacts, solver side files and undeclared scratch can no
  longer leak across audit cases.
- Numeric audit records include the rejection margin
  (`min(accepted) - max(rejected)`); an audit fails when the positive and
  negative score bands overlap. Exact-match tasks record `n/a`.
- `integrity_policy.allow_native_deck_edit` is confirmed in spec/01 section 2
  and spec/02 section 2 as a channel declaration: native decks may be edited,
  but the verifier re-runs the submitted deck and the L6.2 comparison plus the
  N5 fabricated-summary negative cover the anti-forgery path.
- Release preparation: image build recipes now require
  `VERICAX_OSWORLD_SERVER` instead of falling back to an author-specific path;
  the code-of-conduct reporting channel, provenance wording and the task
  proposal capability list were aligned with the public-release policy.

### Fixed
- pi cost accounting on the recorded task-0001 episode: 7 LLM calls / 4,593
  input / 2,897 output / 1,399 reasoning tokens instead of summing every
  streamed update event.

### Planned
- Public alpha release of the task suite and tooling. Moving to a dedicated
  organisation is deferred until the `vericax` name is held.

### Known limitations
- Conformance for opencode/hermes/openclaw is n=1; no leaderboard claims yet.
- FEniCS ground-truth `.h5` bytes differ between regenerations; pins and
  summaries are stable, and `tree_version` identifies the audited tree.
- `cross-solver/task-0005`'s verifier is 454 lines, a recorded exception in
  spec/02 section 5.

## [0.1.0] - 2026-11-18

First working slice of the framework: specifications, three audited CalculiX
tasks, and the audit/packaging toolchain.

### Added
- Specification set `docs/spec/00`–`07`: vision and scope, task package schema,
  verifier specification (five layers, anti-cheat, audit protocol), scoring and
  result schema, environment specification, roadmap, naming/legal analysis, and
  an Abaqus porting guide.
- `tasks/cae/cli/calculix/task-0001` — stepped cantilever, `exact_match`,
  implements L1/L2/L3; audit 7/7.
- `tasks/cae/cli/calculix/task-0002` — mass-minimising stepped beam,
  `quantified_score`, implements L1/L2/L3/L5 with a two-stage gate; audit 9/9.
  The reference design scores exactly the analytic optimum (0.350000).
- `tasks/cae/cli/calculix/task-0003` — two load cases in one job, implements
  L1/L2/L3/L4; the cross-stage check requires a step-2/step-1 displacement ratio
  of exactly 2; audit 8/8.
- `scripts/audit_task.py` — one-boot audit harness driven by per-task
  `audit_cases.py`; supports boolean and numeric expectations and bakes pinned
  reference values from the gold run.
- `scripts/pack_task.py` — package validation (structure, leakage checks, audit
  record) and `resources.sha256` manifest.
- `scripts/vm_exec.py` — VM probe for task authoring.
- `scripts/_config.py` — single resolver for the two external assets (runtime
  checkout and VM images), with environment variables taking precedence over a
  gitignored `vericax.toml`. No fallback to any sibling directory.

### Notes
- Verifier behaviour is documented in `docs/spec/04` section 6, including the
  measured CalculiX output pitfalls: `.dat` requires `*Node Print` with explicit
  sets, beam stresses are reported at section Gauss points (~0.58x the
  outer-fibre value), and a 1-element-per-segment mesh underestimates deflection
  by 24% while a 10-element mesh converges within 1%.
