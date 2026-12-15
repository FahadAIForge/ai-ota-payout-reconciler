#!/usr/bin/env python3
"""Build the AI OTA Payout Reconciler n8n workflow JSON.

A small hotel/guesthouse sells rooms through OTAs (Booking.com, Expedia
style platforms). Every week the OTA sends a payout; nobody checks it
booking by booking. Schedule Trigger (weekly, Mon 09:00) + Webhook
POST /payout-check. Input: bookings (room amount, tax pass-through,
contracted commission %, status) + the payout actually received per
booking. Deterministic Code computes the expected payout: commission on
the ROOM amount ONLY, tax passes through in full, cancelled = $0
expected. Tiers: MATCH, UNDERPAID, MISSING (expected > 0, received $0),
CLAWBACK_RISK (cancelled but money received - the OTA will take it
back, kept SEPARATE from money owed), OVERPAID, UNKNOWN (missing data,
never guessed, excluded from totals). AI Agent + Groq drafts the
dispute note ONLY for UNDERPAID / MISSING / CLAWBACK_RISK and never
changes a number. No Gmail/Sheets nodes. Demo fixtures verified
2026-12-13: owed total $434.20, clawback risk $240 separate.
"""
import json
import uuid

WORKFLOW_ID = "OtaPayoutRec14"
WORKFLOW_NAME = "AI OTA Payout Reconciler"
WEBHOOK_PATH = "payout-check"
GROQ_CREDENTIAL_ID = "7JX1ltl0qs1xrSEY"
WEBHOOK_ID = "d4e8b2c1-9f5a-4a7b-8c3d-6f9a8b7c5d42"


def nid():
    return str(uuid.uuid4())


VALIDATE_JS = """const body = $json.body || $json;
// Schedule Trigger runs carry no batch: fall back to the demo batch so the
// weekly run is runnable as-is. In live use this is where the real OTA
// bookings + payout ledger would be loaded instead.
const DEMO_BOOKINGS = [
  {booking_id: 'B1', ota: 'OTA-A', room_amount: 1000, tax_amount: 0, commission_pct: 18, status: 'confirmed', payout_received: 820},
  {booking_id: 'B2', ota: 'OTA-A', room_amount: 640, tax_amount: 0, commission_pct: 15, status: 'confirmed', payout_received: 510},
  {booking_id: 'B3', ota: 'OTA-B', room_amount: 480, tax_amount: 0, commission_pct: 20, status: 'confirmed', payout_received: 0},
  {booking_id: 'B4', ota: 'OTA-B', room_amount: 300, tax_amount: 0, commission_pct: 20, status: 'cancelled', payout_received: 240},
  {booking_id: 'B5', ota: 'OTA-A', room_amount: 900, tax_amount: 90, commission_pct: 18, status: 'confirmed', payout_received: 811.80}
];
const week_ending = (body.week_ending || '2026-12-14').toString().trim();
const source = Array.isArray(body.bookings) ? 'webhook' : 'schedule-demo';
const bookings = Array.isArray(body.bookings) ? body.bookings : DEMO_BOOKINGS;
if (!bookings.length) throw new Error('Invalid batch: bookings must be a non-empty array');
bookings.forEach(function(b, i) {
  if (!b || !b.booking_id) throw new Error('Invalid batch: booking #' + (i + 1) + ' needs a booking_id');
});
return [{json: {week_ending, source, bookings}}];
"""

NORMALISE_JS = """const d = $json;
function num(v) { return (typeof v === 'number' && isFinite(v)) ? v : null; }
const bookings = d.bookings.map(function(b) {
  return {
    booking_id: b.booking_id.toString().trim(),
    ota: b.ota ? b.ota.toString().trim() : 'OTA',
    room_amount: num(b.room_amount),
    tax_amount: num(b.tax_amount) === null ? 0 : num(b.tax_amount),
    commission_pct: num(b.commission_pct),
    status: b.status ? b.status.toString().trim().toLowerCase() : null,
    payout_received: num(b.payout_received)
  };
});
return [{json: Object.assign({}, d, {bookings})}];
"""

