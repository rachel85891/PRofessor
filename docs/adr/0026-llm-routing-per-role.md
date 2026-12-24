# 0026. LLM routing per role, with a guard on where student code may go

- **Status:** Accepted (the developer approved the design on 2026-12-17)
- **Date:** 2026-12-17

## Context

ADR 0008 maps each role to a model, and ADRs 0020 and 0022 add two providers, OpenRouter and the developer's Copilot seat, but one setting, `llm.provider`, sends every role to the same one. The seat's monthly allowance is the practical limit: a round with the fixer on is about 163 calls, and the judge rails (ADR 0025) add about 78 per round. The developer wants the reviewer and the judge on OpenRouter, which is paid per token and cheap for them (about $0.74 a round), while the fixer and the author stay on the seat. Sending student code to a second company is a privacy decision, and the lecturer's approval has to be visible in the configuration, not implied.

## Decision

1. `llm.role_providers` is an optional map from a role to a provider (`openrouter` or `copilot`). A role that is not in the map uses `llm.provider`. With no map, nothing changes.
2. Each role's model comes from its provider's own map (`llm.roles` for OpenRouter, `llm.copilot.roles` for Copilot), as today.
3. A new adapter, `RoutingLLMClient`, implements the existing `LLMClient` port: it holds one client per used provider, dispatches every call by role, and passes each call's usage through. No service and no port changes.
4. A provider is started only if some role uses it (no Copilot process when no role routes there, no OpenRouter key needed when none does). All clients are closed when the block ends, on error too.
5. **The student-code guard.** `llm.student_code_roles` (default `reviewer`, `judge`, `fixer`) are the roles that send student code. `llm.student_code_providers` (default `copilot`, the route approved first) lists the providers they may use. When `llm.student_code_approved` is true, a student-code role routed to a provider that is not listed stops the program at startup with a clear message. With approval off, nothing is sent, so the guard does not apply (developer decision 2026-12-23: otherwise the default settings, and the documented OpenRouter fallback, would be refused). The developer adds `openrouter` to the list on purpose (2026-12-17: the lecturer's approval covers it). `llm.student_code_approved` stays a separate switch, set by environment for one run.
6. Startup validation, per used provider: every routed role has a model in that provider's map; OpenRouter needs its key; the OpenRouter `data_collection: deny` rule (ADR 0020) holds. Routing a role that does not exist, or to an unknown provider, is an error.
7. `llm-check` prints each role with its provider and model, and checks every provider in use.

## Consequences

- The reviewer and the judge can run on OpenRouter (about $3 a month) while the fixer and the author stay on the seat, which takes about 78 calls per round off the allowance.
- Two clients may be open in one round; the existing lazy client builds the routing client on first use.
- A new setting group in `config.yaml` (shared file) and a few lines in `bootstrap.py` and `cli.py`.
- Student code reaching OpenRouter is a recorded decision in `config.yaml`, visible in review.

## Rejected alternatives

- **One provider for the whole run (today):** moves the fixer too, and cannot save the seat for the roles that need it.
- **A provider per call chosen by the service:** puts a configuration decision inside services; the role already says what the call is for.
- **No guard (trust the map):** a typo could send student code to a provider that is not approved.
