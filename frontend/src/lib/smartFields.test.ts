import assert from "node:assert/strict";
import test from "node:test";
import {
  applyCreditedOverrideToWithdrawalRegions,
  buildSmartFieldPlan,
  computeLinkedWithdrawalUpdates,
  detectDocumentClockMode,
  extractCurrentSmartFields,
  generateRandomSameDigitAmount,
  parseAmountCents,
  replaceAmountWithRandom,
  replaceDatesWithSystemDate,
  replaceTimesWithSystemTime,
} from "./smartFields.ts";

test("generateRandomSameDigitAmount preserves exact integer, decimal, and comma digit counts", () => {
  const fixedNow = generateRandomSameDigitAmount("43503.30", () => 0.42);
  assert.equal(fixedNow.length, "43503.30".length);
  assert.match(fixedNow, /^[1-9]\d{4}\.\d{2}$/);
  assert.notEqual(fixedNow, "43503.30");

  const withCommas = generateRandomSameDigitAmount("1,25,000.00", () => 0.5);
  assert.match(withCommas, /^[1-9],\d{2},\d{3}\.\d{2}$/);

  const intOnly = generateRandomSameDigitAmount("500", () => 0.25);
  assert.match(intOnly, /^[1-9]\d{2}$/);
});

test("replaceDatesWithSystemDate matches numeric & text formats and updates to system date", () => {
  const dec17 = new Date(2026, 11, 17, 16, 36, 11);

  const smsDate = replaceDatesWithSystemDate("on 15-12-26 by a/c linked to mobile", dec17);
  assert.equal(smsDate.nextText, "on 17-12-26 by a/c linked to mobile");
  assert.equal(smsDate.matches[0]?.original, "15-12-26");
  assert.equal(smsDate.matches[0]?.replaced, "17-12-26");

  const isoDate = replaceDatesWithSystemDate("Date: 2026/01/05", dec17);
  assert.equal(isoDate.nextText, "Date: 2026/12/17");

  const namedDate = replaceDatesWithSystemDate("Paid on 05 Jan 2025", dec17);
  assert.equal(namedDate.nextText, "Paid on 17 Dec 2026");

  // All-caps exhibition poster without year stays untouched
  const poster = replaceDatesWithSystemDate("OCTOBER 24 - MILAN PAVILION", dec17);
  assert.equal(poster.nextText, "OCTOBER 24 - MILAN PAVILION");
});

test("replaceTimesWithSystemTime handles 12h, 24h, and notification Now indicator", () => {
  const at1636 = new Date(2026, 11, 17, 16, 36, 11);

  const notif = replaceTimesWithSystemTime("JD-SBIINB-S · Messages · Now", at1636);
  assert.equal(notif.nextText, "JD-SBIINB-S · Messages · 4:36 PM");
  assert.equal(notif.matches[0]?.original, "Now");

  const proseNow = replaceTimesWithSystemTime("Pay right now or call later", at1636);
  assert.equal(proseNow.nextText, "Pay right now or call later");

  const clock12 = replaceTimesWithSystemTime("09:15 AM", at1636);
  assert.equal(clock12.nextText, "04:36 PM");

  const clock24 = replaceTimesWithSystemTime("Time: 08:05", at1636);
  assert.equal(clock24.nextText, "Time: 16:36");
});

