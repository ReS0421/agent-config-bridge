# Agent Config Bridge

One canonical catalog for Skills, Plugins, Hooks, Settings, Schedules,
Instructions, and MCP servers across:

- Codex CLI and Codex Desktop
- Claude Code CLI and Claude Code Desktop
- native Windows, Linux, and WSL-accessible homes

Agent Config Bridge does not pretend the products use identical formats. Skills
can usually be shared directly. Plugins and Hooks are rendered into
product-specific packages, Settings are merged into public product files by
owned leaf, Schedules are executed through host schedulers and product CLIs,
and Instructions are per-product policy files linked or copied file-by-file
into the product configuration home. A reviewed Codex Markdown instruction can
also be projected deterministically into a developer-instructions-only profile
without replacing Codex's base system instructions. User-scope MCP servers are
declared once and delivered as owned Codex `config.toml` leaves or as explicit
`claude mcp` registrations. All seven component classes still come from one
version-controlled catalog.

> **Status: alpha.** The safety model and core workflow are implemented, but product schemas continue to evolve. Always review `agentbridge plan` before applying or registering anything.

## Why this exists

Codex and Claude Code increasingly share the Agent Skills layout and similar plugin/hook concepts, but their discovery roots, manifests, marketplace files, caches, trust flows, and lifecycle events differ. Environment-specific homes such as `CODEX_HOME` make a directory-only symlink strategy brittle.

Agent Config Bridge separates four concerns:

1. **Canonical source** — one Git repository containing reviewed Skills, Plugin
   overlays, Hook bundles, product-specific Settings fragments, and portable
   Schedule definitions.
2. **Rendering** — separate Codex and Claude Code packages in immutable,
   content-addressed builds, plus immutable per-target Schedule snapshots.
3. **Installation** — conflict-aware links or managed copies for standalone
   Skills and owned-leaf Settings patches.
4. **Registration** — explicit product CLI registration for Plugins/Hooks and
   an ownership-aware host heartbeat for Schedules.

It never shares auth tokens, session databases, caches, logs, trust stores, or an entire product configuration home.

## Current capabilities

- Strict TOML configuration with global and per-target component selection
- Read-only `validate`, `plan`, and `doctor` commands
- Linux symlinks and a safe Windows copy fallback (`link_mode = "auto"`)
- Target-scoped ownership records for standalone Skills, Settings leaves,
  bridge-registered Plugins/Hooks, and host scheduler heartbeats
- Drift detection, deselection reconciliation, and retained backups for managed
  Skill copy updates/removals
- A visible `AGENTBRIDGE-MANAGED.json` provenance marker at every deployed
  skill root, so humans and agents inspecting the directory can tell it is a
  managed projection of the catalog rather than an accidental duplicate
  (written by `apply`, checked by `doctor`)
- A governance core (hand-authored `catalog/governance/*.toml` manifests as
  source of truth, ADR-1 capability axes, `GovernanceFinding` diagnostics) with
  `registry generate` writing a byte-deterministic committed
  `catalog/registry.json` and `registry check` gating drift; the active mode is
  the committed `catalog/governance/policy.toml` (audit implemented)
- An `instructions` component (ADR-5 in the catalog repo) deploying always-on
  policy files from per-product bundle overlays to a strict destination
  allowlist (Claude Code: `CLAUDE.md`, `rules/**`, `agents/**`, `commands/**`,
  `model-instructions/*.md`; Codex: `AGENTS.md`, `agents/**`,
  `model-instructions/*.md`, and declared generated `<name>.config.toml`
  profiles) with per-file single ownership, no render-time merging,
  newline-normalized drift detection, and
  `AGENTBRIDGE-MANAGED.json` markers on managed instruction directories
- Deterministic `instructions generate` and strictly read-only
  `instructions check` commands for Codex profiles whose only TOML data key is
  `developer_instructions`; normal validation and planning reject missing,
  stale, malformed, or undeclared profile outputs. A deployed managed COPY may
  preserve only a closed, typed Codex runtime suffix (model preferences,
  project trust, Hook state, and TUI metadata); Bridge never creates or edits
  those entries
- A `gemini` product for Google's Antigravity CLI (`agy`,
  [ADR-0010](docs/adr/0010-add-antigravity-gemini-product.md)) with the
  `instructions`, `hooks`, and `mcp` components only: `GEMINI.md`, a
  target-local hook plugin under `<config_home>/plugins/`, and owned
  `mcpServers.<name>` entries in `<config_home>/mcp_config.json`. agy reads
  Skills from the Codex projection at `~/.agents/skills`
