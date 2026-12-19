---
name: rust-best-practices
description: "Build high-performance Rust binaries and services with axum, thiserror, bounded channels, and minimal allocations."
license: MIT
metadata:
  author: rust-systems-wg
  version: "3.0.0"
  category: "Systems Programming (Rust & Go)"
---

# Production Rust, Tokio Async & Zero-Copy Memory Safety

Build high-performance Rust binaries and services with axum, thiserror, bounded channels, and minimal allocations.

## Quickstart — Resolve Project Configuration

Project-specific rules, version-matched imports, and schema bindings for `rust-best-practices` are generated dynamically for the current workspace (Cargo workspace features, Tokio async runtime bounds, Axum extractor contracts, and crate versions). Run the configuration resolver to inspect the active project matrix:

```bash
# Standard workspace install (`npx skills add`):
node .agents/skills/rust-best-practices/scripts/init-runtime.mjs --json

# Prompt / temporary session (`npx skills use` supporting files directory):
node "<supporting-files-dir>/scripts/init-runtime.mjs" --json
```

| Skill Location | Command |
|---|---|
| Workspace (`.agents/skills`) | `node .agents/skills/rust-best-practices/scripts/init-runtime.mjs --json` |
| Temporary (`npx skills use` supporting files dir) | `node "<supporting-files-dir>/scripts/init-runtime.mjs" --json` |
| Cursor (`.cursor/skills`) | `node .cursor/skills/rust-best-practices/scripts/init-runtime.mjs --json` |
| Claude Code (`.claude/skills`) | `node .claude/skills/rust-best-practices/scripts/init-runtime.mjs --json` |

| Flag | Output |
|---|---|
| `--json` | Emit workspace configuration, `versionMatchedImports`, `schemaBindings`, and `frameworkRules` as JSON |
| `--strict` | Include strict boundary and compiler-flag compliance findings |
| `--schema` | Print resolved config file paths, path aliases, and dependency versions only |

## Scope & Triggers

Recommended for workflows involving:

- `Designing`
- `Debugging`
- `Optimizing rust best practices workflows in Rust Engineering projects`

## Architectural Principles

### 1. Clarity & Workspace Consistency
- Follow the active path aliases, module system (`esm` vs `cjs`), and router topology reported in `schemaBindings`.
- Write straightforward control flow with early returns to minimize nesting.
- Name functions and variables after their domain intent, not implementation mechanics.

### 2. Defensive Boundaries
- Treat all network, filesystem, and CLI inputs as untrusted until validated.
- Enforce strict schema checks on JSON payloads and configuration files.
- Fail closed when permissions, tokens, or required environment variables are missing.

### 3. Maintainable Operations
- Separate read paths from write paths where scaling or caching demands differ.
- Ensure idempotency for retried operations, webhooks, and background jobs.
- Track latency, error rates, and saturation metrics for critical workflows.

## Recommended Workflow

1. **Resolve**: Run `scripts/init-runtime.mjs --json` to load workspace rules, imports, and schema bindings.
2. **Plan**: Identify the smallest cohesive change set aligned with `recommendedTargets`.
3. **Implement**: Write modular code conforming to `frameworkRules` and `versionMatchedImports`.
4. **Validate**: Run the test suite and re-check `scripts/init-runtime.mjs --strict` before finalizing.

## Pre-Flight Checklist

- [ ] Diagnostic script `scripts/init-runtime.mjs` exits cleanly with `--json`
- [ ] Imports match the installed dependency versions in `detectedStack`
- [ ] Public APIs have explicit parameter and return types
- [ ] Edge cases (null, empty, overflow, timeout) are handled

## Toolchain Reference

- Analyzer: `oxc-tsconfig` -> `resolveTsConfigMatrix`
- Category: `Systems Programming (Rust & Go)`
- License: `MIT`
