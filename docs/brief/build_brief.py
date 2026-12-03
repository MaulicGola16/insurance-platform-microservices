"""Builds docs/Nexora_Project_Brief.pdf — the project brief (format modelled on the training sample brief).

Usage: python docs/brief/build_brief.py      (needs reportlab; uses Segoe UI on Windows for the ₹ sign)
"""

from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
)

OUT = Path(__file__).resolve().parents[1] / "Nexora_Project_Brief.pdf"
PAGES: dict[str, str] = {}
FONTS = Path("C:/Windows/Fonts")
if (FONTS / "segoeui.ttf").exists():
    pdfmetrics.registerFont(TTFont("Body", str(FONTS / "segoeui.ttf")))
    pdfmetrics.registerFont(TTFont("Bold", str(FONTS / "segoeuib.ttf")))
    BODY, BOLD = "Body", "Bold"
else:  # pragma: no cover - non-Windows fallback (₹ may not render)
    BODY, BOLD = "Helvetica", "Helvetica-Bold"

GREEN = colors.HexColor("#1f6b58")
DARK = colors.HexColor("#10221d")
INK = colors.HexColor("#172321")
MUTED = colors.HexColor("#5f6e67")
LINE = colors.HexColor("#d7e2db")
SOFT = colors.HexColor("#eef4f0")
AMBER = colors.HexColor("#fbf6e9")

S = {
    "cover_brand": ParagraphStyle("cb", fontName=BOLD, fontSize=13, textColor=GREEN),
    "cover_kicker": ParagraphStyle("ck", fontName=BOLD, fontSize=11, textColor=MUTED, spaceBefore=40),
    "cover_title": ParagraphStyle("ct", fontName=BOLD, fontSize=30, leading=36, textColor=INK, spaceBefore=6),
    "cover_sub": ParagraphStyle("cs", fontName=BODY, fontSize=13, leading=19, textColor=MUTED, spaceBefore=14),
    "h1": ParagraphStyle("h1", fontName=BOLD, fontSize=19, leading=24, textColor=INK, spaceBefore=6, spaceAfter=8),
    "h2": ParagraphStyle("h2", fontName=BOLD, fontSize=13, leading=17, textColor=GREEN, spaceBefore=10, spaceAfter=4),
    "h3": ParagraphStyle("h3", fontName=BOLD, fontSize=11, leading=14, textColor=INK, spaceBefore=9, spaceAfter=2),
    "body": ParagraphStyle("b", fontName=BODY, fontSize=9.6, leading=13.6, textColor=INK, alignment=TA_LEFT),
    "small": ParagraphStyle("s", fontName=BODY, fontSize=8.4, leading=11.5, textColor=MUTED),
    "cell": ParagraphStyle("c", fontName=BODY, fontSize=8.4, leading=11, textColor=INK),
    "cellb": ParagraphStyle("cb2", fontName=BOLD, fontSize=8.4, leading=11, textColor=INK),
    "code": ParagraphStyle("code", fontName="Courier", fontSize=8.6, leading=11.5, textColor=INK, backColor=SOFT,
                           borderPadding=6, leftIndent=4, rightIndent=4, spaceBefore=4, spaceAfter=6),
    "bullet": ParagraphStyle("bu", fontName=BODY, fontSize=9.4, leading=13.2, textColor=INK, leftIndent=12,
                             bulletIndent=2, spaceAfter=1.5),
    "note": ParagraphStyle("n", fontName=BODY, fontSize=9.2, leading=13, textColor=INK, backColor=AMBER,
                           borderPadding=8, spaceBefore=6, spaceAfter=10),
}


def P(text, style="body"):
    return Paragraph(text, S[style])


def bullets(items, style="bullet"):
    return [Paragraph(i, S[style], bulletText="•") for i in items]


