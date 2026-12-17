import assert from "node:assert/strict";
import test from "node:test";
import {
  buildSmartFieldPlan,
  detectDocumentClockMode,
  extractCurrentSmartFields,
  generateRandomSameDigitAmount,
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
