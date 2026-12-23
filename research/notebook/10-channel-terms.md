# Notebook 10: WhatsApp and Telegram terms

All pages accessed 2026-12-22. "No date" means the page shows none. Lines marked **Inference** are our reading, not the
platform's wording. † marks a quote taken by the research pass and not re-checked before writing; unmarked quotes were
fetched a second time and matched. This is not legal advice.

## Flag for the owner

**The planned "remind my contacts about money they owe" feature is not allowed as designed, on either platform.**

- **Telegram:** a bot cannot message a contact who never started it.
- **WhatsApp:** a business may only contact people who gave it their number and opted in, and **debt collection** and
  **peer-to-peer lending** are prohibited categories.
- We found no exception for personal debts between friends and no definition of "debt collection". **Inference:** a
  reminder that asks a contact to repay is at high risk even after opt-in. A loan tracker that only reminds its own user
  may also be read as facilitating peer-to-peer lending; this is unconfirmed and worth asking Meta before building on
  WhatsApp.

## WhatsApp: reminders to third parties

| Claim | Quote | Source |
|---|---|---|
| Debt collection and P2P lending are prohibited | "Payday loans, paycheck advances, peer-to-peer lending, debt collection, and bail bonds These prohibitions apply irrespective of the global or local licenses, registrations, or other approvals your business may hold." | [Business Messaging Policy](https://whatsappbusiness.com/policy/?lang=en), updated 2026-09-23 |
| Opt-in is required, from the recipient | "You may only contact people on WhatsApp if: (a) they have given you their mobile phone number or username; and (b) you have received opt-in permission from the recipient" | same |
| No surprise messages | "Do not confuse, deceive, defraud, mislead, spam, or surprise people with your communications." | same |
| Business use only | "you will use our Platform Services solely for business, commercial, and authorized purposes, and not for personal use"† | [Business Platform terms](https://www.whatsapp.com/legal/WhatsApp-Terms-for-WhatsApp-Business-Platform?lang=en), effective 2026-09-23 |
| Opt-in names the business | "Businesses must clearly state the business's name that a person is opting in to receive messages from."† | [Getting opt-in](https://developers.facebook.com/documentation/business-messaging/whatsapp/getting-opt-in.md), no date |

**Inference:** a number typed in by our user satisfies neither (a) nor (b). **Unconfirmed:** any clause that names one
user's reminder to a third party.

## WhatsApp: templates, window, pricing

- Outside a conversation the contact started: "You may only initiate conversations using an approved Message Template"
  ([Policy](https://whatsappbusiness.com/policy/?lang=en), 2026-09-23).
- "You may reply to a user message without use of a Message Template as long as it's within the 24-hour customer service
  window, which opens and resets with each user message."† (same)
- Charged per delivered message, by category and market, since 2025-07-01; since 2026-10-01 service messages beyond
  1,000 free per number per month are charged.†
  ([Pricing](https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing.md), updated 2026-12-15)
- Peru: utility and authentication rates increased on 2026-10-01.† (same) **Unconfirmed:** the amounts; rate cards were
  not downloaded.

## WhatsApp: verification, limits, one number for many users

- "Newly created business portfolios have a messaging limit of 250"; business verification is one way to reach 2,000.†
  ([Messaging limits](https://developers.facebook.com/documentation/business-messaging/whatsapp/messaging-limits.md),
  updated 2026-12-17)
- The platform may not be resold or rented to third parties, and no one may register on behalf of another person.†
  ([Meta Terms for WhatsApp Business Platform](https://www.facebook.com/legal/Meta-Terms-for-WhatsApp-Business-Platform),
  modified 2026-09-23, section 4.1)
- **Unconfirmed:** an explicit rule on one platform-owned number sending for many individual users. None found.
- App Review: "If you are building an app that other businesses will be using, you must request Advanced access"; a
  Direct Developer using the API for itself needs none.†
  ([App Review](https://developers.facebook.com/documentation/business-messaging/whatsapp/solution-providers/app-review.md),
  no date) **Inference:** one platform-owned number makes us a Direct Developer.

## WhatsApp: the AI assistant ban (ADR-11)

Confirmed. Meta's page says "AI Providers" may offer general-purpose AI assistants on the Business Platform only "where
Meta is legally required to permit this use case", effective 2026-01-15
([AI providers](https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing/ai-providers.md), no
date). The terms add that the ban applies when AI is "the primary (rather than incidental or ancillary) functionality
being made available for use, as determined by Meta in its sole discretion"†
([Meta Terms](https://www.facebook.com/legal/Meta-Terms-for-WhatsApp-Business-Platform), 2026-09-23, section 4.7). The
exceptions listed are the UK, Türkiye, Brazil, Italy and EEA countries†; Peru is not among them.

**Inference:** a debt and reminder app where AI is optional and incidental is outside the ban; a general assistant is
inside it. Meta decides which. This supports ADR-03 (AI optional).

## WhatsApp: category of a debt reminder, end of marketing

- Utility templates "_Must_ be **non-promotional**, not containing any promotional or persuasive intent" and be specific
  to or requested by the user, or essential to them
  ([Template categorisation](https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/template-categorization.md),
  no date). **Inference:** a factual payment reminder can be utility; the category does not lift the debt-collection ban.
- "Cloud API will stop supporting marketing messages on **October 13, 2027**"; delivery moves to the Marketing Messages
  API, and utility messages stay on Cloud API
  ([Marketing messages](https://developers.facebook.com/documentation/business-messaging/whatsapp/marketing-messages/overview.md),
  no page date).

## Telegram

| Claim | Quote | Source (no date) |
|---|---|---|
| No first contact | "Bots can't start conversations with users. A user must either add them to a group or send them a message first." | [Bots](https://core.telegram.org/bots) |
| No unsolicited messages | "Your TPA must not harass or spam users with unsolicited messages" | [Bot Developer terms](https://telegram.org/tos/bot-developers) |
| Third parties' data | "must not upload, promote or facilitate the spread of ... harassment, ... personal information or media belonging to unconsenting third parties" | same |
| Connected (Secretary Mode) bots cannot cold-message | `can_reply`: "True, if the bot can send and edit messages in the private chats that had incoming messages in the last 24 hours"† | [Bot API](https://core.telegram.org/bots/api) |
| Connecting one needs no Premium | "Connecting a business bot does not require Telegram Premium"† | [Connected bots](https://core.telegram.org/api/bots/connected-business-bots) |
| Data from connected chats | not to be disclosed to third parties, "including third-party APIs", without the user's authorization† | [Bot Developer terms](https://telegram.org/tos/bot-developers), §5.4 |
| Rate limits | about one message per second per chat and 30 per second in bulk; more costs Stars and needs 100,000 monthly users† | [Bot FAQ](https://core.telegram.org/bots/faq) |

No pre-launch app review was found on these pages; verification exists for organisations that apply†
([Verify](https://telegram.org/verify)). The word "debt" does not appear in the bot terms, which is not permission†.

## Option, not a decision: the user sends it

The app writes the reminder; the user taps a link and presses send from their own account.

| Link | What the docs say | Source |
|---|---|---|
| `https://wa.me/<number>?text=<encoded>` | the text "will automatically appear in the text field of a chat"† | [Click to chat](https://faq.whatsapp.com/5913398998672934/?locale=en_US), no date |
| `https://wa.me/?text=<encoded>` | the user is "shown a list of contacts you can send your message to"† | same |
| `https://t.me/share/url?url={url}&text={text}` | the user chooses the chat; `url` is required | [Share widget](https://core.telegram.org/widgets/share), no date |
| `t.me/<username>?text=…` or `t.me/+<phone>?text=…` | pre-fills the input of that chat† | [Links](https://core.telegram.org/api/links), no date |
| `t.me/<bot>?start=<param>` | invites the contact to the bot; they must press Start† | [Bot features](https://core.telegram.org/bots/features), no date |

**Inference:** this avoids bot and business-number contact rules, because a person sends a personal message. No page
read states that the user must press send; that follows from the text only being pre-filled. The app cannot know whether
it was sent. If the contact does start the bot, the unsolicited-message and third-party-data rules still apply.