test("buildSmartFieldPlan extracts Date, Time, Amount without false-matching card/phone digits", () => {
  const dec17 = new Date(2026, 11, 17, 16, 36, 11);
  const regions = [
    { region: { id: "reg_1", text: "JD-SBIINB-S · Messages · Now" }, text: "JD-SBIINB-S · Messages · Now" },
    { region: { id: "reg_3", text: "XXXXXXXX5610 is credited by Rs.43503.30" }, text: "XXXXXXXX5610 is credited by Rs.43503.30" },
    { region: { id: "reg_4", text: "on 15-12-26 by a/c linked to mobile" }, text: "on 15-12-26 by a/c linked to mobile" },
    { region: { id: "reg_5", text: "0XXXXXX362-NARPROECOM INTERNAT" }, text: "0XXXXXX362-NARPROECOM INTERNAT" },
    { region: { id: "reg_6", text: "(IMPS Ref no 625963964728). If not done by" }, text: "(IMPS Ref no 625963964728). If not done by" },
    { region: { id: "reg_7", text: "you, call 1800 11 1109. -SBI" }, text: "you, call 1800 11 1109. -SBI" },
  ];

  const plan = buildSmartFieldPlan(regions, dec17, () => 0.37);
  assert.equal(plan.extracted.dates.length, 1);
  assert.equal(plan.extracted.dates[0].currentValue, "17-12-26");
  assert.equal(plan.extracted.times.length, 1);
  assert.equal(plan.extracted.times[0].currentValue, "4:36 PM");
  assert.equal(plan.extracted.amounts.length, 1);
  assert.match(plan.extracted.amounts[0].currentValue, /^[1-9]\d{4}\.\d{2}$/);
  assert.equal(plan.regionTextUpdates.size, 3);
  assert.ok(!plan.regionTextUpdates.has("reg_5"));
  assert.ok(!plan.regionTextUpdates.has("reg_6"));
  assert.ok(!plan.regionTextUpdates.has("reg_7"));
});

test("replaceAmountWithRandom ignores missing amounts cleanly", () => {
  const res = replaceAmountWithRandom("240 GSM COTTON EDITION");
  assert.equal(res.match, null);
  assert.equal(res.nextText, "240 GSM COTTON EDITION");
});

test("extractCurrentSmartFields tracks live Date, Time, Amount after replacement", () => {
  const regions = [
    { region: { id: "reg_1", text: "JD-SBIINB-S · Messages · Now" }, text: "JD-SBIINB-S · Messages · 4:38 PM" },
    { region: { id: "reg_3", text: "XXXXXXXX5610 is credited by Rs.43503.30" }, text: "XXXXXXXX5610 is credited by Rs.78294.15" },
    { region: { id: "reg_4", text: "on 15-12-26 by a/c linked to mobile" }, text: "on 17-12-26 by a/c linked to mobile" },
  ];
  const cur = extractCurrentSmartFields(regions);
  assert.equal(cur.dates[0].originalValue, "15-12-26");
  assert.equal(cur.dates[0].currentValue, "17-12-26");
  assert.equal(cur.times[0].originalValue, "Now");
  assert.equal(cur.times[0].currentValue, "4:38 PM");
  assert.equal(cur.amounts[0].originalValue, "43503.30");
  assert.equal(cur.amounts[0].currentValue, "78294.15");
  assert.equal(cur.amounts[0].prefix, "Rs.");
});

test("detectDocumentClockMode keeps 12h consistent across status bar and SMS timestamps", () => {
  const at1650 = new Date(2026, 11, 17, 16, 50, 23);

  // Screenshot mixing bare '11:43:56' and explicit '11:43:56 am' -> entire document is 12h
  const pnbRegions = [
    { region: { id: "r0", text: "11:43:56" }, text: "11:43:56" },
    { region: { id: "r1", text: "11:43:56 am" }, text: "11:43:56 am" },
    { region: { id: "r2", text: "15-12-2026 11:43:56" }, text: "15-12-2026 11:43:56" },
  ];
  assert.equal(
    detectDocumentClockMode(pnbRegions.map((r) => r.region.text)),
    "12h"
  );
  const pnbPlan = buildSmartFieldPlan(pnbRegions, at1650);
  assert.equal(pnbPlan.regionTextUpdates.get("r0"), "04:50:23");
  assert.equal(pnbPlan.regionTextUpdates.get("r1"), "04:50:23 pm");
  assert.equal(pnbPlan.regionTextUpdates.get("r2"), "17-12-2026 04:50:23");

  // Pure 24h screenshot without AM/PM keeps 24h formatting
  const full24Regions = [
    { region: { id: "r0", text: "15:43:56" }, text: "15:43:56" },
    { region: { id: "r1", text: "15-12-2026 15:43:56" }, text: "15-12-2026 15:43:56" },
  ];
  assert.equal(
    detectDocumentClockMode(full24Regions.map((r) => r.region.text)),
    "24h"
  );
  const plan24 = buildSmartFieldPlan(full24Regions, at1650);
  assert.equal(plan24.regionTextUpdates.get("r0"), "16:50:23");
  assert.equal(plan24.regionTextUpdates.get("r1"), "17-12-2026 16:50:23");
});

