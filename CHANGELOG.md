# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed

- On macOS, `agentbridge init` now omits unsupported schedules from the
  starter configuration so `validate` and `plan` work immediately.

## [0.3.11] - 2026-12-22

### Changed

- gemini hooks are rendered per target OS (ADR-0010, verified with agy 1.6.1):
  agy runs hook commands with `/bin/sh` on Linux and `cmd.exe` on Windows.
  A handler may add `commandWindows`, which Windows targets render as
  `command`; a Windows target whose selected handler lacks it fails the plan.
  Commands may use agy's `PLUGIN_ROOT` and `PLUGIN_DATA` (previously
  rejected); a `$` reference to them in `commandWindows`, a `%` reference in
  `command`, or another product's plugin-root variable is rejected.
  `PreToolUse` and `PostToolUse` now require matcher groups
  (`{"matcher", "hooks"}`), because agy ignores bare handlers there; catalogs
  with bare tool-event handlers no longer validate.
- `doctor` reads agy's plugin enablement from `<config_home>/config.json`:
  `hooks.disabled` warns when agy has disabled the Bridge hook plugin.

### Added

- `doctor` warns `gemini.skills-dir` when `~/.gemini/skills` has entries:
  agy loads it next to `~/.agents/skills`, so a skill in both loads twice.

## [0.3.10] - 2026-12-18

### Added

- A `gemini` product for Google's Antigravity CLI (`agy`,
  [ADR-0010](docs/adr/0010-add-antigravity-gemini-product.md)) with the
  `instructions`, `hooks`, and `mcp` components. `GEMINI.md` is delivered to
  `<config_home>/GEMINI.md`; hooks come from each artifact's own
  `gemini/hooks.json` (one group, six documented events, `command` handlers)
  into a target-local `agent-config-bridge-hooks` plugin owned by a marker plus
  `hook-plugin.json`; MCP servers become owned `mcpServers.<name>` entries in
  `mcp_config.json`, with `disabled` left unowned. `doctor` adds
  `mcp.disabled`, `mcp.unowned-conflict`, `skills.gemini-projection`, and
  warnings for a non-empty `<config_home>/AGENTS.md`; it only reports whether
  Orca's `orca-status` hook group exists. Config load rejects `skills`,
  `settings`, `plugins`, and `schedules` for gemini targets and any
  `config_home` other than `<user_home>/.gemini/config`. The Bridge never
  writes `hooks.json`, `AGENTS.md`, `antigravity-cli/settings.json`, or
  `~/.gemini/GEMINI.md`.
- A repository-local `verify-bridge` agent skill (`.agents/skills/verify-bridge`,
  linked from `.claude/skills`) with a standard-library helper that runs the
  CLI from this checkout against a throwaway catalog, state directory, and
  target homes: validate, doctor, plan, apply, a no-op re-plan, and the
  modified-copy and unmanaged-destination conflicts. It refuses to apply when
  any configured path or planned destination falls outside its temporary root.
  The helper is a contributor tool; Bridge runtime behavior does not change.

### Fixed

- The read-only vendor marketplace and plugin list probes now time out after
  30 seconds instead of 5. Claude Code 2.1.351 on WSL takes about 5.6 seconds
  for `claude plugin marketplace list --json`, so `doctor` failed
  `plugins.marketplace-preflight` with "vendor JSON command timed out", and
  `apply`'s registration ownership check failed the same way.

## [0.3.9] - 2026-12-08

### Added

- macOS targets: `platform = "macos"` is a valid target platform, and
  `platform = "auto"` resolves to it on a darwin host, which previously stopped
  with an unsupported-platform error. Product homes are the same as on Linux
  (`~/.codex`, `~/.claude`, and `~/.agents/skills` for Codex Skills), paths and
  command previews use POSIX semantics, and `auto` link mode means symlinks as
  on Linux. Skills and Instructions are the supported components on macOS.
  Governance `[[targets]]` blocks accept `platform = "macos"`; a catalog must
  add those blocks before required-mode governance deploys anything to a macOS
  target.