- Canonical Codex Skill destination: `~/.agents/skills`
- Claude Code Skill destination: `~/.claude/skills`
- Dual plugin source overlays with `.codex-plugin/plugin.json` and `.claude-plugin/plugin.json`
- Product-specific local marketplace catalogs backed by immutable builds and
  published at `<state_dir>/marketplace`
- Shared hook bundles packaged as a synthetic plugin instead of overwriting user settings
- Product-specific Codex `config.toml` and Claude Code `settings.json`
  fragments merged by explicit owned leaf, preserving unrelated local values
- An `mcp` component ([ADR-0009](docs/adr/0009-register-mcp-servers-by-owned-entry.md))
  with one product-neutral `catalog/mcp/<name>/server.toml` per user-scope
  server: Codex receives owned `mcp_servers.<name>` leaves during `apply`,
  Claude Code receives `claude mcp add-json/remove --scope user` commands during
  `register`, `mcp adopt` hands over existing entries that exactly equal
  their declaration, and `mcp release` hands ownership back; the schema has no
  field for secret values, and common token shapes in free-text fields are
  rejected
- Portable five-field cron definitions with IANA time zones, per-target
  immutable snapshots, overlap protection, and manual-run support
- One target-scoped, once-per-minute heartbeat in the Linux user crontab or
  Windows Task Scheduler; the heartbeat evaluates all due canonical Schedules
- Registration-time discovery or an optional per-target override pins the
  product CLI to an absolute executable path for unattended runs
- Explicit `register` command that refreshes and reconciles bridge-managed
  marketplace installations and host scheduler heartbeats
- POSIX and copyable PowerShell command previews according to target platform
- Catalog validation for every nested Windows path component, with only
  contained file symlinks accepted
- Conservative multi-root Skill migration with deterministic priority,
  conflict retention, secret-pattern scanning, legacy frontmatter repair, and
  HADS Markdown plus JSON reports

## Install for development

```bash
git clone https://github.com/ReS0421/agent-config-bridge.git
cd agent-config-bridge
uv sync --extra dev
uv run agentbridge --help
```

The runtime supports Python 3.11+, uses PyYAML for Skill metadata, and uses
`tomlkit` for comment-preserving Codex Settings edits. Native Windows also
installs `tzdata` so IANA Schedule timezones do not depend on a system timezone
database. `uv` is used for reproducible development, but the package can also
be installed with `pipx` or `pip`.

## Quick start

Create a new bridge catalog:

```bash
agentbridge init
agentbridge validate
agentbridge plan
```

`init` enables schedules on Linux and Windows. On macOS it creates the
`catalog/schedules` directory but leaves schedules out of both targets.

Or migrate existing user Skill roots into a private canonical catalog before
configuring targets:

```bash
agentbridge migrate-skills \
  --source linux-agents="$HOME/.agents/skills" \
  --source windows-agents=/mnt/c/Users/USER/.agents/skills \
  --catalog /mnt/c/Users/USER/AgentConfig/catalog \
  --conflicts /mnt/c/Users/USER/AgentConfig/conflicts \
  --report /mnt/c/Users/USER/AgentConfig/reports/skill-migration.md
```

The command is read-only unless `--yes` is supplied. Its `.md` report must stay
outside every source, the catalog, and the conflict store; `--json` produces one
machine-readable document. Review retained conflicts and license/provenance
before applying the migrated catalog. See the
[Windows, Linux, and WSL onboarding guide](docs/onboarding.md) for the complete
workflow and four-root migration example.

Add canonical artifacts below `catalog/`. If an Instruction bundle declares
Codex profiles, generate and drift-check those committed projections before
normal validation:

```bash
agentbridge instructions generate -c agentbridge.toml
agentbridge instructions check -c agentbridge.toml
agentbridge validate
agentbridge doctor
agentbridge plan
```

`instructions generate` is the one Catalog-writing command in this sequence. It
atomically creates or updates only declared profile outputs and refuses symlink
destinations. `instructions check`, `validate`, `doctor`, and `plan` do not
repair output drift. Commit the canonical Markdown, descriptor, and generated
profile together.

Apply standalone Skill links/copies, merge selected Settings, publish the local
marketplace, and render per-target Schedule snapshots:

```bash
agentbridge apply --yes
```

`apply` records the standalone Skills, Instruction files, Settings leaves, and
Codex MCP server leaves it manages and prints the product and host commands
needed to activate rendered Plugins, Hooks, Schedules, and Claude Code MCP
servers.

For automation that must update only standalone Skills, use the fail-closed
skill-only command:

```bash
agentbridge sync-skills -c agentbridge.toml --yes
```

