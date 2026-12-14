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

`~/.gemini/skills/` holds 19 Cloudflare skills on WSL. No Bridge projection
owns them. agy is not documented to read that directory.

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
skill targets `gemini` but no Codex target on that host projects it.

### Instructions: `~/.gemini/config/rules/*.md` vs one `GEMINI.md`

Rules files need YAML frontmatter, and the frontmatter contract is only partly
documented. One always-on file mirrors the Codex `AGENTS.md` path. Codex's file
is 9.6 KB, well inside the 24 KB per-file limit.

## Decision

1. Add `Product.GEMINI = "gemini"`. A `gemini` target has these defaults:
   - `config_home` is `<user_home>/.gemini/config`.
   - `settings_home` is `<user_home>/.gemini/antigravity-cli`.
   - It is supported on `linux` and `windows`. On `macos` the catalog decides,
     and no Mac target is planned.
   - The components it can select are `instructions`, `hooks`, `settings`, and
     `mcp`. `skills`, `plugins`, and `schedules` are rejected at config load.
2. **Instructions.** The bundle `instructions/<bundle>/gemini/GEMINI.md` is
   delivered as `<config_home>/GEMINI.md`. The Bridge owns the whole file, as
   it does Codex `AGENTS.md`, and conflict and drift rules are unchanged.
   `<user_home>/.gemini/GEMINI.md` and `<config_home>/AGENTS.md` are never
   written. `doctor` warns when either one is non-empty, because agy also
   loads it.
3. **Hooks.** The renderer emits one Antigravity plugin package per hook
   artifact, called `agentbridge-<artifact>`. It holds the plugin manifest and
   a `hooks.json` built from the artifact's `common/` and `gemini/` documents.
   `apply` installs it under `<config_home>/plugins/` and keeps a provenance
   marker. A directory there without the marker is an unowned conflict.
   `<config_home>/hooks.json` is never read for planning and never written.
   `doctor` only reports whether an `orca-status` group exists.
4. **Settings.** Owned leaves (ADR-0004) apply to
   `<settings_home>/settings.json`, in the JSON engine already used for Claude
   Code. The first use is `permissions.ask` entries for `command(git push)`
   and `command(gh pr merge)`. A list value is owned as a whole leaf, as for
   Claude Code. Unknown keys and product-written values are never owned.
5. **MCP.** Owned entries (ADR-0009) go in `<config_home>/mcp_config.json`
   under `mcpServers.<name>`, written by `apply` in the JSON engine. An `http`
   manifest renders as `serverUrl`, and `stdio` renders as
   `command`/`args`/`env`. Plugin-scoped MCP is not used, so tool names stay
   unprefixed. Adoption and release work as they do for Codex.
6. **Runtime state.** The following are on the ADR-0002 never-share list:
   - `~/.gemini/antigravity*/`, apart from the owned leaves of
     `antigravity-cli/settings.json`
   - `~/.gemini/config/projects/` and `~/.gemini/config/sidecars/`
   - `~/.gemini/config/config.json`
   - `~/.gemini/settings.json`

## Consequences

### Positive

- agy receives the same rules, MCP servers, and memory hooks through reviewed
  catalog changes. Plan and doctor report drift on all three products.
- Orca's status hooks and the Bridge's hooks never share a file.
- No duplicate skills.

### Negative

- Skill delivery to agy depends on the Codex projection on the same host.
- The Bridge cannot write global rules for agy that differ per file. All agy
  policy is in one file, bounded by the 20,000-token budget.
- agy loads the plugin directory. A plugin-enablement switch in agy's own
  `config.json` could disable it, and the Bridge does not own that switch.
  `doctor` checks that the plugin is loaded only when agy offers a
  non-interactive way to list plugins.

### Security

- `permissions.ask` and a `PreToolUse` hook are advisory. User hooks fail open.
  The git-ops rules in `GEMINI.md` remain the primary control, as they are for
  the other products.
- The Agent Organization boundary applies. An agy process started for the
  organization must use its own home or `config_home`, never ReS's
  `~/.gemini/config`. Otherwise the SAMC memory hook copies organization turns
  into SAMC. The SAMC `gemini` client enforces its own guard; see
  shared-agent-memory-core.

## Verification before Accepted

Confirm each item on a real `agy` installation on WSL and Windows. Record the
agy version for each.

1. Plugins under `~/.gemini/config/plugins/` load without being registered,
   and the hooks in them fire.
2. `~/.agents/skills/` is read, and `~/.gemini/skills/` is not.
3. `~/.gemini/config/GEMINI.md` is always loaded.
4. `serverUrl` works with the loopback SAMC endpoint.
5. `permissions.ask` with `command(git push)` prompts before a push.
6. The Windows paths are the same layout under `%USERPROFILE%`.

## Related decisions

- ADR-0001, ADR-0002 (amended: gemini runtime paths), ADR-0003 (third plugin
  renderer), ADR-0004, ADR-0009.

## References

- Antigravity docs: hooks, skills, mcp, rules, permissions, settings (CLI),
  cli/plugins — https://antigravity.google/docs