- Config validation rejects an enabled macOS target that selects `schedules`,
  because the Bridge has no launchd backend. Host scheduler registration
  refuses any platform other than Linux and Windows with the same reason, and
  `doctor` reports no scheduler executable for a macOS target.
- A product CLI override (`executable`) on a macOS target must be executable,
  the same POSIX check that Linux targets have.

## [0.3.8] - 2026-11-02

### Added

- An `mcp` component (ADR-0009) for user-scope MCP servers. Each server is
  declared once in `catalog/mcp/<name>/server.toml` (schema version 1) with a
  transport, command and arguments or URL, forwarded environment-variable
  names, a required package pin, and a required access declaration. Unknown
  keys are rejected, so the schema has no field for environment values,
  headers, or tokens. Unpinned `npm`/`pypi` packages, URLs with userinfo, a
  query, a fragment, or `;` path parameters, a bearer token on a URL that is
  neither `https` nor loopback `http`, and placeholders other than
  `{user_home}` are rejected. `command`, `args`, and `url` stay free text:
  common token shapes (also checked in `package.name`, `package.version`, and
  `access.paths`), credential-named flags with a value (including camelCase
  names such as `--accessToken`), `-e`/`--env` with a credential-named
  `NAME=value`, `-H`/`--header` with an `Authorization` or other credential
  header, and a `NAME=value` assignment in `command` are rejected as likely
  accidents, naming only the field and argument index, but catalog review
  remains the control. Governance
  gates each server with `capability_kind = "tool"` and
  `delivery = "mcp-registration"`; the new GOV038 finding rejects a `tool`
  capability that delivers a non-MCP artifact and vice versa.
- Codex MCP servers are merged by `apply` as owned `mcp_servers.<name>` leaves
  in `<config_home>/config.toml`. A desired server never merges into an
  existing unowned server table, whatever it holds (credentials, approvals, or
  the other transport); that is a conflict until `mcp adopt` takes it over.
  Comments and the unowned `tools` approvals of a declared server are
  preserved, and deselection removes only unchanged owned leaves. Removing a
  server deletes its whole table, including `tools` approvals and empty
  `args`/`env_vars` arrays, so Codex is never left with a server table it
  cannot load; the plan warns how many approvals that deletes, any other
  leftover unowned key is a conflict that names the keys, and the comment lines
  that end the removed table (often the note for the next table) are kept.
- Claude Code MCP servers are registered by `register` through
  `claude mcp add-json/remove --scope user`. The Bridge never writes
  `~/.claude.json`; it reads the user config to report unowned, drifted,
  missing, and unreadable entries, re-checks it before each command, records
  ownership after each successful command, and verifies the stored entry. The
  read requires a regular file of at most 64 MiB, does not block on special
  files, rejects non-finite numbers and excessive nesting, and never prints
  server names that only that file contains.
- MCP ownership for both products lives in `state_dir/targets/<target>/mcp.json`:
  owned Codex leaves and created containers, and Claude server names with spec
  digests.
- `agentbridge mcp adopt` records ownership of existing unowned MCP entries
  that exactly equal their declaration, without changing product
  configuration. On Codex the only extra key allowed in the table is `tools`,
  and an empty `args` or `env_vars` array counts as absent. `--json` without
  `--yes` is a read-only preview; mismatches exit with status 1 and are never
  adopted.
- `agentbridge mcp release` forgets Bridge ownership of selected MCP servers,
  including missing or drifted owned entries and targets that deselected `mcp`,
  without changing product configuration. It follows the same preview,
  confirmation, platform, and orphaned-state rules as `mcp adopt`; conflict and
  doctor messages for those entries point to it with `--target` and `--name`.
  `register`, `mcp adopt`, and `mcp release` take no state lock and must not
  run concurrently for one target.
- `doctor` reports `mcp.manifests`, `mcp.drift`, `mcp.missing`,
  `mcp.unowned-conflict`, `mcp.removal-blocked`, `mcp.claude-config`,
  `mcp.state`, and `mcp.entries`, plus the warnings `mcp.pending-registration`
  and `mcp.unowned-keys` and the `mcp.platform-skipped` information check.
  `validate` counts MCP servers; `plan` reviews each server's command or URL,
  access, package pin (marked "pin recorded, not verified" for `binary` and
  `local`), and environment-variable names, and warns about unowned keys in
  owned Codex server tables. Key names read from product files are printed
  with control and other non-printable characters escaped.

