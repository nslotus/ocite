# Ocite plan: reach, agents, cross-jurisdiction comparison

Written 2026-12-06. Before more laws (Australia is parked after its licence and format check; Singapore is blocked at the source). Builds on `GO_TO_MARKET.md`; items marked **check** are unverified claims about other services.

## 0. Where we are

- Held: CH 1738, EU 1496, GB 2495, US 529 articles. Bot live on Stars; the paid test and refund are not done.
- API, MCP server and x402/credit billing are coded but not reachable by outsiders (no public host, demo-mode x402, no self-serve keys, not on PyPI).
- Akoma Ntoso: every instrument is written as AKN XML under `data/akn/` (101 manifest rows) and loaded into the pack.
- Cross-jurisdiction map today: `concept_members.json` has 30 members, all migrated from the old EU/CH crosswalk. UK, US and any new country are not mapped. So `compare` mostly works for EU vs CH only.

## 1. Getting it in front of the people who need it

Who: compliance and legal-ops people at fintech, crypto and data businesses working across the EU, Switzerland, UK and US (the corpus is finance, AML, data protection and tax); consultants and small law firms; researchers.

1. **Pick one wedge, not four countries.** Suggested: "cross-border crypto/fintech compliance" (MiCA, FinSA/FINMA, FSMA, BSA/FinCEN, GDPR/UK GDPR). The held laws already fit it.
2. **Proof pages.** One public page per held instrument and article ("GDPR Article 17 text, version date, source") generated from the pack, with the citation in the title. These are what search engines and answer engines index. Needs the public host.
3. **Show a real answer.** README and landing page lead with three real outputs (GDPR 17, FSMA 19, 26 USC 1202), each with date, link and licence notice.
4. **Where the audience is** (**check** each rule before posting): Telegram crypto and legal-tech groups, LinkedIn posts from compliance practitioners, Hacker News "Show HN", relevant subreddits, legal-tech newsletters. One post per new country or feature, never a blast.
5. **Trust items before pushing traffic:** the real Stars payment and refund test, a short terms and privacy page, a lawyer's read of the "not the official version" notice.
6. **Measure:** misses are the shopping list. Log questions with no hit (already in `billing.db` stats) and let them choose the next law.

## 2. Getting agents to find and use it

Blockers first (all from GO_TO_MARKET): public host with TLS, x402 off demo mode or credit-only, self-serve key, PyPI package, `llms.txt`.

Order:
1. Decide billing: prepaid credit first (no custody question), x402 later.
2. Public host: expose `/mcp`, `/v1/*`, `/docs`, `/llms.txt`; demo mode off.
3. Self-serve key: first top-up creates a key; first 10 calls free.
4. Publish `citebot` to PyPI, then `server.json` to the official MCP Registry (the README `mcp-name` line verifies it).
5. Tool descriptions written for agents: when to call `cite` vs `search` vs `compare`, always quote date, URL and notice, a miss is free. These descriptions are the real "marketing" an agent sees.
6. Directories (**check** names and rules): Smithery, Glama, PulseMCP, mcp.so, x402 Bazaar-style catalogues.
7. An `llms.txt` plus a machine-readable instrument index (`/v1/instruments`) so an agent can see what is held before asking.
8. Watch: calls per key, miss rate, repeat keys at 7 days.

## 3. Using our AKN structure to compare laws across jurisdictions

What the AKN layer already gives: one normalised shape for every country (work, expression with version date and licence, numbered provisions with stable eIds), so any article can be addressed the same way.

What is missing is the **semantic** layer: AKN says where a provision is, not what it is about. The existing mechanism is `concepts` (topic → members across jurisdictions, with `role`, `confidence`, `status`, `verified_by`). It is the right design but nearly empty (30 members, EU/CH only). The product rule stays: list what is filed under the same topic, quote each side with its date, never say two laws are equivalent or one is stricter.

Plan:
1. **Schema check.** Confirm concept members can point at UK and US eIds (work_uri already generic). Add roles that matter across common law and civil law: `defines`, `requires`, `prohibits`, `penalty`, `exemption`, `authority`.
2. **A topic list** of about 25 concepts for the wedge in section 1: data subject erasure, breach notification, AML customer due diligence, suspicious activity reporting, crypto-asset service authorisation, market abuse, record keeping, sanctions, beneficial ownership, cross-border transfers of data, etc.
3. **Candidate generation by machine, verification by evidence.** Use the existing concept `suggest()` (embeddings or Jev) to propose members per concept per country; keep `status: proposed` until a person (or a checked citation in the text itself, such as UK GDPR Art 17 citing the EU GDPR) verifies it. Only `verified` links show in answers.
4. **Use structure for free links.** AKN cross-references already in the text (UK GDPR to EU GDPR, GwG to AMLD recitals, MLR 2017 to the Directive) are verified-by-text edges: harvest them automatically with `verified_by: text-reference`.
5. **Comparison output.** For concept X: one row per jurisdiction with the article label, version date, a short neutral quote, and the source URL; a "not held" row where a country has no article (a real gap is information). Add a table view to the API (`/v1/compare?concept=`), MCP `compare` and the bot.
6. **Eval before selling it.** Hand-check 20 concept maps against a legal source; publish the error rate internally; drop any concept that fails.
7. **Then** more countries are worth adding mainly where they fill a concept gap in the wedge (Australia's AML/CTF Act, Singapore's PSA are such gaps).

## Order of work (proposed)

1. Real Stars payment and refund test (user).
2. Public host + credit billing + self-serve key (unblocks both audiences).
3. PyPI, MCP Registry, `llms.txt`, README with real outputs.
4. Concept layer for UK and US plus about 25 wedge concepts; compare table.
5. Proof pages; first posts.
6. Resume laws, picked from the miss log and concept gaps (Australia first: licence and format are ready).

## Decisions needed from the owner

- ~~Wedge~~ DECIDED 2026-12-06: cross-border crypto/fintech compliance (MiCA, FinSA/FINMA, FSMA, BSA/FinCEN, AML directives, GDPR/UK GDPR). Revisit after 90 days using the miss log.
- ~~Billing for agents~~ DECIDED 2026-12-06: prepaid credit first (USDC on Base, TON or USDT); x402 stays in demo mode until later.
- Where to host the public API (cPanel Passenger is possible but needs TLS and a decision to expose it).
- Is a semantic-comparison product the right promise given the "never say equivalent" rule?
