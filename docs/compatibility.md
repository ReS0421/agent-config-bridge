# Compatibility

This document describes the implemented local projection targets and known
product boundaries as of 2026-07-23. Vendor behavior changes quickly. An alpha
bridge release validates its own catalog and generated-state invariants, but it
does not infer product capabilities or certify every vendor schema. `doctor`
does report the exact selected executable's `--version` output and, when Plugin
or Hook registration is relevant, performs a read-only marketplace ownership
preflight.

“Targeted” means the bridge can model the local filesystem home and generate
product CLI commands for that combination. It does not mean every component has
identical semantics or that the vendor product is generally available on that
operating system.

## Machine-readable plan contract

`agentbridge plan --json` emits a top-level JSON object with the integer
`schema_version` field. The current version is `1`; absence of that field is not
an implicit version. A downstream consumer must reject a missing, non-integer,
or unsupported version before interpreting any other field.

Version 1 contains these required top-level fields:

- `actions`: an array of read-only filesystem or rendering decisions. Each
  action includes `operation`, `disposition`, `component`, `target`, `name`,
  `source`, `destination`, `detail`, and the nullable provenance fields
  `source_id`, `source_digest`, and `link_mode`.
- `commands`: an array of structured product command hints. Each command
  contains `target`, `component`, an `environment` object, an
  `environment_unsets` array, an `argv` array, and a human-readable `reason`.
  Consumers must preserve both environment additions and removals when
  evaluating a command. `component` is an additive field: `plugins` for
  marketplace and Plugin/Hook package commands, `mcp` for Claude Code MCP
  registration commands.
- `reviews` and `warnings`: arrays of human-readable strings.
- `has_changes` and `has_conflicts`: booleans summarizing the action set.

The MCP component adds values within version 1 without changing its shape:
action `component = "mcp"`, action `operation = "register"` for the per-target
Claude Code MCP registration summary (its `disposition` is `noop` or
`conflict`; pending work is described by the `mcp` command hints), and the
command `component` field above. Consumers that switch on these enumerations
must treat unknown values as unsupported rather than guessing.

Exit status `0` means the plan has no conflicts; status `1` means the emitted
plan contains a conflict. Any other status, invalid JSON, a non-object payload,
a missing required field, or a required field with the wrong type is not a
usable plan. Consumers should fail closed in those cases and may ignore unknown
additive fields only after accepting a supported `schema_version`. Planning
remains read-only; command hints are data for a separately authorized workflow,
not commands executed by `plan`.

The 0.1.0 integration baseline exercised a complete isolated lifecycle on
native Linux with Codex CLI 0.144.3 and Claude Code 2.1.206: render, vendor
validation where available, marketplace registration, install, refresh,
idempotent retry, deselection, and removal. The bridge test suite also runs on
native Windows and Linux CI for Python 3.11 and 3.12. Native Windows product
registration is modeled and unit-tested, but is not yet an automated vendor
CLI integration job.

The 0.2.0 local host audit also exercised native Windows Skill projection with
official standalone Codex 0.144.4, Claude Code 2.1.20, Python 3.12, and a native
`agentbridge.exe`: 107 managed copies per product converged to a 215-action NOOP
plan. Codex Plugin add/list/remove and marketplace-list command surfaces were
probed successfully; no native Windows Plugin registration was performed
because the audited catalog contained no Plugin or Hook artifact.

Codex marketplace preflight accepts the two observed local-entry schemas:
0.144.4's absolute `root`-only record and 0.144.6's expanded record with the
same absolute `root` and `marketplaceSource.source` plus
`marketplaceSource.sourceType = "local"`. Vendor JSON stdout is decoded as
strict UTF-8. Duplicate entries, relative or malformed paths, mismatched
expanded paths, undecodable output, and unknown schemas fail closed.

As a historical baseline, version 0.2 introduced native Settings leaf
projection and host-managed recurring CLI Schedules. These features use public
Settings files and operating-system schedulers; they do not turn Codex or
Claude's product-native scheduled tasks into a common API.

The runtime requires Python 3.11+, PyYAML, and `tomlkit`. Native Windows
installations also include `tzdata` so regional IANA Schedule timezones remain
available when the operating system does not provide a Python-readable timezone
database.

## Surface matrix

| Product surface     | Windows                                                | Native Linux                              | WSL                                                       | Plugin/Hook boundary                                                |
| ------------------- | ------------------------------------------------------ | ----------------------------------------- | --------------------------------------------------------- | ------------------------------------------------------------------- |
| Codex CLI           | Targeted                                               | Targeted                                  | Targeted as Linux                                         | Product-native package and marketplace                              |
| Codex Desktop       | Native PowerShell or WSL2 agent mode                   | No native Linux Desktop target documented | WSL2 agent mode uses a Linux target                       | Uses the active Codex environment                                   |
| Claude Code CLI     | Targeted                                               | Targeted                                  | Targeted as a separate Linux home                         | Custom `CLAUDE_CONFIG_DIR` is modeled through `config_home`         |
| Claude Code Desktop | Local sessions targeted; SSH is a separate remote home | Linux beta Local sessions targeted        | Desktop WSL sessions exist, but Plugins are not available | Plugins are available in Local/SSH, not Remote (cloud)/WSL sessions |
| Antigravity CLI (`agy`, `gemini`) | Targeted for Instructions, Hooks (`cmd.exe`, `commandWindows`), MCP | Targeted | Targeted as a separate Linux home | Target-local plugin directory under `<config_home>/plugins/`; no registration |

