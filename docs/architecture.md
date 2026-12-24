# Architecture

Agent Config Bridge projects one canonical catalog of reusable agent
customizations into the native layouts expected by Codex and Claude Code. It
shares declarative content—Skills, Plugin source, Hook source, selected public
Settings, recurring CLI workflows, allowlisted always-loaded Instructions, and
user-scope MCP server declarations—but keeps credentials, sessions, caches,
trust decisions, and other runtime state local to each product installation.

The core rule is:

> Author once, render per product, inspect the plan, then apply and register.

This is a projection system, not a home-directory synchronizer.

## Goals and non-goals

The bridge is designed to:

- maintain one reviewable catalog for Windows and Linux;
- target Codex CLI, Claude Code CLI, Codex Desktop, and Claude Code Desktop;
- enable `skills`, `plugins`, `hooks`, `settings`, `schedules`,
  `instructions`, and `mcp`
  independently, globally or per target;
- produce separate Codex and Claude Code Plugin packages from shared source;
- patch explicit product Settings leaves without replacing unrelated local
  configuration;
- declare user-scope MCP servers once and deliver them through each product's
  native writer, with ownership, drift checks, and value-proven adoption;
- run portable recurring prompts through the native host scheduler and public
  product CLI;
- reconcile only paths and installations that the bridge has recorded as owned;
- keep product-native trust, cache, and permission behavior in product control.

It does not synchronize login state, conversations, history, caches, approval
databases, arbitrary or managed-policy settings, private Desktop scheduler
state, or cloud-side installations. It does not translate settings or Hook
semantics, infer installed product capabilities, invoke vendor validators for
arbitrary catalog content, or assert that a Plugin is fully active after the
product CLI returns. `doctor` reports the selected launcher's informational
`--version` output without turning it into a capability decision.

## System context

```text
                    +----------------------+
                    | canonical catalog    |
                    | skills/plugins/hooks |
                    | settings/schedules/  |
                    | instructions/mcp     |
                    +----------+-----------+
                               |
                      discover + validate
                               |
                    +----------v-----------+
                    | read-only plan       |
                    | actions/reviews/cmds |
                    +----+-------------+---+
                         |             |
                  apply --yes     register --yes
                         |             |
            +------------+--+       product CLIs
            |               |       + host scheduler
      Skills + Instructions |       + claude mcp
      + Settings + Codex MCP|
      leaves + ownership    |
                            v
                  immutable build
             marketplaces + target schedules
                       |                  |
           stable local marketplace   minute tick
```

The catalog is the source of truth. Immutable builds, the published marketplace,
Schedule snapshots, Skill links/copies, Instruction links/copies, Settings
patches, Codex MCP leaves, Claude MCP registrations, scheduler heartbeats, and
product install caches are derived artifacts.
The stable marketplace and per-target Schedule pointers let registered
consumers use content without depending on a changing build digest.

## Configuration model

Configuration schema version 1 has bridge-wide settings and explicit targets:

```toml
schema_version = 1

[bridge]
catalog = "./catalog"
state_dir = "./.agentbridge"
link_mode = "auto"
# On Linux and Windows, add "schedules" to match the defaults from init.
components = ["skills", "plugins", "hooks", "settings", "instructions", "mcp"]

[[targets]]
name = "local-codex"
product = "codex"
platform = "auto"
user_home = "~"
executable = "/opt/codex/bin/codex"
surfaces = ["cli", "desktop"]
enabled = true

[[targets]]
name = "local-claude"
product = "claude-code"
platform = "auto"
user_home = "~"
components = ["skills", "hooks", "settings", "instructions"]
surfaces = ["cli"]
enabled = true
```

Version 1 requires `schema_version`; all four `[bridge]` keys shown above; and
each target's `name`, `product`, `platform`, `user_home`, `surfaces`, and
`enabled`. Target `config_home`, `executable`, and `components` may be omitted.
The product home is then derived from `user_home`, and target components inherit
`[bridge].components`. Use `platform = "auto"` for host detection.

Windows native, WSL, and a separate Linux host are distinct targets even when
they run on the same physical computer. Every enabled `user_home` must be
accessible using the path syntax of the process running the bridge. In practice,
host-specific TOML files can point to the same canonical catalog: use a native
Windows path when running on Windows and a Linux or `/mnt/...` path when running
under WSL. Registration still runs on the target platform. Two enabled targets
cannot use equal or nested `config_home` paths, even across products. Equal or
nested physical Skill discovery roots are allowed only under a single-writer
rule: at most one target may select `skills`, while all other targets sharing
that root are passive consumers with `skills` excluded. Planning also counts a
non-empty previous Skill ownership record as a writer claim until cleanup has
completed, which keeps two-step target handoffs fail-closed. An enabled target's
`config_home` also cannot overlap another target's discovery root; Codex cannot
overlap its own root. Claude Code's
intentional same-target `<config_home>/skills` relationship is the sole
exception. Target `surfaces` currently drives compatibility diagnostics; it
does not cause a separate surface-specific render. A target selecting
`schedules` must include the `cli` surface because every host-managed run invokes
the product CLI.

Only the canonical `catalog` is cross-host source. Each native Windows, WSL, or
Linux host uses its own stable `state_dir`; ownership identities and registered
marketplace sources contain host-native physical paths and are not portable
runtime state. A shared operational state directory would make the other host's
records appear orphaned or mismatched.