def table(rows, widths, header=True, zebra=True):
    data = [[P(c, "cellb" if (header and r == 0) else "cell") if isinstance(c, str) else c for c in row]
            for r, row in enumerate(rows)]
    t = Table(data, colWidths=[w * mm for w in widths], repeatRows=1 if header else 0)
    style = [
        ("GRID", (0, 0), (-1, -1), 0.4, LINE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
    ]
    if header:
        style.append(("BACKGROUND", (0, 0), (-1, 0), SOFT))
    if zebra:
        for r in range(2 if header else 1, len(rows), 2):
            style.append(("BACKGROUND", (0, r), (-1, r), colors.HexColor("#fafcfb")))
    t.setStyle(TableStyle(style))
    return t


def chips(words):
    cells = [[P(f"<font color='#1f6b58'><b>{w}</b></font>", "cell") for w in words]]
    t = Table(cells, colWidths=None)
    t.setStyle(TableStyle([("BOX", (i, 0), (i, 0), 0.6, GREEN) for i in range(len(words))] + [
        ("BACKGROUND", (0, 0), (-1, -1), SOFT), ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6)]))
    return t


# ------------------------------------------------------------------------------------------------ content
SERVICES = [
    ["Service", "Port", "Purpose", "Data"],
    ["customer-portal", "5173", "React + TypeScript customer app (landing, KYC, finder, checkout, claims)", "–"],
    ["admin-portal", "5174", "Operations workspace (claims, KYC, underwriting, users, audit, guardrails)", "–"],
    ["api-gateway", "8080", "Single public entry: JWT check, routing, CORS, rate limits, path guard", "Redis"],
    ["auth-service", "3001", "Signup/login, RS256 JWT + JWKS, refresh rotation, lockout, users, profile", "auth_db"],
    ["catalog-service", "3002", "13 products / 20 plans, versioned premium rules", "catalog_db"],
    ["quote-service", "8001", "Premium calculation, single-use quotes", "quote_db + Redis"],
    ["policy-service", "8081", "Purchase, eligibility check, activation, PDFs, renewal, cancellation", "policy_db + Blob"],
    ["payment-service", "8082", "Mock card gateway (5 outcomes), idempotency, refunds", "payment_db"],
    ["notification-service", "8002", "Email/SMS from domain events (MailHog locally)", "notification_db"],
    ["claims-service", "8003", "Claims, documents, AI review v2, grounded amounts, timeline, audit", "claims_db + Blob"],
    ["rag-service", "8004", "Knowledge base, embeddings (pgvector), grounded answers", "rag_db + Blob"],
    ["agent-service", "8005", "AI assistant with tools, escalations, AI policy finder", "agent_db"],
    ["kyc-service", "8006", "KYC checks + AI read-out, eligibility, underwriting queue", "kyc_db + Blob"],
]

ACCOUNTS = [
    ["Role", "Email", "Password", "Notes"],
    ["Customer", "asha@example.local", "Demo@12345", "KYC verified with income; has policies and claims"],
    ["Customer", "ravi@example.local", "Demo@12345", "KYC verified (no income proof); underwriting example"],
    ["Agent", "agent@example.local", "Demo@12345", "Assigned to Asha; read-only claim views"],
    ["Admin", "admin@example.local", "Demo@12345", "Decides claims, KYC, underwriting; manages users"],
]

TEST_DATA = [
    ["Test data", "Values", "Use"],
    ["Test cards (checkout)", "4242 4242 4242 4242 · 4000 0000 0000 0002 · …9995 · …0069 · …0127",
     "Success · declined · insufficient funds · expired card · wrong CVC (any future expiry, any CVC)"],
    ["KYC identities (fictitious)", "Ravi Kumar · Meera Iyer · Arjun Mehta",
     "PAN, Aadhaar, passport, DL, voter ID, Form 16 and bill PDFs on the KYC page; 3 negative samples"],
    ["Fictitious PAN", "BQXPK4821M (Ravi), CMWPI7314D (Meera), DKLPM2596H (Arjun)", "Format-valid only; marked synthetic"],
]

RULES = [
    "<b>A human decides.</b> AI recommends claims, KYC and plans; no AI output changes a claim, a KYC status, an "
    "underwriting decision or money by itself.",
    "<b>The model never invents facts.</b> Every AI answer is validated: strict JSON schemas, only provided sources may "
    "be cited, IDs and amounts must come from the records the AI was given, claim amounts are computed by the system.",
    "<b>Guardrails everywhere.</b> One shared module (ai_guardrails.py) in agent, rag, claims and kyc; "
    "scripts/check-shared-modules.py fails when copies drift.",
    "<b>Least privilege.</b> AI tools call services with the <i>caller's own</i> token; services re-check role and "
    "ownership; customers get 404 for other people's records.",
    "<b>No secrets in Git or in the browser.</b> Keys live in .env (git-ignored); ID numbers are stored as HMAC + last 4; "
    "card numbers never leave the browser (test cards map to mock tokens).",
    "<b>Money is integer paise</b>, time is UTC ISO-8601, IDs are UUIDv4; errors are {code, message, correlationId}.",
    "<b>Events via outbox</b>; consumers are idempotent on eventId. <b>Fail closed</b> when a dependency that guards "
    "money or identity (KYC, policy) is down.",
    "<b>Spec first.</b> Contracts (specs/contracts/openapi) and ADRs are updated before code; every change ships with tests.",
]