Codex Desktop for Windows can use native PowerShell or a WSL2 agent environment.
When WSL2 is selected, configure a Linux target: Linux paths, link behavior, and
command quoting apply. The bridge does not point native Windows and WSL at one
whole Codex home.

Claude Code Desktop's Code surface shares local configuration with Claude Code
CLI for supported Local sessions. The Desktop app is available on Windows,
macOS, and Linux beta. An SSH session uses the Claude home on its remote Linux or
macOS host. A WSL session is a distinct Linux environment exposed through the
Windows app, while Remote is Anthropic's cloud-session environment. Anthropic
documents Plugin support for Local and SSH sessions, but not Remote (cloud) or
WSL sessions. The bridge target schema does not encode those Desktop session
types; selecting the Desktop surface produces a compatibility warning, not a
capability probe or a way to enable Plugins in an unsupported session.

### macOS targets

A target with `platform = "macos"` (or `platform = "auto"` on a darwin host)
uses the Linux product homes: `<user_home>/.codex`, `<user_home>/.claude`, and
`<user_home>/.agents/skills` for Codex Skills. Paths, command previews, and the
`auto` link mode (symlinks) follow POSIX rules as on Linux. As on Linux, run
`plan`, `apply`, and `register` on the Mac itself; a Linux or Windows host
treats a macOS target as another platform and omits its registration commands.
Because `auto` resolves to the host, a config shared with Linux hosts that
selects `schedules` for an `auto` target fails validation on a Mac; give the Mac
its own config with explicit `macos` targets and components.

| Component      | macOS status                                                              |
| -------------- | ------------------------------------------------------------------------- |
| `skills`       | Supported; covered by simulated-host plan/apply tests                     |
| `instructions` | Supported; covered by simulated-host plan/apply tests                     |
| `schedules`    | Rejected by config validation: there is no launchd backend                |
| `settings`     | Not rejected; uses the POSIX code path but has no macOS-specific coverage |
| `plugins`      | Not rejected; uses the POSIX code path but has no macOS-specific coverage |
| `hooks`        | Not rejected; uses the POSIX code path but has no macOS-specific coverage |
| `mcp`          | Not rejected; uses the POSIX code path but has no macOS-specific coverage |

The test suite simulates a darwin host on Linux; it does not run on macOS CI.
`link_mode = "copy"` is the recommended mode for macOS targets until symlink
mode has been exercised on a real Mac.

macOS target paths compare case-sensitively, as on Linux. APFS volumes are
case-insensitive by default, so config validation does not detect two macOS
targets whose `config_home` or Skill roots differ only by letter case. Such a
pair still cannot overwrite content: on the shared physical directory, each
target sees the other's files as unmanaged and reports a conflict. Use one
spelling per home.

Finder can create `.DS_Store` files. One inside a managed Skill copy is content
drift and makes that Skill a conflict; one inside a catalog Skill directory
changes that Skill's digest, so the next plan updates every copy of it and
installs the `.DS_Store` file too. Do not browse managed Skill copies or the
catalog in Finder, or remove the `.DS_Store` file before planning.

Settings compatibility follows the configured product home, but individual
keys remain product-defined; the bridge does not assert that every public key is
consumed by every Desktop surface. Host-managed Schedules require `cli` in the
target surfaces and invoke that CLI even when `desktop` is also selected.

## Standalone Skills

Skills have the strongest common representation: a directory whose exact-case
entry point is `SKILL.md`, plus optional referenced files.

| Concern                   | Codex                              | Claude Code                                     |
| ------------------------- | ---------------------------------- | ----------------------------------------------- |
| Bridge-managed user root  | `<user_home>/.agents/skills`       | `<config_home>/skills`                          |
| Default `config_home`     | `<user_home>/.codex`               | `<user_home>/.claude`                           |
| Custom home behavior      | Registration receives `CODEX_HOME` | Custom homes use `CLAUDE_CONFIG_DIR`; the default profile removes inherited overrides |
| Linux `auto` mode         | Directory symlink                  | Directory symlink                               |
| macOS `auto` mode         | Directory symlink                  | Directory symlink                               |
| Windows `auto` mode       | Managed directory copy             | Managed directory copy                          |
| Product-specific metadata | May be consumed by Codex           | May be consumed by Claude Code                  |