Codex standalone Skills always target `<user_home>/.agents/skills`. Claude Code
standalone Skills target `<config_home>/skills`, including when `config_home`
models a custom `CLAUDE_CONFIG_DIR`. Selected Settings target
`<config_home>/config.toml` for Codex and `<config_home>/settings.json` for
Claude Code. Schedule working directories are portable relative paths resolved
beneath each target's `user_home` during rendering.

The optional target `executable` controls Plugin/Hook registration, its
marketplace ownership preflight, and Scheduled product CLI runs. The
loader normalizes it to an absolute path, using `user_home` as the base for a
relative spelling. At registration the path must resolve to a real executable
file (and to a native `.exe` or `.com` launcher for Windows). When it is omitted,
Plugin/Hook commands retain the product's bare PATH command. Schedule
registration uses the stricter absolute, non-CWD PATH search. Its validated
absolute vendor path becomes part of the reviewed heartbeat command and
ownership digest, so the host scheduler never has to rediscover it. Windows Task
Scheduler operations use the absolute System32 path returned by WinAPI, not an
environment-derived or bare `schtasks.exe` command.

## Canonical catalog

```text
catalog/
├── skills/<name>/
│   ├── SKILL.md
│   └── ...supporting files
├── plugins/<name>/
│   ├── common/                 # shared payload
│   ├── codex/
│   │   └── .codex-plugin/plugin.json
│   └── claude-code/
│       └── .claude-plugin/plugin.json
├── hooks/
│   ├── .version                 # generated Hook Plugin SemVer
│   └── <name>/
│       ├── common/
│       ├── codex/
│       └── claude-code/
├── settings/<bundle>/
│   ├── codex/config.toml        # optional native fragment
│   └── claude-code/settings.json
├── schedules/<name>/
│   ├── schedule.toml
│   └── PROMPT.md
├── mcp/<name>/
│   ├── server.toml               # product-neutral server manifest
│   └── README.md                 # optional
└── instructions/<bundle>/
    ├── projections.toml          # optional Codex profile projection metadata
    ├── codex/                    # AGENTS.md, agents/**, model-instructions/*.md,
    │                             # generated <name>.config.toml profiles
    └── claude-code/              # CLAUDE.md, rules/**, agents/**, commands/**,
                                  # model-instructions/*.md
```

Artifact identities are lowercase kebab-case and portable to Windows. Discovery
validates every nested path component, rejecting Windows device names, invalid
characters, trailing dots/spaces, and case-insensitive sibling collisions. Group
or artifact roots may not escape the catalog. Nested symlinks must resolve to a
regular file inside the same artifact; broken, escaping, and directory symlinks
are rejected. Managed copy mode currently rejects standalone Skills containing
even an accepted file symlink.

Standalone `SKILL.md` files require YAML frontmatter whose `name` matches the
directory and whose `description` is non-empty. Plugins require both product
manifests; their names must match the artifact directory and their strict SemVer
versions must match each other. Product manifests belong in their product
overlay, not `common/`. The name `agent-config-bridge-hooks` is reserved for the
generated Hook Plugin. Settings bundles and Schedules use the same portable
lowercase kebab-case identity. A Settings bundle must contain at least one
non-empty product fragment. A Schedule contains exactly its two declared files.
An Instruction bundle contains one or both product overlays. Each source is
non-empty UTF-8 without BOM, every destination is on the product allowlist, and
only one bundle may own a destination for a product. An MCP bundle contains
`server.toml` and an optional `README.md`, both real regular files.

### Codex instruction profile projection

An optional Instruction-bundle `projections.toml` is a closed, versioned
generation contract:

```toml
schema_version = 1

[[codex_profiles]]
name = "team-lead"
source = "codex/model-instructions/team-lead.md"
```

The document has exactly `schema_version` and `codex_profiles`; every profile
entry has exactly `name` and `source`. Names are portable lowercase kebab-case.
Sources must be contained, real, non-symlink, direct
`codex/model-instructions/*.md` files. Each declaration derives exactly one
`codex/<name>.config.toml` output. The base `codex/config.toml` and undeclared
profile outputs are forbidden.

`agentbridge instructions generate` LF-normalizes the source and atomically
creates or updates the declared profile. The renderer emits deterministic UTF-8
and LF bytes, a source SHA-256 comment, and exactly one TOML data key:
`developer_instructions`. TOML escaping round-trips Unicode, quotes,
backslashes, control characters, and the source's trailing newline. Parsed
`developer_instructions` must equal the normalized source exactly.

`agentbridge instructions check` is strictly read-only and byte-compares the
committed output with a fresh in-memory render. Catalog discovery additionally
rejects a missing, stale, malformed, symlinked, or undeclared output; extra TOML
data keys and blank or non-string prompts are errors. This makes `validate`,
`plan`, and the apply-time rediscovery gate fail closed when the source and
profile drift. Generated-output line endings are not normalized during this
comparison: a CRLF-materialized profile is stale, so the Catalog repository
must enforce LF checkout for `codex/*.config.toml` generated profiles.

The descriptor is generation metadata and is never an `InstructionFile`.
Generated profiles are ordinary Codex Instruction files, so planning, target
ownership, symlink/copy delivery, drift detection, backup, update, and removal
all reuse the existing per-file lifecycle. A pre-existing runtime
`<config_home>/<name>.config.toml` remains unmanaged and conflicts even when its
bytes equal the generated source.