COMPUTE_JS = """const d = $json;
function r2(n) { return Math.round(n * 100) / 100; }
// Deterministic expected payout. Commission is contracted on the ROOM
// amount only; tax is a pass-through the OTA must return in full.
// Cancelled booking = $0 expected, so any money received for one is
// CLAWBACK_RISK (the OTA will reclaim it) and is NEVER counted in the
// money-owed total. Missing room/commission/status/payout data =
// UNKNOWN, never guessed, excluded from totals. One item per booking.
return d.bookings.map(function(b) {
  const missing = [];
  if (b.room_amount === null) missing.push('room_amount');
  if (b.commission_pct === null) missing.push('commission_pct');
  if (b.status !== 'confirmed' && b.status !== 'cancelled') missing.push('status');
  if (b.payout_received === null) missing.push('payout_received');
  if (missing.length) {
    return {json: Object.assign({}, b, {
      commission_amount: null, expected_payout: null, difference: null,
      amount_owed: 0, clawback_amount: 0, tier: 'UNKNOWN',
      note: 'Missing ' + missing.join(', ') + ' - refused to judge, excluded from totals. Staff check the OTA ledger.',
      dispute_note: null
    })};
  }
  if (b.status === 'cancelled') {
    const claw = r2(b.payout_received);
    return {json: Object.assign({}, b, {
      commission_amount: 0, expected_payout: 0, difference: r2(0 - b.payout_received),
      amount_owed: 0, clawback_amount: claw > 0 ? claw : 0,
      tier: claw > 0 ? 'CLAWBACK_RISK' : 'MATCH', note: null, dispute_note: null
    })};
  }
  const commission = r2(b.room_amount * b.commission_pct / 100);
  const expected = r2(b.room_amount - commission + b.tax_amount);
  const diff = r2(expected - b.payout_received);
  let tier = 'MATCH';
  if (b.payout_received === 0 && expected > 0) tier = 'MISSING';
  else if (diff > 0.005) tier = 'UNDERPAID';
  else if (diff < -0.005) tier = 'OVERPAID';
  return {json: Object.assign({}, b, {
    commission_amount: commission, expected_payout: expected, difference: diff,
    amount_owed: (tier === 'UNDERPAID' || tier === 'MISSING') ? diff : 0,
    clawback_amount: 0, tier: tier, note: null, dispute_note: null
  })};
});
"""

PARSE_NOTE_JS = """// AI Agent output {output: '<json>'} per flagged booking - recover the
// dispute note and re-attach it to the computed booking (matched by
// booking_id). Every number and the tier always come from Compute
// Expected Payout, never the AI.
const computed = $('Compute Expected Payout').all().map(function(i) { return i.json; });
function textOf(raw) {
  if (typeof raw === 'string') return raw.trim();
  if (raw && typeof raw === 'object') return (raw.output || raw.text || raw.message || '').toString().trim();
  return '';
}
let raw = textOf($json.output);
raw = raw.replace(/```json/gi, '').replace(/```/g, '').trim();
let parsed = null;
try { parsed = JSON.parse(raw); } catch (e) {
  const m = raw.match(/\\{[\\s\\S]*\\}/);
  if (m) { try { parsed = JSON.parse(m[0]); } catch (e2) { parsed = null; } }
}
const id = parsed && parsed.booking_id ? parsed.booking_id.toString().trim() : null;
const base = computed.find(function(b) { return b.booking_id === id; });
if (!base) throw new Error('Dispute note parse failed: AI output did not name a computed booking: ' + raw.slice(0, 200));
const note = parsed.dispute_note ? parsed.dispute_note.toString().trim() : '';
const fallback = base.tier === 'CLAWBACK_RISK'
  ? ('Booking ' + base.booking_id + ' was cancelled but $' + base.clawback_amount.toFixed(2) + ' was paid out. Hold this amount - the OTA is expected to reclaim it.')
  : ('Booking ' + base.booking_id + ': expected payout $' + base.expected_payout.toFixed(2) + ' (room $' + base.room_amount.toFixed(2) + ' less ' + base.commission_pct + '% commission on room only, plus tax pass-through $' + base.tax_amount.toFixed(2) + '), received $' + base.payout_received.toFixed(2) + '. Shortfall $' + base.amount_owed.toFixed(2) + ' - please review and remit.');
return {json: Object.assign({}, base, {dispute_note: note || fallback})};
"""