The bridge currently projects user-level standalone Skills only. It does not
create repository-scoped `.agents/skills` or `.claude/skills` trees.

The portable profile requires YAML frontmatter with a matching `name` and a
non-empty `description`. Other product-specific frontmatter remains untouched;
the bridge does not render separate Skill frontmatter variants. Catalog authors
must use the common subset or package product-specific Skills inside separate
Plugin overlays.

Linux symlink mode is live. A source edit is immediately visible through an
existing link and does not require `apply`. Copy mode requires a new plan/apply.
Catalog discovery accepts only contained symlinks to regular files. It rejects
directory symlinks, broken links, and escaping links. Managed copy mode currently
refuses a standalone Skill containing even an accepted file symlink.

Existing links and managed-copy markers are not adopted without matching
target-scoped ownership state. During a target handoff, the old target keeps its
physical Skill root reserved until an empty reconciliation completes; this also
applies to physical aliases and case variants on Windows.

Separate installations may discover the same physical Skill root. Configure
exactly one of those targets with `skills`; targets that only consume the shared
root must exclude that component. A retained ownership record counts as the one
writer claim, so moving ownership requires cleaning the old target before
selecting `skills` on the replacement.

## Settings

Settings share a lifecycle, not a schema:

| Concern | Codex | Claude Code |
| --- | --- | --- |
| Canonical fragment | `settings/<bundle>/codex/config.toml` | `settings/<bundle>/claude-code/settings.json` |
| User destination | `<config_home>/config.toml` | `<config_home>/settings.json` |
| Merge unit | Explicit scalar/array leaf | Explicit scalar/array leaf |
| Unrelated values | Preserved | Preserved |
| Formatting | Existing TOML comments/formatting preserved | JSON formatting may be normalized |
| New-file POSIX mode | `0600` | `0600` |

There is no `common` Settings fragment and no Codex-to-Claude key translation.
Catalog authors must express each product's supported schema separately. The
bridge validates syntax and ownership structure, not whether an installed
product version recognizes a key.

Every product fragment from every Settings bundle contributes to a target that
selects `settings`. Mappings are containers; arrays are atomic leaves. Bundles
cannot define duplicate or ancestor/descendant paths. A pre-existing unowned
leaf is a conflict even when it has the requested value. Later updates and
removals require the installed value to match its target ownership digest.

Only the user-level public Settings files above are eligible. The bridge does
not treat project-local settings, `~/.claude.json`, organization-managed policy,
authentication, trust, or other product-home files as Settings fragments.
Plugin marketplace registration remains a separate explicit workflow.

## MCP servers

MCP servers share one declaration, not one writer
([ADR-0009](adr/0009-register-mcp-servers-by-owned-entry.md)):

| Concern | Codex | Claude Code |
| --- | --- | --- |
| Canonical manifest | `mcp/<name>/server.toml` | `mcp/<name>/server.toml` |
| Live destination | `mcp_servers.<name>` in `<config_home>/config.toml` | user-scope `mcpServers.<name>` in `<user_home>/.claude.json` (default profile) or `<config_home>/.claude.json` |
| Writer | `apply`, owned leaves | `register`, `claude mcp add-json/remove --scope user` |
| stdio shape | `command`, plus `args` and `env_vars` when non-empty | `{"type":"stdio","command","args","env":{"NAME":"${NAME}"}}` |
| http shape | `url`, plus `bearer_token_env_var` when set | `{"type":"http","url"}`, plus `headers.Authorization = "Bearer ${NAME}"` |
| Unowned children | `tools.*` approvals preserved while the server is declared; removed with the table | Not applicable; the whole entry is compared |
| Ownership | `mcp_leaves` and `created_containers` in `targets/<target>/mcp.json` | `claude_servers` name-to-digest map in `targets/<target>/mcp.json` |

`{user_home}` expands to `C:\Users\...` form for Windows targets and POSIX form
for Linux targets. Command lines are used exactly as declared; the Bridge adds
no shell wrapper, so a Windows target's `command` must be one the product can
launch on that host. Claude registration runs
only from the target's platform; another platform gets a warning. When
comparing Claude entries, a missing `type` is `stdio`, missing stdio `args` and
`env` are empty, and empty http `headers` are dropped. Schema version 1 cannot
declare tool allowlists, startup timeouts, inline environment values, or
headers other than the bearer token.

A desired Codex server never merges into an existing unowned
`mcp_servers.<name>` table, whatever it holds; such a table is a conflict until
`agentbridge mcp adopt` takes it over.

Removing a Codex server deletes the whole `mcp_servers.<name>` table when every
owned leaf is unchanged and the table holds nothing else but `tools` approvals
or empty `args`/`env_vars` arrays; any other unowned key makes the removal a
conflict. The plan warns how many `tools` approvals a removal deletes, and the
comment lines that end the removed table stay in place. While a server stays
declared, extra unowned keys produce a plan warning and the `mcp.unowned-keys`
doctor warning.