test("buildSmartFieldPlan ignores status-bar KB/S decimals and $4GII tokens when Rs amounts exist", () => {
  const at1650 = new Date(2026, 11, 17, 16, 50, 23);
  const pnbRegions = [
    { region: { id: "r0", text: "11:43:56" }, text: "11:43:56" },
    { region: { id: "r1", text: "6.00" }, text: "6.00" },
    { region: { id: "r2", text: "$4GII" }, text: "$4GII" },
    { region: { id: "r3", text: "11:43:56 am" }, text: "11:43:56 am" },
    { region: { id: "r4", text: "with Rs.12574.80" }, text: "with Rs.12574.80" },
    { region: { id: "r5", text: "15-12-2026 11:43:56" }, text: "15-12-2026 11:43:56" },
    { region: { id: "r6", text: "Rs.15858.65 CR. (UPI" }, text: "Rs.15858.65 CR. (UPI" },
  ];
  const plan = buildSmartFieldPlan(pnbRegions, at1650, () => 0.41);
  assert.equal(plan.extracted.amounts.length, 2);
  assert.equal(plan.extracted.amounts[0].originalValue, "12574.80");
  assert.equal(plan.extracted.amounts[1].originalValue, "15858.65");
  assert.ok(!plan.regionTextUpdates.has("r1"));
  assert.ok(!plan.regionTextUpdates.has("r2"));
});

test("preserves currency symbols and recovers OCR-degraded Account Records date/time strings", () => {
  const at2305 = new Date(2026, 11, 17, 23, 5, 19);
  const regions = [
    { region: { id: "a0", text: "-₹35,947.00" }, text: "-₹35,947.00" },
    { region: { id: "a1", text: "17Dec2026at11.09 AM" }, text: "17Dec2026at11.09 AM" },
    { region: { id: "a2", text: "17 Dec 2026 at11:09 AM" }, text: "17 Dec 2026 at11:09 AM" },
    { region: { id: "a3", text: "INR 32,352.30" }, text: "INR 32,352.30" },
    { region: { id: "a4", text: "-₹ 3,594.70" }, text: "-₹ 3,594.70" },
    { region: { id: "a5", text: "17 Dec 2026 at 1109AM" }, text: "17 Dec 2026 at 1109AM" },
    { region: { id: "a6", text: "17 Dec 2026 at 11:09.AM" }, text: "17 Dec 2026 at 11:09.AM" },
    { region: { id: "a7", text: "17Dec2026at 11D9AM" }, text: "17Dec2026at 11D9AM" },
    { region: { id: "a8", text: "17 Dec 2026 at l1:O9 AN" }, text: "17 Dec 2026 at l1:O9 AN" },
    { region: { id: "a9", text: "17 Dec 2026 at 1109" }, text: "17 Dec 2026 at 1109" },
    { region: { id: "ctrl", text: "Paid Rs.10 an item" }, text: "Paid Rs.10 an item" },
  ];
  const plan = buildSmartFieldPlan(regions, at2305, () => 0.37);
  assert.equal(plan.extracted.times.length, 7);
  assert.equal(plan.regionTextUpdates.get("a1"), "17 Dec 2026 at 11:05 PM");
  assert.equal(plan.regionTextUpdates.get("a2"), "17 Dec 2026 at 11:05 PM");
  assert.equal(plan.regionTextUpdates.get("a5"), "17 Dec 2026 at 11:05 PM");
  assert.equal(plan.regionTextUpdates.get("a6"), "17 Dec 2026 at 11:05 PM");
  assert.equal(plan.regionTextUpdates.get("a7"), "17 Dec 2026 at 11:05 PM");
  assert.equal(plan.regionTextUpdates.get("a8"), "17 Dec 2026 at 11:05 PM");
  assert.equal(plan.regionTextUpdates.get("a9"), "17 Dec 2026 at 11:05");
  assert.match(plan.regionTextUpdates.get("a0") ?? "", /^-₹[1-9]\d,\d{3}\.\d{2}$/);
  assert.match(plan.regionTextUpdates.get("a3") ?? "", /^INR [1-9]\d,\d{3}\.\d{2}$/);
  assert.match(plan.regionTextUpdates.get("a4") ?? "", /^-₹ [1-9],\d{3}\.\d{2}$/);
});