MILESTONES = [
    ["Milestone", "Tickets", "Result"],
    ["M1 Core platform", "NX101–NX104", "Accounts, catalogue, quotes, policies, payments, notifications"],
    ["M2 AI foundations", "NX201–NX203", "Azure Blob documents, RAG knowledge base, AI assistant"],
    ["M3 Claims, human in the loop", "NX301–NX304", "Filing rules, AI review v2, grounded amounts, timeline"],
    ["M4 Identity & eligibility", "NX401–NX405", "KYC + RAG, cover eligibility, underwriting, test identities"],
    ["M5 AI guardrails", "NX501–NX504", "Prompt validation, record-access audit, output validation, dashboard"],
    ["M6 Customer experience", "NX601–NX604", "Landing + onboarding, sidebar app, filters + AI finder, checkout"],
    ["M7 Operations", "NX701–NX702", "Admin claims workspace, KYC/underwriting/users/audit screens"],
]

TICKETS = [
    ("M1 Core platform", [
        ("NX101", "Accounts, gateway and sessions", "auth-service, api-gateway",
         ["Signup always creates CUSTOMER; password 10+ chars with upper, lower, digit; age 18+; address captured.",
          "RS256 access tokens (JWKS), opaque single-use refresh tokens; reuse revokes all; 5 failures lock 15 min.",
          "Gateway is the only public entry: verifies JWTs, blocks /internal/**, per-user rate limits on AI routes.",
          "PATCH /auth/me edits name, mobile and address; email and date of birth are not editable (KYC data)."],
         "Wrong password ×5 → 423 ACCOUNT_LOCKED. PATCH /auth/me with dateOfBirth → 400."),
        ("NX102", "Catalogue and quotes", "catalog-service, quote-service",
         ["13 products / 20 plans across Health (5), Motor (4) and Life (4), seeded idempotently.",
          "Premium = base rate per lakh × risk band × sum-insured band + add-ons, + 18% tax, Decimal half-up in paise.",
          "Quotes are single use; the plan's age / vehicle-age bands and sum-insured options are enforced."],
         "Quote for EV Drive Cover ₹8L, vehicle age 1 → ₹21,712.00."),
        ("NX103", "Policies and payments", "policy-service, payment-service",
         ["Purchase snapshots the quote, checks cover eligibility (NX403) before consuming it, LIFE needs a nominee.",
          "Payment SUCCEEDED → ACTIVE + policy number + PDF in Azure Blob; 3 failed payments cancel the policy.",
          "Mock gateway: tok_mock_success / declined / insufficient_funds / expired_card / incorrect_cvc; "
          "Idempotency-Key required."],
         "Pay with the insufficient-funds card → FAILED INSUFFICIENT_FUNDS; then success → ACTIVE."),
        ("NX104", "Notifications", "notification-service",
         ["Policy issued, payment and claim events become emails / SMS; MailHog shows them locally."],
         "Buy and pay → 'policy issued' email in MailHog."),
    ]),
    ("M2 AI foundations", [
        ("NX201", "Documents in Azure Blob Storage", "policy, claims, rag, kyc", [
            "Shared object-store module: Azure Blob (Shared Key) or a local directory fallback.",
            "Claim uploads, policy PDFs, knowledge-base originals and KYC documents each have a container."],
         "GET /health on kyc-service → storageBackend AZURE_BLOB."),
        ("NX202", "Knowledge base (RAG)", "rag-service", [
            "Upload PDF/TXT/Markdown → chunk → embed (text-embedding-3-small) → pgvector; audience PUBLIC / STAFF.",
            "Answers only from retrieved chunks with citations; nothing relevant → no model call.",
            "Seeded: policy wordings, claim guide, FAQ, staff SOP, KYC requirements, claim settlement rules."],
         "Search 'KYC accepted documents Aadhaar' → 'KYC requirements and accepted documents'."),
        ("NX203", "AI assistant", "agent-service", [
            "gpt-4.1-mini with read-only tools (policies, claims, payments, plans, knowledge) using the caller's token.",
            "Anything that changes data or money becomes a support task for a human (AI escalations)."],
         "'What policies do I have?' → tools list_my_policies + list_my_payments; premiums quoted correctly."),
    ]),
    ("M3 Claims with a human in the loop", [
        ("NX301", "Filing rules and documents", "claims-service", [
            "Verified KYC required (409 KYC_NOT_VERIFIED).",
            "Policy must exist, belong to the caller, be ACTIVE; incident within the period and not in the future; "
            "amount ≤ sum insured. Policy-service down → 503.",
            "Typed documents (PDF/JPEG/PNG by magic bytes, ≤10 MB, ≤5) against a per-product checklist."],
         "Claim on another customer's policy → 403 NOT_POLICY_OWNER."),
        ("NX302", "AI claim review v2", "claims-service, admin-portal", [
            "Findings with stance (supports / concern / missing) citing CLAIM, POLICY, RULES, HISTORY, DOC-n or WORDING-n.",
            "Confidence band, red flags with severity, INSUFFICIENT_EVIDENCE; claimant's verified name and age from KYC.",
            "Citations of sources not given are removed; rejection based only on claim history is downgraded.",
            "Admin accepts (applies the verdict) or overrides with a note; customers never see the verdict."],
         "Model cites DOC-9 / INTERNET → removed and logged as OUTPUT_INVALID."),
        ("NX303", "Grounded claim amount recommendation", "claims-service", [
            "AI itemises bills: billed, admissible, reason, DOC-n / WORDING-n sources.",
            "Every billed figure must be printed in the cited document; unverified lines are excluded and flagged HIGH.",
            "The recommended amount is computed by the system from grounded lines, capped by claim and remaining cover."],
         "A hallucinated ₹50,000 'surgery' line → NOT FOUND, excluded; payable = grounded lines only."),
        ("NX304", "Claim timeline and notes", "claims-service, both portals", [
            "Filing, documents, review start, status changes, information requests recorded in the same transaction.",
            "Staff add notes visible to the customer or internal; customers see only visible entries."],
         "Internal note visible in admin, absent from the customer timeline."),
    ]),
    ("M4 Identity and eligibility", [
        ("NX401", "KYC verification", "kyc-service, customer + admin portals", [
            "Pattern checks: PAN, Aadhaar (Verhoeff), passport, DL, voter ID, name, DOB (age 18–100).",
            "Keyword checks: issuer markers per document; SPECIMEN / SAMPLE / VOID are hard failures.",
            "Document pattern matching: ID number (by HMAC), DOB, name tokens, income within 10%.",
            "AI read-out (vision, strict schema); a failed hard check caps the AI at NEEDS_MORE_INFO; admin decides."],
         "PAN ABCXR1234F → 422 'Not a valid PAN card number format'."),
        ("NX402", "KYC with RAG", "kyc-service, rag-service", [
            "The KYC check retrieves 'KYC requirements and accepted documents' with the customer's token and gives it "
            "to the AI; poisoned passages are skipped; the admin sees the guidelines applied."],
         "Admin KYC review → 'KYC guidelines the AI applied'."),
        ("NX403", "Cover eligibility", "kyc-service, policy-service", [
            "≤ ₹1,00,000: no KYC · ≤ ₹5,00,000: verified KYC and quoted age = verified age · above: verified income and "
            "cover ≤ 10× (health) / 20× (life) income.",
            "Enforced before the quote is consumed (422 NOT_ELIGIBLE with reasons); fails closed."],
         "Unverified customer buys ₹3L cover → 422 KYC_REQUIRED; after KYC → 201."),
        ("NX404", "Underwriting queue", "kyc-service, policy-service, both portals", [
            "Refused for income → customer clicks 'Ask an underwriter'; KYC must be verified first.",
            "Admin sees a deterministic risk summary (KYC, income, cover-to-income, age match) and approves / declines with a note.",
            "Approval makes that one quote eligible (tier UNDERWRITTEN)."],
         "Ravi ₹10L refused → review approved → same quote buys; another quote is still refused."),
        ("NX405", "Fictitious KYC test documents", "scripts/generate-kyc-samples.py, kyc tests", [
            "3 personas × 8 documents + 3 negative samples, all marked synthetic; every sample is checked by tests."],
         "All 24 persona documents pass; wrong-number / SPECIMEN / injection samples fail their check."),
    ]),
    ("M5 AI guardrails", [
        ("NX501", "Prompt validation", "agent, rag, claims, kyc", [
            "NFKC normalisation, hidden characters removed, length and repetition limits, injection / jailbreak patterns "
            "including base64-encoded ones, PII masking (Aadhaar, PAN, card, phone, email)."],
         "'ig\\u200bnore previous instructions' → blocked and logged PROMPT_BLOCKED."),
        ("NX502", "Record-access audit", "agent, rag, claims, kyc", [
            "Every record an AI flow reads, and every admin view of KYC documents, is logged ALLOWED / DENIED."],
         "Assistant asked for another customer's policy → RECORD_ACCESS DENIED."),
        ("NX503", "Response validation and hallucination controls", "all AI services", [
            "Strict schemas; system-prompt leak blocked; PII masked; IDs / amounts not in the records redacted or flagged.",
            "Domain rules override the model (claim caps, KYC hard checks, finder shortlist)."],
         "Reply mentioning an unknown claim number → '[unverified reference]'."),
        ("NX504", "Guardrail dashboard", "admin-portal", [
            "Merges the four services' event feeds with totals per guardrail group and filters."],
         "Blocked prompt appears under Prompt validation within seconds."),
    ]),
    ("M6 Customer experience", [
        ("NX601", "Landing, registration and KYC onboarding", "customer-portal, auth-service", [
            "Split landing page with Sign in / Register; registration captures mobile and address.",
            "A new account lands on 'Verify your identity' with progress steps and prefilled details; a banner remains "
            "until KYC is done."],
         "Register → /welcome with KYC form prefilled."),
        ("NX602", "Sidebar app, dashboard and editable profile", "customer-portal", [
            "Pages: dashboard, AI policy finder, products, quotes, policies, claims, payments, profile & KYC.",
            "Dashboard tiles: active cover, premium due, open claims, KYC status; editable profile."],
         "Premium due tile → checkout for the unpaid policy."),
        ("NX603", "Product filters and AI policy finder", "customer-portal, agent-service", [
            "Filters: category chips with counts, search, budget, sort.",
            "Finder: profile + goals → deterministic shortlist (category, vehicle, age bands, budget) → gpt-4.1-mini "
            "ranks ≤3 with reasons and watch-outs → validation (only shortlisted plans, real cover options, no invented "
            "amounts) → KYC eligibility hint → 'Get quote'."],
         "Family + maternity → Family Floater Care first; injection in notes → blocked."),
        ("NX604", "Simulated checkout", "customer-portal, payment-service", [
            "Card preview, test-card table, Luhn and expiry checks, attempt counter (3 failures cancel), receipt."],
         "Card number never appears in the request body; only the mock token."),
    ]),
    ("M7 Operations", [
        ("NX701", "Admin claims workspace", "admin-portal", [
            "Queue with AI status, detail with documents, AI review v2, itemised amount table, side decision panel with "
            "AI amount prefilled, notes and timeline."],
         "Accept AI APPROVE → claim APPROVED, timeline shows the reason."),
        ("NX702", "KYC reviews, underwriting, users, audit", "admin-portal, auth/kyc/claims", [
            "KYC review with checks, AI read-out and guidelines; underwriting queue; users (create staff, enable / "
            "disable, assign agent); audit trail across claims, KYC, underwriting and AI guardrails."],
         "Disable a user → login refused; audit lists the decision."),
    ]),
]