For a managed regular-file COPY only, a destination may retain a bounded
product/user-owned runtime suffix. Its only optional top-level fields are
`model`, `model_reasoning_effort`, `plan_mode_reasoning_effort` (nonblank
strings), `projects` (each identifier maps to exactly `trust_level` with value
`trusted` or `untrusted`), `hooks.state` (each identifier has a lowercase SHA-256
`trusted_hash` and optional boolean `enabled`), and
`tui.model_availability_nux` (identifiers map to nonnegative integers, not
booleans). Identifiers and scalar strings are nonblank and C0/C1-control-free.
No model/reasoning enum or runtime authority is inferred. Hook state retains
the literal column-zero `[hooks.state]` header without a trailing comment.

An incremental normalized-prefix hash identifies the recorded managed bytes
even when model preferences precede Hook state. The parser checks the managed
developer-instructions-only document, closed suffix, and complete TOML
boundary, including duplicate-key rejection. The recorded digest is never
changed to adopt runtime data. A no-op does not rewrite the file; updates,
backups, and deselection preserve the suffix byte-for-byte. This is preservation
of existing local state, not generation, editing, authority validation, or
cross-target synchronization. Other Instructions, base config, symlinks,
unmanaged profiles, alternate Hook-header formatting, malformed state, and
unknown extra data still conflict. POSIX apply
creates or repairs these profile copies and their retained backups to mode
`0600`; Windows uses inherited ACLs instead of treating POSIX mode bits as an
access-control guarantee.

## Product-specific rendering

For each selected product, the renderer copies `common/` and then that product's
overlay into a separate package tree:

```text
<state_dir>/builds/<digest>/plugins/codex/<name>/
<state_dir>/builds/<digest>/plugins/claude-code/<name>/
```

Files at the same output path must be byte-identical; otherwise rendering fails.
Raw filesystem permission bits do not participate in overlay identity, source or
rendered digests, or marketplace integrity. The renderer never combines Codex
and Claude Code manifests in one package, but it also does not inspect textual
absolute/`..` path references inside manifests or `.mcp.json`.

Because file mode is not a portable identity, the bridge does not guarantee that
an executable bit survives Git, Windows, WSL, or another filesystem. Hook and MCP
commands should name an explicit interpreter, such as `python script.py`, and
use product metadata where the product exposes execution intent.

Hook bundles are combined into a generated `agent-config-bridge-hooks` package
for each selected product. Hook event arrays from `common/hooks.json` and the
matching product overlay are appended. This is a structural merge only: the
bridge does not infer event equivalence, rewrite handlers, or verify blocking
semantics. It type-checks the known optional `commandWindows`,
`additionalContextLimit`, `statusMessage`, and `async` fields but does not infer
runtime support from their presence. Authors must keep non-portable
declarations in product overlays.

Rendering first captures every selected Plugin/Hook artifact as an exact
descriptor-checked frozen tree. Planning derives both the marketplace action
digest and human review strings from those same captured entries, listing
`command` and `commandWindows` separately. Before either planning or rendering
uses a snapshot, the captured entries are privately materialized and passed
through the existing artifact-tree, Plugin manifest, and Hook document Catalog
validators. Apply/register freeze the inputs again and require that validated
snapshot to equal the reviewed RENDER action before any captured file reaches
the package renderer. Contained source symlinks resolve only through captured
tree entries. A live catalog rediscovery and digest check still runs after
rendering, so the frozen-input binding supplements rather than replaces normal
staleness detection.

The `gemini` product has no marketplace package. Its hook plugin is rendered by
a separate agy renderer from each artifact's `gemini/hooks.json`
(`gemini_hooks.py` validates the schema without importing other Bridge modules),
merged into one `agent-config-bridge-hooks` plugin, and installed by `apply`
into `<config_home>/plugins/`. Each handler is rendered for the target OS:
`command` for Linux (`/bin/sh`) and `commandWindows` for Windows (`cmd.exe`), so
the package digest differs per OS. agy hook documents are never derived from
`common/` or the Codex/Claude Code documents.

Every immutable build contains both marketplace documents and an integrity
marker. Before reuse, the complete generated tree is rehashed and its Plugin
lists/manifests are checked. The bridge then copies the build to
`<state_dir>/marketplace`, validates the copy, and replaces the previous
published snapshot. Product registration always points to this stable path.

Package versions are part of cache correctness:

- both manifests for a canonical Plugin require the same strict SemVer;
- changing any rendered Plugin content requires increasing both matching
  manifest versions;
- a non-empty Hook catalog requires `hooks/.version` with strict SemVer;
- changing any generated Hook package content requires increasing
  `hooks/.version`.

For a package name present in both the current published snapshot and its
replacement, the renderer rejects changed content unless the new strict SemVer
has higher precedence. This protects the immediate cache transition only. The
bridge has no permanent release ledger, so deleting state or removing and later
re-adding a package removes that comparison history.

## Settings projection

Settings are native fragments rather than a translated common schema:

```text
catalog/settings/<bundle>/codex/config.toml
catalog/settings/<bundle>/claude-code/settings.json
```

For a target selecting `settings`, every fragment for that target's product is
flattened into explicit leaves. Mappings are containers; arrays and scalar
values are atomic leaves. Duplicate paths and ancestor/descendant claims across
bundles are rejected. The destination is the product's user-level public
Settings file under `config_home`.

