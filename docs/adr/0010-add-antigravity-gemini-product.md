# ADR-0010: Add Antigravity (agy) as the `gemini` product

## Status

Proposed — 2026-12-14

## Context

ReS runs Claude Code and Codex on the same operating base: catalog-owned
instructions, skills, hooks, settings, and MCP servers, projected by the Bridge
on every host. Google's Antigravity CLI, `agy`, is a headless terminal agent
that replaces Gemini CLI. It shares its agent engine and its user configuration
directory with the Antigravity desktop app and IDE. ReS decided on 2026-12-14
to add it as a third product.

These facts come from the official Antigravity documentation. The
"Verification" section lists the ones a real installation must still confirm.

- Shared user configuration lives in `~/.gemini/config/`:
  - `hooks.json`
  - `mcp_config.json`
  - `skills/`, `rules/`, and `plugins/`
  - the always-on instruction files `AGENTS.md` and `GEMINI.md`
- CLI user settings live in `~/.gemini/antigravity-cli/settings.json`. This
  file holds `permissions.{allow,ask,deny}`, `agentMode`, `toolPermission`,
  and `trustedWorkspaces`.
- Conversation data lives in `~/.gemini/antigravity-cli/`, next to the
  settings file.
- Skills are also read from the cross-tool `~/.agents/skills/`. The Bridge
  already projects that directory for Codex.
- `hooks.json` has a group name at its top level and one or more event keys
  inside each group. The documented events are `SessionStart`, `PreToolUse`,
  `PostToolUse`, `PreInvocation`, `PostInvocation`, and `Stop`. Timeouts are
  in seconds. User hooks fail open.
- Verified with agy 1.6.1 on WSL and Windows: tool events (`PreToolUse`,
  `PostToolUse`) take matcher groups `{"matcher", "hooks"}` and agy silently
  ignores bare handlers there; the other four events take bare handlers. agy
  sets `PLUGIN_ROOT` (the plugin directory) and `PLUGIN_DATA`
  (`~/.gemini/antigravity-cli/plugin_data/<plugin>`) for plugin hooks. It runs
  hook commands with `/bin/sh` on Linux and `cmd.exe` on Windows, where `$HOME`
  stays literal and `sh` is not on `PATH`. Hook stdin is a JSON object with
  camelCase keys (`hookEventName`, `conversationId`, `cwd`, `transcriptPath`,
  `workspacePaths`, `lastUserInput`, `modelName`; tool events add `toolCall`
  with `name`, `args`, `id`). The shell tool is `run_command`.
- A plugin is a directory under `~/.gemini/config/plugins/<name>/`. It holds a
  manifest and its own `hooks.json`, `mcp_config.json`, `skills/`, and
  `rules/`. MCP tools from a plugin are namespaced `<plugin>_<server>`.
- MCP entries are `mcpServers.<name>`. Each entry uses either `command` with
  `args`, `env`, and `cwd`, or `serverUrl`. `httpUrl` and SSE are not
  supported.
- Global and always-on rules share a budget of 20,000 tokens, and each file is
  limited to 24,000 bytes. When the budget is exceeded, agy demotes the largest
  files to on-demand pointers.

Orca already writes an `orca-status` group into `~/.gemini/config/hooks.json`
on both hosts for its session status. Orca's writer edits only the JSON path
under that group key, as seen in Orca's bundled `node-cli` code. That
observation comes from reading the code; it was not tested at runtime. Orca
also writes Gemini CLI hooks into `~/.gemini/settings.json`. Gemini CLI is a
separate product, and this ADR does not touch that file.

`~/.gemini/skills/` is not owned by any Bridge projection. agy is not
documented to read it, but agy 1.6.1 does: a skill there loads next to the
skills from `~/.agents/skills/`.

## Decision drivers

- Same policy, skills, MCP servers, and memory hooks as the other two products,
  so `git-ops` rule 5 and the data boundaries also bind agy sessions.
- Never become a second writer of a file another tool regenerates (Orca's
  `hooks.json` group, product-written conversation and login state).
- Reuse the owned-leaf engine (ADR-0004), owned MCP entries (ADR-0009), and
  target-specific rendering (ADR-0001) rather than adding a new mutation model.