RANK_JS = """const meta = $('Validate Batch').first().json;
function r2(n) { return Math.round(n * 100) / 100; }
// Merge Results appends flagged (with AI dispute notes), MATCH/OVERPAID
// and UNKNOWN branches. Dedupe by booking_id, rank by money at stake
// (owed, then clawback) descending, UNKNOWN last, excluded from totals.
const seen = {};
const bookings = [];
$input.all().forEach(function(i) {
  const b = i.json;
  if (b && b.booking_id && !seen[b.booking_id]) { seen[b.booking_id] = true; bookings.push(b); }
});
if (!bookings.length) throw new Error('Rank failed: no bookings reached the report');
function stake(b) { return Math.max(b.amount_owed || 0, b.clawback_amount || 0); }
bookings.sort(function(a, b) {
  if (a.tier === 'UNKNOWN' && b.tier === 'UNKNOWN') return a.booking_id.localeCompare(b.booking_id);
  if (a.tier === 'UNKNOWN') return 1;
  if (b.tier === 'UNKNOWN') return -1;
  return stake(b) - stake(a);
});
let rank = 0;
bookings.forEach(function(b) { b.rank = b.tier === 'UNKNOWN' ? null : ++rank; });
const owed = r2(bookings.reduce(function(s, b) { return s + (b.amount_owed || 0); }, 0));
const claw = r2(bookings.reduce(function(s, b) { return s + (b.clawback_amount || 0); }, 0));
return [{json: {
  week_ending: meta.week_ending,
  source: meta.source,
  bookings: bookings,
  ranking: bookings.map(function(b) { return b.booking_id; }),
  counts: {
    match: bookings.filter(function(b) { return b.tier === 'MATCH'; }).length,
    underpaid: bookings.filter(function(b) { return b.tier === 'UNDERPAID'; }).length,
    missing: bookings.filter(function(b) { return b.tier === 'MISSING'; }).length,
    clawback_risk: bookings.filter(function(b) { return b.tier === 'CLAWBACK_RISK'; }).length,
    overpaid: bookings.filter(function(b) { return b.tier === 'OVERPAID'; }).length,
    unknown: bookings.filter(function(b) { return b.tier === 'UNKNOWN'; }).length
  },
  total_money_owed: owed,
  total_clawback_risk: claw
}}];
"""

