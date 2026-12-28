# Data Flows & Network Egress Reference

**Repository:** `howlcipher/howlplane`  
**Purpose:** Comprehensive map of network egress points, local-versus-remote data handling, telemetry, and third-party service integrations across the repository.

---

## 1. Overview & Privacy Principles

HowlPlane operates primarily as a **local-first control plane and knowledge base**.
- **Operating Mode Enforcement:** Controlled by `operating_mode: "local_only"` (default) or `"connected"` in `config/settings.yaml`. In `local_only` mode, network egress is mechanically prevented across providers, telemetry, and external document integrations.
- **Enforcement Scope:** Network isolation in `local_only` mode is enforced at the application runtime level (blocking hosted provider dispatches, suppressing telemetry, and failing preflight checks on cloud model ids). Note that application-level egress governance complements but is distinct from OS-level kernel network sandboxing.
- Core rulebooks (`AGENTS.md`), domain skills (`.agents/skills/`), and prompts (`.agents/prompts/`) are evaluated locally on disk.
- Embeddings and semantic search run against local ChromaDB (`.chroma/`) or optional local PostgreSQL pgvector.
- Telemetry is stored in local SQLite (`.telemetry/telemetry.db`) and never transmitted externally by default.

---

## 2. Network Egress Integration Points

| Integration Point | Trigger Condition | Data Sent | Destination | Configuration Gating | Default Status |
| --- | --- | --- | --- | --- | --- |
| **Hosted LLM Providers (LiteLLM)** | Explicit invocation of non-local model (`claude`, `gemini`, `gpt`) | Task instructions, prompts, diffs, context | Provider APIs (Anthropic, Google AI, OpenAI) | `operating_mode: connected` AND `tier_models` in `config/settings.yaml` | Off by default (hard-blocked in `local_only` mode) |
| **Operator context library** | `[context_library]` is set in private local config and a hosted implementation or remediation worker runs | Pointer mode: file paths, then whatever the worker chooses to read. Inline mode: the redacted index text | The worker's hosted provider | `[context_library]` plus `operating_mode: connected`; see `documentation/CONTEXT_LIBRARY.md` | Off |
| **Local Ollama** | Standard generation passes | Prompts, task instructions | `localhost:11434` (Strictly local) | `provider: ollama` in `config/settings.yaml` | Active local backend (allowed in `local_only` and `connected`) |
| **Model Context Protocol (MCP) - `fetch`** | Tool call requiring web research or URL scraping | Target URL, HTTP request headers | Requested web domains | `active_mcps: [fetch]` in `config/settings.yaml` | Disabled unless configured in `active_mcps` |
| **Model Context Protocol (MCP) - `memory`** | Context indexing/retrieval | Memory keys and knowledge snippets | Subprocess `mcp-server-memory` (Local IPC) | `active_mcps: [memory]` in `config/settings.yaml` | Active (Local subprocess) |
| **LangSmith Tracing** | Optional LLM observability | Prompts, outputs, metadata | `api.smith.langchain.com` | `operating_mode: connected` AND `LANGCHAIN_TRACING_V2=true` | Disabled in `local_only` mode (hard-disabled) |
| **Google Drive / Docs API** | User runs `scripts/push_to_docs.py` or `scripts/pull_from_docs.py` | Exported markdown docs, OAuth tokens | Google Workspace APIs | `operating_mode: connected` AND `credentials.json` | Off by default (hard-blocked in `local_only` mode) |
| **Workspace trust (`agents doctor --repo --live`, `factory prepare`)** | Explicit operator command | A no-op prompt with a deliberately invalid model name (the CLI rejects it before inference) and the workspace path; Cursor preparation adds its documented `--trust` flag | Cursor and Devin services | `connected` mode and an explicit command | Without `--live`, trust is read from local vendor files only; nothing is sent in `local_only` mode |
| **Agent doctor (`howlplane agents doctor`, `factory doctor`)** | Level 1: each installed agent CLI's own auth-status and model-list commands. `--live` (explicit opt-in): one `Respond exactly: HOWL_READY` prompt per eligible CLI | The fixed smoke prompt only; no repository content (runs in an empty temporary directory) | Each agent CLI's provider (OpenAI, Anthropic, Cursor, AGY, OpenCode Go, Devin) | `connected` mode for any hosted probe; `--live` for the smoke; OpenCode additionally requires exact model, reviewed version, included entitlement, and disabled overflow | In `local_only` mode only executable lookup and `--version` run; auth, model listing, and `--live` are skipped |
| **OpenCode text-only planning** | Explicit planning selection or an eligible OpenCode doctor smoke | The planning prompt and instructions discovered by OpenCode. The adapter grants no repository read, edit, shell, web, subagent, or extension tools. Live smoke uses a fixed synthetic prompt in an empty directory | `https://opencode.ai/inference/go/openai/v1` for the Kimi chat-completions route | `connected`, configured and enabled, explicit selection, exact Go model, reviewed CLI 2.6.4, operator entitlement and overflow confirmations, model privacy and region review, and `public` or `synthetic` task classification | Off by default; no automatic routing, fallback, non-Go provider, or paid overflow |
| **Semantic recommendation (HowlInstinct)** | `[ai_resources.semantic_recommendation] mode` is `shadow` or `active`, the role is a configured decision role, and Plane has an eligible set of two or more resources | A redacted objective of at most 1000 bytes, task class, risk, reasoning tier, required skills, role, and the already eligible resource ids with capability, tier, locality, and capacity facts. No repository content, no credentials, no raw retained state | Local `howlinstinct` subprocess over stdin. HowlInstinct then talks to its own configured provider (its mock is offline; a Jev compatible endpoint is a network destination chosen in HowlInstinct config) | `mode` not `off`; skipped when `operating_mode` is `local_only` unless `allow_in_local_only = true`; skipped when the task forbids egress | Off by default |
| **Creative pipeline (`howlplane creative run`)** | Explicit operator command with a reviewed `--command-config` | Dream: the objective and constraints; Writer: the copy spec (current copy, canonical evidence text, constraints); Create: the Dream candidate and Writer copy. One bounded call per Writer request | The remote CLI named in the operator's howl-provider-core command profile (for example `claude -p` with tools disabled) | Explicit `--command-config`; provider-core denies shells, local launchers and non-remote profiles; children always run with `HOWL_FORBID_LOCAL_INFERENCE=1` | Off unless invoked. `doctor --creative` sends nothing |
| **Write pipeline (`howlplane write run`)** | Explicit operator command with a required `--provider` | Whatever HowlWriter sends for the chosen operation: the prompt (compose), the input file (humanize), or the project's evidence excerpts and brief (project-draft). Plane itself sends nothing | The model named by `--provider` (and `--review-provider`), through HowlWriter: `local` stays on this machine | Required `--provider`; inherited `HOWLWRITER_*PROVIDER` choices are removed; HowlWriter's own gate refuses remote drafting of project evidence until the owner runs `howlwriter project authorize-remote` | Off unless invoked. Outputs stay in the run directory and HowlWriter's private project store |
| **GitHub Actions CI/CD** | Git push to remote repository | Repository commits, test execution | GitHub runners (`github.com`) | Standard Git push operations | CI only on push |

