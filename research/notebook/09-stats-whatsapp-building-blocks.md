# 09 — Repository statistics, WhatsApp official API, backend building blocks

Retrieval date for everything in this notebook: **2026-12-22**.

Evidence labels used throughout:

- **[V]** verified today against a primary source (GitHub API/page, PyPI, Go module proxy, npm registry, project README).
- **[S]** secondary source or search-result excerpt of a primary page that could not be opened directly (most Meta and Telegram pages — see caveats).
- **[K]** stated from the project's documentation as known to the analyst, **not re-verified today**; treat as a claim to confirm before relying on it.
- **[R]** recommendation (opinion, not fact).

---

## Part 1 — Repository statistics

### 1.1 Table

| Repo | Stars | Forks | Open issues | Open PRs | License (SPDX, as GitHub reports) | Archived | Created | Latest release (date) | Published advisories |
|---|---:|---:|---:|---:|---|---|---|---|---|
| open-jarvis/OpenJarvis | 23257 | 5789 | 72 | 85 | Apache-2.0 | false | 2026-02-15 | desktop-v1.0.5 (2026-11-11) | 0 |
| codeWithNitish01/OpenUltron | 2780 | 433 | 15 | 23 | Apache-2.0 | false | 2026-11-28 | ultron-v1.1.0 (2026-12-13) | 0 |
| n8n-io/nod | 7896 | 1180 | 160 | 318 | Apache-2.0 | false | 2026-09-25 | nod-v0.11.2 (2026-12-21) | 0 |
| n8n-io/n8n | 214917 | 61925 | 327 | 818 | NOASSERTION | false | 2019-06-22 | n8n@3.6.8 (18 Dec, year not shown) | 251–260 (26 pages × 10) |
| go-vikunja/vikunja | 6428 | 943 | 191 | 82 | AGPL-3.0 | false | 2018-11-28 | v2.9.1 (2026-12-18) | 157 (tab badge; 16 pages) |
| super-productivity/super-productivity (was johannesjo/…) | 24841 | 2490 | 1025 | 335 | MIT | false | 2017-01-06 | v20.4.0 (2026-12-18) | 2 |
| donetick/donetick | 2840 | 245 | 224 | 35 | AGPL-3.0 | false | 2024-06-30 | v0.1.91 (02 Dec, year not shown) | 1 (Critical, 2025-05-17) |
| chrisvel/tududi | 3619 | 325 | 9 | 8 | MIT | false | 2023-11-13 | v2.1.8 (2026-12-20) | 11–20 (2 pages) |
| monicahq/monica | 26127 | 2672 | 382 | 14 | AGPL-3.0 | false | 2017-02-17 | v4.1.2 (2024-05-04) | 0 |
| usememos/memos | 65237 | 5093 | 29 | 57 | MIT | false | 2021-12-08 | 26.11.3 (28 Nov, year not shown) | 1 |
| toeverything/AFFiNE | 83179 | 6032 | 617 | 60 | NOASSERTION | false | 2022-07-31 | v0.27.4 (18 Aug, year not shown) | 2 |
| AppFlowy-IO/AppFlowy | 80762 | 6532 | 716 | 99 | AGPL-3.0 | false | 2021-06-16 | 0.15.3 (2026-12-11) | 0 |
| AppFlowy-IO/AppFlowy-Cloud | 2033 | 613 | 98 | 16 | AGPL-3.0 | **true** (2026-09-11) | 2021-06-16 | 0.9.64 (2025-07-04) | 0 |
| siyuan-note/siyuan | 47786 | 3177 | 6 | 0 | AGPL-3.0 | false | 2020-08-30 | v3.9.0 (10 Dec, year not shown) | 374 (tab badge; 38 pages) |
| logseq/logseq | 46000 | 2929 | 777 | 136 | AGPL-3.0 | false | 2020-05-23 | 2.0.4 "Desktop APP (Beta Testing)" (04 Dec, year not shown) | 1 (Critical, 2025-08-18) |
| khoj-ai/khoj | 38516 | 2609 | 4 | 0 | AGPL-3.0 | false | 2021-08-16 | 2.0.0 (2026-12-20) | 6 |
| letta-ai/letta | 25799 | 2707 | 0 | 0 | Apache-2.0 | false | 2023-10-11 | 0.16.8 (2026-05-14) | 0 |
| Volmarg/personal-management-system | 4215 | 348 | 2 | 1 | MIT | false | 2019-03-26 | v3.0.0 (2026-11-30) | 0 |
| dotstell/dotstell | 12 | 2 | 5 | 1 | AGPL-3.0 | false | 2026-07-10 | v0.9.2 (2026-10-19) | 0 |
| lybekk/offPIM | 79 | 8 | 0 | 0 | MIT | false | 2019-11-29 | v0.5.0 (2020-08-23) | 0 |

