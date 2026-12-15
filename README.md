# AI OTA Payout Reconciler

An n8n workflow that reconciles OTA (online travel agency) payouts for a
small hotel or guesthouse, booking by booking, every week.

## The problem

OTA commission is large — Cloudbeds' OTA commission guide puts the
average at 15% to 30%+ depending on the platform, the market, and the
property's leverage. Payouts arrive as one lump sum, and almost nobody
checks them booking by booking. Shortfalls hide in plain sight:
commission charged on the tax pass-through, a payout that never arrived,
money paid on a cancelled booking that the OTA will later claw back.

## How it works

- **Triggers:** Weekly Schedule (Mon 09:00) + Webhook `POST /payout-check`
  (schedule runs use the demo batch until a real OTA ledger is connected).
- **Input:** `{week_ending, bookings: [{booking_id, ota, room_amount,
  tax_amount, commission_pct, status, payout_received}]}`.
  `payout_received: null` = not in the ledger yet; `0` = ledger shows no
  payout.
- **Deterministic Code decides every number** (never AI arithmetic):
  expected payout = room − commission + tax pass-through, where
  commission is contracted on the **room amount only**; a cancelled
  booking expects **$0**.
- **Tiers:** `MATCH`, `UNDERPAID`, `MISSING` (expected > 0, received $0),
  `CLAWBACK_RISK` (cancelled but paid — kept **out** of the money-owed
  total), `OVERPAID`, and `UNKNOWN` when data is missing — never
  guessed, excluded from totals.
- **AI (Groq) only drafts the dispute note** for UNDERPAID / MISSING /
  CLAWBACK_RISK bookings, using the exact computed numbers. It never
  changes a figure.
- **Output:** ranked HTML reconciliation report + JSON with total money
  owed and clawback risk held separately. No dispute is sent and no
  money moves automatically — staff review and send.

## Live tests — 5/5 PASS

Tested live on the production webhook 2026-12-14 (see
`payout-TESTS.md` and `tests/`):

- Full batch: B1 MATCH $820/$820; B2 UNDERPAID $34 ($544 expected, $510
  received); B3 MISSING $384 ($384 expected, $0 received); B4 cancelled
  but paid $240 = CLAWBACK_RISK (separate); B5 room $900 + tax $90 @18%
  expected $828.00, received $811.80 = UNDERPAID $16.20 (commission
  wrongly charged on tax). **Total owed $434.20, clawback risk $240.**
- All-match batch, isolated tax trap, cancelled + missing-data
  (UNKNOWN refused), and overpaid + missing cases all exact.

## Files

- `payout.json` — importable n8n workflow (16 nodes incl. sticky note
  and Groq model)
- `build-payout.py` — regenerates `payout.json`
- `run-payout-tests.sh` — re-runs the 5 live tests (75s spacing for the
  Groq free tier)
- `tests/` — 5 payloads + 5 live responses
- `post-text-payout.txt` — the LinkedIn post for this build
- `payout-wide-1080.jpg` — single wide editor screenshot (added at
  publish time)