`sync-skills` still builds and rechecks the complete plan. It refuses to write
when any component conflicts or when Plugins, Hooks, Settings, Schedules,
Instructions, or Codex MCP servers have a pending create, update, or removal.
It never renders those components and never runs registration commands. A converged run does not ask
for confirmation. When `link_mode` changes from `symlink` to `copy`, a
still-matching Bridge-owned Skill link is atomically replaced by a marked copy
and the prior link is retained in the backup tree; changed or unowned links
remain conflicts. If a multi-Skill migration stops after installing only some
copies, the next plan resumes copies whose ownership marker and installed,
current, and canonical source digests all still match. Each new Skill is
recorded in ownership state before its filesystem create, then that checkpoint
is rolled back if the create fails; an abrupt stop therefore leaves durable
evidence for any completed or pending create. Even a no-change invocation
revalidates the full plan and reconciles Skill ownership/provenance, allowing a
previously completed removal to clear stale state without prompting. Copy
updates first create and verify a non-destructive final backup snapshot. Only
after revalidating the live destination do they swap it aside on its own
filesystem, atomically install the staged copy, and remove the redundant swap.
Managed-copy removals use the same snapshot-and-revalidate rule. If removing
the local swap partially fails, the Bridge reconstructs and verifies the prior
destination from the retained backup through a fresh same-filesystem staging
path; it never restores the damaged swap or consumes the only verified backup.

Generated marketplace builds and managed Skill backups expose bounded retention
planning:

```bash
agentbridge state prune -c agentbridge.toml --json
agentbridge state prune -c agentbridge.toml --yes --json
```

Planning is byte-preserving and reports retention candidates. A blocker-bearing
plan exits with status 1 without entering apply. Otherwise `--yes` captures each
POSIX Skill backup directory candidate into private Bridge state, verifies its
device, inode, inode generation, and marker-inclusive digest after the move, and
deletes only verified captures
([ADR-0008](docs/adr/0008-generation-bound-retention-capture.md)).

Deletion needs a passing capability probe: Linux on `x86_64` or `aarch64`,
symlink-safe descriptor-relative `rmtree`, a working `FS_IOC_GETVERSION` and a
readable mount ID for the backups root, an `ext2`/`ext3`/`ext4` state
filesystem, and a private `retention/` tree on the same device. On any other
host or filesystem (for example `tmpfs`, `xfs`, `btrfs`, or WSL `9p`/drvfs),
every Skill backup candidate is deferred. Marketplace builds, terminal symlink
snapshots, native Windows candidates, and snapshots changed in the last 15
minutes are also reported as `deferred`, each with a `reason_code`, and kept.
Deferrals never make `--yes` fail.

`--yes` exits with status 0 and `applied: true` only when the final plan has no
deletion candidates and no blockers, so `converged` is then `true`. Any other
apply exits with status 2 and prints `applied: false` and `error`, together with
what the run deleted, restored, or quarantined. That covers:

- a capture that no longer matches, which is restored or quarantined;
- a kept snapshot of the same group that changed or disappeared;
- a backup ancestor that went missing or was redirected;
- a busy capture rename;
- a mount found in a verified capture, which is quarantined;
- recovery that quarantined an interrupted capture;
- recovery that restored an interrupted capture while other candidates or
  blockers remain. A lone restored capture is usually deferred by the
  quiescence window, so that run exits with status 0 and lists it in `restored`
  and `recovered`.

The next run then reviews a fresh plan. No backup/build marker migration is
performed. The currently published marketplace build remains pinned, and
Instruction backups remain outside this retention policy.

Registration remains deliberately separate:

```bash
agentbridge register --target local-codex --yes
agentbridge register --target local-claude-code --yes
```

Omit `--target` to reconcile every enabled target for the current operating
system; targets for another OS are left for registration on that OS. For a
Claude Code target with `mcp` selected, `register` runs the reviewed
`claude mcp add-json/remove --scope user` commands, re-reading the user config
before each one, and records ownership after each successful command.

Existing MCP entries that were configured by hand are unowned conflicts. Hand
them over without recreating them:

```bash
agentbridge mcp adopt -c agentbridge.toml --json   # read-only preview
agentbridge mcp adopt -c agentbridge.toml --yes
```

Adoption records ownership only for unowned entries whose values exactly equal
the rendered declaration and never changes product configuration; mismatches
are listed, exit with status 1, and stay conflicts until fixed by hand. On Codex
the only key allowed besides the declared leaves is the `tools` approval table.

To hand an owned server back, or to unblock an owned entry that is missing or
was changed by hand, forget its ownership without touching product
configuration:

```bash
agentbridge mcp release -c agentbridge.toml --name github --json   # preview
agentbridge mcp release -c agentbridge.toml --name github --yes
```