BUILD_REPORT_JS = """const d = $json;
function money(v) { return v === null || v === undefined ? '-' : '$' + Number(v).toFixed(2); }
const rows = d.bookings.map(function(b) {
  const note = b.dispute_note ? '<br><em>' + b.dispute_note + '</em>' : (b.note ? '<br><em>' + b.note + '</em>' : '');
  return '<tr><td>' + (b.rank === null ? '-' : b.rank) + '</td><td>' + b.booking_id + ' (' + b.ota + ')</td><td>' + money(b.room_amount) + '</td><td>' + money(b.tax_amount) + '</td><td>' + (b.commission_pct === null ? '-' : b.commission_pct + '%') + '</td><td>' + money(b.expected_payout) + '</td><td>' + money(b.payout_received) + '</td><td>' + b.tier + '</td><td>' + note + '</td></tr>';
}).join('');
const html = '<!DOCTYPE html><html><head><meta charset="utf-8"><title>OTA Payout Reconciliation - week ending ' + d.week_ending + '</title></head><body>'
  + '<h1>OTA Payout Reconciliation</h1>'
  + '<p>Week ending ' + d.week_ending + ' | MATCH: ' + d.counts.match + ' | UNDERPAID: ' + d.counts.underpaid + ' | MISSING: ' + d.counts.missing + ' | CLAWBACK_RISK: ' + d.counts.clawback_risk + ' | OVERPAID: ' + d.counts.overpaid + ' | UNKNOWN: ' + d.counts.unknown + '</p>'
  + '<p><strong>Money owed to the property: $' + d.total_money_owed.toFixed(2) + '</strong> (underpaid + missing payouts). Clawback risk held separately: $' + d.total_clawback_risk.toFixed(2) + ' paid on cancelled bookings - expect the OTA to reclaim it, do not spend it.</p>'
  + '<table border="1" cellpadding="6"><tr><th>Rank</th><th>Booking</th><th>Room</th><th>Tax pass-through</th><th>Commission</th><th>Expected</th><th>Received</th><th>Tier</th><th>Dispute note</th></tr>' + rows + '</table>'
  + '<p><small>Deterministic maths decides: expected payout = room - commission (commission on the ROOM amount only, never on tax) + tax pass-through in full; cancelled = $0 expected, so money received on a cancelled booking is CLAWBACK_RISK and is kept out of the owed total; missing data = UNKNOWN, never guessed, excluded from totals. AI only drafts the dispute note for UNDERPAID / MISSING / CLAWBACK_RISK; it never changes a number. No dispute is sent and no money moves automatically - staff review and send.</small></p>'
  + '</body></html>';
return [{json: Object.assign({}, d, {report_html: html})}];
"""

LOG_JS = """const d = $json;
return [{json: {
  logged: true,
  week_ending: d.week_ending,
  source: d.source,
  counts: d.counts,
  total_money_owed: d.total_money_owed,
  total_clawback_risk: d.total_clawback_risk,
  summary: 'Payout reconciliation week ending ' + d.week_ending + ': ' + d.counts.match + ' MATCH, ' + d.counts.underpaid + ' UNDERPAID, ' + d.counts.missing + ' MISSING, ' + d.counts.clawback_risk + ' CLAWBACK_RISK, ' + d.counts.unknown + ' UNKNOWN. Owed $' + d.total_money_owed.toFixed(2) + ', clawback risk $' + d.total_clawback_risk.toFixed(2) + '.'
}}];
"""

NOTE_PROMPT = (
    "={{ '<context>You draft a short dispute note a small hotel can send its OTA (online travel agency) about one booking payout. The tier and every number were decided by deterministic code - you did NOT decide them and must never change or restate them differently.</context>'"
    " + '<task>Return ONLY one JSON object, no markdown, no fences, no commentary, with flat keys: booking_id, dispute_note.</task>'"
    " + '<input>Booking: ' + $json.booking_id + ' | OTA: ' + $json.ota + ' | Tier: ' + $json.tier + ' | Room: $' + $json.room_amount + ' | Tax pass-through: $' + $json.tax_amount + ' | Commission: ' + $json.commission_pct + '% on room only | Expected payout: $' + $json.expected_payout + ' | Received: $' + $json.payout_received + ' | Amount owed: $' + $json.amount_owed + ' | Clawback amount: $' + $json.clawback_amount + '</input>'"
    " + '<rules>booking_id must be exactly the booking id given. dispute_note: under 60 words, polite and factual. For UNDERPAID or MISSING: state expected vs received and ask the OTA to review and remit the shortfall; if tax is above zero, note commission applies to the room amount only, not the tax pass-through. For CLAWBACK_RISK: this is an internal hold note, not a dispute - the booking was cancelled but paid, so hold the amount for reclaim. Never invent a number, a date, or a contract clause. Never accuse the OTA of fraud.</rules>' }}"
)