Planning compares the desired leaves with the destination and target-scoped
digest-only ownership state. A new leaf can claim only an absent path. An
existing unowned leaf is a conflict even when its value equals the desired
value. A previously owned leaf can be updated or removed only while its current
value matches the recorded digest. Cleanup prunes only empty mapping containers
that the bridge recorded as created.

Apply reparses and rehashes the destination immediately before an atomic
same-directory replacement. Codex TOML editing preserves unrelated comments and
formatting. Claude JSON preserves unrelated values but may normalize formatting.
Ownership state does not retain the original or displaced values, so unrelated
product configuration is not copied into bridge state.

## MCP server projection

An MCP server is declared once in `catalog/mcp/<name>/server.toml`
([ADR-0009](adr/0009-register-mcp-servers-by-owned-entry.md)). Schema version 1
accepts only `schema_version`, `transport` (`stdio` or `http`), `command`,
`args`, `url`, `env_vars`, `bearer_token_env_var`, a required `[package]`
(`ecosystem`, `name`, `version`), and a required `[access]` (`mode`, `paths`).
Unknown keys, wrong-transport values, an `npm`/`pypi` pin that does not appear
in `args`, a URL with userinfo, a query, a fragment, or `;` path parameters, a
bearer token on a non-`https` URL other than loopback `http`, control
characters, and any placeholder other than `{user_home}` are validation errors.
`command`, `args`, and `url` are also checked for common token shapes,
credential-named flags with a value, and a `NAME=value` assignment in `command`;
the error names only the field and argument index. That check is a heuristic,
and catalog review stays the control. `validate`, `plan`,
and `doctor` parse every manifest. Governance gates each server per target with
`capability_kind = "tool"` and `delivery = "mcp-registration"`; a `tool`
capability must deliver only `mcp/` artifacts and vice versa (GOV038).

A `LeafMcpLayout` describes a product whose servers are owned leaves in a config
file: the container key (`mcp_servers` or `mcpServers`), the server keys, the
unowned children, and the arrays that count as absent when empty. Codex and
gemini (`mcpServers` in `<config_home>/mcp_config.json`, unowned `disabled`)
share one engine. A gemini `disabled` leaf is ignored while the server is
declared and removed with the table, as Codex `tools` are.

The products keep their native writers (gemini has its own row below):

| Product | Delivered by | Desired shape | Ownership |
| --- | --- | --- | --- |
| Codex | `apply` | owned leaves `mcp_servers.<name>.{command,args,env_vars}` or `{url,bearer_token_env_var}` in `<config_home>/config.toml`; empty lists are omitted | `mcp_leaves` and `created_containers` in `targets/<target>/mcp.json`, separate from Settings |
| Gemini (Antigravity CLI) | `apply` | owned leaves `mcpServers.<name>.{command,args}` or `{serverUrl}` in `<config_home>/mcp_config.json`; unowned `disabled` | `mcp_leaves` and `created_containers` in `targets/<target>/mcp.json`, separate from Settings |
| Claude Code | `register` | `claude mcp add-json --scope user <name> <json>`; an update is `remove` then `add-json`; a deselection is `remove` | `claude_servers` (name → spec digest) in `targets/<target>/mcp.json`; `plugins.json` holds no MCP data |

Codex leaves use the Settings owned-leaf engine with source IDs `mcp/<name>`, so
comments survive and unowned children such as `tools.<tool>.approval_mode` are
never owned or compared while the server stays declared. Each desired server
table is claimed: a desired server may create it, but when no owned leaf lies
below it and the table already exists with any child (credentials, approvals,
or the other transport), the table is one unowned conflict and none of its
leaves are planned, so only `mcp adopt` can take it over. The engine accepts
owned-table rules for MCP servers: when a plan removes every owned leaf of a
server and their digests still match, the whole `mcp_servers.<name>` table is
removed if its remaining children are only `tools` or empty `args`/`env_vars`
arrays, because Codex rejects a server table without a transport. Any other
leftover key turns the removal into a conflict that names the keys. A declared
server whose table carries such extra keys gets a plan warning instead, and a
removal that deletes `tools` approvals gets a warning with their count. Because
tomlkit stores the comment block above the next table header inside the
preceding table, apply puts the comment lines that end a removed table back in
place: above the following sibling, or after anything added to the same
container, so a note for the next table survives byte-for-byte. Key names read
from the file are escaped before they reach plan, doctor, or adoption output. A
Settings fragment that declares
`mcp_servers` is rejected, so the two ownership records never claim the same
path. `apply` re-plans the MCP patch against the fresh file and requires the
reviewed desired digest before the atomic replacement.

For Claude Code, planning reads `mcpServers` from the user config
(`<user_home>/.claude.json` for the default profile, otherwise
`<config_home>/.claude.json`) and compares normalized specs: a missing `type`
is `stdio`, missing stdio `args` and `env` are empty, and empty http `headers`
are dropped. Rendered specs contain only `${NAME}` references for environment
variables and bearer tokens. The plan carries one `register` action per Claude
target that is a no-op or a conflict; pending work appears as command hints.
An unowned same-name entry, a changed owned entry, a missing owned entry, a
blocked Codex table removal, and an unreadable or invalid user config are
conflicts. Like every other conflict they make `plan.has_conflicts` true, which
blocks `apply`, `register`, and `sync-skills`. Pending Claude registration is
not a conflict and blocks none of them; `doctor` reports it as a warning.
Targets on another platform get a warning instead of commands.

