# AI OTA Payout Reconciler — live tests

Workflow `OtaPayoutRec14`, active, 16 nodes (incl. sticky + Groq model),
Weekly Schedule (Mon 09:00) + webhook POST `/payout-check` (tested on
localhost `http://localhost:5678/webhook/payout-check`; public tunnel
`https://chuck-jumbo-compress.ngrok-free.dev/` GET HTTP 200 at build
time, but a public POST from the build session was blocked by that
session's egress policy — HTTP 403 `read_only_preparation`, not a
workflow fault. The 21:00 PST publish run must re-verify one public
webhook call before posting).
Built early 2026-12-14 morning per standing order; NOT published to
LinkedIn/GitHub — tonight's 21:00 PST run does that.
DB backup before import: `~/workspace/n8n-stack/database.sqlite.bak-2026-12-14-payout`.
Stack was down at start (tunnel 404, local 000); repair + watchdog
restored local + tunnel HTTP 200 by ~08:00 PST.

## Status: 5/5 PASS live (incl. AI dispute notes), screenshot PENDING

Screenshot not taken in this session (no live-browser access in the
build subagent) — tonight's run must take the single wide white/light
editor shot, tight-cropped 2922x1080, saved as
`~/workspace/linkedin/staged/2026-12-14-ota-payout-reconciler/payout-wide-1080.jpg`,
and eye-check it before publishing. Do not publish without it.
Editor: open the workflow on the tunnel URL, zoom-to-fit, browser
screenshot (PDF page-save crops — avoid).

## Results (2026-12-14, PST)

| Test | Time | HTTP | Result |
|---|---|---|---|
| T2 all match (run first, no AI) | 08:00:04, 1s | 200 | PASS: B1 $1,000 @18% expected $820 received $820 MATCH; B6 room $500 + tax $50 @10% expected $500 received $500 MATCH. Counts match 2, owed $0, clawback $0. No AI branch. |
| T1 full batch | 08:00:08, 10s | 200 | PASS exact vs preview: B1 MATCH $820/$820; B2 $640 @15% expected $544 received $510 UNDERPAID $34; B3 $480 @20% expected $384 received $0 MISSING $384; B4 cancelled expected $0 received $240 CLAWBACK_RISK $240 (separate); B5 room $900 + tax $90 @18% expected $828.00 received $811.80 UNDERPAID $16.20. Counts 1/2/1/1/0/0. **Total owed $434.20, clawback risk $240.** Ranking B3>B4>B2>B5>B1. AI dispute notes for B2/B3/B4/B5, numbers correct. |
| T3 tax trap isolated | 08:01:34, 2s | 200 | PASS: B5 expected $828.00 received $811.80 UNDERPAID $16.20 (commission wrongly on tax); B1 MATCH. Owed $16.20. AI note correct. |
| T4 cancelled + missing data | 08:02:53, 1s | 200 | PASS: B4 cancelled paid $240 CLAWBACK_RISK; B7 cancelled paid $0 MATCH; B8 payout_received null → UNKNOWN, unranked, excluded from totals. Owed $0, clawback $240. AI hold note correct. |
| T5 overpaid + missing | 08:04:12, 2s | 200 | PASS: B9 $400 @25% expected $300 received $320 OVERPAID (not owed, no AI note); B3 MISSING $384. Owed $384. AI note correct. |

Groq calls spaced 75s+ between tests. Expected values recomputed in
Python and offline Node validation of all Code nodes + the Agent
prompt expression passed before import; all matched live.
Rules: expected = room − commission (commission on ROOM only) + tax
pass-through; cancelled = $0 expected; received $0 with expected > 0 =
MISSING; cancelled but paid = CLAWBACK_RISK kept out of the owed
total; missing data = UNKNOWN excluded.

Post text: `post-text-payout.txt` in the staged folder and here
(hook "The OTA paid $811.80. It owed $828.", CTA DM "PAYOUT";
Cloudbeds 15%–30%+ average commission framing only).