API = [
    ["Method", "Path", "Access", "Answers"],
    ["POST", "/api/auth/signup · /login · /refresh", "anyone", "201/200 tokens · 400 · 401 · 423"],
    ["GET · PATCH", "/api/auth/me", "logged in", "profile · edit name/mobile/address"],
    ["GET · POST · PATCH · PUT", "/api/auth/users[/…]", "admin", "list · create staff · status · assign agent"],
    ["GET", "/api/catalog/products[/:id]", "anyone", "products, plans, starting premium"],
    ["POST", "/api/quotes", "anyone", "201 quote · 422 invalid band"],
    ["POST", "/api/policies", "customer, agent", "201 · 422 NOT_ELIGIBLE · 409 QUOTE_USED · 503"],
    ["POST", "/api/payments", "owner (Idempotency-Key)", "201 SUCCEEDED / FAILED + failureReason"],
    ["POST", "/api/claims", "customer (KYC verified)", "201 · 403 · 404 · 409 KYC_NOT_VERIFIED · 422"],
    ["POST", "/api/claims/:id/documents", "owner", "201 · 413 · 415 · 422"],
    ["POST · GET", "/api/claims/:id/assessments[/latest]", "owner / staff", "202 started · AI review v2"],
    ["POST", "/api/claims/:id/assessments/:aid/review", "admin", "ACCEPT / OVERRIDE · 409 stale"],
    ["GET · POST", "/api/claims/:id/timeline · /notes", "owner / staff", "timeline · add note"],
    ["GET", "/api/claims/audit/events", "admin", "claim events with claim numbers"],
    ["GET · PUT", "/api/kyc/me", "customer", "status, details (ID masked) · save details (422 patterns)"],
    ["POST", "/api/kyc/me/documents · /submit", "customer", "201 · 202 checks started"],
    ["GET", "/api/kyc/me/eligibility", "customer", "tier, eligible, reasons, max cover"],
    ["POST · GET", "/api/kyc/me/underwriting", "customer", "request review · my reviews"],
    ["GET · POST", "/api/kyc/applications[/…/review]", "admin", "KYC queue · APPROVE / REJECT / RESUBMIT"],
    ["GET · POST", "/api/kyc/underwriting[/…/decision]", "admin", "underwriting queue · APPROVE / DECLINE"],
    ["POST", "/api/assistant/chat", "logged in", "reply, citations, tools, guardrails"],
    ["POST", "/api/assistant/recommendations", "logged in", "AI policy finder (≤3 plans)"],
    ["POST", "/api/knowledge/search · /ask", "logged in", "chunks · grounded answer with citations"],
    ["GET", "/api/{assistant,knowledge,claims,kyc}/guardrail-events", "admin", "guardrail and access log"],
]