`agentbridge mcp adopt` previews, then records ownership of unowned entries
whose values exactly equal the rendered declaration, without touching product
configuration. Codex requires every declared leaf to be equal, treats an empty
`args` or `env_vars` array as absent, and allows no key in the table besides
the declared leaves and `tools`; Claude requires equal normalized JSON.
`agentbridge mcp release` is the inverse: it forgets ownership of selected
servers (Codex leaves and created containers, or Claude name and digest),
including owned entries that are missing or drifted and targets that no longer
select `mcp` but still hold ownership. Conflict details and doctor messages for
those entries name `mcp release --name <name>`. Both commands are limited to
targets on the current platform, preview before writing, re-check before
writing, fail closed on orphaned state, and change only `mcp.json`. There is no
state lock, so `register`, `mcp adopt`, and `mcp release` must not run
concurrently for one target; a lost ownership update shows up on the next plan
as an unowned conflict.

## Host-managed Schedules

A Schedule is a product-neutral recurring CLI intent:

```toml
schema_version = 1
cron = "0 9 * * 1-5"
timezone = "Asia/Seoul"
working_directory = "workspace/project"
timeout_seconds = 1800
```

The five-field cron grammar is numeric and deliberately excludes vendor
extensions. The IANA timezone is evaluated for each real UTC minute, including
DST transitions. `working_directory` is a portable POSIX-style relative path
that must resolve to a real directory beneath the target `user_home` when
`apply` renders the immutable target snapshot. `PROMPT.md` is passed on standard
input; catalog Schedules cannot define environment variables.

`register` installs one target-scoped, once-per-minute heartbeat, not one host
job per Schedule:

- Linux: a marked block in the current user's crontab;
- Windows: `AgentConfigBridge-Heartbeat-<target>` in Task Scheduler, using the
  current user's interactive token and least privilege.

Both invoke an absolute `agentbridge schedule tick` command with an absolute
configuration path, target name, and validated absolute product CLI path. The
tick briefly acquires a non-blocking target lock to claim one snapshot/minute,
records that claim, then releases the lock before vendor work starts. A duplicate
claim is skipped and missed minutes are not replayed.

Each product invocation holds a separate lock keyed by target and Schedule name.
If the same Schedule's previous invocation is still active, only that recurrence
is skipped; other Schedules and later minute claims can continue. Codex receives
an ephemeral `codex exec` invocation; Claude Code receives a non-persistent
`claude --print` invocation. Prompt text stays on standard input, vendor
invocation does not use a shell, and the bridge adds no permission-bypass
option.

Windows Task Scheduler uses `MultipleInstancesPolicy=Parallel` and
`ExecutionTimeLimit=PT0S`. This lets the next minute heartbeat start and avoids
Task Scheduler terminating a legitimate long vendor invocation. Bridge minute
claims and per-Schedule locks provide overlap control, while each canonical
Schedule's `timeout_seconds` bounds its product subprocess.

Scheduler ownership is separate from the rendered snapshot. A marked crontab
block or Windows task is updated or removed only while both its embedded digest
and target ownership record agree. `apply` publishes Schedule content;
`register` owns the host heartbeat. Deselecting `schedules` therefore requires
both commands to remove the snapshot and heartbeat safely.

This design does not integrate with product-native scheduler storage. Codex
scheduled tasks are web/Desktop-managed. Claude CLI loop tasks are
session-scoped, Claude Desktop exposes only the prompt file as public local task
storage, and Remote Routines are account-owned cloud resources. The bridge does
not read or write any of those private or product-managed lifecycle records.

## Planning

`instructions check`, `validate`, `plan`, and `doctor` are read-only.
`instructions generate` is a separate, explicit Catalog-generation step.
Planning reads configuration, catalog content, destination paths, generated
marketplace integrity metadata, and bridge ownership records. It reports:

- Skill link/copy creates, updates, removals, no-ops, and conflicts;
- Instruction file link/copy creates, updates, removals, no-ops, and conflicts;
- aggregate Settings leaf create/update/remove/no-op/conflict counts;
- aggregate Codex MCP leaf counts and one Claude MCP registration action per
  target, plus a review item per server with its transport, command or URL,
  access mode and paths, package pin, and environment-variable names;
- whether the stable marketplace must be created or refreshed;
- whether each per-target Schedule snapshot must be published or removed;
- explicit product CLI commands for registration and reconciliation;
- Hook event, matcher, handler type, and command/URL/prompt review items;
- Plugin manifest or `.mcp.json` command/URL review items;
- compatibility warnings such as the Claude Code Desktop session boundary and
  the host-managed/native-Desktop Schedule boundary.

Text command previews use POSIX environment assignment/quoting for Linux targets
and PowerShell `$env:` assignment plus single-quoted arguments for Windows
targets. A default Claude profile is represented as `env -u
CLAUDE_CONFIG_DIR` on POSIX and `Remove-Item Env:CLAUDE_CONFIG_DIR` in
PowerShell. JSON plans expose argv, environment assignments, and
`environment_unsets` separately. When the running host and target platforms
differ, planning omits registration commands and emits a warning to rerun from
the target platform with native paths.

Planning does not probe product versions or feature capabilities, run vendor
schema validators, resolve executable arguments, or validate an installed cache.
Review items are an inspection aid, not a safety certification, and may include
literal command or URL values from the catalog.

