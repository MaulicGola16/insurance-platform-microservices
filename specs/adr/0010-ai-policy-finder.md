# ADR-0010: AI policy finder

- Status: Accepted
- Date: 2026-12-03
- Builds on: ADR-0005 (Azure OpenAI), ADR-0008 (eligibility), ADR-0009 (guardrails)

## Context
The catalogue now has 13 products across health, motor and life. Customers need help choosing, and a free-text
chatbot that "recommends insurance" can invent plans, prices or benefits.

## Decision
`POST /assistant/recommendations` in agent-service (any end-user role; rate-limited like chat at the gateway).

1. **Input** is a structured profile (age, people to cover, children, income, yearly budget, vehicle and its age,
   employer cover, pre-existing conditions, goals) plus optional notes. Notes go through `validate_prompt`; blocked
   notes return no recommendations and a `PROMPT_BLOCKED` event.
2. **Deterministic shortlist** from the live catalogue (catalog-service public API, cached 5 minutes): category from
   the request or the goals; motor only for the matching vehicle product and vehicle age within the plan's bands; age
   within the plan's risk bands; starting premium within the budget. Goals and family situation give a score.
3. **Ranking**: Azure OpenAI with a strict JSON schema picks up to 3 of the shortlisted plans, a sum insured, a fit
   band, reasons and watch-outs. Without a model (or if it fails) the local scorer ranks; the response says which.
4. **Validation** (ADR-0009): picks of plans outside the shortlist and duplicates are dropped; a sum insured that is
   not one of the plan's options is snapped to the nearest option; reasons quoting rupee amounts that are not in the
   catalogue are dropped; text is PII-masked. Corrections are logged as `OUTPUT_INVALID` `FLAGGED`.
5. **Eligibility** for each pick comes from kyc-service `GET /kyc/me/eligibility` with the customer's own token, so
   the customer sees "needs verified KYC" before trying to buy.
6. The page states that this is guidance, not financial advice; "Get quote" creates a normal quote.

## Consequences
- The model can only reorder and explain plans the system already considers buyable; it cannot invent a product or
  a price. Premiums shown are catalogue "from" prices; the quote gives the exact premium.
- One catalogue read per 5 minutes per agent-service instance (plus plan details).