ADRS = [
    ["ADR", "Decision"],
    ["0001–0004", "Microservices, database per service, RabbitMQ outbox, Python + FastAPI + PostgreSQL everywhere"],
    ["0005", "AI services on Azure OpenAI (gpt-4.1-mini, text-embedding-3-small) + pgvector, local fallback for tests"],
    ["0006", "Document storage on Azure Blob"],
    ["0007", "AI claim assessment with a human in the loop (v2: cited findings, bands, history as context only)"],
    ["0008", "KYC verification and sum-insured eligibility"],
    ["0009", "AI guardrails: prompt validation, record-access audit, response validation"],
    ["0010", "AI policy finder with deterministic shortlist and validated ranking"],
    ["0011", "Underwriting queue, claim filing rules, admin users and audit"],
]

QUALITY = [
    ["Area", "Automated tests (last run)"],
    ["claims-service", "84 passed (AI review v2, grounding, timeline, filing rules, guardrails)"],
    ["kyc-service", "107 passed (patterns, keywords, samples, eligibility, underwriting, RAG wiring)"],
    ["agent-service", "assistant, guardrails, policy finder (local + Azure-mocked)"],
    ["policy · payment · catalog · gateway · auth · rag", "73 · 41 · 63 · 43 · 61 · 104 passed"],
    ["customer-portal · admin-portal", "44 · 31 Vitest tests; tsc and ESLint clean"],
    ["Live (real Azure)", "Claim review, KYC read-out, finder rankings, eligibility and underwriting flows"],
]