`doctor` separately validates the exact explicit or PATH-selected product
launcher and invokes it with `--version`. A missing or invalid configured
launcher is an error; ambient PATH discovery and version-probe failures are
warnings unless an explicit launcher caused them. When Plugin or Hook
registration is relevant, Doctor also uses the same shared, read-only registry
probe as `register` and reports absent/owned, foreign, malformed, or skipped
marketplace state. Both probes capture bytes and decode vendor text as strict
UTF-8 rather than using the host locale. These checks validate executable
identity and registration readiness; they do not certify Plugin, Hook,
Settings, or Schedule feature semantics. Doctor also reports MCP manifest
validity (`mcp.manifests`) and, per target, owned-entry drift (`mcp.drift`),
missing owned entries (`mcp.missing`), unowned same-name entries
(`mcp.unowned-conflict`), blocked Codex table removals (`mcp.removal-blocked`),
an unreadable Claude user config (`mcp.claude-config`), and unreadable MCP
ownership state (`mcp.state`) as errors; pending Claude registration
(`mcp.pending-registration`) and extra unowned keys in owned Codex tables
(`mcp.unowned-keys`) as warnings; and a target on another platform
(`mcp.platform-skipped`) as information. Messages name servers, key names, and
files, never values. The marketplace preflight and `claude plugin` probe run
only for Plugin command hints, never for MCP hints.

## Apply and filesystem reconciliation

Before `apply`, the bridge rediscovers the catalog and rebuilds the complete
plan. If the newly derived plan differs from the reviewed plan, apply stops as
stale. Selected source or relevant destination/ownership changes normally alter
the plan; damage that does not change plan identity can instead fail a later
integrity check. Any planned conflict aborts before the action loop starts.

Actions then run sequentially:

- the marketplace build and stable published snapshot are rendered as needed;
- governed Hook attribution files are included under
  `licenses/<hook>/` in each rendered product Hook plugin;
- Hook attribution declarations participate in marketplace identity, so a
  declaration change cannot reuse an older immutable build;
- selected product Settings leaves are patched and their digest-only ownership
  state is updated;
- immutable per-target Schedule snapshots are published or deselected pointers
  are removed;
- Linux `auto` mode creates standalone Skill directory symlinks;
- Windows `auto` mode creates managed standalone Skill copies;
- Instruction destinations use the same selected copy/symlink mode at the
  allowlisted file level;
- generated Codex profiles use that same Instruction path; apply never invokes
  the profile generator or repairs Catalog drift;
- a replacement managed copy is staged and verified next to its destination;
- before a managed Skill-copy update or removal, the old destination is copied
  non-destructively into its final `state_dir/backups/<target>/...` path and
  that snapshot's marker, source identity, and installed digest are verified;
- a managed Instruction-copy update or removal instead binds parsing, exact
  bytes, and identity to one descriptor observation, revalidates that
  observation, atomically renames the destination to a private sibling, and
  only then retains and verifies the backup from that exact displaced file;
- a symlink-to-copy migration similarly recreates and verifies the old link in
  the final backup path rather than moving the live link across filesystems;
- for managed Skill copies, after snapshot creation the live destination is
  revalidated immediately before mutation so drift during backup copying
  aborts without swapping it;
- updates use a same-filesystem destination swap, atomically install the staged
  copy, and then remove the redundant swap;
- deselection unlinks a still-matching recorded symlink;
- managed-copy deselection uses the same verified snapshot-first rule and then
  removes a same-filesystem swap; if swap cleanup partially fails, recovery is
  staged afresh from the retained backup, verified, and atomically installed at
  the original destination without consuming the backup;
- drift, changed ownership, or an unmanaged destination becomes a conflict;
- successful reconciliation writes target-scoped Skill, Instruction, and
  Settings ownership state.

An existing canonical-pointing symlink or valid managed-copy marker is not, by
itself, ownership proof. It can be a no-op or update only when that same target
has a matching prior Skill ownership entry. A target with non-empty prior Skill
state also reserves its physical Skill root during `components = []` cleanup;
path aliases and Windows case variants cannot transfer the root until the old
target completes an empty reconciliation and is then removed or disabled.

The current alpha does not hold a target lock and does not wrap all actions in
one atomic transaction. Individual managed-copy and marketplace replacements use
temporary paths and local replacement checks, but a later action can fail after
an earlier one succeeded. Managed-copy operations perform the localized
snapshot/swap recovery described above, but there is no transaction-wide
rollback or recovery log. Run a fresh `plan` after an interrupted apply;
retained managed-copy backups remain available for manual recovery. The
Instruction copy/backup/install path does not fsync file contents or parent
directories and therefore makes no power-loss durability claim.

## Plugin, Hook, MCP, and Schedule registration

`register` is deliberately separate from `apply`. It requires confirmation,
refuses targets whose platform differs from the current host, rechecks the plan
and scheduler inspection, publishes the marketplace, and executes product
commands sequentially with the target's product-home environment. Codex always
receives `CODEX_HOME`; Claude removes an inherited `CLAUDE_CONFIG_DIR` for the
default profile and sets it only for a custom `config_home`, because default
profile metadata lives beside `<user_home>/.claude`. It then reconciles any selected or previously owned
scheduler heartbeat.