### Changed

- Plan JSON gains additive values within schema version 1: action
  `component = "mcp"`, action `operation = "register"`, and a `component` field
  (`plugins` or `mcp`) on command hints.
- `doctor` runs the marketplace preflight and `claude plugin` probe only for
  Plugin command hints.
- A Codex Settings fragment that declares `mcp_servers` is now a validation
  error; declare MCP servers under `catalog/mcp` instead.
- Settings parse errors now give the file and the line and column only, never
  parser text; value errors in product settings files no longer name keys, and
  catalog fragment errors print key paths with non-printable characters
  escaped. Duplicate JSON keys are reported without the key name.

## [0.3.7] - 2026-10-20

### Changed

- `agentbridge state prune --yes` deletes Skill backup directory snapshots
  again (ADR-0008). An action-bearing plan that it applies now exits with
  status 0 and `applied: true`; before, every action-bearing `--yes` exited
  with status 2 before mutation.
- Exit status 0 with `applied: true` now always implies `converged: true`.
  Any apply whose final plan still has deletion candidates or blockers exits
  with status 2 and prints `applied: false`, `error`, and what it deleted,
  restored, or quarantined. A recovery that restores an interrupted capture
  deletes nothing new in that run, and it exits with status 2 only if
  candidates or blockers remain.
- Marketplace builds, terminal symlink snapshots, native Windows, snapshots
  changed within the 15-minute quiescence window, and hosts or filesystems that
  fail the capability probe (non-Linux, filesystems outside `ext2`/`ext3`/`ext4`
  such as `tmpfs`, `xfs`, `btrfs`, or `9p`) are reported as `deferred` and never
  deleted. Each deferral has a `reason_code`: `marketplace_build`,
  `symlink_snapshot`, `capture_unavailable`, or `quiescence`. Deferrals are not
  actions and never make `--yes` fail.
- The prune JSON stays at `schema_version` 1. `converged` now means no
  non-deferred actions and no blockers. Additive fields:
  - `fully_converged`, `deferred`, `deferred_bytes`, `recovery_pending`,
    `capture`, `restored`, `quarantined`, `busy`, `pending_cleanup`,
    `recovered`;
  - per-action `generation`, `capture_digest`, `entry_count`; per-deferral
    `reason_code`.

  `actions`, `blockers`, and `safe` describe the reviewed plan. `converged`,
  `fully_converged`, `deferred`, `deferred_bytes`, `recovery_pending`, and
  `capture` describe the final plan. A failed `--yes --json` also prints the
  payload with `applied: false` and `error`.

### Fixed

- Stop interpreter-written bytecode caches from making an installed managed
  Skill copy look modified ("managed copy was modified after installation",
  current and previously managed). Only regular `.pyc`/`.pyo` files directly
  inside a `__pycache__` directory, and a `__pycache__` directory holding
  nothing else, are ignored, and only when comparing a live installed Skill copy
  and when digesting a Skill source (so source caches are also not copied).
  Digests are otherwise strict: other files in `__pycache__`, nested
  directories, symlinks, sourceless `.pyc` files elsewhere, and everything else
  still count as drift. New backups omit caches (a legacy copy recorded with
  caches is backed up as recorded); backup, restore, retention and Bridge's own
  staged-copy checks verify strictly. Copies recorded with caches before this
  change still verify and are re-recorded without them on the next update.
  Trade-off: anyone who can write to an installed Skill can make Python run a
  planted or forged cache instead of the verified source without Bridge
  reporting drift.

### Security