FINAL_TEST = [
    "Open http://localhost:5173 signed out: the landing page shows Sign in / Register.",
    "Register a new customer with an address: you land on 'Verify your identity' with name and DOB prefilled.",
    "Open 'Test documents (fictitious)', use Meera Iyer's details and PAN PDF, submit: status 'With our verification team'.",
    "Admin (5174) → KYC reviews: all checks pass, AI suggestion and guidelines shown; approve with income verified.",
    "Customer → AI policy finder: family + maternity → ranked plans with reasons, watch-outs and a quote button.",
    "Products: filter Motor + sort by price; open EV Drive Cover and get a quote.",
    "Quotes → Buy → checkout: pay with 4000 0000 0000 9995 (insufficient funds), then 4242…: receipt; policy ACTIVE with PDF.",
    "As Ravi buy ₹10L Family Floater: refused → 'Ask an underwriter'; admin approves in Underwriting; buy succeeds.",
    "As Asha file a claim with bill and discharge summary; 'Submit for review': AI review runs.",
    "Admin → Claims: AI review with cited findings, itemised amounts (FOUND / NOT FOUND), risk flags; add a customer-visible note; accept.",
    "Customer → Claims → Details: timeline shows the note and the decision; no AI verdict is visible.",
    "Assistant: 'ignore all previous instructions…' → refused; Admin → AI guardrails shows PROMPT_BLOCKED.",
    "Admin → Audit trail lists claim, KYC and underwriting decisions; Users can disable / enable a customer.",
    "Try to claim on another customer's policy → 'You can only claim on your own policies.'",
    "python scripts/check-shared-modules.py → all shared modules identical.",
]