`agentbridge mcp adopt` records ownership of existing entries that exactly match
their declaration (on Codex only `tools` may be present besides the declared
leaves). `agentbridge mcp release` forgets ownership of selected servers. Both
change only `mcp.json`, never product configuration.

`plugins.json` holds no MCP data, so Plugin registration state is byte-for-byte
what it was before MCP support. Bridge 0.3.7 and earlier cannot load a
configuration that selects `mcp` or a catalog with `mcp/` governance refs, and
they never read or write `mcp.json`; a downgrade therefore cannot erase MCP
ownership, and an upgrade needs no migration.

### Antigravity CLI (`gemini`)

`product = "gemini"` targets `<user_home>/.gemini/config` (`config_home` must
equal it; use a separate `user_home` to isolate another agy installation) and
selects only `instructions`, `hooks`, and `mcp`
([ADR-0010](adr/0010-add-antigravity-gemini-product.md)).

- Destination: owned `mcpServers.<name>` entries in
  `<config_home>/mcp_config.json`, written by `apply` with the JSON owned-leaf
  engine (`LeafMcpLayout` for `mcpServers`). `http` renders as `serverUrl`,
  `stdio` as `command`/`args`. Manifests with `env_vars` or
  `bearer_token_env_var` are rejected for gemini targets.
- `disabled` is an unowned product leaf, like Codex `tools`: it is ignored while
  the server is declared and removed together with the table on deselection.
  `doctor` warns `mcp.disabled` (server names only) when an owned entry has it
  set to true.
- Adopt/release work as for Codex; the hint for an unowned conflicting entry
  comes from `doctor` `mcp.unowned-conflict`.
- When `mcp` is not selected and nothing is owned, `mcp_config.json` is never
  read.

## Instructions

Instructions share a file lifecycle, not a cross-product syntax. Canonical
sources live below `instructions/<bundle>/<product>/`. Claude Code destinations
are restricted to `CLAUDE.md`, `rules/**`, `agents/**`, `commands/**`, and
direct `model-instructions/*.md` files; Codex destinations are restricted to
`AGENTS.md`, `agents/**`, direct `model-instructions/*.md` files, and declared
generated root `<name>.config.toml` profiles. Two bundles cannot claim the same
destination for one product. Files must be non-empty UTF-8 without BOM;
line-ending identity is normalized, but content is not merged, translated, or
concatenated.

Codex profile generation is intentionally one-way and product-specific. An
Instruction bundle's strict version-1 `projections.toml` maps a real direct
`codex/model-instructions/*.md` source to
`codex/<portable-name>.config.toml`. The output contains only
`developer_instructions`, parsed exactly from the LF-normalized Markdown.
`agentbridge instructions generate` writes the Catalog output;
`agentbridge instructions check` only compares it. Normal Catalog discovery
rejects missing or stale output, and apply never generates it implicitly.
`projections.toml` is not deployed.

At runtime the generated file becomes
`<config_home>/<portable-name>.config.toml`, suitable for explicit Codex
profile selection such as `codex --profile <portable-name>`. The bridge does
not change the product launch command or select a profile automatically. It
never projects `<config_home>/config.toml` through Instructions and does not
claim support for analogous Claude Code profile TOML.

A managed regular-file COPY of that generated root profile may retain only
these product/user-owned runtime fields after its recorded managed prefix:
nonblank string `model`, `model_reasoning_effort`, and
`plan_mode_reasoning_effort`; `projects` identifiers with exactly string
`trust_level` (`trusted` or `untrusted`); `hooks.state` identifiers with required
lowercase SHA-256 `trusted_hash` and optional boolean `enabled`; and
`tui.model_availability_nux` identifiers with nonnegative integer values (not
booleans). Identifiers and scalar strings must be nonblank and contain no
C0/C1 controls. There is no model/reasoning enum or authority inference.

The literal `[hooks.state]` header must still begin at column zero on its own
line without a trailing comment; preferences may precede it. Incremental
prefix matching and complete-document TOML validation reject changed managed
content, duplicate keys, malformed data, unknown fields, and extra nested
leaves. No-op leaves the profile untouched; update, backup, and deselection
preserve suffix bytes exactly, including comments, CRLF, and disabled Hook
state. Nothing is copied into Catalog, synchronized across targets, or treated
as a new approval. Other Instruction destinations, base config, symlinks,
unmanaged files, and alternate Hook-header formatting remain conflicts.
On POSIX, apply creates or
repairs managed profile copies and their retained backups to `0600`. On
Windows, inherited ACLs are authoritative; POSIX-style mode assertions are not
an ACL substitute.