`doctor` reports pending Claude MCP registration as the warning
`mcp.pending-registration` and extra unowned keys in an owned Codex server table
as `mcp.unowned-keys`; ownership is recorded in
`state_dir/targets/<target>/mcp.json`. For a
target with `schedules` selected, `register` installs or updates one heartbeat
in that host's current-user scheduler. Run one published Schedule immediately
without changing its cadence with:

```bash
agentbridge schedule run --target local-codex --name daily-review
```

Run registration from the target operating system. A WSL process may render a
Windows target, but `plan` omits registration commands when the current host and
target platforms differ so Linux paths are never presented as copyable native
Windows commands.
The catalog stays canonical; host-specific TOML files may use different native
paths while pointing at that same catalog. Keep `state_dir` host-local at a
stable path—do not share one operational state directory between native Windows,
WSL, and Linux processes.

Use `agentbridge register`, rather than running the printed product commands by
hand, when you want later deselection to be reconciled automatically. Manual
commands bypass the bridge ownership record.

## Configuration

```toml
schema_version = 1

[bridge]
catalog = "./catalog"
state_dir = "./.agentbridge"
link_mode = "auto" # auto | symlink | copy
# On Linux and Windows, add "schedules" to match the defaults from init.
components = ["skills", "plugins", "hooks", "settings", "instructions", "mcp"]

[bridge.retention]
marketplace_builds = 20
skill_backups = 3

[[targets]]
name = "local-codex"
product = "codex"
platform = "auto" # auto | linux | windows | macos
user_home = "~"
# executable = "/absolute/path/to/codex" # optional product CLI override
surfaces = ["cli", "desktop"]
enabled = true

[[targets]]
name = "local-claude-code"
product = "claude-code"
platform = "auto"
user_home = "~"
components = ["skills", "hooks", "settings"] # optional target override
surfaces = ["cli", "desktop"]
enabled = true

# Antigravity CLI (agy). Skills, settings, plugins, and schedules are rejected.
# [[targets]]
# name = "local-gemini"
# product = "gemini"
# platform = "auto"
# user_home = "~"
# components = ["instructions", "hooks", "mcp"]
# enabled = true
```

`config_home` is optional and defaults to `<user_home>/.codex`,
`<user_home>/.claude`, or `<user_home>/.gemini/config`. Keep it explicit for nonstandard runtimes. For Claude
Code, standalone Skills are projected to `<config_home>/skills`, so a custom
`CLAUDE_CONFIG_DIR` layout is honored. For Claude's default
`<user_home>/.claude` home, Bridge removes any inherited `CLAUDE_CONFIG_DIR`
because setting it would select a nested `<user_home>/.claude/.claude.json`
profile; custom homes set the reviewed value explicitly.
Relative catalog and state paths resolve from the TOML file. The loader keeps
the catalog and generated state physically isolated from enabled product homes
and Skill discovery roots. Product homes must also remain disjoint from other
targets' discovery roots; Claude Code's own `<config_home>/skills` relationship
is the intended exception. Multiple installations may consume the same physical
Skill root when at most one selects `skills`; every other target must exclude
that component. A previous Skill ownership record remains a write claim until its
target completes cleanup, so handoffs still require two separate reconciliations.
Isolated sibling directories under one `user_home` remain valid.
A `gemini` target's `config_home` must equal `<user_home>/.gemini/config`;
config loading rejects any other value, so isolate a separate agy installation
with its own `user_home`. A `gemini` target has no Skill root: agy reads Skills
from `~/.agents/skills`, which a Codex target on the same platform projects
(`doctor` warns with `skills.gemini-projection` when a skill targeted at
`gemini` is missing there).
`doctor` warns when a declared Skill discovery root, or one of its existing
parents, is redirected through a symlink, junction, or directory reparse point.
Validation and planning still use the effective physical path for isolation and
ownership checks. Standalone Skill links below the discovery root do not trigger
this warning.

The optional target `executable` selects the Codex or Claude Code CLI used by
Plugin/Hook registration, its marketplace ownership preflight, and Schedules.
An explicit path is normalized to an absolute host path (`user_home` is the base
for a relative value), then must resolve to a real file. Linux requires it to be
executable; Windows requires a native `.exe` or `.com` launcher. Without an
override, Plugin/Hook registration preserves the normal bare `codex` or
`claude` PATH lookup. Schedule registration separately resolves only absolute
non-CWD `PATH` entries and pins that validated path in the heartbeat. Later
Schedule ticks therefore do not depend on cron or Task Scheduler `PATH` lookup.

See [examples/bridge.toml](examples/bridge.toml) for a working selective-sharing example.

## Canonical catalog layout