- Retention deletion uses generation-bound atomic capture.
  - Each candidate is bound to `(st_dev, st_ino, i_generation)` and a
    marker-inclusive, length-prefixed `capture_digest`.
  - It is renamed by descriptor into a private `state_dir/retention/capture/`
    run and verified after the move. The kept snapshots of its group are
    checked again before it is recorded as `verified`.
  - Only captures recorded as `verified` in the run's on-disk manifest are
    removed. A byte-identical replacement, reused inode, or concurrent swap is
    restored or quarantined instead.
  - A mount at or inside a candidate is a planning blocker. A mount found in a
    verified capture just before `rmtree` is quarantined, never deleted.
  - Only a capture that is a real directory is renamed back; anything else is
    quarantined. A refused delete is recorded as `captured` again before its
    capture is renamed back.
  - A read-only subdirectory inside a verified capture is set to `0700` through
    its own no-follow descriptor, so the delete completes.
  - Interrupted runs recover on the next apply and are reported as non-blocking
    `recovery_pending`. Recovery quarantines only on definitive errors and
    keeps the run for a retry otherwise. Planning never creates `retention/`.

## [0.3.6] - 2026-09-07

### Fixed

- Update CI's pinned Twine distribution validator to 7.0.0 so valid Core
  Metadata 2.5 from current Hatchling builds passes the wheel and source
  distribution checks. Keep validation failures blocking, align the release
  instructions, and add offline workflow regression guards. Runtime dependencies
  and package metadata are unchanged.
- Preserve an existing managed Codex profile COPY's bounded model/reasoning
  preferences, project trust, optional Hook enablement, and TUI model state
  byte-for-byte through no-op, update, backup, and deselection. Canonical
  generated profiles remain developer-instructions-only; unknown fields,
  invalid types, modified managed prefixes, and unowned destinations still
  fail closed. Destination parsing validates the complete TOML boundary,
  preserves the strict Hook-header subset and existing race/recovery checks,
  and finds recorded prefixes using linear incremental hashing. Representation
  validation never grants authority, edits settings, or synchronizes runtime
  state across targets.

## [0.3.5] - 2026-07-31

- Preserve only Codex-owned, strictly validated `[hooks.state]` trust metadata
  appended to a generated profile copy while keeping canonical Catalog output
  developer-instructions-only and all other profile drift fail-closed. Codex
  profile copies are created and repaired to `0600` on POSIX, including retained
  profile backups; Windows confidentiality remains governed by inherited ACLs.
  Backup, install, and recovery use no-replace hard links when available and
  verified exclusive-copy fallbacks otherwise. The displaced inode remains
  named through backup and replacement validation, while recovery never removes
  or overwrites an occupied active destination.
- Validate the known additive Hook handler fields `commandWindows`,
  `additionalContextLimit`, `statusMessage`, and `async` by their documented
  types. Render, apply, and provider registration now consume only an exact
  frozen Plugin/Hook source snapshot validated under the normal Catalog
  contracts. Planning derives the action digest and human review strings,
  including a distinct `commandWindows` item, from the same snapshot;
  apply/register require a fresh validated snapshot with that reviewed digest,
  closing transient source A→B→A races while retaining the existing post-render
  catalog staleness check.

## [0.3.4] - 2026-07-29

### Added

- Instruction bundles may declare strict version-1 Codex profile projections
  from canonical direct `codex/model-instructions/*.md` sources. The new
  `agentbridge instructions generate` command writes deterministic,
  developer-instructions-only TOML profiles atomically, while
  `agentbridge instructions check` performs a strictly read-only byte drift
  check.

### Security

- Catalog discovery, validation, planning, and apply-time rediscovery now fail
  closed on missing, stale, malformed, symlinked, undeclared, escaping, or
  colliding profile outputs; the Codex base `config.toml`, extra TOML keys, and
  blank or non-string instructions remain forbidden. Generated profiles use the
  existing Instruction ownership and backup lifecycle, so an unmanaged runtime
  destination is never adopted or overwritten.

## [0.3.3] - 2026-07-28

### Added

- Instruction bundles may project direct Markdown files under
  `model-instructions/` for Codex and Claude Code. Nested paths and non-Markdown
  files remain rejected by the destination allowlist.

### Security

- `agentbridge state prune --yes` now fails closed before mutation whenever the
  reviewed plan contains deletion candidates. A filesystem candidate
  ABA/path-generation gap could otherwise allow a byte-identical replacement
  to reuse observable metadata and be deleted as the reviewed object. Read-only
  planning and locked no-change validation remain available; generation-bound
  atomic candidate capture is deferred.