- Do not load any skill twice into agy.

## Considered options

### Hooks: edit `~/.gemini/config/hooks.json` by owned group

The Bridge would own a group key such as `agent-config-bridge` next to
Orca's `orca-status` group. That makes the Bridge a second writer of a file
Orca rewrites on its own schedule. Merge order across groups is also
undocumented.

### Hooks: deliver an Antigravity plugin package (chosen)

ADR-0003 already renders hooks into per-product plugin packages. A third
renderer writes `~/.gemini/config/plugins/<package>/` with the agy manifest
and `hooks.json`. The Bridge owns the whole directory, and `hooks.json`
stays Orca's alone.

### Skills: project into `~/.gemini/config/skills/`

This copies the same skills that agy already reads from `~/.agents/skills/`.
Two copies of a skill under one name give agy duplicate or ambiguous entries.

### Skills: rely on the shared `~/.agents/skills/` projection (chosen)

The `skills` component is not offered for `gemini` targets. A catalog skill
reaches agy when it targets Codex on the same platform. `doctor` warns when a
skill targets `gemini` but no Codex target on that host projects it, and
warns when `~/.gemini/skills/` has entries, because agy reads that directory
too and a skill in both places loads twice.

### Instructions: `~/.gemini/config/rules/*.md` vs one `GEMINI.md`

Rules files need YAML frontmatter, and the frontmatter contract is only partly
documented. One always-on file mirrors the Codex `AGENTS.md` path. Codex's file
is 9.6 KB, well inside the 24 KB per-file limit.

## Decision

1. Add `Product.GEMINI = "gemini"`. A `gemini` target has these defaults:
   - `config_home` is `<user_home>/.gemini/config`.
   - It is supported on `linux` and `windows`. On `macos` the catalog decides,
     and no Mac target is planned.
   - The components it can select are `instructions`, `hooks`, and `mcp`.
     `skills`, `settings`, `plugins`, and `schedules` are rejected at config
     load.
2. **Instructions.** The bundle `instructions/<bundle>/gemini/GEMINI.md` is
   delivered as `<config_home>/GEMINI.md`. The Bridge owns the whole file, as
   it does Codex `AGENTS.md`, and conflict and drift rules are unchanged.
   `<user_home>/.gemini/GEMINI.md` and `<config_home>/AGENTS.md` are never
   written. `doctor` warns when `<config_home>/AGENTS.md` is non-empty,
   because agy loads it as always-on policy next to the owned `GEMINI.md`.
   Catalog validation rejects a `gemini/GEMINI.md` larger than 24,000 bytes,
   because agy demotes larger files to an on-demand pointer, which would
   silently drop always-on policy.
