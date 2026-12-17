export type SmartFieldKind = "date" | "time" | "amount";

export interface DetectedFieldItem {
  kind: SmartFieldKind;
  regionId: string;
  originalValue: string;
  currentValue: string;
  prefix: string;
}

export interface ExtractedSmartFields {
  dates: DetectedFieldItem[];
  times: DetectedFieldItem[];
  amounts: DetectedFieldItem[];
}

const MONTHS_SHORT = [
  "Jan",
  "Feb",
  "Mar",
  "Apr",
  "May",
  "Jun",
  "Jul",
  "Aug",
  "Sep",
  "Oct",
  "Nov",
  "Dec",
];

const MONTHS_FULL = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
];

const MONTH_INDEX: Record<string, number> = {
  jan: 0,
  january: 0,
  feb: 1,
  february: 1,
  mar: 2,
  march: 2,
  apr: 3,
  april: 3,
  may: 4,
  jun: 5,
  june: 5,
  jul: 6,
  july: 6,
  aug: 7,
  august: 7,
  sep: 8,
  sept: 8,
  september: 8,
  oct: 9,
  october: 9,
  nov: 10,
  november: 10,
  dec: 11,
  december: 11,
};

function pad2(n: number): string {
  return String(n).padStart(2, "0");
}

function matchMonthCasing(sample: string, target: string): string {
  if (sample === sample.toUpperCase()) return target.toUpperCase();
  if (sample === sample.toLowerCase()) return target.toLowerCase();
  return target;
}

/**
 * Generate a random monetary amount keeping exact integer/decimal digit counts and
 * comma separators of `originalAmount` (never leading-zero shrinking multi-digit values).
 */
export function generateRandomSameDigitAmount(
  originalAmount: string,
  rng: () => number = Math.random
): string {
  const dotIdx = originalAmount.indexOf(".");
  const digitCount = (originalAmount.match(/\d/g) ?? []).length;
  if (digitCount === 0) return originalAmount;

  for (let attempt = 0; attempt < 8; attempt++) {
    let seenIntDigit = false;
    let out = "";
    for (let i = 0; i < originalAmount.length; i++) {
      const ch = originalAmount[i];
      if (ch < "0" || ch > "9") {
        out += ch;
        continue;
      }
      const inFraction = dotIdx >= 0 && i > dotIdx;
      if (!inFraction && !seenIntDigit) {
        seenIntDigit = true;
        // Preserve leading 0 only when original integer is literally "0" (e.g. "0.50")
        const intPartDigits =
          (dotIdx >= 0 ? originalAmount.slice(0, dotIdx) : originalAmount).match(/\d/g) ?? [];
        if (intPartDigits.length === 1 && intPartDigits[0] === "0") {
          out += "0";
        } else {
          out += String(1 + Math.floor(rng() * 9));
        }
      } else {
        out += String(Math.floor(rng() * 10));
      }
    }
    if (out !== originalAmount || digitCount === 0) {
      return out;
    }
  }
  return originalAmount;
}