Claude MCP registration refuses to start while the target has MCP conflicts and
requires the fresh MCP plan to equal the reviewed one. Before each command it
re-reads the user config: `remove` runs only while the entry still matches its
recorded digest, and `add-json` only while the name is absent. Ownership is
written after each successful command, and after `add-json` the stored entry
must equal the requested spec. A failed command stops the run with the
completed steps recorded, so the next plan reconciles from the real state.

The desired installation set is the selected canonical Plugins plus the
generated Hook Plugin when Hooks are selected. Registration:

- removes only names recorded by an earlier successful bridge `register` run;
- registers or refreshes the stable marketplace;
- installs or refreshes the desired product packages;
- explicitly runs Claude's marketplace and Plugin update commands;
- writes `state_dir/targets/<target>/plugins.json` after that target's commands
  succeed.

Unrelated product installations are never removed. Commands copied from a plan
and run manually bypass bridge ownership recording, so later deselection cannot
reconcile those manual actions. Product CLIs remain authoritative for cache
contents, trust, permission prompts, and whether an installation is usable.
Likewise, a manually created or edited scheduler entry is never adopted by
name; an unrecorded or digest-mismatched heartbeat is a conflict.

Target `name` is also the key below `state_dir/targets`. Before changing a
target's name, product, or home—or deleting it—retain the old identity, set its
`components = []`, then run `apply` and `register` to reconcile Skills,
Instruction files, Settings, Codex MCP leaves, Schedule snapshots, registered
Plugins/Hooks, Claude MCP registrations, and the host heartbeat.
After the empty ownership records are cleared, the target can be changed or
removed. Otherwise its state directory is orphaned; diagnostics fail and
state-changing commands stop rather than guessing a
replacement identity or deleting it. Restore the old target identity and
complete the empty reconciliation before continuing.

Plugin ownership records also bind the product home and stable marketplace
source. If only the repository or `state_dir` path moves, registration performs
an explicit uninstall/remove/add/install migration so a product never retains
the same marketplace name at a stale absolute source. Before the first
product command, a read-only registry preflight accepts only an absent entry,
the recorded old source, or the desired new source from a partial retry. Without
prior ownership state, only absence or the desired source is accepted, so a
Claude marketplace add cannot silently replace another checkout's same-name
entry.

Codex registry parsing accepts either an absolute `root`-only local entry
(observed in 0.144.4) or an expanded local entry whose absolute `root` and
`marketplaceSource.source` agree (observed in 0.144.6). A shared parser and
strict UTF-8 subprocess transport serve both Doctor and registration, so schema
or decoding drift cannot pass one gate and fail differently at mutation time.

With no `--target` arguments, `register` selects enabled targets for the current
host platform only. An explicitly selected target for another platform remains
an error.

## State and ownership

`state_dir` contains generated, bridge-owned operational data:

```text
state_dir/
├── builds/<digest>/                 # immutable marketplace builds
├── marketplace/                    # stable marketplace snapshot
├── schedule-builds/<digest>/<target>/snapshot.json
├── schedules/<target>.json          # stable Schedule pointer
├── schedule-runtime/                # claim/run locks + minute marker
├── backups/<target>/...             # verified Skill/Instruction backups
├── retention/                       # 0700 capture runs and quarantine (apply only)
└── targets/<target>/
    ├── skills.json                  # standalone Skill ownership
    ├── instructions.json            # file-granular Instruction ownership
    ├── plugins.json                 # Plugin registration ownership
    ├── settings.json                # owned paths/value digests
    ├── mcp.json                     # MCP ownership: Codex/gemini leaves/containers, Claude name → digest
    ├── hook-plugin.json             # gemini hook-plugin ownership (plugin name, source id)
    └── scheduler.json               # heartbeat ownership
```

`agentbridge state prune` defines bounded retention planning for two generated
subtrees.
`bridge.retention.marketplace_builds` defaults to 20, and
`bridge.retention.skill_backups` defaults to 3 per target/Skill; both must be
integers of at least one. Planning remains read-only, never creates
`retention/`, and reports candidates under those limits.

[ADR-0008](adr/0008-generation-bound-retention-capture.md) defines
generation-bound capture. Phase 1 makes only POSIX Skill backup directory
snapshots actions. Each action records `generation`, `capture_digest`, and
`entry_count`, and the plan records the identities of the kept snapshots in
each affected group.

Everything else selected past a limit is a `deferred` entry with a reason:

- marketplace builds;
- terminal symlink snapshots;
- native Windows candidates;
- snapshots changed within the 15-minute quiescence window (newest `ctime` in
  the tree);
- every candidate when the capability probe fails.

Deferred entries are kept, are not actions, and never make `--yes` fail.

Under `.agentbridge-retention.lock`, `--yes` first recovers interrupted runs
and then requires an equal fresh plan. Each action is then:

1. renamed by descriptor into `retention/capture/<run>/`;
2. recorded as `captured` in an atomically replaced `manifest.json`;
3. verified after the move, and its group's kept snapshots re-checked;
4. recorded as `verified`;
5. checked again for its identity and for mounts, then deleted with
   descriptor-based `rmtree`;
6. recorded as `deleted`.

A mismatched real directory is renamed back when its name is free; anything
else is moved to `retention/quarantine/<run>/`, which stays a blocker until an
operator acts. A mount found in a verified slot is quarantined. An interrupted
run is reported as non-blocking `recovery_pending`.