```text
catalog/
├── skills/
│   └── hello/
│       └── SKILL.md
├── plugins/
│   └── hello-shared/
│       ├── common/                 # shared skills, scripts, assets
│       ├── codex/                  # Codex overlay
│       │   └── .codex-plugin/plugin.json
│       └── claude-code/            # Claude Code overlay
│           └── .claude-plugin/plugin.json
├── hooks/
│   ├── .version                 # version of the generated hook plugin
│   └── audit-event/
│       ├── common/
│       │   ├── hooks.json       # common event/handler subset
│       │   └── scripts/
│       ├── codex/               # optional additions
│       └── claude-code/         # optional additions
├── settings/
│   └── shared-defaults/
│       ├── codex/config.toml    # Codex-native fragment
│       └── claude-code/settings.json
├── schedules/
│   └── daily-review/
│       ├── schedule.toml        # cron, timezone, worktree, timeout
│       └── PROMPT.md            # prompt passed on standard input
├── mcp/
│   └── browser/
│       ├── server.toml          # transport, command/url, pin, access
│       └── README.md            # optional
└── instructions/
    └── global-policy/
        ├── projections.toml       # generated Codex profile declarations
        ├── claude-code/         # optional product overlay (no common/)
        │   ├── CLAUDE.md
        │   └── rules/git-workflow.md
        ├── codex/
        │   ├── AGENTS.md
        │   ├── model-instructions/team-lead.md
        │   └── team-lead.config.toml # generated; never hand-edit
        └── gemini/
            └── GEMINI.md          # delivered as <config_home>/GEMINI.md
```

Gemini (Antigravity CLI) hook artifacts use their own document, never a
translation of `common/` or another product's file:

```text
hooks/<hook>/gemini/hooks.json     # regular file: {"<hook>": {"<Event>": [handlers]}}
hooks/<hook>/gemini/scripts/       # optional; must be a real directory
```

Scripts install at
`<config_home>/plugins/agent-config-bridge-hooks/scripts/<hook>/<file>`.

The document has exactly one group, named after the hook. Its events come from
the six documented agy events (`SessionStart`, `PreToolUse`, `PostToolUse`,
`PreInvocation`, `PostInvocation`, `Stop`). Handlers are `command` handlers
with only `type`, `command`, and a finite positive `timeout`. Commands must
not use a plugin-root variable (agy is not documented to set one) or contain
control characters. agy's working directory is the workspace, so commands must
use absolute or `$HOME`-based paths such as
`$HOME/.gemini/config/plugins/agent-config-bridge-hooks/scripts/<hook>/<file>`
(stable because `config_home` is fixed) and call an interpreter explicitly
(`sh`, `python3`), since the plugin digest does not cover file modes. The agy format is
not the Codex or Claude Code hook format and is never derived from it.

An MCP manifest that declares `env_vars` or `bearer_token_env_var` cannot
target a `gemini` target; `http` renders as `serverUrl` and `stdio` as
`command`/`args`.

Instruction bundles have no `common/` overlay and are never merged: each
destination file below the product configuration home has exactly one owning
bundle, and an existing unmanaged destination file is a conflict even when its
content matches. Sources must be non-empty UTF-8 without BOM; content identity
normalizes CRLF/CR to LF so a line-ending-only difference never reads as drift.

`projections.toml` has the exact top-level schema below. Each entry has only
`name` and `source`; names are portable lowercase kebab-case and sources are
real, non-symlink, direct `codex/model-instructions/*.md` files:

```toml
schema_version = 1

[[codex_profiles]]
name = "team-lead"
source = "codex/model-instructions/team-lead.md"
```

The generated `codex/team-lead.config.toml` contains comments plus exactly one
TOML data key, `developer_instructions`, whose parsed value equals the
LF-normalized Markdown source including its trailing newline. The source digest
comment and bytes are deterministic. `projections.toml` is metadata and is
never deployed. The generated profile is deployed to
`<config_home>/team-lead.config.toml` through the existing Instruction
ownership and backup lifecycle. Codex's base `<config_home>/config.toml` is
never a permitted Instruction destination. Because checking is intentionally
byte-strict, the Catalog's Git attributes must materialize generated
`codex/*.config.toml` profiles with LF endings on every platform.

The deployed managed COPY may later gain a product/user-owned runtime suffix.
After finding the recorded newline-normalized managed prefix with incremental
hashing, Bridge validates the complete TOML boundary and only these optional
suffix fields:

| Runtime field | Accepted representation |
| --- | --- |
| `model`, `model_reasoning_effort`, `plan_mode_reasoning_effort` | Nonblank strings; no model/effort enum is inferred |
| `projects.<identifier>` | Exactly `trust_level = "trusted"` or `"untrusted"` |
| `hooks.state.<identifier>` | Required lowercase `sha256:<64 hex>` `trusted_hash`, optional boolean `enabled` |
| `tui.model_availability_nux.<identifier>` | Nonnegative integer, never boolean |

Identifiers are nonblank strings; identifiers and scalar strings cannot contain
C0/C1 controls. If Hook state is present, the literal `[hooks.state]` header
must still begin at column zero on its own line without a trailing comment.
Model preferences may precede this header. Duplicate keys, malformed TOML,
unknown fields/nested leaves, commands, MCP, approval/sandbox settings, or a
changed managed prefix remain conflicts. This exception never applies to
other Instructions, base config, symlinks, or unmanaged destinations.

A no-op never rewrites the profile or changes its recorded managed digest.
Update, backup, and deselection retain validated suffix bytes exactly, including
comments, CRLF formatting, and an existing `enabled = false`. Bridge neither
creates nor edits preferences/trust, copies them into Catalog, synchronizes
them across targets, nor treats representation validation as approval or proof
of authority. See [ADR-0007](docs/adr/0007-preserve-codex-profile-hook-trust-state.md).
On POSIX, apply creates profile copies as `0600`, repairs legacy
managed profile modes through a reviewed update, and tightens the retained
profile backup to `0600`; Windows relies on user-private inherited ACLs rather
than POSIX mode bits.

`common/` is copied into each package, followed by only that product's overlay.
Overlay files must be identical or non-overlapping; conflicting target files
fail rendering. Hook event arrays from `common/` and the selected product
overlay are additive. The bridge does not translate hook semantics between
products, so catalog authors must put only truly portable declarations in
`common/hooks.json`. Structural validation type-checks the known optional
handler fields `commandWindows`, `additionalContextLimit`, `statusMessage`, and
`async` without claiming that every target product/version implements their
behavior; in particular, accepting a boolean `async` field is not an
asynchronous-execution guarantee.

Rendered packages are separated by product under the immutable path
`<state_dir>/builds/<digest>/plugins/{codex,claude-code}/`. An
integrity-checked copy is published at the stable `<state_dir>/marketplace` path
registered with product CLIs, and each product marketplace lists only the
components selected for that product. Before a new build, the renderer freezes
the exact selected Plugin/Hook trees. Planning derives both its marketplace
digest and human review strings from one such snapshot, with `command` and
`commandWindows` shown as distinct review items. Every frozen snapshot is
materialized privately and checked under the normal Hook, Plugin manifest, and
artifact-tree Catalog contracts. Apply/register freeze again, require the
validated bytes to match that reviewed digest, and render only from the
matching snapshot. The normal post-render catalog rediscovery remains an
additional staleness check. Do not edit either generated location.

Plugin manifests must use strict SemVer and the Codex and Claude Code versions
for a canonical plugin must match. If any rendered plugin content changes, bump
that version in both manifests. Hook catalogs with content require a strict
SemVer in `catalog/hooks/.version`; bump it whenever the generated hook package
changes. When a package exists in both the current published snapshot and its
replacement, its new SemVer precedence must be strictly higher if the rendered
content changed. This is a cache-safety check against the current snapshot, not
a permanent release history.

Raw filesystem permission bits are not part of catalog, copy, overlay, or
marketplace identity. The bridge therefore does not promise that an executable
bit authored on one filesystem survives another OS or checkout. Prefer an
explicit interpreter in Hook/MCP commands (for example, `python script.py`) and
product manifest metadata instead of relying on ambient file mode.

Settings deliberately have no `common` cross-product document. Every catalog
bundle contributes its native fragment for a target's product; mappings are
containers and arrays are atomic leaf values. An existing unowned leaf is a
conflict even when it already equals the desired value. The bridge removes a
deselected leaf only while its current digest still proves bridge ownership.
Unrelated local settings remain in place, and Codex TOML comments are
preserved. The bridge never manages credentials, `~/.claude.json`, managed
policy, or whole product homes.

An MCP server bundle contains `server.toml` and an optional `README.md`. The
manifest is product-neutral and strict; unknown keys are errors, so the schema
has no field for environment values, headers, tokens, or product tuning keys:

```toml
schema_version = 1
transport = "stdio"                 # stdio | http
command = "npx"                     # stdio only
args = ["-y", "@playwright/mcp@0.0.78", "--headless", "--isolated"]
env_vars = []                       # stdio only; forwarded variable names
# url = "http://127.0.0.1:7337/mcp" # http only; no userinfo, query, fragment
# bearer_token_env_var = "TOKEN"    # http only; a variable name; https or loopback

[package]                           # supply-chain pin
ecosystem = "npm"                   # npm | pypi | binary | local | none
name = "@playwright/mcp"
version = "0.0.78"

[access]                            # reviewed scope, shown in plan reviews
mode = "read-write"                 # read-only | read-write
paths = []                          # may use {user_home}
```