STICKY = """## AI OTA Payout Reconciler (demo - 5 bookings)
The OTA paid $811.80. It owed $828. The $16.20 gap was commission charged on tax. Weekly (Schedule Trigger Mon 09:00) or on a manual batch (Webhook POST /payout-check: {week_ending, bookings:[{booking_id, ota, room_amount, tax_amount, commission_pct, status, payout_received}]}), deterministic Code computes the expected payout per booking: commission on the ROOM amount ONLY, tax pass-through returned in full, cancelled = $0 expected. MATCH / UNDERPAID / MISSING (expected > 0, received $0) / CLAWBACK_RISK (cancelled but paid - kept OUT of the owed total) / OVERPAID / UNKNOWN (missing data, never guessed, excluded). AI (Groq) drafts the dispute note ONLY for UNDERPAID + MISSING + CLAWBACK_RISK - never changes a number. Ranked report + total money owed. No dispute sent, no money moved. Schedule runs use the demo batch until a real OTA ledger is connected."""


def switch_rule(tier):
    return {
        "conditions": {
            "options": {"caseSensitive": True, "leftValue": "",
                        "typeValidation": "loose", "version": 2},
            "conditions": [{
                "id": str(uuid.uuid4()),
                "leftValue": "={{ $json.tier }}",
                "rightValue": tier,
                "operator": {"type": "string", "operation": "equals"},
            }],
            "combinator": "and",
        },
        "renameOutput": True,
        "outputKey": tier,
    }


def node(name, ntype, version, x, y, params, extra=None):
    n = {"id": nid(), "name": name, "type": ntype, "typeVersion": version,
         "position": [x, y], "parameters": params}
    if extra:
        n.update(extra)
    return n