## [0.3.2] - 2026-07-24

### Added

- Governance now validates the redistribution vocabulary and requires
  digest-pinned imported-Git provenance, concluded license and rights metadata,
  and contained regular evidence and attribution files before an artifact may
  declare `redistribution = "allowed"`.
- Rendered Hook plugins now include governed attribution files under
  `licenses/<hook>/`; renderer identity and marketplace digests include that
  governance input so older builds cannot be reused.

### Changed

- Active security, architecture, onboarding, compatibility, and release
  documentation now consistently describes all six component classes,
  Instruction ownership and backup behavior, and the build-once cross-host
  release workflow.
- `apply` and `register` command help now names every state class each command
  reconciles.

## [0.3.1] - 2026-07-23

### Added

- Machine-readable `agentbridge plan --json` output now declares
  `schema_version = 1` and documents its required fields and fail-closed
  consumer contract.
- A CI-enforced release contract now keeps project and lock metadata aligned,
  prevents post-tag distribution changes from retaining the released version,
  and verifies exact version tags against package metadata and a clean
  worktree.
- Governance provenance validation now uses a closed origin vocabulary,
  including `orca-runtime`, and rejects unknown or malformed provenance
  origins before registry generation.

### Changed

- Cross-host promotion now requires one build from a clean, exactly tagged
  commit, recorded wheel and source-distribution SHA-256 digests, and
  installation of those same artifacts instead of rebuilding an existing
  version on each host.

## [0.3.0] - 2026-07-23

### Added

- `agentbridge state prune`, with a read-only default plan and explicit
  `--yes` apply mode, bounds immutable marketplace builds and managed Skill
  backups through optional `[bridge.retention]` limits. It pins the published
  build, excludes Instruction backups, safely unlinks terminal symlink
  snapshots, and fails closed before every deletion when state shape,
  ownership, integrity, path ancestry, or identity is unsafe.
- `doctor` now performs the same read-only marketplace schema and ownership
  preflight used by registration and reports absent, owned, foreign, malformed,
  undecodable, timed-out, or cross-platform-skipped registry state.
- `agentbridge sync-skills` applies only reviewed standalone Skill changes,
  while failing closed on full-plan conflicts or pending non-Skill mutations,
  preserving plan TOCTOU verification, and never rendering or registering
  other components. Converged runs require no confirmation. Switching from a
  Bridge-owned symlink installation to `link_mode = "copy"` now performs a
  checked, staged migration with a managed marker and retained link backup;
  interrupted multi-Skill migrations can resume only from fully matching
  managed copies. Skill creates use a per-action durable ownership checkpoint,
  no-change runs reconcile stale Skill state after completed removals, and copy
  updates create and verify a non-destructive final backup snapshot before a
  same-filesystem destination swap installs the staged replacement. Managed
  copy removals use the same snapshot-first retention model.
  Both paths revalidate the live destination after snapshot creation, and a
  partially deleted removal swap is recovered only through a newly verified
  restore staged from the retained backup.

- An `instructions` component (catalog ADR-5) bringing always-loaded policy
  files under the Bridge: `catalog/instructions/<bundle>/{claude-code,codex}/`
  overlays deploy file-by-file to overlay-relative paths below the target
  `config_home`, gated by a per-product destination allowlist (Claude Code:
  `CLAUDE.md`, `rules/**`, `agents/**`, `commands/**`; Codex: `AGENTS.md`,
  `agents/**`). Each destination file has exactly one owning bundle (two
  bundles shipping one relpath for one product is a validation error), the
  Bridge never merges or concatenates, and an existing unmanaged destination
  file conflicts even when its content matches. Sources must be non-empty
  UTF-8 without BOM; content identity normalizes CRLF/CR to LF. Delivery
  reuses the standalone link/copy machinery at file granularity with a
  per-target `instructions.json` ownership record, retained backups, safe
  deselection, `ResolvedInventory.instructions_for_target` governance gating
  in `required` mode, and `AGENTBRIDGE-MANAGED.json` provenance markers on
  managed instruction directories (root-level single files carry no marker).