The prune JSON stays at `schema_version` 1. `converged` means no non-deferred
actions and no blockers. Additive fields are `fully_converged`, `deferred`
(each with a `reason_code`), `deferred_bytes`, `recovery_pending`, `capture`,
`restored`, `quarantined`, `busy`, `pending_cleanup`, and `recovered`.
`actions`, `blockers`, and `safe` describe the reviewed plan; `converged`,
`fully_converged`, `deferred`, `deferred_bytes`, `recovery_pending`, and
`capture` describe the final plan. Exit status 0 with `applied: true` implies
`converged: true`. Any other apply exits with status 2, and `--json` prints the
payload with `applied: false`, `error`, and what was already deleted.

Backup naming and the marker schema are unchanged. The published marketplace
build is pinned even when it is older than the normal cutoff; a missing
corresponding immutable build is a blocker.

Instruction backups below `backups/<target>/instructions/` are deliberately
excluded because their file-granular layout has a different lifecycle. A
terminal symlink snapshot remains a valid historical Skill backup and is
deferred, never unlinked automatically. Any unexpected name, special node,
redirected ancestor, invalid build marker, mismatched Skill marker/digest,
malformed capture manifest, unknown capture entry, or quarantined capture
remains a global blocker.

This state is designed to be non-secret: the bridge never writes product auth,
session, trust, cache, or conversation state there. The ownership files contain
target IDs, artifact names, paths, link modes, and content/value digests—not
credentials or displaced Settings values. Rendered output and backups reproduce
canonical catalog content, so secrets must not be placed in the catalog.

On POSIX, newly written target ownership files and Schedule snapshot/runtime
files use mode `0600`, and their managed directories use `0700`; a newly created
vendor Settings file also starts at `0600`, while an existing file retains its
mode. These numeric modes do not establish a Windows DACL. On Windows, inherited
ACLs remain authoritative, so operators must choose user-private ACL-protected
locations for `state_dir` and product homes.

The schema physically resolves existing symlink/junction ancestors and rejects
equal, ancestor, or descendant overlap between `catalog` and `state_dir`, and
between either bridge path and every enabled target's `config_home` or Skill
discovery root. Windows-target comparisons are case-insensitive, including in
mixed-platform configurations. Keep these paths in isolated sibling trees;
merely sharing a `user_home` ancestor is allowed. See
[ADR-0002](adr/0002-never-share-runtime-state.md) and [security.md](security.md).

## Alpha limitations

- No all-actions atomic transaction, apply/register lock shared with retention, automatic
  rollback, or recovery log. Schedule ticks use a separate runtime lock.
- External mutation and ownership-state persistence are separate steps. A crash
  after a Settings/product-registry/crontab/Task-Scheduler change but before its
  state write can leave a fail-closed conflict that requires inspection and
  explicit reconciliation.
- Symlink mode is live; canonical Skill edits are visible immediately without
  another `apply`.
- No automatic product capability inference, arbitrary vendor artifact
  validation, or full installed-state validation. Doctor's selected-CLI
  `--version` probe is informational.
- Product CLIs own trust, permissions, plugin caches, and refresh behavior.
- Manual product commands do not update bridge ownership records.
- Settings are schema-preserving native fragments, not a cross-product
  translation; arrays are owned and replaced as atomic leaf values.
- Host Schedules run fresh CLI processes, do not replay missed minutes, and do
  not appear in product-native scheduler views.
- Codex scheduled tasks, Claude Desktop scheduled task metadata, Claude CLI
  loops, and Claude Remote Routines remain product-owned and unsynchronized.
- Raw filesystem permission bits are not preserved as content identity; use an
  explicit interpreter instead of relying on executable mode.
- Plugin and Hook changes are compared only with overlapping packages in the
  current published snapshot and require a strict SemVer precedence increase.
- Renamed/deleted targets can leave orphan ownership state unless reconciled
  empty first.
- Claude Code Desktop is available on Linux beta. Plugins load only in Local or
  SSH sessions; Remote (cloud) and WSL sessions do not load them.

## References

- [OpenAI: Build skills](https://learn.chatgpt.com/docs/build-skills)
- [OpenAI: Build plugins](https://learn.chatgpt.com/docs/build-plugins)
- [OpenAI: Hooks](https://learn.chatgpt.com/docs/hooks)
- [OpenAI: Scheduled tasks](https://learn.chatgpt.com/docs/automations)
- [OpenAI: Codex configuration](https://learn.chatgpt.com/docs/config-file/config-basic)
- [Anthropic: Extend Claude with skills](https://code.claude.com/docs/en/skills)
- [Anthropic: Create plugins](https://code.claude.com/docs/en/plugins)
- [Anthropic: Plugin marketplaces](https://code.claude.com/docs/en/plugin-marketplaces)
- [Anthropic: Hooks reference](https://code.claude.com/docs/en/hooks)
- [Anthropic: Claude Code configuration](https://code.claude.com/docs/en/configuration)
- [Anthropic: Claude Code scheduled tasks](https://code.claude.com/docs/en/scheduled-tasks)
- [Anthropic: Desktop scheduled tasks](https://code.claude.com/docs/en/desktop-scheduled-tasks)
- [Anthropic: Remote Routines](https://code.claude.com/docs/en/web-scheduled-tasks)
- [Anthropic: Claude Code on desktop](https://code.claude.com/docs/en/desktop)