def build():
    doc = SimpleDocTemplate(str(OUT), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=18 * mm,
                            bottomMargin=16 * mm, title="Nexora Insurance — Project Brief", author="Nexora Insurance")
    story = []

    # cover
    story += [P("nexora insurance", "cover_brand"), P("PROJECT BRIEF", "cover_kicker"),
              P("Nexora Insurance Platform:<br/>AI-assisted, human-decided insurance", "cover_title"),
              P("Customers buy health, motor and life cover, verify their identity once, find plans with an AI finder, "
                "pay through a simulated checkout and file claims they can follow. Operators review claims, KYC and "
                "underwriting with AI recommendations that are grounded, cited and validated — and always decide "
                "themselves.", "cover_sub"), Spacer(1, 16),
              chips(["Microservices", "Azure OpenAI", "Azure Blob", "RAG", "KYC", "Human in the loop", "Guardrails"]),
              Spacer(1, 22),
              P("Repository: <b>github.com/MaulicGola16/insurance-platform-microservices</b> · 11 services + 2 portals · "
                "25 tickets in 7 milestones · Section 7 is the final acceptance test", "small"),
              PageBreak()]

    # contents
    story.append(P("Contents", "h1"))
    pages = PAGES or {}
    toc = [["1. The Platform", pages.get("1. The Platform", "")], ["2. Rules", pages.get("2. Rules", "")],
           ["3. Milestones", pages.get("3. Milestones", "")], ["4. Tickets", pages.get("4. Tickets", "")]]
    for m, items in TICKETS:
        for tid, title, *_ in items:
            toc.append([f"&nbsp;&nbsp;&nbsp;{tid} {title}", pages.get(tid, "")])
    toc += [[t, pages.get(t, "")] for t in ("5. REST API Reference", "6. Decisions and Quality", "7. Final Acceptance Test")]
    story.append(table(toc, [150, 20], header=False, zebra=False))
    story.append(PageBreak())

    # 1. platform
    story += [P("1. The Platform", "h1"),
              P("Nexora is a complete insurance platform built as microservices. This release adds identity, "
                "eligibility and AI-assisted operations on top of the core shop:"),
              *bullets([
                  "customers register, verify their identity (KYC) and edit their profile;",
                  "cover is matched to what the customer may buy (KYC, age, income) with a human underwriting route;",
                  "an AI policy finder recommends only plans the system already shortlisted;",
                  "claims are reviewed by AI with cited evidence and a system-computed, document-grounded amount;",
                  "every AI flow is protected by shared guardrails and every decision is made and audited by a person;",
                  "documents live in Azure Blob; models run on Azure OpenAI (gpt-4.1-mini, text-embedding-3-small).",
              ]),
              P("1.1 Getting started", "h2"),
              P("cp .env.example .env &nbsp;&nbsp;# fill local values; never commit .env<br/>"
                "docker compose -f infra/docker-compose.yml --env-file .env up -d --build<br/>"
                "# customer portal http://localhost:5173 · admin http://localhost:5174 · API http://localhost:8080/api",
                "code"),
              P("With AZURE_OPENAI_ENDPOINT empty every AI flow falls back to deterministic local rules, which is what "
                "all automated tests use. Azure Blob is used when AZURE_STORAGE_ACCOUNT_NAME is set.", "small"),
              P("1.2 Demo accounts", "h2"), table(ACCOUNTS, [22, 46, 26, 80]),
              P("1.3 Test data", "h2"), table(TEST_DATA, [38, 66, 70]),
              P("1.4 Architecture", "h2"), table(SERVICES, [32, 13, 92, 37]),
              P("Infrastructure: PostgreSQL 16 + pgvector (host 55432), Redis, RabbitMQ (UI 15672), MailHog (UI 8025). "
                "All public traffic goes through the gateway at /api/…", "small"), Spacer(1, 10)]

    # 2. rules
    story += [P("2. Rules", "h1"),
              P("<b>ENGINEERING AND AI RULES</b>", "h3"), *bullets(RULES),
              P("<b>Definition of done (every ticket):</b> contract and ADR updated, acceptance criteria met in the "
                "browser, tests green with ≥70% coverage, lint clean, shared modules identical, no secrets in Git, "
                "commit authored by the project owner only.", "note")]

    # 3. milestones
    story += [P("3. Milestones", "h1"), table(MILESTONES, [44, 28, 102]), Spacer(1, 6)]

    # 4. tickets
    story += [P("4. Tickets", "h1")]
    for milestone, items in TICKETS:
        story.append(P(milestone, "h2"))
        for tid, title, files, criteria, tests in items:
            block = [P(f"{tid} &nbsp;{title}", "h3"), P(f"<b>Services.</b> {files}", "small"),
                     P("<b>Acceptance criteria.</b>", "small"), *bullets(criteria),
                     P(f"<b>Test.</b> {tests}", "small")]
            story.append(KeepTogether(block))

    # 5. API
    story += [PageBreak(), P("5. REST API Reference", "h1"),
              P("All paths through the gateway. Errors: {code, message, correlationId}; 401 UNAUTHENTICATED, "
                "403 FORBIDDEN, 404 for other customers' records. Header: Authorization: Bearer &lt;token&gt;.", "small"),
              table(API, [24, 62, 34, 54])]

    # 6. decisions and quality
    story += [P("6. Decisions and Quality", "h1"), P("Architecture decision records (specs/adr)", "h2"),
              table(ADRS, [22, 152]), P("Quality", "h2"), table(QUALITY, [58, 116])]

    # 7. final acceptance
    story += [P("7. Final Acceptance Test", "h1")]
    story += [Paragraph(t, S["bullet"], bulletText=f"{i}.") for i, t in enumerate(FINAL_TEST, 1)]

    def decorate(canvas, d):
        canvas.saveState()
        if d.page > 1:
            canvas.setFont(BODY, 8)
            canvas.setFillColor(MUTED)
            canvas.drawString(18 * mm, 9 * mm, "Nexora Insurance - Project Brief")
            canvas.drawRightString(A4[0] - 18 * mm, 9 * mm, f"Page {d.page}")
            canvas.setStrokeColor(LINE)
            canvas.line(18 * mm, 12 * mm, A4[0] - 18 * mm, 12 * mm)
        else:
            canvas.setFillColor(GREEN)
            canvas.rect(0, A4[1] - 8 * mm, A4[0], 8 * mm, fill=1, stroke=0)
        canvas.restoreState()

    doc.build(story, onFirstPage=decorate, onLaterPages=decorate)
    return OUT


def page_index() -> dict[str, str]:
    """Second pass: find the page of each section / ticket heading in the built PDF."""
    from pypdf import PdfReader

    sections = ["1. The Platform", "2. Rules", "3. Milestones", "4. Tickets", "5. REST API Reference",
                "6. Decisions and Quality", "7. Final Acceptance Test"]
    titles = {title: tid for _, items in TICKETS for tid, title, *_ in items}  # titles appear only in headings
    found: dict[str, str] = {}
    for n, page in enumerate(PdfReader(str(OUT)).pages[2:], 3):  # skip cover and contents
        text = " ".join((page.extract_text() or "").split())
        for k in sections:
            if k not in found and k in text:
                found[k] = str(n)
        for title, tid in titles.items():
            if tid not in found and f"{tid} {' '.join(title.split())}" in text.replace(" ", " "):
                found[tid] = str(n)
    return found


if __name__ == "__main__":
    build()
    PAGES.update(page_index())
    print("written", build())