- Governance core (`catalog/governance/*.toml` manifests as source of truth,
  ADR-1 capability axes, `GovernanceFinding` diagnostics) with `registry
  generate` writing a byte-deterministic `catalog/registry.json` and `registry
  check` gating drift. The active mode is the committed
  `catalog/governance/policy.toml` (`audit` and `required` implemented).
- `required` governance mode: a `ResolvedInventory` derived from the manifests
  gates which Skills deploy and which hooks render into each product's plugin,
  by deployable lifecycle and matching `[[targets]]`. Quarantining or removing
  a capability in the ledger retracts it on the next reconcile.
- `migrate-skills` dry-run/apply workflow for importing multiple existing Skill
  roots by priority, deduplicating portable text line endings, retaining
  divergent variants, repairing explicitly approved legacy frontmatter, and
  generating content-free HADS Markdown and JSON reports.
- Discovery-root redirect diagnostics for symlinks, junctions, and directory
  reparse points.
- Doctor validation and `--version` probing for the exact configured or
  PATH-selected product executable.
- Single-writer/multiple-passive-consumer support for installations sharing one
  physical Skill discovery root.
- End-to-end Windows, Linux, and WSL onboarding documentation.

### Changed

- Codex marketplace discovery supports both the absolute `root`-only local
  entry observed in CLI 0.144.4 and the expanded, matching
  `marketplaceSource` entry observed in 0.144.6. Product JSON and executable
  version output are decoded as strict UTF-8 rather than the host locale.
- Default Claude homes remove any inherited `CLAUDE_CONFIG_DIR`; command plans,
  JSON, copyable previews, and internal registration all model that removal,
  while custom homes still receive the reviewed value.
- A target `executable` now selects the reviewed product CLI for Plugin/Hook
  preflight and registration as well as Schedules.
- Skill validation accepts wrapped YAML `description` values commonly found in
  installed Skills.

### Security

- Retention rebuilds the complete reviewed plan under an exclusive lock and
  revalidates inode/device/timestamps, ownership markers, content digests, and
  real ancestors immediately before descriptor-anchored deletion of only
  Bridge-generated entries. Platforms without that safe primitive fail closed.
- Skill migration never mutates source roots; refuses overlapping or redirected
  catalog, conflict, and report outputs; verifies retained variants on rerun;
  bounds each Skill to 100 MiB before reading; excludes transient bytecode/cache
  artifacts; materializes only contained regular-file links; escapes untrusted
  report text; and reports secret rule/file matches without matched values.
- `migrate-skills --json` now emits one JSON document for dry runs, applies, and
  no-op report refreshes.

## [0.2.0] - 2026-07-14

### Added

- Independently selectable `settings` component with product-native canonical
  fragments for Codex `config.toml` and Claude Code `settings.json`.
- Conflict-aware Settings reconciliation by explicit leaf, including
  target-scoped value digests, drift detection, safe deselection, atomic writes,
  and preservation of unrelated local values.
- Comment-preserving Codex TOML patches and structural Claude JSON patches.
- Independently selectable `schedules` component with strict five-field cron,
  IANA timezone, target-relative working directory, bounded timeout, and prompt
  schema.
- Immutable per-target Schedule snapshots and direct manual execution through
  `agentbridge schedule run`.
- Idempotent minute ticks with a short target minute-claim lock, no
  missed-minute replay, and shell-free product CLI invocation with prompts on
  standard input.
- Ownership-aware current-user crontab heartbeat on Linux and namespaced
  Windows Task Scheduler heartbeat, reconciled through `agentbridge register`.
- Optional per-target Schedule vendor executable override, with validated
  absolute-path discovery at registration when omitted.
- Runtime dependencies on `tomlkit` for Codex Settings preservation and native
  Windows `tzdata` for IANA Schedule timezones.
- Architecture decisions for owned-leaf Settings and host scheduler adapters.

### Changed

- The canonical catalog and component selection model now cover Skills,
  Plugins, Hooks, Settings, and Schedules.
- `apply` also reconciles Settings and publishes Schedule snapshots;
  `register` also reconciles host scheduler heartbeats.