Resource selection applies `local_only` and per-task no-egress filters before
hosted adapter lookup. In local-only mode `howlplane providers`, `howlplane doctor`, governed
planning, implementation, review, remediation, synthesis, and dogfood perform
zero hosted readiness requests and zero hosted generation. `howlplane route` is
read-only in every mode and uses persisted capacity without probing. Local
Ollama traffic remains loopback-only. Operator configuration and current
capacity live outside the repository in `~/.config/howlplane/`; neither carries
credentials. Agent readiness evidence lives in
`~/.local/state/howlplane/agent_readiness.json` (mode 0600). It holds parsed
facts only, never raw auth output, and emails, names, organization IDs, and
tokens are redacted. OpenCode stores archived sessions in its native data
directory. HowlPlane does not copy those sessions into its evidence ledger and
does not claim they are ephemeral; live adapter evaluation therefore uses
synthetic prompts.

---

## 3. Local Data Stores

1. **Telemetry Database (`.telemetry/telemetry.db`)**
   - Stores API latency, token counts, gate attempts, and failure records.
   - Strictly local SQLite database; zero network transmission.
2. **Vector Index (`.chroma/`)**
   - Local ChromaDB vector database storing chunk embeddings for semantic retrieval.
   - Built locally via `sentence-transformers` running on CPU/GPU.
3. **Evidence Ledger (`logs/control_plane/evidence_ledger.jsonl`)**
   - Append-only structured log of control plane events and verification runs.
   - Sanitized before persistence by `evidence_ledger.redact_sensitive_data`: the ledger's own patterns (`name=value` secrets, GitHub and `sk-` tokens, PEM private keys, e-mail addresses) and then `presentation/redact.redact_operator_text`, the one credential pattern set every operator surface uses (authorization headers, bearer tokens, URL credentials, bare provider tokens, private keys). A credential class added to `redact_operator_text` is therefore covered in the ledger as well.
   - **Decision (2026-11-23):** the two redaction primitives are layered, not merged. A live comparison showed each missed secrets the other caught: bearer tokens and URL credentials reached the ledger unredacted, and private keys reached operator text. Merging into one function would also have to choose one e-mail policy, and the two surfaces need different ones: evidence masks addresses, while operator text keeps them because they are usually the operator's own. Layering only ever redacts more, keeps prose that merely mentions a secret readable (DOG-029), and changes no record already written. If it over-redacts evidence, the fallback is to drop the `redact_operator_text` call in `redact_sensitive_data`; the pattern additions in `redact.py` stand on their own. Regression: `tests/test_redaction_union.py`.
   - Files the ledger creates (the active file and gzip archives) are owner-only (0600); an existing file keeps its mode. Every reader is the HowlPlane process of the same user.
   - Rotated at 64 MiB into gzip archives beside it (`evidence_ledger.jsonl.<UTC timestamp>.gz`). Archives stay local, are read together with the active file, and are never deleted.
4. **Factory Queue Ledger (`~/.local/state/howlplane/factory_queue/<queue-hash>.jsonl`)**
   - Append-only record of which orchestration session each queue task revision became, how it ended, and which revisions were superseded.
   - Holds ids, fingerprints, statuses, and paths only; redacted before writing; never transmitted.