def build():
    nodes = [
        node("README Note", "n8n-nodes-base.stickyNote", 1, 0, 0,
             {"color": 4, "content": STICKY, "height": 400, "width": 680}),
        node("Weekly Schedule (Mon 09:00)", "n8n-nodes-base.scheduleTrigger", 1.2, 0, 460,
             {"rule": {"interval": [{"field": "cronExpression",
                                     "expression": "0 9 * * 1"}]}},
             {"notes": "Weekly OTA payout reconciliation, Monday 09:00. Runs the demo batch until a real OTA bookings + payout ledger source is connected."}),
        node("Payout Check Webhook", "n8n-nodes-base.webhook", 2, 0, 680,
             {"httpMethod": "POST", "options": {}, "path": WEBHOOK_PATH,
              "responseMode": "responseNode"},
             {"notes": "POST a bookings batch here (JSON): {week_ending: '2026-12-14', bookings: [{booking_id: 'B5', ota: 'OTA-A', room_amount: 900, tax_amount: 90, commission_pct: 18, status: 'confirmed', payout_received: 811.80}, ...]}. payout_received null = not in ledger yet (UNKNOWN, never guessed); 0 = ledger shows no payout (MISSING).",
              "webhookId": WEBHOOK_ID}),
        node("Validate Batch", "n8n-nodes-base.code", 2, 280, 560,
             {"jsCode": VALIDATE_JS}),
        node("Normalise Bookings", "n8n-nodes-base.code", 2, 520, 560,
             {"jsCode": NORMALISE_JS}),
        node("Compute Expected Payout", "n8n-nodes-base.code", 2, 760, 560,
             {"jsCode": COMPUTE_JS}),
        node("Route by Tier", "n8n-nodes-base.switch", 3.2, 1000, 560,
             {"mode": "rules",
              "rules": {"values": [switch_rule("UNDERPAID"), switch_rule("MISSING"),
                                   switch_rule("CLAWBACK_RISK"), switch_rule("MATCH"),
                                   switch_rule("OVERPAID"), switch_rule("UNKNOWN")]},
              "options": {"fallbackOutput": "extra",
                          "renameFallbackOutput": True,
                          "fallbackOutputKey": "UNKNOWN"}}),
        node("Flagged Bookings", "n8n-nodes-base.merge", 3, 1240, 300,
             {"mode": "append", "numberInputs": 3, "options": {}}),
        node("AI Dispute Note", "@n8n/n8n-nodes-langchain.agent", 3.1, 1480, 300,
             {"promptType": "define", "text": NOTE_PROMPT,
              "options": {"systemMessage": "You draft one short OTA dispute note per flagged booking. Return ONLY the JSON object - no markdown, no fences, no extra commentary."}}),
        node("Parse Dispute Note", "n8n-nodes-base.code", 2, 1720, 300,
             {"jsCode": PARSE_NOTE_JS, "mode": "runOnceForEachItem"}),
        node("Merge Results", "n8n-nodes-base.merge", 3, 1960, 560,
             {"mode": "append", "numberInputs": 3, "options": {}}),
        node("Rank & Total Owed", "n8n-nodes-base.code", 2, 2200, 560,
             {"jsCode": RANK_JS}),
        node("Build Reconciliation Report", "n8n-nodes-base.code", 2, 2440, 560,
             {"jsCode": BUILD_REPORT_JS}),
        node("Respond — Reconciliation", "n8n-nodes-base.respondToWebhook", 1.1, 2680, 560,
             {"respondWith": "text",
              "responseBody": "={{ JSON.stringify($json) }}",
              "options": {"responseHeaders": {"entries": [
                  {"name": "Content-Type", "value": "application/json; charset=utf-8"}]}}}),
        node("Log Run Summary", "n8n-nodes-base.code", 2, 2920, 560,
             {"jsCode": LOG_JS}),
        node("Groq Chat Model", "@n8n/n8n-nodes-langchain.lmChatGroq", 1, 1480, 60,
             {"model": "openai/gpt-oss-120b",
              "options": {"temperature": 0.3, "maxTokensToSample": 8000}},
             {"credentials": {"groqApi": {"id": GROQ_CREDENTIAL_ID, "name": "Groq account"}}}),
    ]

    connections = {}
    for src, dst, inp in [
        ("Weekly Schedule (Mon 09:00)", "Validate Batch", 0),
        ("Payout Check Webhook", "Validate Batch", 0),
        ("Validate Batch", "Normalise Bookings", 0),
        ("Normalise Bookings", "Compute Expected Payout", 0),
        ("Compute Expected Payout", "Route by Tier", 0),
        ("Flagged Bookings", "AI Dispute Note", 0),
        ("AI Dispute Note", "Parse Dispute Note", 0),
        ("Parse Dispute Note", "Merge Results", 0),
        ("Merge Results", "Rank & Total Owed", 0),
        ("Rank & Total Owed", "Build Reconciliation Report", 0),
        ("Build Reconciliation Report", "Respond — Reconciliation", 0),
        ("Respond — Reconciliation", "Log Run Summary", 0),
    ]:
        connections.setdefault(src, {"main": [[]]})
        connections[src]["main"][0].append({"index": inp, "node": dst, "type": "main"})
    # Switch: UNDERPAID + MISSING + CLAWBACK_RISK -> AI dispute-note branch;
    # MATCH + OVERPAID bypass AI; UNKNOWN (+ fallback) bypass, excluded.
    connections["Route by Tier"] = {"main": [
        [{"index": 0, "node": "Flagged Bookings", "type": "main"}],
        [{"index": 1, "node": "Flagged Bookings", "type": "main"}],
        [{"index": 2, "node": "Flagged Bookings", "type": "main"}],
        [{"index": 1, "node": "Merge Results", "type": "main"}],
        [{"index": 1, "node": "Merge Results", "type": "main"}],
        [{"index": 2, "node": "Merge Results", "type": "main"}],
        [{"index": 2, "node": "Merge Results", "type": "main"}],
    ]}
    connections["Groq Chat Model"] = {"ai_languageModel": [
        [{"index": 0, "node": "AI Dispute Note", "type": "ai_languageModel"}],
    ]}

    return {"id": WORKFLOW_ID, "active": True, "connections": connections,
            "name": WORKFLOW_NAME, "nodes": nodes, "pinData": {},
            "settings": {"executionOrder": "v1"}}


if __name__ == "__main__":
    wf = build()
    out = "/home/hatch/workspace/projects/ai-ota-payout-reconciler/payout.json"
    with open(out, "w") as f:
        json.dump(wf, f, indent=1, ensure_ascii=False)
    print("wrote", out, "nodes:", len(wf["nodes"]), "id:", wf["id"])
    print("webhookId:", WEBHOOK_ID)