An `npm` pin must appear in `args` as `<name>@<version>` and a `pypi` pin as
`<name>==<version>`; `none` is only for `http`. `{user_home}` is the only
placeholder and expands to the target's native home path. Each server needs a
governance manifest with `capability_kind = "tool"` and
`delivery = "mcp-registration"`. Codex receives `command`, `args`, and
`env_vars` (or `url` and `bearer_token_env_var`) as owned leaves; children such
as `mcp_servers.<name>.tools.*` approvals stay user-owned while the server is
declared and are removed together with the server table when it is deselected.
Claude Code receives
`{"type":"stdio","command":…,"args":…,"env":{"NAME":"${NAME}"}}` or
`{"type":"http","url":…}` with an `Authorization: Bearer ${NAME}` header. A
Settings fragment may not declare `mcp_servers`.

`command`, `args`, and `url` are free text that appears in plan reviews and
rendered commands. Parsing rejects common token shapes (for example `ghp_…`,
`sk-…`, `AKIA…`, JWTs), credential-named flags with a value such as
`--api-key=…` or `--token …`, and `NAME=value` in `command`, but this is a
heuristic: review every manifest before approving it.

A Schedule directory contains exactly `schedule.toml` and `PROMPT.md`. The
definition uses a strict five-field numeric cron expression, an IANA timezone,
a portable working directory relative to the target `user_home`, and an
optional bounded timeout. `apply` must run before `register` so the heartbeat
can consume a current immutable snapshot. See [Schedules](docs/schedules.md)
for the schema and lifecycle.

## Safety model

- `instructions check`, `validate`, `plan`, and `doctor` never write Catalog,
  Bridge, or product state. `doctor` invokes the
  selected product executable with `--version`, so review explicit executable
  paths as code before running it.
- Existing unmanaged destinations are conflicts, even when their content happens to match.
- A previously recorded Skill symlink is removed on deselection only while it
  still points to the recorded canonical source; links are never repointed or
  adopted automatically.
- A target with non-empty Skill ownership state reserves its physical Skill
  root even while `components = []`; another target may claim that root only
  after the old target completes an empty reconciliation.
- Copy mode updates only when the ownership marker matches and the installed digest has not drifted.
- Updated or deselected, unchanged managed copies are retained under the
  configured state directory.
- `state prune` is a byte-preserving dry run by default and never creates
  `retention/`. A blocker-bearing plan, including a mount inside a candidate,
  exits with status 1 without entering apply. Otherwise, `--yes` recovers
  interrupted capture runs and revalidates the plan under a lock. It deletes
  only Skill backup directories that were renamed into a private capture run
  and matched after the move on a non-reusable `(st_dev, st_ino,
  i_generation)` identity. Deferred entries are kept. A mismatch, a changed
  kept snapshot, a missing or redirected ancestor, a busy rename, or a
  quarantine exits with status 2 and `applied: false`, and so does a recovery
  that restores a capture while candidates or blockers remain.
- Marketplace builds are immutable and addressed by source digest; the stable
  published snapshot is integrity-checked before reuse or replacement.
- Settings update/remove only while each current value matches its target-scoped
  ownership digest; unrelated values are never backed up or copied into state.
- Plugin/Hook, Claude Code MCP, and host scheduler registration require
  separate confirmation.
- The Bridge never writes `~/.claude.json`. It reads the Claude user config only
  to check MCP entries; `register` refuses to remove an entry that changed after
  review or to add one that appeared after review, `mcp adopt` records
  ownership only for exact matches, and `mcp release` only forgets ownership.
- `register` removes only Plugins/Hooks recorded by an earlier bridge
  registration. Before any product registration commands it verifies that the product's
  bridge-named marketplace is absent, still at the recorded source, or already
  at the desired source after a partial retry; unrelated sources are refused.
- Scheduler registration replaces or removes only a target-scoped crontab block
  or Windows task whose ownership marker and digest remain intact.
- On POSIX, new ownership state, Schedule snapshots/runtime files, and newly
  created Settings files are restricted to user-private modes. Windows mode
  bits are not an ACL guarantee; place `state_dir` and product homes in a
  user-private ACL-protected location.