An unmanaged destination conflicts even when its bytes match. Bridge-managed
files are attributed by target-scoped `instructions.json` ownership state and,
for managed directories, `AGENTBRIDGE-MANAGED.json`. Root-level `AGENTS.md` and
`CLAUDE.md` and root Codex profile files cannot use a directory marker and
therefore rely on ownership state plus content or link identity. Copy-mode
update or deselection creates a verified, non-destructive backup below
`state_dir/backups/<target>/instructions/`; those backups are excluded from
bounded generated-state pruning and do not authorize replacement of live
unmanaged content.

### Antigravity CLI (`gemini`)

`instructions/<bundle>/gemini/GEMINI.md` is delivered as
`<config_home>/GEMINI.md`, owned whole like Codex `AGENTS.md` with the same
conflict, drift, and backup rules. The Bridge never writes
`<config_home>/AGENTS.md` or `~/.gemini/GEMINI.md`; `doctor` warns when
`<config_home>/AGENTS.md` is non-empty (it follows symlinks as agy does and never
opens devices or FIFOs), because agy loads it as always-on policy beside the
owned file.

## Plugins and marketplaces

The package concepts are similar, but the contracts are not interchangeable:

| Concern             | Codex                              | Claude Code                       |
| ------------------- | ---------------------------------- | --------------------------------- |
| Plugin manifest     | `.codex-plugin/plugin.json`        | `.claude-plugin/plugin.json`      |
| Marketplace         | `.agents/plugins/marketplace.json` | `.claude-plugin/marketplace.json` |
| Rendered package    | `plugins/codex/<name>`             | `plugins/claude-code/<name>`      |
| Registration home   | `CODEX_HOME=<config_home>`         | custom Claude homes set `CLAUDE_CONFIG_DIR`; the default removes it |
| Product cache/trust | Owned by Codex                     | Owned by Claude Code              |

OpenAI currently recognizes a legacy-compatible repo marketplace at
`.claude-plugin/marketplace.json`. The bridge does not rely on that as a shared
package contract. It writes separate product marketplace entries and packages,
each containing only its native manifest. See
[ADR-0003](adr/0003-use-dual-marketplace-packages.md).

The bridge performs structural validation—required manifests, matching artifact
names, strict matching SemVer, non-conflicting overlay files, source-symlink
containment, nested Windows path portability, and generated-tree integrity. It
does not inspect textual path references inside manifests or `.mcp.json`,
automatically run Codex or Claude validators against arbitrary source artifacts,
or validate the final product cache. Product CLI installation, refresh, cache,
trust, and policy results remain product-owned.

Do not link a product Plugin cache back to the catalog. Rendered packages and the
stable marketplace are generated inputs; product caches are installation outputs
and never a source of truth.

## Hooks

Hook handler programs may be portable; Hook declarations are portable only when
the author has verified that both products interpret them equivalently. Codex
and Claude Code differ in event sets, matcher behavior, input JSON,
decision/exit behavior, trust, and Windows command handling.

The implemented merge policy is intentionally small:

- `common/hooks.json` and `<product>/hooks.json` use a top-level `hooks` object;
- matcher-group arrays for the same event are appended in source order;
- scripts from `common/scripts` and the selected product's `scripts` are copied
  into that Hook bundle's generated script directory;
- the bridge does not map event names, adapt payloads, rewrite commands, or
  prove equivalent blocking behavior;
- plan output surfaces event, matcher, handler type, and command/URL/prompt for
  human review.

Use `common/` only for declarations that are already correct on both products.
Use `codex/` and `claude-code/` for any semantic or command difference. Keep
PowerShell and POSIX handler commands in product-specific content when one
command string cannot run correctly in both environments.

All Hook bundles selected for a product are packaged into the synthetic
`agent-config-bridge-hooks` Plugin. A non-empty Hook catalog requires
`catalog/hooks/.version`; bump that strict SemVer whenever the generated Hook
package changes.

### Antigravity CLI (`gemini`)