test("links Bank Withdrawal, Requested, Fee (10%), and Credited calculations cleanly", () => {
  const now = new Date(2026, 11, 18, 11, 15, 0);
  const appRegions = [
    { region: { id: "r4", text: "BankWithdrawal", x: 201, y: 389, width: 290, height: 33 }, text: "BankWithdrawal" },
    { region: { id: "r5", text: "-₹35,947.00", x: 698, y: 384, width: 250, height: 44 }, text: "-₹35,947.00" },
    { region: { id: "r8", text: "17Dec 2026 at11:09 AM", x: 239, y: 555, width: 318, height: 37 }, text: "17Dec 2026 at11:09 AM" },
    { region: { id: "r9", text: "Requested", x: 105, y: 648, width: 147, height: 31 }, text: "Requested" },
    { region: { id: "r10", text: "Fee (10%)", x: 382, y: 646, width: 129, height: 37 }, text: "Fee (10%)" },
    { region: { id: "r11", text: "Credited", x: 656, y: 648, width: 121, height: 32 }, text: "Credited" },
    { region: { id: "r12", text: "₹35,947.00", x: 105, y: 687, width: 190, height: 34 }, text: "₹35,947.00" },
    { region: { id: "r13", text: "-₹3,594.70", x: 380, y: 685, width: 190, height: 37 }, text: "-₹3,594.70" },
    { region: { id: "r14", text: "₹32,352.30", x: 656, y: 687, width: 188, height: 33 }, text: "₹32,352.30" },
  ];

  const plan = buildSmartFieldPlan(appRegions, now, () => 0.42);
  assert.equal(plan.extracted.linkedWithdrawal, true);
  assert.equal(plan.regionTextUpdates.get("r8"), "18 Dec 2026 at 11:15 AM");

  const topStr = plan.regionTextUpdates.get("r5")!;
  const reqStr = plan.regionTextUpdates.get("r12")!;
  const feeStr = plan.regionTextUpdates.get("r13")!;
  const credStr = plan.regionTextUpdates.get("r14")!;
  assert.ok(topStr.startsWith("-₹") && topStr.endsWith(".00"));
  assert.ok(reqStr.startsWith("₹") && reqStr.endsWith(".00"));
  assert.ok(feeStr.startsWith("-₹"));
  assert.ok(credStr.startsWith("₹"));

  const topCents = parseAmountCents(topStr.replace(/^-?₹/, ""))!;
  const reqCents = parseAmountCents(reqStr.replace(/^-?₹/, ""))!;
  const feeCents = parseAmountCents(feeStr.replace(/^-?₹/, ""))!;
  const credCents = parseAmountCents(credStr.replace(/^-?₹/, ""))!;
  assert.equal(topCents, reqCents);
  assert.equal(feeCents, Math.round(reqCents * 0.1));
  assert.equal(credCents, reqCents - feeCents);

  // Manual edit of Bank Withdrawal recalculates Requested, Fee (10%), and Credited live
  const edited = computeLinkedWithdrawalUpdates(appRegions, {
    useCurrentText: true,
    editedRegionId: "r5",
    editedText: "-₹50,000.00",
  });
  assert.ok(edited);
  assert.equal(edited.updates.get("r12"), "₹50,000.00");
  assert.equal(edited.updates.get("r13"), "-₹5,000.00");
  assert.equal(edited.updates.get("r14"), "₹45,000.00");
  assert.equal(edited.updates.has("r5"), false);
});

