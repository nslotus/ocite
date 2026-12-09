# Ocite: how it is found, marketed and used by agents

Written 2026-12-06 from what the repo does today. Items marked **check** are claims about other companies' services that I have not verified; confirm them before relying on them.

## What Ocite is, in one line for an agent

Given a citation or a plain question, Ocite names the held EU, Swiss, UK, US, Australian, Canadian, Liechtenstein, German, Austrian, Dutch or Estonian article, with the text, its version date, the official source link and the licence notice. It is a citation lookup, not legal advice, and a miss is free. That sentence (and its disclaimer) is the product: agents researching law want a source they can quote and verify.

## Who uses it, and for what

| User | Job | Calls that matter |
| --- | --- | --- |
| A research or compliance agent drafting a memo | "What does the text actually say?" with a date and a link to quote | `cite`, then `search` |
| A due-diligence agent comparing regimes | Same topic in two jurisdictions, no equivalence claimed | `compare`, `search` with `jurisdictions=` |
| A document-review agent | Which articles does this contract or policy touch? | `match_document` |
| A person on Telegram | The same, paid in Stars | bot |

Why an agent prefers it to a general web search: the answer is one pinned article with a version date and a source URL, so the agent can cite it and a reviewer can check it. Misses say so and cost nothing.

## What exists today

- **Telegram bot** @OCite_bot: live, polling by cron, first article free, then 75 Stars. Payment and refund test still to do.
- **HTTP API** (`/v1/cite`, `/v1/search`, `/v1/match`, `/v1/compare`, `/v1/trip`, `/health`, `/docs`, `/openapi.json`): coded and tested.
- **MCP server** (tools `cite`, `search`, `match_document`, `compare`; stdio and `POST /mcp`): coded and tested.
- **Pricing for agents:** cite $0.01 (EU and Swiss together $0.02), document match $0.05, search preview free, misses free, 10 free calls per key. Pay by prepaid credit (USDC on Base, TON or USDT) or x402 (USDC).
- **Manifest:** `server.json` for the official MCP Registry.

## What stops agents using it today

These are gaps, not features. Until they are closed, no outside agent can use Ocite, however well it is marketed.

1. **No public host.** The API and MCP server run only on the PC. On cPanel the Passenger app exists, but the public URL, TLS and a decision to expose the API are not set. `server.json` still points at `https://onfile.example.com/mcp`.
2. **x402 is in demo mode.** Demo accepts unsigned payments and does not settle. The deploy notes say not to issue API keys on a server in demo mode. Real use needs mainnet settlement and a facilitator (`X402_MODE=mainnet`, `X402_SETTLE=1`, `X402_FACILITATOR_URL`), or prepaid credit only.
3. **No self-serve onboarding.** Every paid route requires an API key (`401 API key required`), and keys are created only by the operator with `python -m citebot key create`. An agent cannot sign up. Options: a pay-to-get-key route (a first top-up creates the key), or pure x402 per call with no key.
4. **Not on PyPI.** The MCP Registry verifies the package through the `mcp-name` line in the README, so `citebot` must be published first.
5. **No agent-readable front page.** There is no website, no `llms.txt`, and `/` returns only a small JSON.
6. **Rights and risk.** Each text carries its licence notice. Singapore is not sold (the SSO terms are restrictive and revocable). Selling cards that say "not the official version" is in line with the sources' own terms, but have a lawyer read the terms page before charging at scale.

## How agents will find it (channels, in the order I would do them)

1. **Official MCP Registry** (publish `server.json` after steps 1 and 4 above). Agents and client apps read it.
2. **Third-party MCP directories** (**check** current names and submission rules, for example Smithery, Glama, PulseMCP, mcp.so): one listing each, using the same one-line description.
3. **GitHub repo README as the landing page.** The first screen should show a real `cite` call and its output for GDPR 17, FSMA 19 and 26 USC 1202.
4. **`llms.txt` and a plain `/docs` page** on the public host, listing tools, prices and examples, so an agent that browses can use it without a human.
5. **x402 discovery** (**check** whether a Bazaar-style catalogue is open to new services): this is where pay-per-call agents look for endpoints.
6. **Telegram directories and one post per new country** for human users; each new law is a reason to post.
7. **Search and answer engines:** short pages per instrument ("GDPR Article 17 text, version date") with the citation format in the title. Cheap to generate from the pack, and they bring agents that search first.

## How an agent should use it (what to tell it in the tool descriptions)

1. Known citation: `cite` ("GDPR 17", "FSMA 2000 19", "26 USC 1202", "31 CFR 800.241").
2. Only a topic: `search` (free preview) with `jurisdictions=` set, then `cite` the one it wants.
3. Two regimes: `compare`, and quote both sides with their dates; do not claim equivalence.
4. A contract or policy: `match_document`.
5. Always quote the date, source URL and notice returned, and say it is not legal advice.

## Offer and price (to decide)

- Keep the free tier (10 calls) so an agent can test; keep misses and search previews free.
- Per-call prices are low on purpose. The risk is volume without margin, so watch `billing.db` for the cost of each call (the Jev step is the expensive part) before launch.
- A flat monthly credit pack (for example $10 of credit) is easier for a human who sets up an agent than raw x402.

## Measures

Calls per key, miss rate (a high miss rate means a country or act people want is not held), first-call-to-paid conversion, repeat keys after 7 days, and the questions that missed. The missed questions are the shopping list for the next laws.

## Order of work

1. Decide: prepaid credit first, x402 mainnet later (simpler and no custody question).
2. Public host and TLS for the API and MCP, with demo mode off.
3. Self-serve key route (top up, get a key).
4. Publish `citebot` to PyPI, then publish `server.json`.
5. Landing page / README with real outputs, `llms.txt`.
6. Directory listings, then one post per new country.