- Product runtime state and secrets are out of scope by design.
- `gemini` targets write only `<config_home>/GEMINI.md`,
  `<config_home>/plugins/agent-config-bridge-hooks/`, and owned
  `mcpServers.<name>` entries in `<config_home>/mcp_config.json`. The Bridge
  never writes `<config_home>/hooks.json` (Orca keeps an `orca-status` group
  there; `doctor` only reports whether that group exists), `<config_home>/AGENTS.md`,
  `~/.gemini/antigravity-cli/settings.json`, or `~/.gemini/GEMINI.md`.

Target `name` is the ownership-state identity. Before renaming or deleting a
target—or changing its product/home identity—keep the old identity, set
`components = []`, run both `apply` and `register` to reconcile its managed
Skills/Plugins/Hooks/Settings/Schedules/Instructions/MCP servers, and only then
change or remove the target. Otherwise the old `state_dir/targets/<name>` record becomes orphaned and
diagnostics report
that it cannot be reconciled automatically. `apply` and `register` then stop until
the old target identity is restored and reconciled; the bridge never adopts or
deletes orphan state by guesswork.

The same staged rule applies when replacing a target that refers to the same or
a nested physical Skill discovery root through normal spelling, a symlink alias,
or a Windows case variant. Reconcile the old target by itself, then remove or
disable it before enabling the replacement target. Discovery roots remain
exclusive even when a target does not select the `skills` component.

Plugin ownership also records the stable marketplace source. If the repository
or `state_dir` moves, `register` removes bridge-recorded installs and the old
marketplace entry before installing the same selection from the new path.

The generated `state_dir` is operational, non-secret bridge state: rendered
catalog content, small ownership records, and Skill backups. It contains no
auth/session/trust records by design. Keep secrets out of the canonical catalog,
because generated packages and backups reproduce catalog content.

Read [the security model](docs/security.md) before applying an untrusted catalog
or enabling unattended Schedules.

## Product limitations

- Plugin manifests are not interchangeable; keep both product overlays.
- Only the common command-hook schema should live in `common/hooks.json`. Use product additions for events or outputs with different semantics.
- Codex requires users to review and trust changed non-managed Hooks.
- Claude Code Desktop is available as a Linux beta as well as on Windows and
  macOS. Plugins work in Local and SSH sessions; Anthropic documents that they
  are unavailable in Remote (cloud) and WSL sessions.
- Large Skill catalogs can be shortened in initial model context; prefer repo-scoped Skills or Plugins to keep activation focused.
- Plugin caches are installation outputs. They are rendered or installed, never used as the canonical source.
- Host-managed Schedules do not appear in the Codex Desktop or Claude Code
  Desktop scheduler views. Codex scheduled tasks are web/Desktop-managed;
  Claude CLI loops are session-scoped, while Claude Desktop task cadence and
  Remote Routines are product-managed. The bridge does not copy or edit their
  private/native scheduler state.
- Scheduled prompts run fresh, non-persistent CLI invocations. They do not
  inherit a Desktop conversation, and missed minutes are not replayed.
- Windows Task Scheduler permits parallel minute heartbeats with no scheduler
  execution-time cap. A short minute-claim lock suppresses duplicate claims;
  a separate per-Schedule lock skips only a recurrence whose previous run is
  still active, while the Schedule's own timeout remains authoritative.
- Alpha releases do not provide an all-actions atomic transaction, an
  apply/register target lock shared with retention, automatic rollback,
  recovery logs, product
  capability inference, or full post-install validation. Doctor's selected-CLI
  `--version` probe is informational. Schedule ticks use a separate runtime
  lock.
- A process crash can occur after an external file, product registry, crontab,
  or Task Scheduler mutation succeeds but before its ownership-state write.
  The next run fails closed or reports a conflict; inspect the external state
  and reconcile explicitly rather than expecting automatic rollback.
- Symlink mode is live: editing canonical Skill content changes what the product
  sees without another `apply`.
- Product CLIs remain responsible for plugin caches, hook trust, permissions,
  and installation behavior. Running previewed commands manually does not update
  bridge ownership state.
- Only contained regular-file symlinks are valid catalog inputs. Directory
  symlinks, broken/escaping links, and nested Windows-incompatible names are
  rejected; managed Skill copy mode rejects all source symlinks.

See the full [compatibility matrix](docs/compatibility.md) and [architecture](docs/architecture.md).

## Development

```bash
uv run --extra dev ruff check .
uv run --extra dev ruff format --check .
uv run --extra dev mypy
uv run --extra dev pytest --cov=agent_config_bridge --cov-report=term-missing
```

Contributions are welcome. Start with [CONTRIBUTING.md](CONTRIBUTING.md) and record significant design changes as an ADR under [docs/adr](docs/adr/README.md).

## License

[MIT](LICENSE)