Raw copy: `/home/user/mk-smart-brain/research/data/github-stats.tsv` (also carries `pushed_at`, `default_branch`, and the API's combined `open_issues_count`).

### 1.2 Method and caveats

Endpoints that **worked**:

- `https://api.github.com/search/repositories?q=repo:a+repo:b+…` from the shell (HTTP 200, search rate limit 30/min). Source of stars, forks, `open_issues_count`, `license.spdx_id`, `archived`, `created_at`, `pushed_at`, `default_branch`. One request covered 19 repos; the 20th needed a second query (rename, below).
- `https://api.github.com/search/issues?q=repo:<r>+type:pr+state:open` and `…+type:issue+state:open` from the shell. Source of the open-issue / open-PR split (`total_count`). For every repo, issues + PRs equals the API's `open_issues_count`, which is a consistency check.
- `https://github.com/<r>/releases/latest` through the web-fetch tool. Source of latest release tag and date.
- `https://github.com/<r>/security/advisories?state=published` through the web-fetch tool. Source of advisory counts.

Endpoints that **did not work**: `api.github.com/repos/<r>`, `…/releases/latest`, `…/security-advisories`, `…/contributors` (HTTP 403 from both the shell and the web tool). **Contributor counts: unknown** (use `authors_total` in `git-stats.tsv` as the proxy).

Caveats:

1. **Release dates.** The release page shows day and month only. A year is given in the table only where it is corroborated: by the tag date in `git-stats.tsv` (vikunja, super-productivity, tududi, AppFlowy-Cloud, khoj, letta, personal-management-system, dotstell, offPIM), by the repo's creation year (OpenJarvis, OpenUltron, nod), by a changelog heading on the page (nod, monica), or by an exact timestamp match with `pushed_at` (AppFlowy). For n8n, donetick, memos, AFFiNE, siyuan and logseq the year is **not confirmed**.
2. **"Latest release" is GitHub's "latest" flag, not the newest tag.** Differences against `git-stats.tsv`: monica latest release is v4.1.2 (2024) while the newest tag is `v6.0.0-preview.3` (2026-12-20); AFFiNE latest stable v0.27.4 vs beta tags `v0.27.5-beta.7`; donetick v0.1.91 vs `v0.1.92-beta.2`; siyuan v3.9.0 vs `v3.9.1-rc.1`; n8n `n8n@3.6.8` vs newest-dated tag `n8n@2.50.17` (parallel release lines); OpenJarvis `desktop-v1.0.5` vs dev tags `v1.0.5.dev1474`.
3. **Advisory counts.** The page gives no explicit total. For ≤10 advisories the listed rows were counted. For multi-page lists the range is pages × 10; for vikunja and siyuan the "Security" tab badge (157, 374) falls inside that range and matched the row count on every single-page repo, so it is reported as the count. n8n and tududi are ranges. Newest advisories seen: vikunja 2026-12-21 (three, Moderate/Low), n8n 2026-12-10 (Moderate), siyuan 2026-12-15 (Critical), tududi 2026-12-20 (Low), khoj 2026-06-24 (Low), AFFiNE 2026-03-02 (Moderate), super-productivity 2026-07-22 (Moderate), memos 2025-11-14 (Low). A high count signals active disclosure as much as weakness; zero does not mean audited.
4. **License `NOASSERTION`** means GitHub could not classify the licence file. n8n ships `LICENSE.md` + `LICENSE_EE.md` and AFFiNE ships `LICENSE` + `LICENSE-MIT` (per `git-stats.tsv`); read the files before any reuse decision.

### 1.3 Notable observations

- **johannesjo/super-productivity redirects to super-productivity/super-productivity** (same HEAD commit `21b03479a` via `git ls-remote`). Use the new name with the search API; the old name returns nothing.
- **AppFlowy-Cloud is archived** ("archived by the owner on Sep 11, 2026… read-only"). Its last release is 0.9.64 from 2025-07-04. AppFlowy itself shows 3 commits in 12 months in `git-stats.tsv` while still publishing releases.
- **monica**: the GitHub repo dates from 2017, but the local clone's first commit is 2026-08-06 with 787 commits (`git-stats.tsv`), and the default branch is `main`. The stable release is still v4.1.2 from 2024; v6 is preview-only. The history discontinuity is unexplained — open question.
- **letta**: 0 open issues and 0 open PRs, last push 2026-10-18, last release 2026-05-14, 12 commits in 6 months. Whether the tracker was closed or moved is not established.
- **khoj** (4 open issues, 0 PRs) and **siyuan** (6 open issues, 0 PRs) have very small open trackers relative to their size; triage policy not investigated.
- **OpenUltron** lists the same 14 CI workflows and the same four `deploy/docker/Dockerfile*` paths as OpenJarvis in `git-stats.tsv`, and was created 2026-11-28. GitHub does not flag it as a fork. Whether it is derived from OpenJarvis should be checked in the code workstream.
- **nod** is 3 months old (created 2026-09-25) with 318 open PRs; **OpenJarvis** is 10 months old. Both are pre-maturity by age regardless of star count.
- **dotstell** (12 stars, 3 authors) and **offPIM** (last release 2020) are effectively single-maintainer or dormant.

### 1.4 Leads not in the list (unverified — search API metadata only)

Found via `search/repositories?q=topic:…` (personal-crm, second-brain, reminders, personal-assistant, agent-memory, personal-finance, each with self-hosted where applicable). Descriptions are the repos' own; nothing was inspected.

| Project | Stars | License | One line (repo description) |
|---|---:|---|---|
| [Casvt/MIND](https://github.com/Casvt/MIND) | 303 | GPL-3.0 | Self-hosted reminder application that sends push notifications |
| [sneg55/pingcrm](https://github.com/sneg55/pingcrm) | 137 | AGPL-3.0 | Personal networking CRM, self-hostable, syncs Gmail/Telegram |
| [arvarik/contrack](https://github.com/arvarik/contrack) | 127 | AGPL-3.0 | Self-hosted contact management and tracking |
| [JinyangWang27/people-context](https://github.com/JinyangWang27/people-context) | 61 | MIT | Local-first memory about people; MCP server + CLI on SQLite |
| [smixs/iva-agent](https://github.com/smixs/iva-agent) | 328 | MIT | Self-hosted Telegram AI assistant "that remembers everything" |
| [theexperiencecompany/gaia](https://github.com/theexperiencecompany/gaia) | 337 | NOASSERTION | Self-hostable proactive assistant: inbox triage, scheduling, follow-ups |
| [topoteretes/cognee](https://github.com/topoteretes/cognee) | 34125 | Apache-2.0 | Agent memory SDK |
| [mem0ai/mem0](https://github.com/mem0ai/mem0) | 70812 | Apache-2.0 | Agent memory layer (alternative to Letta for the memory role) |
| [mayswind/ezbookkeeping](https://github.com/mayswind/ezbookkeeping) | 6304 | MIT | Self-hosted personal finance app |

Also seen: getzep/graphiti (33739, Apache-2.0, temporal knowledge graph), supermemoryai/supermemory (32286, MIT). The `debt-tracker` and `expense-sharing` topics returned only projects under ~50 stars; **no established open-source project dedicated to personal debt/obligation follow-up was found** by this method.

---

## Part 2 — WhatsApp official API (and Telegram)

**Access caveat.** `developers.facebook.com`, `business.whatsapp.com` and `core.telegram.org` are outside this session's network allowlist. Everything below is **[S]**: search-engine excerpts of the Meta/Telegram pages, plus vendor documentation. URLs are the primary pages to re-read once those hosts are allowed. Vendor blogs disagree with each other on details; conflicts are stated.

### 2.1 Onboarding

- A Meta **business portfolio** and a **WhatsApp Business Account (WABA)** tied to it are required; the Get Started flow creates a test WABA and test phone number automatically. Source: [Cloud API Get Started](https://developers.facebook.com/documentation/business-messaging/whatsapp/get-started).
- A real number must be **registered** via the API; **two-step verification is required** or onboarding fails. Same source.
- The `whatsapp_business_messaging` permission requires App Review for apps serving other businesses. Same source.
- A number already on the WhatsApp Business app may be offered "coexistence" or migration, subject to eligibility — vendor source only ([Wati](https://www.wati.io/en/blog/migration-of-whatsapp-business-number-to-whatsapp-business-api/)).
- **Not confirmed today:** test-number recipient cap, display-name review, exact role of business verification in raising limits.

### 2.2 The 24-hour customer service window

- A user message opens a 24-hour window in which free-form (non-template) replies are allowed. "Outside the 24-hour customer service window, you may only send messages via approved Message Templates." Source: [Get opt-in for WhatsApp](https://developers.facebook.com/documentation/business-messaging/whatsapp/getting-opt-in).

### 2.3 Templates

- Three categories: **Marketing, Utility, Authentication**. Anything not utility or authentication is marketing. Source: [Template categorization](https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/template-categorization).
- Utility is tied to a specific user transaction or request and must carry no promotional content; Meta may reject or **re-categorise** a template (e.g. utility → marketing), which changes billing. Vendor sources: [Infobip](https://www.infobip.com/docs/whatsapp/message-types-and-templates/message-types), [Sinch](https://sinch.com/messaging/conversation-api/channels/whatsapp/message-categories/), [Exotel](https://developer.exotel.com/docs/whatsapp-support/template-categories).
- Templates need Meta approval before use. Review timing not confirmed today.

### 2.4 Opt-in

- "Before messaging people on WhatsApp, businesses are required to obtain opt-in permission, which can be general and not specifically for WhatsApp" (November 2024 policy update). Businesses "must clearly state that a person is opting in to receive messages from the business over WhatsApp." Source: [Get opt-in for WhatsApp](https://developers.facebook.com/documentation/business-messaging/whatsapp/getting-opt-in).
- Users must be able to opt out at any time (vendor summary, [Infobip](https://www.infobip.com/en/blog/how-to-collect-whatsapp-business-opt-ins)).

### 2.5 Pricing

- **Model:** per-message pricing by template category and recipient country since 2025-07-01 (replaced per-conversation pricing). Volume tiers exist for utility and authentication: "Volume tiers are aligned to our rate cards and differ by market and category." Source: [Pricing on the WhatsApp Business Platform](https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing).
- **Change on 2026-10-01 (multiple vendor sources agree; Meta page not read directly):**
  - Service (free-form, in-window) messages became chargeable beyond **1,000 free service messages per business phone number per month**.
  - Utility templates sent inside an open window, free from 2025-07-01 to 2026-09-30, are now charged at the utility rate.
  - Marketing and authentication were already billable.
  - Sources: [SendPulse](https://sendpulse.com/blog/whatsapp-service-message-pricing), [respond.io](https://respond.io/blog/whatsapp-pricing-change-2026), [YCloud](https://www.ycloud.com/blog/whatsapp-api-message-pricing-update-effective-october-1-2026), [dualhook](https://dualhook.com/docs/whatsapp-pricing-changes-2026).
- **Peru (third-party rate tables, conflicting):**
  - Marketing: **USD 0.0703** per message — consistent across sources.
  - Utility and authentication: **USD 0.0200** on the July 2026 card, **USD 0.0300** on the October 2026 card according to some sources; another still lists 0.02. The Meta pricing page excerpt mentions an increase for Peru utility/authentication effective 2026-10-01 without the figure.
  - Service: one source lists 0.03 after the free allowance; another lists it as free. **Unconfirmed.**
  - Sources: [srileo.com Peru](https://srileo.com/tools/whatsapp-api-pricing-calculator/peru/), [mobilevalidate dataset](https://mobilevalidate.com/datasets/whatsapp-rate-card-history), [cartsaver](https://cartsaver.net/tools/whatsapp-pricing/).
- **Order of magnitude for a single user:** one utility template per day to one Peruvian number is roughly USD 0.60–0.90 per month at those rates; a personal bot's inbound-triggered replies fit inside the 1,000 free service messages. Cost is not the constraint; policy and onboarding are.
- **Marketing on Cloud API is being retired:** Meta's developer blog post of 2026-10-21 says marketing messages via Cloud API sunset on **2027-10-13** (new accounts from 2027-04-13 cannot send them) in favour of the Marketing Messages API; utility, authentication and service stay on Cloud API. Sources: [Meta blog](https://developers.facebook.com/blog/post/2026/10/21/sunsetting-marketing-messages-on-the-cloud-api/), [ppc.land](https://ppc.land/whatsapp-cloud-api-loses-marketing-messages-on-october-13-2027/).

### 2.6 Messaging limits and quality

- Since 2025-10-07 limits are set **per business portfolio**, shared by all its numbers. Tier ladder: **250 → 2,000 → 10,000 → 100,000 → unlimited** unique recipients of business-initiated messages in a rolling 24 hours. New portfolios start at 250; 2,000 is reachable via verification steps. Source: [Messaging limits](https://developers.facebook.com/documentation/business-messaging/whatsapp/messaging-limits); tier details from vendor blogs ([AiSensy](https://m.aisensy.com/blog/whatsapp-message-limits-guide/), [chatarmin](https://chatarmin.com/en/blog/whats-app-messaging-limits)).
- Default throughput 80 messages/second per number (vendor figure); see [Throughput](https://developers.facebook.com/documentation/business-messaging/whatsapp/throughput).
- **Quality rating** per number: Green / Yellow / Red, from user blocks and reports over the last 7 days. Low quality sets status **Flagged**; while flagged the tier cannot rise. Source: [AWS End User Messaging docs](https://docs.aws.amazon.com/social-messaging/latest/userguide/understanding-phone-number-quality-rating.html).
- **Conflict:** the AWS page says an unrecovered flag lowers the limit one tier after 7 days; a vendor source says that under portfolio-level limits a quality dip no longer costs the tier. Not resolved.
- Templates with poor quality can be paused or disabled (vendor guidance).
- Violations are reported through the `account_update` webhook with restriction type and duration. Source: [Policy enforcement](https://developers.facebook.com/documentation/business-messaging/whatsapp/policy-enforcement).

### 2.7 Webhooks

- Event POSTs carry `X-Hub-Signature-256`. Validation per Meta: "Generate an HMAC-SHA256 hash using the JSON payload as the message input and your app secret as the secret key. Compare your generated hash to the hash assigned to the X-Hub-Signature-256 header (everything after sha256=)." Source: [Create a webhook endpoint](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/create-webhook-endpoint).
- Hash the **raw request body**, compare in constant time; the GET verification handshake (verify token) carries no signature. Source: [Hookdeck guide](https://hookdeck.com/webhooks/whatsapp/verify).
- Inbound messages and outbound statuses (`sent`, `delivered`, `read`, `failed`) arrive under the `messages` webhook field — **[K]**, not confirmed by today's searches.
- Consequence for a home server: a publicly reachable HTTPS endpoint (or tunnel) is mandatory; there is no polling mode.

### 2.8 Automation, AI and personal use

- Automation is allowed, with a human escalation path required (handoff, phone number, e-mail or form). Vendor summaries of the Business Messaging Policy: [Blip help](https://help.blip.ai/hc/en-us/articles/4474389735191-Human-Escalation-Policy-in-WhatsApp-Business).
- From **2026-01-15** the Business Solution terms bar providers of general-purpose AI assistants from distributing them over the Business API; AI used incidentally in a business's own support/notification flows remains allowed. Sources: [TechCrunch](https://techcrunch.com/2025/10/18/whatssapp-changes-its-terms-to-bar-general-purpose-chatbots-from-its-platform/), [respond.io](https://respond.io/blog/whatsapp-general-purpose-chatbots-ban). Meta keeps discretion over what counts as "general-purpose". **A personal assistant bot that answers arbitrary questions over WhatsApp sits close to this line.**
- **Personal (non-business) use:** no explicit clause was found today. The platform's onboarding presupposes a business (portfolio, WABA, display name). Treat "a private individual running a personal bot" as unsupported rather than permitted — **unconfirmed**.
- Policy page reported as last updated 2026-09-23: [WhatsApp Business Messaging Policy](https://business.whatsapp.com/policy).

### 2.9 Daily nudge to a third party ("please send me the invoice")

Assessment built from the rules above; the conclusion is **[R]**.

- **Technically feasible:** outside the window it must be an approved template; each send is billed (utility or marketing rate).
- **Category:** a payment/invoice reminder tied to a specific transaction fits utility on its face, but the recipient is not the account holder's customer in the usual sense, and Meta decides the category. Expect possible re-categorisation to marketing.
- **Opt-in:** required from the **recipient** before the first message. A brother or a supplier who has not agreed makes every send a policy violation.
- **Risk:** a daily repeat is exactly the pattern that gets blocked or reported. On a new 250-tier number with a handful of recipients, a single block is a large share of the quality signal — Flagged status, paused template or account restriction are plausible outcomes.
- **Recommendation [R]:** do not automate nudges to third parties over the official API. Send the reminder to the **owner** (who has opted in by definition) with a pre-written message and a `wa.me` deep link so the owner sends it personally. Keep third-party automation for cases with recorded consent and a capped cadence.

### 2.10 On-Premises API

- Sunset: the final On-Premises client expired on **2025-10-23**; the changelog marks the product as no longer available. Cloud API is the only Meta-hosted option. Sources: [On-Premises API sunset](https://developers.facebook.com/docs/whatsapp/on-premises/sunset), [migration guide](https://developers.facebook.com/docs/whatsapp/cloud-api/guides/migrating-from-onprem-to-cloud). Meta pages disagree on the final version number (v2.61.1 vs v2.63).
- So "self-hosted WhatsApp" in the official sense no longer exists: messages always transit Meta's Cloud API.

### 2.11 Unofficial libraries

- **whatsapp-web.js** (npm 1.34.8, 2026-11-12, Apache-2.0; repo now `wwebjs/whatsapp-web.js`, old `pedroslopez/…` name resolves to the same HEAD) **[V]** and **Baileys** (npm `baileys` 7.3.0, 2026-12-22, MIT; WhiskeySockets/Baileys 12041 stars) **[V]** automate the consumer app / multi-device protocol.
- Both are unofficial; whatsapp-web.js states it is "not guaranteed you will not be blocked". Using them breaches WhatsApp's consumer terms on unauthorised/automated clients and risks a permanent ban of the personal number. Source: [developer guide](https://whatsapp.checkleaked.cc/bn/blog/avoid-whatsapp-ban) (secondary), projects' READMEs.
- The existence of an "anti-ban middleware" package for Baileys is itself evidence that bans are a routine operating condition.
- **[R]** Acceptable only as an explicitly experimental, opt-in adapter on a number the user can afford to lose; never the default channel.

### 2.12 Telegram Bot API (brief)

- **Free.** Bots can broadcast about 30 messages/second at no cost; paid broadcasts allow up to 1,000/second at 0.1 Stars per message above the free rate. Source: [Bots FAQ](https://core.telegram.org/bots/faq).
- About 1 message/second per chat and 20/minute per group — vendor restatements of the FAQ ([Activepieces](https://www.activepieces.com/blog/telegram-bot-api-rate-limits-file-sizes-errors)); irrelevant at single-user volume.
- **Bots cannot initiate chats**: the user must message the bot (`/start`) first — vendor restatement ([SleekFlow](https://sleekflow.io/en-us/blog/telegram-api)); consistent with long-standing behaviour **[K]**. So third-party nudges need the third party to start the bot.
- **Long polling (`getUpdates`) vs webhooks (`setWebhook`)**: mutually exclusive. Long polling needs **no inbound port or public URL**, which suits a home server behind NAT. Source: [Bot API](https://core.telegram.org/bots/api). Latest version seen in search: Bot API 10.3 (date not confirmed).
- No template approval, no 24-hour window, no per-message fee, no business verification.
- **[R]** Telegram is the right first channel for owner-facing reminders; WhatsApp Cloud API second, owner-facing only at first.

---

## Part 3 — Building blocks for a custom backend

Version and date columns are **[V]** from PyPI, the Go module proxy or `git ls-remote` today. Licence and star figures are from the GitHub search API today. Semantics are **[V]** where the README was read, otherwise **[K]**.

### 3.1 Job schedulers and queues (PostgreSQL-only, no Redis)

#### Go

| Library | Latest / licence | Persistence | Delayed | Periodic | Retries | Unique | Misfire after downtime | Multi-instance | Time zones |
|---|---|---|---|---|---|---|---|---|---|
| [River](https://github.com/riverqueue/river) | v0.51.3, 2026-12-18; MPL-2.0; 6028 stars | Postgres (or SQLite) tables; **transactional enqueue** — "enqueued if their transaction commits" [V] | "Scheduled jobs" at a future time [V] | Periodic and cron jobs [V]; defined in code at start-up, not stored as rows [K] | Automatic retries [V]; exponential backoff, default max attempts 25 [K] | "by args, period, queue, and state" [V] | Scheduled jobs are rows, so they run late rather than vanish [K]. Periodic jobs: `RunOnStart` option [S]; no catch-up of each missed tick [K] | Leader election among clients sharing a schema; maintenance and periodic enqueue run only on the leader [S, pkg.go.dev] | Cron schedule type is pluggable; zone handling to confirm |
| [gocron v2](https://github.com/go-co-op/gocron) | v2.23.2, 2026-11-18; MIT; 7203 stars | **None** — in-memory scheduler [V] | One-time jobs at given times [V] | Cron, duration, daily, weekly, monthly [V] | None built in | n/a | Missed runs are lost on restart (no store) | Optional `Elector` (leader) and `Locker` (per-run lock) via separate modules [V] | `WithLocation` [K] |
| [neoq](https://github.com/acaloiaro/neoq) | v0.72.2, 2026-10-04; MIT; 340 stars | Memory, Postgres or Redis backends [V] | "Future Jobs" [V] | Cron syntax [V] | Configurable, exponential backoff with jitter [V] | Fingerprint by payload and status [V] | Not documented | Not documented | Not documented |
| btubbs/pgq | pseudo-version from 2019-01-01 only | — | — | — | — | — | — | — | Unmaintained; exclude |

neoq is "pre-1.0. Future releases may change the API" and the repo carries a notice that it has moved to code.adriano.fyi [V]. Other Postgres-backed Go options seen: vgarvardt/gue v5.9.0 (2025-09-29).

**[R] Go:** River. It is the only one combining durable Postgres rows, transactional enqueue, uniqueness and leader election. Use gocron only as an in-process ticker, never as the system of record.

#### Python

| Library | Latest / licence | Persistence | Delayed | Periodic | Retries | Unique | Misfire after downtime | Multi-instance | Time zones |
|---|---|---|---|---|---|---|---|---|---|
| [Procrastinate](https://github.com/procrastinate-org/procrastinate) | 3.12.0, 2026-11-19; MIT; Python ≥3.11; PostgreSQL 15+ [V] | Postgres only [V] | `schedule_at` / `schedule_in` [K] | `@app.periodic(cron=…)`, 6th field for seconds [S] | Retry strategies incl. exponential wait [K] | `queueing_lock`: one waiting job per lock; `lock`: serial execution [S] | A missed period is deferred on worker start only if overdue by less than `max_delay` (about 10 min by default), else waits for the next slot [S] | "even if you have multiple workers, periodic tasks will only be deferred once per period" [S]; stalled-job retry helper | Cron evaluated in UTC [K] — confirm |
| [PgQueuer](https://github.com/janbjorge/pgqueuer) | 2.4.0, 2026-12-22; MIT; Python ≥3.11 | Postgres only; `FOR UPDATE SKIP LOCKED` + LISTEN/NOTIFY with polling fallback [V] | `execute_after` [V] | Cron-style recurring tasks, no separate scheduler process [V] | Via custom executors (retry/backoff) [V] | Dedupe key [K] — not on README | Not documented | SKIP LOCKED makes workers safe [V] | Not documented |
| [APScheduler 3.x](https://github.com/agronholm/apscheduler) | 3.11.4, 2026-12-21; MIT | SQLAlchemy job store on Postgres [K] | `date` trigger | `cron`, `interval` | None built in | Job id + `replace_existing` | **`misfire_grace_time` and `coalesce`** — the most explicit misfire model here [K] | **One scheduler process per job store** in 3.x; sharing arrived only in 4.0 [S, version history] | Per-trigger time zone, DST-aware [K] |
| APScheduler 4.x | 4.0.0a6, 2025-04-27 — **alpha**, no release in 20 months | Postgres data store, shareable across nodes [V] | yes | cron, interval, calendar-interval [V] | — | — | "limit on how late a job may start" [V] | Multiple schedulers and workers on one store [V] | yes |
| [Celery beat](https://github.com/celery/celery) | 5.7.0, 2026-11-05; BSD-3-Clause | **Needs a broker** (Redis/RabbitMQ); beat schedule is a local file by default [K] | `eta` / `countdown` | beat (single instance only) | yes | no (third-party) | beat does not replay missed ticks [K] | Workers yes; beat must be a singleton | yes |
| [arq](https://github.com/python-arq/arq) | 0.28.0, 2026-04-16; MIT | **Redis only** [K] | yes | cron | yes | job id | — | yes | — |
| [Dramatiq](https://github.com/Bogdanp/dramatiq) | 2.2.1, 2026-09-02; LGPL-3.0-or-later | **Redis or RabbitMQ** broker [K] | `delay` | none built in | yes, backoff | no | — | yes | — |

APScheduler 4.0's own README: "The v4.0 series is provided as a pre-release and may change in a backwards incompatible fashion without any migration pathway, so do NOT use this release in production!" [V].

**[R] Python:** Procrastinate for the queue (durable, Postgres-only, locks, mature). Celery, arq and Dramatiq are excluded by the no-Redis constraint. APScheduler 3.x is workable only as a single-process ticker; 4.x is not production-ready.

#### Engine-level and hand-rolled

| Option | Latest / licence | Notes |
|---|---|---|
| [Temporal](https://github.com/temporalio/temporal) | server v1.34.0; MIT; SDKs: Go v1.53.0 (2026-12-08), Python `temporalio` 1.38.0 (2026-12-09) | Durable workflows. Schedules have overlap policies (Skip default, BufferOne, BufferAll, CancelOther, TerminateOther, AllowAll), a **catch-up window** for actions missed during outages, and named time zones (UTC default) — [docs](https://docs.temporal.io/schedule) [S]. Smallest deployment: one server process + PostgreSQL + Web UI; `docker-compose-postgres.yml` avoids Elasticsearch — [small deployment guide](https://docs.temporal.io/self-hosted-guide/small-deployment) [S]. Schema upgrades are manual with admin-tools. **No official RAM/CPU minimum was found — unknown.** |
| [pg_cron](https://github.com/citusdata/pg_cron) | v1.6.8; PostgreSQL licence | Cron inside the database. `cron.timezone` defaults to GMT [S]. Needs `shared_preload_libraries` (custom Postgres image). No catch-up of missed runs, no per-job retries [K]. Good for housekeeping SQL, not for business reminders. |
| Hand-rolled `SELECT … FOR UPDATE SKIP LOCKED` | — | A `due_at` column polled by a worker. Durable by construction; downtime just means late delivery. All semantics (retry, backoff, idempotency keys, dedupe) are yours to write and test. This is what River, Procrastinate and PgQueuer implement. |

**[R] Overall design.** Keep obligations and follow-up policies as **domain rows** (`next_due_at`, policy, status) and let a small, idempotent "tick" compute what is due. Use the queue library only for delivery jobs with retries. This makes misfire handling a domain decision ("after downtime send one consolidated nudge, not seven") instead of depending on a library's periodic-job semantics, which are the weakest area in every candidate. Temporal is disproportionate for one user on a home server.

### 3.2 Recurrence rules (RFC 5545 RRULE)

| Library | Latest / licence | Notes |
|---|---|---|
| [python-dateutil](https://github.com/dateutil/dateutil) `rrule` | 4.0.0, 2026-11-01; BSD-3-Clause (PyPI) | Reference Python implementation; `rrulestr`, `rruleset` with EXDATE/RDATE [K]. Time-zone-aware when DTSTART is aware. |
| [teambition/rrule-go](https://github.com/teambition/rrule-go) | v1.8.2, **2023-01-13**; MIT; 388 stars; last push 2024-08-15 | Go port of dateutil's rrule. Works, but effectively in maintenance-only state. |
| recurring-ical-events | 3.10.3, 2026-12-09; LGPL-3.0-or-later | Only needed for full iCalendar import. |

**[R]** Store the RRULE string plus an IANA time zone and DTSTART; expand in local time and persist `next_due_at` in UTC. "Every day until paid" is not a pure RRULE: model it as recurrence + a domain stop condition.

### 3.3 Money in PostgreSQL

- **ISO 4217:** PEN (sol) has 2 minor-unit digits; USD 2; JPY 0; some currencies 3 [K, ISO 4217 table].
- **Two sound encodings:** `BIGINT` minor units + `CHAR(3)` currency (exact, fast, awkward for mixed exponents), or `NUMERIC(19,4)` + currency (exact, readable in SQL, tolerates 3-decimal currencies and FX). Never `float`/`double precision`, and avoid PostgreSQL's `money` type (locale-dependent, no currency) [K, PostgreSQL docs](https://www.postgresql.org/docs/current/datatype-money.html).
- Libraries: Go [shopspring/decimal](https://github.com/shopspring/decimal) v1.6.0 (2026-10-18), [Rhymond/go-money](https://github.com/Rhymond/go-money) v1.0.15 (2025-04-30); Python stdlib `decimal`.
- **[R]** `NUMERIC(19,4)` amount + ISO currency code on every monetary row, with a check constraint; never sum across currencies; derive balances from an append-only entries table.

### 3.4 Ledger references and reusable models

| Project | Latest / licence | What it offers | Fit for a single-user home server |
|---|---|---|---|
| [Firefly III](https://github.com/firefly-iii/firefly-iii) | v6.7.23; AGPL-3.0; 25547 stars | Double-entry personal finance (PHP/Laravel). Liabilities are accounts of type loan, debt or mortgage — "money you owe or money that is owed to you"; fields are informational, interest is not calculated automatically; credit cards are not liabilities — [docs](https://docs.firefly-iii.org/how-to/firefly-iii/finances/liabilities/) [S] | Good **model reference** and a possible sidecar via its REST API. No follow-up or reminder policy. AGPL. |
| [hledger](https://github.com/simonmichael/hledger) / [beancount](https://github.com/beancount/beancount) / [ledger](https://github.com/ledger/ledger) | beancount 3.2.3 (2026-05-05), GPL-2.0-only; ledger v3.4.1 | Plain-text accounting: postings sum to zero, `Assets:Receivable:<person>` and `Liabilities:Payable:<person>` express who owes whom [K] | Concepts and account naming to copy; file-based tools are not a backend. |
| [Spliit](https://github.com/spliit-app/spliit) | 1.30.0; MIT; 3152 stars | Group expense splitting (Next.js + Postgres) | Shared-expense model only; no lending lifecycle. |
| [I Hate Money](https://github.com/spiral-project/ihatemoney) | 7.2.1; licence NOASSERTION | Shared budget with settle-up (Flask) | Same limitation. |
| [Formance Ledger](https://github.com/formancehq/ledger) | v2.4.19; MIT; 1525 stars | Programmable ledger service on Postgres with its own DSL | A separate service for fintech volumes; too much machinery. |
| [pgledger](https://github.com/pgr0ss/pgledger) | v0.10.0; MIT; 518 stars | Double-entry ledger as **one SQL file** of tables, functions and views; single-currency accounts, transfers, entries with running balances, optional non-negative constraint, idempotency keys [V] | Closest fit: can be vendored into the same database, or copied as a pattern. Young (v0.x). |
| [TigerBeetle](https://github.com/tigerbeetle/tigerbeetle) | Apache-2.0; 17648 stars (latest tag not retrieved) | Dedicated financial transactions database | Separate datastore designed for very high throughput; not sensible here. |

**[R]** Build a small ledger inside the main PostgreSQL database: `obligation` (principal, currency, counterparty, direction, due date, status) plus append-only `obligation_entry` rows (disbursement, repayment, adjustment, write-off); remaining balance is a sum, never a stored mutable field. Borrow pgledger's entry/idempotency pattern and plain-text accounting's receivable/payable naming. Do not adopt Firefly III, Formance or TigerBeetle as the source of truth.

### 3.5 Search: PostgreSQL full-text + pgvector

- **Full-text search** is built in: `tsvector`/`tsquery`, GIN indexes, `websearch_to_tsquery`, language configurations including `spanish` and `english`, plus `unaccent` and `pg_trgm` extensions for accents and typos — [PostgreSQL docs](https://www.postgresql.org/docs/current/textsearch.html) [K].
- **[pgvector](https://github.com/pgvector/pgvector)**: latest tag v1.0.0 (previous v0.8.7); 24087 stars; licence reported NOASSERTION by GitHub (PostgreSQL-style licence [K]). HNSW and IVFFlat indexes [K]. Clients: Python `pgvector` 0.5.1 (2026-10-09), Go `pgvector-go` v0.4.1 (2026-07-30) [V].
- **[R]** One database: FTS + trigram for exact recall (names, amounts, dates), pgvector for semantic recall, merged with reciprocal rank fusion in SQL. Embeddings must be optional so the system works with no AI provider. No separate vector store is justified at personal scale.

### 3.6 Natural-language dates without an LLM

| Library | Latest / licence | Spanish | Notes |
|---|---|---|---|
| [dateparser](https://github.com/scrapinghub/dateparser) (Python) | 1.5.1, 2026-11-17; BSD-3-Clause | **Yes** — README examples "Martes 21 de Octubre de 2014", "Hace una semana" [V] | "more than 200 language locales"; `PREFER_DATES_FROM='future'`, `TIMEZONE`, `RETURN_AS_TIMEZONE_AWARE`; `search_dates` extracts dates from longer text but is described as limited [V] |
| [Duckling](https://github.com/facebook/duckling) (Haskell; page shows `meta/duckling`) | no releases; BSD; 763 commits | Has an ES rule set [K]; README says most languages do not cover all dimensions [V] | Runs as an HTTP server (`POST /parse`), Dockerfile included [V]. Returns grain and intervals. Extra container and a Haskell build. Not archived per page; activity not verified. |
| [olebedev/when](https://github.com/olebedev/when) (Go) | v1.1.0, 2024-11-03; Apache-2.0 | **No** — rule sets are EN, RU, BR, ZH, NL [V] | Spanish would need custom rules. |

**[R]** Python backend: dateparser with `PREFER_DATES_FROM='future'` and the user's zone, plus a small hand-written layer for obligation phrases ("fin de mes", "cada día hasta que…"), with an optional LLM as the fallback parser. Go backend: there is no ready Spanish parser — either write rules for `when`, run Duckling as a sidecar, or keep parsing in a Python service. This is a real point in favour of Python for the capture path.

### 3.7 MCP server SDKs

| SDK | Latest / licence | Status |
|---|---|---|
| [modelcontextprotocol/python-sdk](https://github.com/modelcontextprotocol/python-sdk) (`mcp` on PyPI) | 2.4.0, 2026-12-18; MIT; Python ≥3.11; 25216 stars | "The official Python SDK". v2 line supports protocol version 2026-07-28; high-level `MCPServer` with decorator-defined tools/resources; transports stdio, Streamable HTTP, SSE [V] |
| [modelcontextprotocol/go-sdk](https://github.com/modelcontextprotocol/go-sdk) | v1.9.1, 2026-12-07; "Apache 2.0 for new contributions, with existing code under MIT" (GitHub: NOASSERTION); 5494 stars | "The official Go SDK… Maintained in collaboration with Google." 1.x line; supports spec versions 2024-11-05 through 2026-07-28 [V] |
| [mark3labs/mcp-go](https://github.com/mark3labs/mcp-go) | v1.10.0, 2026-12-15; MIT; 9295 stars | Community Go SDK, older and more widely starred than the official one |
| [fastmcp](https://pypi.org/project/fastmcp/) | 4.2.11, 2026-12-22; Apache-2.0 | Independent Python framework built on the official SDK |

**[R]** Expose the domain through REST first and add a thin MCP server over the same service layer using the official SDK for the chosen language. Both official SDKs are released and current, so MCP does not constrain the Python-vs-Go choice.

---

## Open questions carried forward

1. Re-read Meta's pricing, messaging-limits, policy and get-started pages directly once `developers.facebook.com` and `business.whatsapp.com` are reachable; confirm the Peru rate card and the October 2026 service-message change.
2. Is a private individual eligible to run a Cloud API number for personal use, and does a personal assistant fall under the general-purpose AI prohibition?
3. Confirm River's periodic-job behaviour after downtime and its cron time-zone handling against riverqueue.com docs; confirm Procrastinate's cron time zone.
4. Temporal's real memory footprint on a home server — measure, no official minimum found.
5. Contributor counts for all 20 repos (API endpoint blocked).
6. Explain monica's commit-history discontinuity and letta's empty tracker.
7. Is OpenUltron derived from OpenJarvis?