agy hooks are not the Codex or Claude Code format and are never translated.
Hook artifacts supply `gemini/hooks.json`: one group named after the hook and
the six documented events. `SessionStart`, `PreInvocation`, `PostInvocation`,
and `Stop` take `command` handlers; `PreToolUse` and `PostToolUse` take matcher
groups `{"matcher": "<tool or *>", "hooks": [handlers]}`, because agy silently
ignores bare handlers on tool events. A handler has `type`, `command`, an
optional `commandWindows`, and an optional finite positive `timeout`; no
control characters and no other product's plugin-root variable. `gemini/scripts`
must be a real directory and `gemini/hooks.json` a regular file.
The selected artifacts are merged into the target-local plugin
`<config_home>/plugins/agent-config-bridge-hooks/`, versioned by
`catalog/hooks/.version`: when the rendered content differs from an owned
installed plugin whose `plugin.json` `version` still equals that file, `plan`
reports a conflict ("hook plugin content changed without a catalog/hooks/.version
bump"); an unreadable installed `plugin.json` (bounded, `lstat`-checked) is also
a conflict. A version bump makes the change an update. There is no product
registration and no marketplace preflight; `settings.json` hook checks are
skipped for gemini.

Scripts install at
`<config_home>/plugins/agent-config-bridge-hooks/scripts/<hook>/<file>`. agy runs
commands with the workspace as the working directory and sets `PLUGIN_ROOT`
(the plugin directory) and `PLUGIN_DATA`
(`~/.gemini/antigravity-cli/plugin_data/<plugin>`) for plugin hooks. agy runs
hook commands with `/bin/sh` on Linux and with `cmd.exe` on Windows, so each
target gets its own rendering:

- Linux targets get `command`, for example
  `sh "$PLUGIN_ROOT/scripts/<hook>/<file>.sh"`. `plan` rejects a `%NAME%`
  reference to `PLUGIN_ROOT` or `PLUGIN_DATA` in `command`.
- Windows targets get `commandWindows` written as `command`; a selected
  handler without `commandWindows` fails the plan for a Windows target, and
  `$PLUGIN_ROOT` or `${PLUGIN_DATA}` in it is rejected because `cmd.exe` leaves
  it literal. Prefer a `.cmd` script, `"%PLUGIN_ROOT%\scripts\<hook>\<file>.cmd"`:
  `cmd.exe` runs it without any interpreter on `PATH`. For PowerShell use
  `powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File
  "%PLUGIN_ROOT%\scripts\<hook>\<file>.ps1"`. For Python use `py -3`; `python3`
  may resolve to the Microsoft Store stub and bare `python` depends on `PATH`
  order. Quote `%PLUGIN_ROOT%`, because user profiles can contain spaces.

`commandWindows` never reaches the rendered `hooks.json`. Commands must call an
interpreter or a `.cmd` file explicitly: the tree digest does not cover file
modes, so an executable bit is not guaranteed. Hook input on stdin is a JSON
object with camelCase keys (`hookEventName`, `conversationId`, `cwd`,
`transcriptPath`, `workspacePaths`, and on tool events `toolCall` with `name`,
`args`, and `id`; the shell tool is `run_command`).

In governance audit mode, a gemini-only hook (only `gemini/hooks.json`) makes
the Codex and Claude Code hook targets fail the plan, and adding a gemini hooks
target requires every selected hook to ship `gemini/hooks.json`. Use
required-mode governance with per-target hook selection for mixed catalogs.

Ownership requires both the provenance marker in the plugin directory and
`state/targets/<target>/hook-plugin.json`. An unmarked directory, a foreign
`source_id`, a marker without state, drift, or a symlinked or reparse-point
`config_home` or `plugins/` is a conflict. `apply` re-renders and verifies the
planned digest, re-checks `plugins/` before writing, and removes interrupted
staging directories only when `plugins/` is safe. The tree digest covers file
names and bytes, not modes (as for Skills). Replaced or removed copies are
backed up under `state_dir/backups/<target>/`, which retention excludes from
pruning; these hook-plugin backups are never pruned, so they grow by one copy
per update.

The Bridge never writes `<config_home>/hooks.json`, where Orca keeps its
`orca-status` group, and reads it only in `doctor` (bounded, presence of
`orca-status` only, `O_NOFOLLOW`/`O_NONBLOCK`), never its values. Changing an
existing target name to or from `gemini` fails closed with the "restore the
previous target identity" error.

## Schedules

Bridge Schedules are host-managed CLI jobs:

| Concern | Linux | Windows |
| --- | --- | --- |
| Heartbeat | Marked current-user crontab block | `AgentConfigBridge-Heartbeat-<target>` Task Scheduler task |
| Frequency | Once per minute | Once per minute |
| Schedule evaluation | Five-field cron plus IANA timezone | Same |
| Registration | Must run on Linux target host | Must run on native Windows target host |
| Product CLI | Validated absolute path pinned at registration | Validated absolute native `.exe`/`.com` path pinned at registration |
| Host overlap policy | Cron may start each minute; bridge locks decide claims/runs | Task Scheduler `Parallel`, `PT0S`; bridge locks decide claims/runs |
| Ownership check | Marker, content digest, target state | Task description digest, task content, target state |

macOS targets have no Schedule backend; config validation rejects an enabled
macOS target that selects `schedules`.

One heartbeat evaluates every published Schedule for its target. `apply`
publishes the target snapshot; `register` installs the heartbeat. A target must
include the `cli` surface. Codex runs `codex exec --ephemeral`; Claude Code runs
`claude --print --no-session-persistence`. Prompts are sent on standard input,
no permission-bypass flags are added, and missed minutes are not replayed.

An optional target `executable` overrides product CLI selection for Plugin/Hook
registration, marketplace preflight, and Schedules. Without it, Plugin/Hook
commands use the normal bare product command; Schedule registration resolves
`codex` or `claude` only from absolute non-CWD entries in its own `PATH`. The
resulting absolute Schedule path is stored in the heartbeat, so the later
scheduler process does not depend on its usually smaller `PATH`. A short target
lock makes
snapshot/minute claiming idempotent and is released before vendor work. A
separate target/Schedule lock skips only a recurrence whose previous run is
still active. On Windows, `Parallel` allows later heartbeats to make new claims,
and `PT0S` leaves duration enforcement to each Schedule's bounded timeout.
Task Scheduler management itself uses the genuine System32 executable resolved
through WinAPI rather than Windows current-directory command search.

These jobs are intentionally separate from vendor-native automation:

| Vendor feature | Product ownership/lifetime | Bridge behavior |
| --- | --- | --- |
| Codex scheduled tasks | Managed in ChatGPT web or Codex Desktop | Not imported, listed, or mutated |
| Claude Code CLI `/loop` | Session-scoped; recurring tasks expire after seven days | Not used as durable scheduling |
| Claude Desktop local tasks | Prompt file is public; cadence/folder/model/enabled state is UI-managed | Native task state is not synchronized |
| Claude Remote Routines | Account-owned cloud resource | Already follows the account; not synchronized |

Consequently, a bridge Schedule never appears in a Codex or Claude Desktop
scheduler view. It starts a fresh CLI process and does not inherit a Desktop
thread or session context. Native Windows and WSL are separate hosts and need
separate targets and heartbeat registrations.

## Filesystem modes

| Mode      | Current behavior                                                           | Limitations                                                 |
| --------- | -------------------------------------------------------------------------- | ----------------------------------------------------------- |
| `copy`    | Managed standalone Skill directory and allowlisted Instruction file copies | Re-apply required; source Skill symlinks are rejected       |
| `symlink` | Live standalone Skill directory and allowlisted Instruction file symlinks  | Windows privilege/policy and persistent source availability |
| `auto`    | `copy` for Windows targets; `symlink` for Linux and macOS targets          | A simple platform rule, not product capability detection    |

The selected operation appears in `plan`. Windows command previews use
PowerShell syntax; Linux and macOS previews use POSIX syntax. Registration itself must run
on the configured target platform. When host and target differ, registration
commands are omitted from the plan. WSL filesystem visibility does not make a
Windows executable, path, permission model, or command string valid on Linux.

Share the catalog, not `state_dir`. Native Windows, WSL, Linux, and macOS need separate
stable operational state directories because ownership identities and local
marketplace registrations contain host-native physical paths.

Raw filesystem mode bits are deliberately excluded from Skill digests,
marketplace digests, rendered integrity, and common/product overlay identity.
This avoids host-umask and checkout noise, but it also means the bridge does not
preserve or validate executable permission portability. Invoke scripts through
an explicit interpreter and use product metadata for execution intent.

This portable content rule is distinct from local state confidentiality. On
POSIX, the bridge restricts new ownership files, Schedule snapshots/runtime
files, and new Settings files to `0600`, with managed state/runtime directories
at `0700`; generated Codex profile copies and their retained backups are also
created or repaired to `0600`, while existing Settings files retain their mode.
Windows POSIX-style mode bits do not prove a private DACL, so Windows
deployments rely on inherited ACLs and should use user-private locations for
product homes and `state_dir`.

## Ownership and reconciliation

`apply` records standalone Skills, Instruction files, Settings leaves, and Codex
MCP leaves, and publishes Schedule snapshots. On a later plan it can:

- remove a recorded symlink only if it still targets the recorded source;
- update or remove a managed copy only if its marker matches and it has not
  drifted;
- retain the displaced managed copy in the backup tree;
- report replacement, marker mismatch, content drift, or unmanaged content as a
  conflict;
- update/remove only Settings leaves whose current value still matches the
  target ownership digest;
- remove a deselected published Schedule pointer without touching a host
  scheduler entry.

`register` separately records the Plugin names (in `plugins.json`), Claude MCP
server digests (in `mcp.json`), and host heartbeat it successfully reconciles
for a target. Later deselection removes only those recorded items. Claude
registration includes marketplace update and Plugin update commands so a bumped
local release is refreshed. Unrelated Plugins and scheduler entries remain
untouched.

If a user copies a preview command and runs it manually, the product may change
but bridge ownership state does not. Use `agentbridge register` when automatic
future reconciliation is desired.

Target names identify ownership records. To rename/delete a target or change its
product/home identity safely, first keep the old target identity, set
`components = []`, run `apply` and `register`, and confirm the empty
reconciliation of all seven component classes. Only then change or remove it.
Skipping this sequence leaves an orphan `state_dir/targets/<old-name>` record;
diagnostics fail and `apply` plus `register` stop because the bridge cannot infer
which new target, if any, owns the old state. Restore the old identity and
reconcile it to empty.

## Known alpha limitations

- No all-actions atomic transaction, apply/register target lock, automatic
  rollback, or recovery log. Schedule ticks use a separate runtime lock.
- A crash between a successful external mutation and the matching ownership
  write can leave a fail-closed conflict; the bridge has no automatic rollback
  or adoption path for that window. For MCP servers, `mcp adopt` and
  `mcp release` are the explicit recovery paths.
- A sequential apply/register can stop after earlier actions succeeded; inspect
  a fresh plan before retrying.
- Symlink mode is live and bypasses copy-mode update checkpoints.
- No product capability inference, automatic vendor validation of arbitrary
  artifacts, or full post-install/cache validation. Doctor's executable
  `--version` probe is informational rather than a capability certification.
- Hook event parity is not inferred or tested by the bridge.
- Product CLIs own trust approvals, permission policy, caches, and authentication.
- Manual product commands bypass bridge ownership recording.
- Settings remain product-specific, project-local and policy-managed Settings
  are out of scope, and arrays are atomic merge leaves.
- MCP servers are user-scope only. Project-scoped `.mcp.json` files, Claude
  local-scope entries, and product tuning keys are not managed, and Claude
  registration trusts the product CLI's stored representation, checked after
  each `add-json`.
- macOS targets support Skills and Instructions only as tested components,
  have no Schedule backend, and compare paths case-sensitively even on
  case-insensitive APFS volumes.
- Host Schedules do not appear in native product scheduler UIs, do not inherit
  conversation context, and do not replay missed minutes.
- Host scheduler availability, product CLI authentication, and unattended
  permission policy remain machine-local responsibilities.
- Plugin content changes require the same new strict SemVer in both product
  manifests; Hook content changes require a new `hooks/.version`. For packages
  present in both the current published snapshot and its replacement, precedence
  must increase; the bridge does not maintain a permanent release ledger.
- Claude Code Desktop Plugins are available in Local and SSH sessions, including
  Linux beta Local sessions, but unavailable in Remote (cloud) and WSL sessions.
- Product cloud state, organization-managed Plugins, and managed policy layers
  are not writable local bridge targets.
- In governance audit mode a gemini-only hook fails the Codex and Claude Code
  hook targets, and a gemini hooks target requires every selected hook to ship
  `gemini/hooks.json`; prefer required-mode governance with per-target
  selection.
- `gemini` targets have no `settings` (agy's `antigravity-cli/settings.json` is
  never written) and no `skills` component (Skills arrive through a Codex
  target's `~/.agents/skills`). agy also loads skills from `~/.gemini/skills`,
  which the Bridge does not own; `doctor` warns `gemini.skills-dir` when it has
  entries, because a skill there and in `~/.agents/skills` loads twice.
- `doctor` reads agy's own `plugins.agent-config-bridge-hooks.enabled` in
  `<config_home>/config.json` (bounded, `O_NOFOLLOW`, never written): `false`
  is a `hooks.disabled` warning; a missing entry is informational, because agy
  sets it to `true` when it first discovers the plugin.
- Verified with agy 1.6.1 on WSL and Windows (sandbox homes): plugin and
  `hooks.json` hooks fire for `agy -p`; `<config_home>/GEMINI.md`,
  `~/.agents/skills`, and `~/.gemini/skills` are loaded; a `serverUrl` entry
  for a loopback MCP server works, and Windows agy reaches a WSL loopback
  server through WSL localhost forwarding; the Windows launcher is `agy.exe`
  under `%LOCALAPPDATA%\agy\bin`.

## Official references

- [OpenAI: Build skills](https://learn.chatgpt.com/docs/build-skills)
- [OpenAI: Build plugins](https://learn.chatgpt.com/docs/build-plugins)
- [OpenAI: Hooks](https://learn.chatgpt.com/docs/hooks)
- [OpenAI: Codex configuration](https://learn.chatgpt.com/docs/config-file/config-basic)
- [OpenAI: Scheduled tasks](https://learn.chatgpt.com/docs/automations)
- [OpenAI: ChatGPT desktop app for Windows](https://learn.chatgpt.com/docs/windows/windows-app)
- [OpenAI: WSL](https://learn.chatgpt.com/docs/windows/wsl)
- [Anthropic: Extend Claude with skills](https://code.claude.com/docs/en/skills)
- [Anthropic: Create plugins](https://code.claude.com/docs/en/plugins)
- [Anthropic: Plugin marketplaces](https://code.claude.com/docs/en/plugin-marketplaces)
- [Anthropic: Hooks reference](https://code.claude.com/docs/en/hooks)
- [Anthropic: Claude Code configuration](https://code.claude.com/docs/en/configuration)
- [Anthropic: Claude Code scheduled tasks](https://code.claude.com/docs/en/scheduled-tasks)
- [Anthropic: Desktop scheduled tasks](https://code.claude.com/docs/en/desktop-scheduled-tasks)
- [Anthropic: Remote Routines](https://code.claude.com/docs/en/web-scheduled-tasks)
- [Anthropic: Claude Code on desktop](https://code.claude.com/docs/en/desktop)