- Minute claiming now releases its target lock before vendor execution and uses
  a separate per-Schedule run lock, allowing later minutes and other Schedules
  to proceed without overlapping the same Schedule name.
- Windows heartbeat tasks use `MultipleInstancesPolicy=Parallel` and
  `ExecutionTimeLimit=PT0S`; canonical Schedule timeouts bound vendor processes.
- Target identity cleanup with `components = []` now reconciles all five
  component classes before a target is renamed, moved, disabled, or deleted.
- Schedule prompt discovery normalizes CRLF and lone CR line endings to LF so
  equivalent Windows and POSIX checkouts produce the same immutable snapshot.

### Security

- Reject unmanaged or drifted Settings leaves instead of adopting or
  overwriting them, even when an unowned current value equals the desired value.
- Store Settings ownership as paths and digests without retaining unrelated
  local values or full product-file backups.
- Constrain Schedule worktrees beneath target user homes and prohibit
  catalog-defined environment variables or permission-bypass flags.
- Protect scheduler create/update/removal with target-scoped markers, content
  digests, ownership state, and stale-plan checks.
- Resolve Windows Task Scheduler through the WinAPI-reported System32 path and
  exclude the current directory and relative entries from unattended product
  CLI discovery; show all resolved heartbeat paths before confirmation.
- Restrict new ownership state, Schedule snapshot/runtime state, and new
  Settings files to private POSIX modes; document that Windows confidentiality
  depends on inherited ACLs rather than POSIX mode bits.
- Document the fail-closed crash window between successful external mutation
  and its ownership-state write; automatic adoption and rollback remain out of
  scope.
- Keep Codex and Claude Desktop scheduler databases, Claude loop sessions, and
  Remote Routine cloud state outside the synchronization boundary.

## [0.1.0] - 2026-07-14

### Added

- Initial cross-platform bridge for selectively sharing skills, plugins, and
  hooks with Codex and Claude Code.
- Canonical catalog layout with common, Codex, and Claude Code plugin overlays.
- Safe greeting skill and event-name-only audit hook examples.
- Immutable content-addressed marketplace builds published through a stable,
  integrity-checked local marketplace path.
- Target-scoped ownership records for standalone Skills and bridge-registered
  Plugins/Hooks, bound to product, platform, and managed roots.
- Skill deselection reconciliation, managed-copy drift detection, retained copy
  backups, and safe recorded-symlink removal.
- Plugin/Hook registration reconciliation with Claude marketplace and Plugin
  refresh commands.
- Custom Claude `config_home` Skill destinations and target-specific POSIX or
  PowerShell command previews.
- Plan review items for Hook handlers and Plugin MCP command/URL declarations.
- Linux beta Claude Code Desktop compatibility, with Local/SSH Plugin support
  distinguished from unsupported Remote (cloud)/WSL sessions.
- Orphan target-state diagnostics and a documented empty-component reconciliation
  workflow before target identity changes.
- Marketplace-source relocation reconciliation and cross-host registration-command
  suppression.
- Fail-closed marketplace-source ownership preflight before all product
  registration commands, including initial add/refresh and safe partial-retry
  handling.
- Staged Skill-root handoff and target-scoped ownership proof, preventing
  physical-path aliases, Windows case variants, canonical links, or copy markers
  from being adopted by another target.

### Security

- Reject catalog path escapes, broken symlinks, special filesystem nodes,
  directory symlinks, Windows device names, nested Windows-incompatible names,
  reserved managed-copy/foreign Plugin metadata, portable cross-overlay output
  collisions, conflicting overlays, and corrupted published marketplace snapshots.
- Block `apply` and `register` when enabled-target ownership records become
  orphaned instead of guessing a new owner.
- Require matching strict SemVer in both product Plugin manifests and
  `hooks/.version` for generated Hook packages; changed packages overlapping the
  current published snapshot require strictly higher precedence.
- Exclude raw filesystem mode bits from portable content identity and document
  that executable permissions are not preserved across targets.
- Normalize Windows extended-path symlink identities and fail closed when
  physical overlap checks encounter looped, broken, or unreadable ancestors.
