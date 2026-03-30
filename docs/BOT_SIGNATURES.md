# Bot Signatures -- Adding and Managing Bot Signatures

> **This document is automatically updated. Last updated: 2026-03-29.**

---

## Table of Contents

1. [Overview](#overview)
2. [Signature Files](#signature-files)
3. [YAML Format Reference](#yaml-format-reference)
4. [Hot-Reloading](#hot-reloading)
5. [Adding a New Bot -- Step by Step](#adding-a-new-bot----step-by-step)
6. [Example: Adding a New AI Crawler](#example-adding-a-new-ai-crawler)
7. [Classification Cascade](#classification-cascade)
8. [Testing Signatures](#testing-signatures)
9. [Guidelines](#guidelines)

---

## Overview

The bot signature registry is the source of truth for identifying known bots. It is config-driven, not code-driven. Adding a new bot signature is a YAML file edit -- it never requires a code change or redeployment.

The registry lives in `core/classification/signatures/` and is loaded at startup. Changes to signature files are detected and reloaded automatically via a 60-second polling interval.

---

## Signature Files

Signatures are organized by bot category into separate YAML files:

| File | Category | Examples |
|------|----------|----------|
| `core/classification/signatures/ai_crawlers.yaml` | AI crawlers | GPTBot, ClaudeBot, PerplexityBot, Google-Extended, Bytespider |
| `core/classification/signatures/search_crawlers.yaml` | Search engine crawlers | Googlebot, Bingbot, YandexBot, Baiduspider |
| `core/classification/signatures/social_crawlers.yaml` | Social media crawlers | facebookexternalhit, Twitterbot, LinkedInBot, Slackbot |
| `core/classification/signatures/known_bots.yaml` | SEO tools, monitors, other bots | AhrefsBot, SEMrushBot, MJ12bot, UptimeRobot |

Choose the file that matches the bot's primary function.

---

## YAML Format Reference

Each signature file contains a top-level `bots` array. Each entry in the array defines one bot:

```yaml
bots:
  - id: "<unique_identifier>"
    name: "<human-readable name>"
    visitor_type: "<visitor_type_enum_value>"
    ai_platform: "<platform_name>"         # Only for AI crawlers; omit for others
    bot_category: "<category>"
    ua_patterns:
      - "<regex_pattern_1>"
      - "<regex_pattern_2>"
    rdns_suffixes:
      - "<expected_rdns_hostname_suffix_1>"
      - "<expected_rdns_hostname_suffix_2>"
    ip_ranges:
      - "<CIDR_range_1>"
      - "<CIDR_range_2>"
    notes: "<optional notes about this bot>"
```

### Field Definitions

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `id` | `string` | Yes | Unique bot identifier. Lowercase, no spaces. Used as `bot_identifier` in the unified schema. Example: `gptbot`, `claudebot`, `perplexitybot`. |
| `name` | `string` | Yes | Human-readable display name. Example: `GPTBot`, `ClaudeBot`, `PerplexityBot`. |
| `visitor_type` | `string` | Yes | The visitor type to assign. Must be a valid enum value: `ai_crawler_unverified`, `search_crawler`, `social_crawler`, `seo_tool`, `monitor`, `other_bot`. AI crawlers always start as `ai_crawler_unverified`; the slow path may upgrade to `ai_crawler_verified`. |
| `ai_platform` | `string` | Conditional | AI platform name. Required when `visitor_type` is `ai_crawler_unverified`. Set to the platform identifier: `openai`, `anthropic`, `perplexity`, `google`, `meta`, `bytedance`, etc. Omit for non-AI bots. |
| `bot_category` | `string` | Yes | Category for grouping: `ai_crawler`, `search_crawler`, `social_crawler`, `seo_tool`, `monitor`, `other_bot`. |
| `ua_patterns` | `list[string]` | Yes | List of regex patterns to match against the User-Agent header. Patterns are case-insensitive. At least one pattern is required. Patterns are pre-compiled at load time for performance. |
| `rdns_suffixes` | `list[string]` | No | Expected reverse DNS hostname suffixes for identity verification (slow path). Example: `.openai.com`, `.anthropic.com`. Used by the rDNS verifier. |
| `ip_ranges` | `list[string]` | No | Known IP CIDR ranges. Example: `20.15.240.0/24`. Used by the IP range verifier as a secondary check. |
| `notes` | `string` | No | Optional notes about the bot (discovery date, behavior patterns, documentation links). |

---

## Hot-Reloading

The signature registry polls for file changes every **60 seconds**. When a change is detected:

1. The modified YAML file(s) are re-parsed and validated.
2. Regex patterns are re-compiled.
3. The in-memory registry is atomically swapped with the new version.
4. A structured log entry is emitted confirming the reload and listing added/removed/modified entries.

If a YAML file has a parse error, the reload is rejected and the previous version remains active. An error is logged with the file path and parse error details.

### What This Means in Practice

- Edit a YAML file, save it, and the new signature is active within 60 seconds.
- No code change. No redeployment. No service restart.
- If you make a mistake in the YAML, the service continues with the previous valid version.

---

## Adding a New Bot -- Step by Step

1. **Identify the bot.** Gather its User-Agent string(s), the organization behind it, and whether it is an AI crawler, search crawler, social crawler, or other bot.

2. **Choose the correct signature file.** See [Signature Files](#signature-files) above.

3. **Write the YAML entry.** Follow the [YAML Format Reference](#yaml-format-reference). Ensure `id` is unique across all signature files.

4. **Add UA patterns.** Write regex patterns that match the bot's User-Agent string. Be specific enough to avoid false positives but general enough to match version variations.

5. **Add rDNS suffixes (if known).** These are used by the slow path to verify the bot's identity via forward-confirmed reverse DNS.

6. **Add IP ranges (if published).** Some bot operators publish their IP ranges. Include them for additional verification.

7. **Save the file.** The registry reloader picks it up within 60 seconds.

8. **Verify.** Check structured logs for a reload confirmation. Send a test request with the bot's User-Agent to confirm classification.

---

## Example: Adding a New AI Crawler

Suppose a new AI company "AcmeAI" launches a crawler called "AcmeBot" with the following characteristics:

- User-Agent: `AcmeBot/1.0 (+https://acme.ai/bot)`
- Organization: Acme AI
- rDNS: `*.crawl.acme.ai`
- Published IP range: `198.51.100.0/24`

### Step 1: Edit `core/classification/signatures/ai_crawlers.yaml`

Add the following entry to the `bots` array:

```yaml
  - id: "acmebot"
    name: "AcmeBot"
    visitor_type: "ai_crawler_unverified"
    ai_platform: "acmeai"
    bot_category: "ai_crawler"
    ua_patterns:
      - "AcmeBot"
      - "acmebot"
    rdns_suffixes:
      - ".crawl.acme.ai"
    ip_ranges:
      - "198.51.100.0/24"
    notes: "AcmeAI's web crawler. Launched 2026-03. Docs: https://acme.ai/bot"
```

### Step 2: Save the File

No other action needed. The registry reloader detects the change within 60 seconds.

### Step 3: Verify

Check the service logs for a message like:

```
event="signature_registry_reloaded" file="ai_crawlers.yaml" added=["acmebot"] removed=[] modified=[]
```

### What Happens at Runtime

1. A request arrives with `User-Agent: AcmeBot/1.0 (+https://acme.ai/bot)`.
2. The fast path classifier matches `AcmeBot` against the pre-compiled regex patterns.
3. The record is classified as:
   - `visitor_type`: `ai_crawler_unverified`
   - `ai_platform`: `acmeai`
   - `bot_identifier`: `acmebot`
   - `bot_category`: `ai_crawler`
4. The record is written to storage with `ip_verified = null`.
5. The slow path picks up the record, performs rDNS lookup, checks against `.crawl.acme.ai` suffix and `198.51.100.0/24` range.
6. If verification succeeds, `ip_verified` is set to `true` and `visitor_type` is updated to `ai_crawler_verified`.

---

## Classification Cascade

The classifier runs in the fast path and uses the signature registry as its primary data source. The cascade order determines priority:

### Fast Path (synchronous, in-memory)

1. **Known Bot UA Match** -- The User-Agent is checked against all pre-compiled regex patterns in the signature registry. First match wins. This catches all bots with known, distinctive User-Agent strings.

2. **Header Heuristics for Agentic Bots** -- If the UA looks like a normal browser but Sec-Fetch-* headers are missing and the source IP belongs to a known AI provider ASN, the request is classified as `agentic_browser`. This catches AI platforms that use headless browsers to render pages.

3. **CDN Bot Score (supplementary)** -- If Cloudflare provides a bot score, it is used as a supplementary signal. A very low score (high bot confidence) on an otherwise-unclassified request may trigger additional scrutiny. This is not a primary classifier.

4. **Human Classification (default)** -- If no bot indicators are found, the visitor is classified as `human`.

### Slow Path (asynchronous, post-storage)

5. **Identity Verification** -- For records classified as `ai_crawler_unverified`, the slow path performs rDNS lookup and IP range check. Updates `ip_verified` and may upgrade `visitor_type` to `ai_crawler_verified` or `ai_crawler_suspicious`.

---

## Testing Signatures

When adding or modifying signatures, verify correctness:

### Unit Tests

Each bot signature should have corresponding test cases in `tests/core/classification/`. Test with:

- The exact User-Agent string from the bot's documentation
- Variations (different versions, with/without URL suffix)
- Partial matches that should NOT match (avoid false positives)
- Case sensitivity variations

### Manual Verification

Send a test request to the ingestion endpoint with the bot's User-Agent:

```bash
curl -X POST http://localhost:8001/v1/logs/cloudflare_worker \
  -H "Content-Type: application/json" \
  -H "X-API-Key: <test-key>" \
  -d '[{
    "timestamp": "2026-03-29T12:00:00Z",
    "client_ip": "198.51.100.1",
    "method": "GET",
    "host": "example.com",
    "path": "/test",
    "status_code": 200,
    "user_agent": "AcmeBot/1.0 (+https://acme.ai/bot)",
    "cache_status": "HIT"
  }]'
```

Then query the stored record to confirm classification fields are set correctly.

---

## Guidelines

1. **`id` must be unique** across all signature files. Use lowercase, no spaces, no special characters beyond underscores.

2. **UA patterns should be specific.** Avoid overly broad patterns like `bot` or `crawler` that match unrelated User-Agent strings. Target the distinctive substring (e.g., `GPTBot`, `ClaudeBot`).

3. **Include version-agnostic patterns.** Bots update their UA strings. `GPTBot` matches both `GPTBot/1.0` and `GPTBot/2.0`.

4. **Always set `visitor_type` for AI crawlers to `ai_crawler_unverified`.** The slow path handles verification. Never set `ai_crawler_verified` directly in the signature file.

5. **rDNS suffixes start with a dot.** Example: `.openai.com`, not `openai.com`. The dot prevents matching unrelated domains like `fakesite-openai.com`.

6. **IP ranges use CIDR notation.** Example: `20.15.240.0/24`, not `20.15.240.1-20.15.240.254`.

7. **Keep notes current.** Include discovery date, documentation links, and any behavioral notes (e.g., "respects robots.txt", "ignores crawl-delay").

8. **Do not duplicate entries.** If a bot is already in one file, do not add it to another. Search existing files before adding.

9. **Test before deploying to production.** Verify in a local or staging environment that the new signature classifies correctly and does not cause false positives.