const NUMERIC_YMD_RE = /(?<![\d/.-])(\d{4})([/.-])(\d{1,2})\2(\d{1,2})(?![\d/.-])/g;
const NUMERIC_DMY_RE = /(?<![\d/.-])(\d{1,2})([/.-])(\d{1,2})\2(\d{2}|\d{4})(?![\d/.-])/g;
const TEXT_DMY_RE =
  /\b(\d{1,2})(?:st|nd|rd|th)?([\s-]+)(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t|tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)(?:([\s,]+)'?(\d{2,4}))?\b/gi;
const TEXT_MDY_RE =
  /\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t|tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+(\d{1,2})(?:st|nd|rd|th)?(?:(,\s*|\s+)'?(\d{2,4}))?\b/gi;

function isValidDayMonth(day: number, month: number): boolean {
  return day >= 1 && day <= 31 && month >= 1 && month <= 12;
}

export function replaceDatesWithSystemDate(
  text: string,
  now: Date = new Date()
): { nextText: string; matches: Array<{ original: string; replaced: string }> } {
  const yearFull = String(now.getFullYear());
  const yearShort = yearFull.slice(-2);
  const monthNum = now.getMonth() + 1;
  const dayNum = now.getDate();

  const matches: Array<{ original: string; replaced: string }> = [];

  let updated = text.replace(NUMERIC_YMD_RE, (full, _y, sep, mStr, dStr) => {
    const m = Number(mStr);
    const d = Number(dStr);
    if (!isValidDayMonth(d, m)) return full;
    const mm = mStr.length === 2 ? pad2(monthNum) : String(monthNum);
    const dd = dStr.length === 2 ? pad2(dayNum) : String(dayNum);
    const replaced = `${yearFull}${sep}${mm}${sep}${dd}`;
    matches.push({ original: full, replaced });
    return replaced;
  });

  updated = updated.replace(NUMERIC_DMY_RE, (full, dStr, sep, mStr, yStr) => {
    const d = Number(dStr);
    const m = Number(mStr);
    if (!isValidDayMonth(d, m)) return full;
    const dd = dStr.length === 2 ? pad2(dayNum) : String(dayNum);
    const mm = mStr.length === 2 ? pad2(monthNum) : String(monthNum);
    const yy = yStr.length === 4 ? yearFull : yearShort;
    const replaced = `${dd}${sep}${mm}${sep}${yy}`;
    matches.push({ original: full, replaced });
    return replaced;
  });

  if (matches.length === 0) {
    updated = updated.replace(
      TEXT_DMY_RE,
      (full, dStr, sep1, mWord, sep2, yStr) => {
        const idx = MONTH_INDEX[mWord.toLowerCase()];
        if (idx === undefined || Number(dStr) < 1 || Number(dStr) > 31) return full;
        const dd = dStr.length === 2 ? pad2(dayNum) : String(dayNum);
        const targetMonth =
          mWord.length > 4 ? MONTHS_FULL[now.getMonth()] : MONTHS_SHORT[now.getMonth()];
        const styledMonth = matchMonthCasing(mWord, targetMonth);
        const ySuffix = yStr ? `${sep2}${yStr.length === 4 ? yearFull : yearShort}` : "";
        const replaced = `${dd}${sep1}${styledMonth}${ySuffix}`;
        matches.push({ original: full, replaced });
        return replaced;
      }
    );
  }

  if (matches.length === 0) {
    updated = updated.replace(TEXT_MDY_RE, (full, mWord, dStr, sep2, yStr) => {
      // Skip all-uppercase banner headlines without year (e.g. "OCTOBER 24 - MILAN PAVILION")
      if (!yStr && mWord === mWord.toUpperCase()) return full;
      const idx = MONTH_INDEX[mWord.toLowerCase()];
      if (idx === undefined || Number(dStr) < 1 || Number(dStr) > 31) return full;
      const dd = dStr.length === 2 ? pad2(dayNum) : String(dayNum);
      const targetMonth =
        mWord.length > 4 ? MONTHS_FULL[now.getMonth()] : MONTHS_SHORT[now.getMonth()];
      const styledMonth = matchMonthCasing(mWord, targetMonth);
      const ySuffix = yStr ? `${sep2}${yStr.length === 4 ? yearFull : yearShort}` : "";
      const replaced = `${styledMonth} ${dd}${ySuffix}`;
      matches.push({ original: full, replaced });
      return replaced;
    });
  }

  return { nextText: updated, matches };
}

const CLOCK_12H_RE = /\b(1[0-2]|0?[1-9]):([0-5]\d)(?::([0-5]\d))?(\s*)(AM|PM|am|pm)\b/g;
const CLOCK_24H_RE = /(?<![.\d:])([01]?\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?(?!\s*(?:AM|PM|am|pm)|[.\d])/g;
const RELATIVE_TIMING_RE =
  /(?:(?<=[·•|]\s*)|^)\b(Just\s+now|Now|\d{1,2}\s*(?:m|min|mins|hr|hrs|h)(?:\s+ago)?)\b(?=\s*(?:$|[·•|]))/gi;

export type ClockMode = "12h" | "24h";

/**
 * Infer whether a screenshot uses 12-hour or 24-hour time formatting across all lines,
 * so status-bar or body times without an AM/PM suffix still match an AM/PM header elsewhere.
 */
export function detectDocumentClockMode(texts: string[]): ClockMode {
  let hasExplicitAmPm = false;
  let hasUnambiguous24h = false;
  let hasBareSingleDigitHour = false;

  for (const raw of texts) {
    CLOCK_12H_RE.lastIndex = 0;
    if (CLOCK_12H_RE.test(raw)) {
      hasExplicitAmPm = true;
    }

    CLOCK_24H_RE.lastIndex = 0;
    let m: RegExpExecArray | null;
    while ((m = CLOCK_24H_RE.exec(raw)) !== null) {
      const hStr = m[1];
      const hNum = Number(hStr);
      if (hNum === 0 || hNum >= 13) {
        hasUnambiguous24h = true;
      } else if (hStr.length === 1) {
        hasBareSingleDigitHour = true;
      }
    }
  }

  if (hasExplicitAmPm && !hasUnambiguous24h) {
    return "12h";
  }
  if (!hasExplicitAmPm && !hasUnambiguous24h && hasBareSingleDigitHour) {
    return "12h";
  }
  return "24h";
}

export function formatSystemTime12h(now: Date = new Date()): string {
  const h24 = now.getHours();
  const h12 = h24 % 12 || 12;
  const ampm = h24 >= 12 ? "PM" : "AM";
  return `${h12}:${pad2(now.getMinutes())} ${ampm}`;
}

export function replaceTimesWithSystemTime(
  text: string,
  now: Date = new Date(),
  clockMode: ClockMode = "24h"
): { nextText: string; matches: Array<{ original: string; replaced: string }> } {
  const h24 = now.getHours();
  const h12 = h24 % 12 || 12;
  const mm = pad2(now.getMinutes());
  const ss = pad2(now.getSeconds());
  const matches: Array<{ original: string; replaced: string }> = [];

  let updated = text.replace(CLOCK_12H_RE, (full, hStr, _mStr, sStr, gap, mer) => {
    const hour = hStr.length === 2 ? pad2(h12) : String(h12);
    const secPart = sStr ? `:${ss}` : "";
    const ampmRaw = h24 >= 12 ? "PM" : "AM";
    const ampm = mer === mer.toLowerCase() ? ampmRaw.toLowerCase() : ampmRaw;
    const replaced = `${hour}:${mm}${secPart}${gap}${ampm}`;
    matches.push({ original: full, replaced });
    return replaced;
  });

  if (matches.length === 0) {
    updated = updated.replace(CLOCK_24H_RE, (full, hStr, _mStr, sStr) => {
      const targetHour = clockMode === "12h" ? h12 : h24;
      const hour = hStr.length === 2 ? pad2(targetHour) : String(targetHour);
      const secPart = sStr ? `:${ss}` : "";
      const replaced = `${hour}:${mm}${secPart}`;
      matches.push({ original: full, replaced });
      return replaced;
    });
  }

  if (matches.length === 0) {
    updated = updated.replace(RELATIVE_TIMING_RE, (full) => {
      const replaced = formatSystemTime12h(now);
      matches.push({ original: full, replaced });
      return replaced;
    });
  }

  return { nextText: updated, matches };
}

const CURRENCY_AMOUNT_RE =
  /((?:₹|Rs\.?|INR|USD|EUR|GBP|\$|€|£)\s*)([\d,]+(?:\.\d{1,2})?)(?![A-Za-z])/gi;
const KEYWORD_AMOUNT_RE =
  /((?:\b(?:credited(?:\s+(?:by|with|for))?|debited(?:\s+(?:by|with|for))?|paid|sent|received|amount|amt|total|balance|bal)\b)\s*[:\-]?\s*)([\d,]+(?:\.\d{1,2})?)(?![A-Za-z])/gi;
const STANDALONE_DECIMAL_AMOUNT_RE = /(?<![\d./-])([\d,]+\.\d{2})(?![\d./-])/g;

export function findAmountMatchInText(
  text: string,
  allowStandaloneDecimal = true
): {
  prefix: string;
  originalAmount: string;
  startIndex: number;
  endIndex: number;
} | null {
  CURRENCY_AMOUNT_RE.lastIndex = 0;
  const cMatch = CURRENCY_AMOUNT_RE.exec(text);
  if (cMatch) {
    const prefix = cMatch[1];
    const num = cMatch[2];
    const startIndex = cMatch.index + prefix.length;
    return {
      prefix: prefix.trim(),
      originalAmount: num,
      startIndex,
      endIndex: startIndex + num.length,
    };
  }

  KEYWORD_AMOUNT_RE.lastIndex = 0;
  const kMatch = KEYWORD_AMOUNT_RE.exec(text);
  if (kMatch) {
    const prefix = kMatch[1];
    const num = kMatch[2];
    const startIndex = kMatch.index + prefix.length;
    return {
      prefix: prefix.trim(),
      originalAmount: num,
      startIndex,
      endIndex: startIndex + num.length,
    };
  }

  if (allowStandaloneDecimal) {
    STANDALONE_DECIMAL_AMOUNT_RE.lastIndex = 0;
    const dMatch = STANDALONE_DECIMAL_AMOUNT_RE.exec(text);
    if (dMatch) {
      const num = dMatch[1];
      return {
        prefix: "",
        originalAmount: num,
        startIndex: dMatch.index,
        endIndex: dMatch.index + num.length,
      };
    }
  }

  return null;
}

export function replaceAmountWithRandom(
  text: string,
  rng: () => number = Math.random,
  allowStandaloneDecimal = true
): {
  nextText: string;
  match: { prefix: string; original: string; replaced: string } | null;
} {
  const found = findAmountMatchInText(text, allowStandaloneDecimal);
  if (!found) return { nextText: text, match: null };
  const replaced = generateRandomSameDigitAmount(found.originalAmount, rng);
  const nextText =
    text.slice(0, found.startIndex) + replaced + text.slice(found.endIndex);
  return {
    nextText,
    match: {
      prefix: found.prefix,
      original: found.originalAmount,
      replaced,
    },
  };
}

export interface RegionTextLike {
  region: { id: string; text: string };
  text: string;
}

/**
 * Inspect original OCR regions for Date, Time, and Amount fields and compute live
 * updated values (today's date, current system time, random same-digit amount).
 */
export function buildSmartFieldPlan(
  regions: RegionTextLike[],
  now: Date = new Date(),
  rng: () => number = Math.random
): {
  extracted: ExtractedSmartFields;
  regionTextUpdates: Map<string, string>;
} {
  const dates: DetectedFieldItem[] = [];
  const times: DetectedFieldItem[] = [];
  const amounts: DetectedFieldItem[] = [];
  const regionTextUpdates = new Map<string, string>();
  const clockMode = detectDocumentClockMode(regions.map((r) => r.region.text));
  const hasExplicitAmount = regions.some(
    (r) => findAmountMatchInText(r.region.text, false) !== null
  );

  for (const item of regions) {
    const origText = item.region.text;
    let nextText = origText;

    const dateRes = replaceDatesWithSystemDate(nextText, now);
    if (dateRes.matches.length > 0) {
      nextText = dateRes.nextText;
      for (const m of dateRes.matches) {
        dates.push({
          kind: "date",
          regionId: item.region.id,
          originalValue: m.original,
          currentValue: m.replaced,
          prefix: "",
        });
      }
    }

    const timeRes = replaceTimesWithSystemTime(nextText, now, clockMode);
    if (timeRes.matches.length > 0) {
      nextText = timeRes.nextText;
      for (const m of timeRes.matches) {
        times.push({
          kind: "time",
          regionId: item.region.id,
          originalValue: m.original,
          currentValue: m.replaced,
          prefix: "",
        });
      }
    }

    const amtRes = replaceAmountWithRandom(nextText, rng, !hasExplicitAmount);
    if (amtRes.match) {
      nextText = amtRes.nextText;
      amounts.push({
        kind: "amount",
        regionId: item.region.id,
        originalValue: amtRes.match.original,
        currentValue: amtRes.match.replaced,
        prefix: amtRes.match.prefix,
      });
    }

    if (nextText !== origText) {
      regionTextUpdates.set(item.region.id, nextText);
    }
  }

  return {
    extracted: { dates, times, amounts },
    regionTextUpdates,
  };
}

/**
 * Derive current live Date, Time, and Amount summaries directly from active region text
 * (comparing against original OCR text for before/after provenance).
 */
export function extractCurrentSmartFields(
  regions: RegionTextLike[]
): ExtractedSmartFields {
  const dates: DetectedFieldItem[] = [];
  const times: DetectedFieldItem[] = [];
  const amounts: DetectedFieldItem[] = [];
  const dummyDate = new Date(2026, 0, 1, 12, 0, 0);
  const hasExplicitAmount = regions.some(
    (r) => findAmountMatchInText(r.region.text, false) !== null
  );

  for (const item of regions) {
    const origDates = replaceDatesWithSystemDate(item.region.text, dummyDate).matches;
    const curDates = replaceDatesWithSystemDate(item.text, dummyDate).matches;
    curDates.forEach((m, idx) => {
      dates.push({
        kind: "date",
        regionId: item.region.id,
        originalValue: origDates[idx]?.original ?? m.original,
        currentValue: m.original,
        prefix: "",
      });
    });

    const origTimes = replaceTimesWithSystemTime(item.region.text, dummyDate).matches;
    const curTimes = replaceTimesWithSystemTime(item.text, dummyDate).matches;
    curTimes.forEach((m, idx) => {
      times.push({
        kind: "time",
        regionId: item.region.id,
        originalValue: origTimes[idx]?.original ?? m.original,
        currentValue: m.original,
        prefix: "",
      });
    });

    const origAmt = findAmountMatchInText(item.region.text, !hasExplicitAmount);
    const curAmt = findAmountMatchInText(item.text, !hasExplicitAmount);
    if (curAmt) {
      amounts.push({
        kind: "amount",
        regionId: item.region.id,
        originalValue: origAmt?.originalAmount ?? curAmt.originalAmount,
        currentValue: curAmt.originalAmount,
        prefix: curAmt.prefix,
      });
    }
  }

  return { dates, times, amounts };
}
