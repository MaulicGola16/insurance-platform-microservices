# ADR-0013: Multi-agent workflows with LangGraph and LangChain

- Status: Accepted (implemented in agent-service, Phase 7)
- Date: 2026-12-09
- Amends: ADR-0005 §2 ("plain `httpx`, no vendor SDK") for agent-service and claims-service only
- Builds on: ADR-0005 (Azure OpenAI, offline fallback), ADR-0007 (claim assessment, human in the loop),
  ADR-0009 (guardrails), ADR-0010 (policy finder)

## Context
The AI features today are single-agent: agent-service runs one tool-calling loop with all 8 tools, and claims-service
makes one structured-output call to assess a claim. That works, but:
- one prompt and one tool list serve every topic (plans, policies, claims, knowledge), so the prompt keeps growing and
  every turn can reach every tool;
- the claim assessment asks one model call to check documents, coverage and consistency at once, which makes its
  findings hard to trace to a single concern;
- confirmation before raising a support task is not possible: the model creates the task in the same turn.

We want specialised agents with narrow tools, explicit workflows that can be read as graphs, and pauses for a person
where a decision matters, using LangGraph (orchestration) and LangChain (model and tool abstractions).

## Decision
1. **Libraries.** `langgraph` (graphs, `interrupt`, checkpoint interface), `langchain-core` (messages, tools,
   `BaseChatModel`) and `langchain-openai` (`ChatOpenAI` against the Azure OpenAI v1 endpoint, ADR-0005 §2 settings
   unchanged). All MIT; `openai` (Apache-2.0) and `tiktoken` (MIT) come in transitively. Exact pins are chosen at
   implementation time from the newest releases that pass pip-audit and Trivy (as of this ADR: langgraph 1.3.x,
   langchain-core 1.9.x, langchain-openai 1.8.x). They are added only to **agent-service** and **claims-service**;
   rag-service and kyc-service keep plain `httpx`.
2. **No LangSmith.** `langchain-core` ships the LangSmith client; tracing stays off (`LANGSMITH_TRACING=false` set
   in config and the Dockerfile) because traces would send prompts and records outside the platform. Observability
   stays our structured logs, `agent_audit` and guardrail events.
3. **Customer and staff assistant (agent-service): supervisor graph.**
   `input_guard → router → specialist(s) → compose → output_guard`
   - `router` picks one or two specialists per turn (structured output with an enum; keyword routing offline).
   - Specialists, each with only the tools it needs:

     | Agent | Tools (all read-only, caller's JWT) |
     |---|---|
     | `KNOWLEDGE` | `search_knowledge` |
     | `PLAN_ADVISOR` | `list_plans`, `search_knowledge` (structured plan matching stays in the ADR-0010 policy finder) |
     | `POLICY_SERVICING` | `list_my_policies`, `get_policy`, `list_my_payments`, `propose_support_task` |
     | `CLAIMS_HELP` | `list_my_claims`, `get_claim`, `search_knowledge`, `propose_support_task` |

   - Guard nodes call the shared `ai_guardrails.py` unchanged (ADR-0009); the module is not modified, so the
     shared-module check stays green.
   - The assistant still never changes another service's state (ADR-0005 §5).
4. **Confirm before escalating (human in the loop, customer side).** `propose_support_task` does not create the
   task. The graph `interrupt()`s with the proposed task; the reply asks the user to confirm; the next request with
   `confirmAction` resumes the graph, which creates the `AgentTask` (true) or drops it (false). Staff approval of the
   task itself is unchanged (FR-AGT-4).
5. **Checkpoints in `agent_db`, without psycopg.** LangGraph's PostgreSQL checkpointer needs `psycopg`, which is
   LGPL-3.0 and not allowed without approval (harness/dependency-policy.md). agent-service implements LangGraph's
   `BaseCheckpointSaver` over SQLAlchemy + asyncpg (already used) in two tables, `graph_checkpoint` and
   `graph_checkpoint_write`, with LangGraph's own serializer. `thread_id` = conversation id, so only the
   conversation's owner can resume it. Checkpoints older than `GRAPH_CHECKPOINT_TTL_DAYS` (default 30) are deleted.
   If psycopg is approved later, the official saver can replace this class without changing the graphs.
6. **Claim assessment (claims-service): parallel specialists, same contract.**
   `load_context → [documents ∥ coverage ∥ consistency] → decide → validate → persist`
   - `load_context` is today's deterministic rule checks and document extraction (ADR-0007 §2–3).
   - `documents`: what each document shows (type, dates, amounts, names) against the required-document checklist.
   - `coverage`: policy period, remaining cover, exclusions and waiting periods from the policy wording
     (rag-service, requesting user's token).
   - `consistency`: dates, amounts and names compared across the claim and its documents. It reports `CONCERN`
     findings only; claim history stays context, never a sole reason to reject (ADR-0007 v2). This is not a fraud
     score.
   - `decide` writes the existing v2 assessment JSON (strict schema); `validate` applies the existing domain rules
     (amount clamp, hard-rule downgrade, citation filtering, `check_output`).
   - The API and the human review (ADR-0007 §4) do not change; findings gain one optional field, `agent`, naming
     the specialist that produced them. `ASSESSMENT_ENGINE`
     (`multi_agent` | `single`) keeps the current single-call assessor as a fallback.
7. **Offline and in tests.** Every model call goes through a `BaseChatModel`. With `AZURE_OPENAI_ENDPOINT` empty,
   deterministic local models stand in (keyword routing, rule-based specialists); tests use scripted fake models and
   never call Azure (ADR-0005 §3).
8. **Limits.** Each specialist has at most `AGENT_MAX_STEPS` model⇄tool rounds; the graph has a `recursion_limit`;
   the router picks at most 2 specialists; claim specialists run with a per-node timeout and the assessment fails
   (`FAILED`, re-runnable) rather than returning partial output.

## Out of scope (each needs its own ADR or spec change)
- Back-office agents driven by events: renewal and retention offers, fraud pattern detection, admin analytics Q&A.
- Any agent that writes to another service, approves money or changes a claim or policy.
- Long-running multi-day workflows (they would need a scheduler and a different checkpoint policy).

## Consequences
- ➕ Each agent has a short prompt and a small tool set; a wrong route reaches fewer tools.
- ➕ Workflows are visible as graphs (LangGraph can render them), which helps reviews and demos.
- ➕ Claim findings come from a named specialist, so an officer can see which check raised a concern.
- ➖ New dependencies (and their transitive packages) in two images; they must pass pip-audit and Trivy in CI.
- ➖ Claim assessment makes about 4 model calls instead of 1: higher cost and latency. The parallel branches keep the
  wall time close to the slowest specialist.
- ➖ A custom checkpoint saver is code we own; it is covered by its own tests.
- Contracts gain optional fields only (chat: `confirmAction`, `agents`, `pendingAction`, plus 409 `NO_PENDING_ACTION`
  when confirming with nothing pending; claims: finding `agent`); existing clients keep working.