3. **Hooks.** agy hook documents come only from each hook artifact's
   `gemini/hooks.json`, written in agy's own schema: one group key with agy
   event names. `common/` and the other products' documents are never
   translated into it, following ADR-0004's rule against invented
   translations. agy runs hook commands with `/bin/sh` on Linux and `cmd.exe`
   on Windows, which share no variable syntax, so a handler carries `command`
   for Linux and may carry `commandWindows` for Windows. The renderer emits
   the one that matches the target platform as `command` and never writes
   `commandWindows`; a Windows target whose selected handler has no
   `commandWindows` fails the plan. Commands locate scripts through agy's
   `PLUGIN_ROOT` (`"$PLUGIN_ROOT/..."` on Linux, `"%PLUGIN_ROOT%\..."` on
   Windows), so the package digest differs per OS. The renderer merges every
   selected artifact into one product plugin, `agent-config-bridge-hooks`,
   which is versioned by `catalog/hooks/.version` (ADR-0003). The rule is
   enforced in `plan`: when an owned installed plugin's digest differs from
   the newly rendered digest and its `plugin.json` `version` still equals
   `catalog/hooks/.version`, the action is a conflict ("hook plugin content
   changed without a catalog/hooks/.version bump"); an unreadable installed
   `plugin.json` (bounded, `lstat`-checked) is also a conflict. A version bump
   is an update.
   - `apply` installs the plugin as `<config_home>/plugins/agent-config-bridge-hooks/`
     and keeps a provenance marker. A directory there without the marker is
     an unowned conflict.
   - `<config_home>/hooks.json` is never read for planning and never written.
     `doctor` only reports whether an `orca-status` group exists.
4. **Settings.** Not offered in the first version. agy keeps
   `permissions.{allow,ask,deny}` as lists in
   `~/.gemini/antigravity-cli/settings.json`. ADR-0004 owns a list as one
   atomic leaf, so an entry that agy appends after a user approval would turn
   the whole target into DRIFT and block `apply`. Push and merge approval is
   enforced instead by `GEMINI.md` and a `PreToolUse` hook in the plugin that
   returns `ask` for `git push` and `gh pr merge`. Settings come back in a
   later ADR, after verification shows which keys agy writes.
5. **MCP.** Owned entries (ADR-0009) go in `<config_home>/mcp_config.json`
   under `mcpServers.<name>`, written by `apply` in the JSON engine. An `http`
   manifest renders as `serverUrl`, and `stdio` renders as
   `command`/`args`. A manifest that declares `env_vars` or
   `bearer_token_env_var` is a plan error for a `gemini` target until
   `${NAME}` expansion in `mcp_config.json` is verified. Plugin-scoped MCP is
   not used, so tool names stay unprefixed. Adoption and release work as they
   do for Codex.
6. **Ownership allowlist.** ADR-0002 is amended by adding exactly these
   `gemini` destinations to the Bridge allowlist:
   - `<config_home>/GEMINI.md`
   - `<config_home>/plugins/agent-config-bridge-hooks/`
   - the owned `mcpServers.<name>` entries in `<config_home>/mcp_config.json`

   Everything else under `~/.gemini/` stays outside Bridge ownership. That
   includes `hooks.json`, `config.json`, `projects/`, `sidecars/`, the
   `antigravity*/` data directories, and Gemini CLI's `~/.gemini/settings.json`.
7. **Implementation notes.**
   - `config.py` currently derives `<config_home>/skills` as the skill root
     for any non-Codex product, and its overlap check exempts only Claude
     Code. A `gemini` target must have no skill root and be exempt from that
     check.
   - Governance `_TARGET_PRODUCTS` gains `gemini`.
   - A skill that targets `gemini` is delivered through the Codex projection.
     `doctor` warns when the host has no Codex target that projects it.

## Implementation notes

Facts settled while building the product; they refine the Decision above.

- **config_home.** A `gemini` target's `config_home` must equal
  `<user_home>/.gemini/config`; config load rejects any other value. Isolate a
  separate agy installation with its own `user_home`.
- **`disabled` is unowned.** In `mcp_config.json`, `disabled` is an unowned
  product leaf, like Codex `tools` (ADR-0009): ignored while the server is
  declared, and removed with the table on deselection. `agy mcp add` writes
  `disabled: false`, and the user or IDE may toggle it, so owning it would turn
  a user toggle into DRIFT. `doctor` warns `mcp.disabled` (server names only)
  when an owned entry has it true. The adopt/release hint for an unowned
  conflicting entry comes from `doctor` `mcp.unowned-conflict`. With `mcp` not
  selected and nothing owned, `mcp_config.json` is never read.
- **Per-target hook set.** The plugin contains only the hooks selected for that
  target. Ownership requires both the provenance marker in the plugin directory
  and `state/targets/<target>/hook-plugin.json`. An unmarked directory, a
  foreign `source_id`, a marker without state, drift, or a symlinked or
  reparse-point `config_home` or `plugins/` is a conflict. `apply` re-renders
  and verifies the planned digest, re-checks `plugins/` before writing, and
  removes interrupted staging directories only when `plugins/` is safe. The
  tree digest covers names and bytes, not file modes (as for Skills). Backups
  are excluded from retention pruning. Switching an existing target name to or
  from `gemini` fails closed with the "restore the previous target identity"
  error.
- **Hook schema allowlist.** Exactly one group, named after the hook; the six
  documented events; bare handlers on lifecycle events and
  `{"matcher", "hooks"}` groups (non-empty string matcher) on tool events;
  `command` handlers with `type`, `command`, optional `commandWindows`, and
  optional finite positive `timeout`; no control characters; no other
  product's plugin-root variable (`CLAUDE_PLUGIN_ROOT` and the like). `command`
  must not use `%PLUGIN_ROOT%`/`%PLUGIN_DATA%`, and `commandWindows` must not
  use `$PLUGIN_ROOT`/`${PLUGIN_DATA}`, because the other shell leaves them
  literal. `gemini/scripts` must be a real directory and `gemini/hooks.json`
  a regular file.
- **Windows hook commands.** Prefer a `.cmd` script
  (`"%PLUGIN_ROOT%\scripts\<hook>\<file>.cmd"`), which `cmd.exe` runs with no
  interpreter on `PATH`; `powershell.exe -NoProfile -NonInteractive
  -ExecutionPolicy Bypass -File "..."` and `py -3 "..."` also work. Avoid
  `python3`, which can resolve to the Microsoft Store stub, and bare `python`,
  which depends on `PATH` order. Quote `%PLUGIN_ROOT%`; user profiles can
  contain spaces. All four forms ran in agy 1.6.1 with a profile path that
  contained a space.
- **Doctor.** Never edits or reports values of Orca's `hooks.json`; it reports
  only whether an `orca-status` group exists (bounded read, `O_NOFOLLOW`,
  `O_NONBLOCK`). It warns on a non-empty `<config_home>/AGENTS.md` (follows
  symlinks like agy, never opens devices or FIFOs) and on a non-empty
  `~/.gemini/skills` (`gemini.skills-dir`). It reads agy's
  `plugins.agent-config-bridge-hooks.enabled` in `<config_home>/config.json`
  (bounded, `O_NOFOLLOW`, never written): `false` is a `hooks.disabled`
  warning, and a missing entry is informational because agy seeds `true` when
  it first discovers the plugin. `skills.gemini-projection`
  warns when gemini-targeted skills are missing from a same-platform Codex
  `.agents/skills`. Marketplace preflight and `settings.json` hook checks are
  skipped for gemini.
- **Never written by the Bridge:** `<config_home>/hooks.json`,
  `<config_home>/AGENTS.md`, `~/.gemini/antigravity-cli/settings.json`, and
  `~/.gemini/GEMINI.md`.
- **Verified with agy 1.5.30 in a sandbox `HOME`**: a plugin directory with
  `plugin.json` and `hooks.json` is auto-discovered and passes
  `agy plugin validate`; `agy mcp add` writes
  `{"mcpServers":{"<n>":{"disabled":false,"serverUrl":...}}}`.
- **Verified with agy 1.6.1 on WSL and Windows** (logged-in `agy -p` in
  sandbox homes): plugin hooks and `<config_home>/hooks.json` groups both fire;
  agy seeds `config.json` `plugins.<name>.enabled = true` on first discovery;
  `<config_home>/GEMINI.md` is loaded; `~/.agents/skills` and
  `~/.gemini/skills` are both loaded; a `serverUrl` entry for loopback SAMC
  (`http://127.0.0.1:7337/mcp`) lists and calls its tools, and Windows agy
  reaches it through WSL localhost forwarding; the Windows launcher is
  `agy.exe` under `%LOCALAPPDATA%\agy\bin`; the Windows layout matches under
  `%USERPROFILE%`. The Windows hook shell is `cmd.exe`, which is why hooks
  are rendered per OS.

## Consequences

### Positive

- agy receives the same rules, MCP servers, and memory hooks through reviewed
  catalog changes. Plan and doctor report drift on all three products.
- Orca's status hooks and the Bridge's hooks never share a file.
- No duplicate skills.

### Negative

- Skill delivery to agy depends on the Codex projection on the same host,
  and a Codex-targeted skill cannot opt out of agy: every skill in
  `~/.agents/skills/` loads into agy sessions.
- The Bridge cannot write global rules for agy that differ per file. All agy
  policy is in one file, bounded by the 20,000-token budget.
- agy loads the plugin directory. The plugin-enablement switch in agy's own
  `config.json` can disable it, and the Bridge does not own that switch;
  `doctor` only reads it and warns when it is `false`.
- Every selected gemini hook handler needs a `commandWindows` before a
  Windows gemini target can select it.

### Security

- The `PreToolUse` hook is advisory. User hooks fail open.
  The git-ops rules in `GEMINI.md` remain the primary control, as they are for
  the other products.
- The Agent Organization boundary applies. An agy process started for the
  organization must use its own `user_home`, never ReS's
  `~/.gemini/config`. Otherwise the SAMC memory hook copies organization turns
  into SAMC. A SAMC-side guard in the planned `gemini` memory client is a
  separate shared-agent-memory-core change and does not exist yet; this ADR
  does not rely on it.

## Verification before Accepted

Confirm each item on a real `agy` installation on WSL and Windows. Record the
agy version for each.

1. Plugins under `~/.gemini/config/plugins/` load without being registered,
   and the hooks in them fire. Verified (agy 1.6.1, WSL and Windows).
2. `~/.agents/skills/` is read, and `~/.gemini/skills/` is not. Wrong:
   both are read (agy 1.6.1); `doctor` warns `gemini.skills-dir`.
3. `~/.gemini/config/GEMINI.md` is always loaded (verified, agy 1.6.1). The
   demotion threshold was measured: files above 24,000 bytes become an
   on-demand pointer. Not yet measured.
4. `serverUrl` works with the loopback SAMC endpoint. Verified (agy 1.6.1,
   WSL; Windows through WSL localhost forwarding).
5. `~/.gemini/config/mcp_config.json` is read by the CLI, not only by the IDE.
   Verified (agy 1.6.1).
6. The Windows paths are the same layout under `%USERPROFILE%`. Verified.
7. Whether agy sets a plugin-root variable for hook commands. It does:
   `PLUGIN_ROOT` and `PLUGIN_DATA` (agy 1.6.1, both hosts).
8. Which keys agy, the IDE, or the desktop app write in
   `antigravity-cli/settings.json` and `mcp_config.json`, including appends to
   `permissions.*`.
9. Whether `${NAME}` is expanded in `mcp_config.json` `env` and `headers`.
10. That a plugin `PreToolUse` hook returning `ask` prompts before
    `git push`, and the exact name of the shell tool.
11. Which shell agy uses to run hook commands on Windows, whether `$HOME`
    expands there, and whether a Windows-specific command field exists.
    `cmd.exe`; `$HOME` stays literal; no agy field was found, so the Bridge
    renders `commandWindows` per target (agy 1.6.1).
12. agy accepts the `.agent-config-bridge.json` marker in the plugin
    directory: `agy plugin validate` passed with it (agy 1.5.30, sandbox).
    Verified.
13. agy ignores dot-prefixed staging directories under `plugins/`.
14. agy picks up changed plugin content after a version bump.
15. Hook scripts run when the command calls them through an interpreter
    (`sh`, `python3`), since the digest does not cover file modes. Verified
    with `sh` on Linux and `.cmd`, `powershell.exe -File`, `py -3`, and
    `python` on Windows (agy 1.6.1).
16. The Windows agy launcher type (executable, `.cmd`, or other), for
    `doctor`'s executable check. `agy.exe` (agy 1.6.1).
17. Tool-event hooks need matcher groups. Verified: agy 1.6.1 ignores bare
    `PreToolUse`/`PostToolUse` handlers.

## Follow-ups

- A `ProductProfile` capability table to replace the scattered
  `Product.GEMINI` guards.
- Move `_gemini_plugins_parent_is_safe` and `_render_gemini_hook_package` into
  a public `gemini_plugin` module.
- `LeafMcpLayout` fields for the config path, renderer, and label.
- A doctor check via `agy plugin list --json`, which would also cover
  enablement set outside `config.json`.

## Related decisions

- ADR-0001, ADR-0002 (amended: gemini allowlisted destinations), ADR-0003 (third plugin
  renderer), ADR-0004, ADR-0009.

## References

- Antigravity docs: hooks, skills, mcp, rules, permissions, settings (CLI),
  cli/plugins — https://antigravity.google/docs