test("paired Credited override sets PNB SMS transaction Credited and ensures Aval Bal > Credited", () => {
  const now = new Date(2026, 11, 18, 12, 10, 0);
  const smsRegions = [
    { region: { id: "s0", text: "06:40:35" }, text: "06:40:35" },
    { region: { id: "s9", text: "06:40:35 pm" }, text: "06:40:35 pm" },
    { region: { id: "s10", text: "Ac XX4949 Credited" }, text: "Ac XX4949 Credited" },
    { region: { id: "s11", text: "with Rs.85771.49" }, text: "with Rs.85771.49" },
    { region: { id: "s12", text: "17-12-2026 06:40:35" }, text: "17-12-2026 06:40:35" },
    { region: { id: "s14", text: "UPI. Aval Bal" }, text: "UPI. Aval Bal" },
    { region: { id: "s15", text: "RS.14616.06 CR. (UPI" }, text: "RS.14616.06 CR. (UPI" },
  ];

  // Credited from Image 1: ₹61,674.30 -> 6167430 cents
  const plan = buildSmartFieldPlan(smsRegions, now, () => 0.35, 6167430);
  assert.equal(plan.regionTextUpdates.get("s11"), "with Rs.61674.30");
  const balLine = plan.regionTextUpdates.get("s15") ?? "";
  assert.match(balLine, /^RS\.(\d+\.\d{2}) CR\. \(UPI$/);
  const balNum = parseAmountCents(/RS\.(\d+\.\d{2})/.exec(balLine)![1])!;
  assert.ok(balNum > 6167430, `Expected Aval Bal > 6167430 cents, got ${balNum}`);

  // Live override update when Image 1 Credited changes to ₹79,920.90 -> 7992090 cents
  const liveSms = smsRegions.map((r) => ({
    ...r,
    text: plan.regionTextUpdates.get(r.region.id) ?? r.text,
  }));
  const liveUpdates = applyCreditedOverrideToWithdrawalRegions(liveSms, 7992090, () => 0.5);
  assert.equal(liveUpdates.get("s11"), "with Rs.79920.90");
  const nextBalLine = liveUpdates.get("s15")!;
  const nextBalCents = parseAmountCents(/RS\.(\d+\.\d{2})/.exec(nextBalLine)![1])!;
  assert.ok(nextBalCents > 7992090, `Expected live Aval Bal > 7992090, got ${nextBalCents}`);
});

test("joins line-wrapped DMY dates and syncs duplicate notification summary card amounts", () => {
  const now = new Date(2026, 11, 18, 18, 54, 24);
  const regs = [
    { region: { id: "r0", text: "JM-PNBSMS-S · Messages · now" }, text: "JM-PNBSMS-S · Messages · now" },
    { region: { id: "r1", text: "Ac XX6180 Credited with Rs.12240.00 15-12-" }, text: "Ac XX6180 Credited with Rs.12240.00 15-12-" },
    { region: { id: "r2", text: "2026 15:38:05 by Om Pal thru UPI. Aval Bal" }, text: "2026 15:38:05 by Om Pal thru UPI. Aval Bal" },
    { region: { id: "r3", text: "Rs.12274.00 CR. (UPI RefID:634915926955)" }, text: "Rs.12274.00 CR. (UPI RefID:634915926955)" },
    { region: { id: "r8", text: "₹12,240" }, text: "₹12,240" },
  ];
  const plan = buildSmartFieldPlan(regs, now, () => 0.4, 1355760);
  assert.equal(plan.regionTextUpdates.get("r1"), "Ac XX6180 Credited with Rs.13557.60 18-12-");
  assert.equal(plan.regionTextUpdates.get("r2"), "2026 18:54:24 by Om Pal thru UPI. Aval Bal");
  assert.equal(plan.regionTextUpdates.get("r8"), "₹13,558");
});

test("keeps all generated amounts strictly below 50,000", () => {
  for (let i = 0; i < 25; i++) {
    const g = generateRandomSameDigitAmount("99,876.50");
    const val = Number(g.replace(/,/g, ""));
    assert.ok(val < 50000, `Expected < 50000, got ${g}`);
  }
  const regions = [
    { region: { id: "a1", text: "Bank Withdrawal", x: 40, y: 100, width: 140, height: 20 }, text: "Bank Withdrawal" },
    { region: { id: "a2", text: "-₹85,432.00", x: 260, y: 100, width: 130, height: 24 }, text: "-₹85,432.00" },
    { region: { id: "a3", text: "Requested", x: 40, y: 180, width: 100, height: 18 }, text: "Requested" },
    { region: { id: "a4", text: "₹85,432.00", x: 40, y: 210, width: 110, height: 20 }, text: "₹85,432.00" },
    { region: { id: "a5", text: "Fee (10%)", x: 200, y: 180, width: 80, height: 18 }, text: "Fee (10%)" },
    { region: { id: "a6", text: "-₹8,543.20", x: 200, y: 210, width: 100, height: 20 }, text: "-₹8,543.20" },
    { region: { id: "a7", text: "Credited", x: 350, y: 180, width: 80, height: 18 }, text: "Credited" },
    { region: { id: "a8", text: "₹76,888.80", x: 350, y: 210, width: 110, height: 20 }, text: "₹76,888.80" },
  ];
  const linked = computeLinkedWithdrawalUpdates(regions, { rng: () => 0.99 });
  assert.ok(linked);
  for (const meta of linked.metaByRegionId.values()) {
    const num = Number(meta.current.replace(/,/g, ""));
    assert.ok(num < 50000, `Expected linked amount < 50000, got ${meta.current}`);
  }
});

test("Withdrawal History detects To: Happy, generates 2k-50k Requested, and matches top Credited", () => {
  const regions = [
    { region: { id: "h0", text: "Withdrawal History", x: 140, y: 20, width: 220, height: 30 }, text: "Withdrawal History" },
    { region: { id: "h1", text: "19 Dec 2026 at 02:03 AM", x: 50, y: 110, width: 210, height: 20 }, text: "19 Dec 2026 at 02:03 AM" },
    { region: { id: "h2", text: "₹630.00", x: 85, y: 175, width: 140, height: 34 }, text: "₹630.00" },
    { region: { id: "h3", text: "To: Happy", x: 85, y: 215, width: 110, height: 20 }, text: "To: Happy" },
    { region: { id: "h4", text: "Requested Amount", x: 55, y: 280, width: 180, height: 22 }, text: "Requested Amount" },
    { region: { id: "h5", text: "₹700.00", x: 380, y: 280, width: 110, height: 22 }, text: "₹700.00" },
    { region: { id: "h6", text: "Processing Fee (10%)", x: 55, y: 325, width: 200, height: 22 }, text: "Processing Fee (10%)" },
    { region: { id: "h7", text: "-₹70.00", x: 385, y: 325, width: 105, height: 22 }, text: "-₹70.00" },
  ];
  const plan = buildSmartFieldPlan(regions, new Date(2026, 11, 21, 13, 30, 0), () => 0.35);
  assert.equal(plan.extracted.linkedWithdrawal, true);
  assert.equal(plan.extracted.names?.length, 1);
  assert.equal(plan.extracted.names?.[0].originalValue, "Happy");
  assert.notEqual(plan.extracted.names?.[0].currentValue, "Happy");
  assert.ok(plan.regionTextUpdates.get("h3")?.startsWith("To: "));

  const byId = new Map(plan.extracted.amounts.map((a) => [a.regionId, a]));
  assert.equal(byId.get("h2")?.roleLabel, "Credited");
  const reqCents = parseAmountCents(byId.get("h5")!.currentValue)!;
  const feeCents = parseAmountCents(byId.get("h7")!.currentValue)!;
  const credCents = parseAmountCents(byId.get("h2")!.currentValue)!;
  assert.ok(reqCents >= 200000 && reqCents < 5000000);
  assert.equal(feeCents, Math.round(reqCents * 0.1));
  assert.equal(credCents, reqCents - feeCents);
});
