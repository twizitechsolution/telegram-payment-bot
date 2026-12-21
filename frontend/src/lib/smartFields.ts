export type SmartFieldKind = "date" | "time" | "amount" | "name";

export interface DetectedFieldItem {
  kind: SmartFieldKind;
  regionId: string;
  originalValue: string;
  currentValue: string;
  prefix: string;
  roleLabel?: string;
}

export interface ExtractedSmartFields {
  dates: DetectedFieldItem[];
  times: DetectedFieldItem[];
  amounts: DetectedFieldItem[];
  names?: DetectedFieldItem[];
  linkedWithdrawal?: boolean;
}

const RECIPIENT_NAMES = [
  "Aman", "Rohit", "Priya", "Vikas", "Sneha", "Arjun", "Neha", "Deepak",
  "Pooja", "Karan", "Anjali", "Rohan", "Nisha", "Suresh", "Kavita", "Amit",
  "Manish", "Ritu", "Sandeep", "Meena", "Aakash", "Divya", "Harsh", "Komal",
  "Nitin", "Payal", "Rahul", "Simran", "Tarun", "Yash", "Abhishek", "Aditi",
  "Ajay", "Akash", "Alok", "Ananya", "Anil", "Ankita", "Ankur", "Anu",
  "Archana", "Arvind", "Asha", "Ashish", "Ayush", "Bhavna", "Chetan", "Darshan",
  "Deepika", "Dev", "Dheeraj", "Dinesh", "Ekta", "Gaurav", "Geeta", "Gopal",
  "Hemant", "Hitesh", "Isha", "Jatin", "Jyoti", "Kajal", "Kamal", "Kapil",
  "Kartik", "Kiran", "Kishore", "Kunal", "Lakshmi", "Lokesh", "Madhu", "Mahesh",
  "Mamta", "Manoj", "Mayank", "Mohit", "Mukesh", "Nandini", "Naveen", "Neelam",
  "Nikhil", "Nirmal", "Pankaj", "Paras", "Pawan", "Pradeep", "Prakash", "Pranav",
  "Prashant", "Pratik", "Preeti", "Puneet", "Rachna", "Rajesh", "Rakesh", "Ramesh",
  "Rani", "Ravi", "Rekha", "Rishabh", "Ritika", "Sachin", "Sagar", "Sahil",
  "Sameer", "Sanjay", "Santosh", "Sapna", "Sarita", "Saurabh", "Seema", "Shalini",
  "Shankar", "Shivam", "Shruti", "Shubham", "Sonal", "Sonu", "Sumit", "Sunil",
  "Sunita", "Suraj", "Swati", "Tanvi", "Tushar", "Umesh", "Varun", "Vijay",
  "Vinay", "Vinod", "Vishal", "Vivek", "Yogesh",
];
let nameDeck: string[] = [];
let lastPickedName = "";
const RECIPIENT_TO_RE = /^\s*(To\s*:?\s*)([A-Za-z][A-Za-z .'-]{1,28})\s*$/i;
const NON_NAME_WORDS = new Set([
  "account", "acc", "ac", "bank", "imps", "neft", "rtgs", "upi",
  "wallet", "merchant", "user", "customer", "self", "beneficiary",
  "pay", "payment", "paytm", "phonepe", "gpay", "card",
]);

export function replaceRecipientName(
  text: string,
  rng: () => number = Math.random
): { nextText: string; match: { prefix: string; original: string; replaced: string } | null } {
  const m = RECIPIENT_TO_RE.exec(text);
  if (!m) return { nextText: text, match: null };
  const prefix = m[1];
  const origName = m[2].trim();
  if (!prefix.includes(":") && origName.split(/\s+/).length > 2) {
    return { nextText: text, match: null };
  }
  const words = origName.toLowerCase().split(/\s+/).map((w) => w.replace(/[.,]/g, ""));
  if (words.some((w) => NON_NAME_WORDS.has(w))) {
    return { nextText: text, match: null };
  }
  if (nameDeck.length === 0) {
    nameDeck = [...RECIPIENT_NAMES];
    for (let i = nameDeck.length - 1; i > 0; i--) {
      const j = Math.floor(rng() * (i + 1));
      [nameDeck[i], nameDeck[j]] = [nameDeck[j], nameDeck[i]];
    }
    if (nameDeck.length > 1 && lastPickedName && nameDeck[0].toLowerCase() === lastPickedName.toLowerCase()) {
      [nameDeck[0], nameDeck[nameDeck.length - 1]] = [nameDeck[nameDeck.length - 1], nameDeck[0]];
    }
  }
  let pickIdx = 0;
  for (let i = 0; i < nameDeck.length; i++) {
    const c = nameDeck[i].toLowerCase();
    if (c !== origName.toLowerCase() && c !== lastPickedName.toLowerCase()) {
      pickIdx = i;
      break;
    }
  }
  const [newName] = nameDeck.splice(pickIdx, 1);
  lastPickedName = newName;
  return {
    nextText: `${prefix}${newName}`,
    match: { prefix: prefix.trim(), original: origName, replaced: newName },
  };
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
        } else if (intPartDigits.length >= 5) {
          // Keep all generated amounts strictly below 50,000
          out += String(1 + Math.floor(rng() * 4));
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
  /(?<![A-Za-z0-9])(\d{1,2})(?:st|nd|rd|th)?([\s-]*)(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t|tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)(?:([\s,]+)'?(\d{2,4})|()(19\d{2}|20\d{2}))?(?![\d])(?=\b|(?:at|on)(?:[\s\d]|$))/gi;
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
      (full, dStr, sep1, mWord, sep2a, yStrA, sep2b, yStrB) => {
        const sep2 = sep2a ?? sep2b ?? "";
        const yStr = yStrA ?? yStrB;
        if (!sep1 && mWord[0] !== mWord[0].toUpperCase()) return full;
        const idx = MONTH_INDEX[mWord.toLowerCase()];
        if (idx === undefined || Number(dStr) < 1 || Number(dStr) > 31) return full;
        const dd = dStr.length === 2 ? pad2(dayNum) : String(dayNum);
        const targetMonth =
          mWord.length > 4 ? MONTHS_FULL[now.getMonth()] : MONTHS_SHORT[now.getMonth()];
        const styledMonth = matchMonthCasing(mWord, targetMonth);
        const outSep2 = sep2 || " ";
        const ySuffix = yStr ? `${outSep2}${yStr.length === 4 ? yearFull : yearShort}` : "";
        const outSep1 = sep1 || " ";
        const replaced = `${dd}${outSep1}${styledMonth}${ySuffix}`;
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

const OCR_CLOCK_DIGIT_MAP: Record<string, string> = {
  l: "1",
  I: "1",
  "|": "1",
  O: "0",
  o: "0",
  D: "0",
  Q: "0",
  g: "9",
  q: "9",
  S: "5",
  s: "5",
  B: "8",
  b: "6",
  Z: "2",
  z: "2",
};

function decodeOcrClockDigits(raw: string): string {
  return raw.replace(/[lI|OoDQgqSsBbzZ]/g, (ch) => OCR_CLOCK_DIGIT_MAP[ch] ?? ch);
}

// Match 12h times including OCR-degraded separators (11.09 AM / 11:09.AM / 11 :09 AM / 11D9AM / l1:O9 AN)
const CLOCK_12H_RE =
  /(?:(?<=[^A-Za-z]at)|(?<=[^A-Za-z]on)|(?<![A-Za-z0-9]))([0-9lI|OoDQgq]{1,2})(?:\s*([:.;,])\s*([0-9lI|OoDQgqSsBbzZ]{2})(?:\s*[:.;]\s*([0-9lI|OoDQgqSsBbzZ]{2}))?|\s([0-9lI|OoDQgqSsBbzZ]{2})|([0-9lI|OoDQgqSsBbzZ]{2}))([\s.,_-]*)(a\.?\s*[mn]\.?|p\.?\s*[mn]\.?|am|pm|4m)\b/gi;
const CLOCK_24H_RE =
  /(?:(?<=[^A-Za-z]at)|(?<=[^A-Za-z]on)|(?<![.\d:A-Za-z]))([01]?\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?(?![\s.,_-]*(?:a\.?\s*[mn]\.?|p\.?\s*[mn]\.?|am|pm|4m)\b|[.\d])/gi;
const DATE_AT_CLOCK_FALLBACK_RE =
  /(?<=\b(?:at|on)\s)([0-2lI|OoDQgqSsBbzZ]{1,2})([:.;,\s]?)([0-5lI|OoDQgqSsBbzZ][0-9lI|OoDQgqSsBbzZ])(?:[:.;]([0-9lI|OoDQgqSsBbzZ]{2}))?\b/gi;
const RELATIVE_TIMING_RE =
  /(?:(?<=[·•|]\s*)|^)\b(Just\s+now|Now|\d{1,2}\s*(?:m|min|mins|hr|hrs|h)(?:\s+ago)?)\b(?=\s*(?:$|[·•|]))/gi;

function isValid12hMatch(
  hStr: string,
  sepChar: string | undefined,
  mToken: string,
  sStr: string | undefined,
  mer: string
): boolean {
  const hDec = decodeOcrClockDigits(hStr);
  const mDec = decodeOcrClockDigits(mToken);
  if (!/^\d{1,2}$/.test(hDec) || Number(hDec) < 1 || Number(hDec) > 12) return false;
  if (!/^\d{2}$/.test(mDec) || Number(mDec) < 0 || Number(mDec) > 59) return false;
  if (sStr) {
    const sDec = decodeOcrClockDigits(sStr);
    if (!/^\d{2}$/.test(sDec) || Number(sDec) < 0 || Number(sDec) > 59) return false;
  }
  const merLow = mer.toLowerCase();
  if ((merLow.includes("n") || merLow.includes("4")) && sepChar !== ":") {
    return false;
  }
  return true;
}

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
    let m12: RegExpExecArray | null;
    while ((m12 = CLOCK_12H_RE.exec(raw)) !== null) {
      const mTok = m12[3] ?? m12[5] ?? m12[6] ?? "";
      if (isValid12hMatch(m12[1], m12[2], mTok, m12[4], m12[8])) {
        hasExplicitAmPm = true;
        break;
      }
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
  clockMode: ClockMode = "24h",
  hasDateContext = false
): { nextText: string; matches: Array<{ original: string; replaced: string }> } {
  const h24 = now.getHours();
  const h12 = h24 % 12 || 12;
  const mm = pad2(now.getMinutes());
  const ss = pad2(now.getSeconds());
  const matches: Array<{ original: string; replaced: string }> = [];

  let updated = text.replace(
    CLOCK_12H_RE,
    (full, hStr, sepChar, mStr, sStr, spaceM, compactM, gap, mer) => {
      const mTok = mStr ?? spaceM ?? compactM ?? "";
      if (!isValid12hMatch(hStr, sepChar, mTok, sStr, mer)) {
        return full;
      }
      const hour = hStr.length === 2 ? pad2(h12) : String(h12);
      const secPart = sStr ? `:${ss}` : "";
      const ampmRaw = h24 >= 12 ? "PM" : "AM";
      let ampm = mer === mer.toLowerCase() ? ampmRaw.toLowerCase() : ampmRaw;
      if (mer.includes(".")) {
        ampm = h24 >= 12 ? "p.m." : "a.m.";
        if (mer === mer.toUpperCase()) ampm = ampm.toUpperCase();
      }
      const effectiveGap = (gap === "" || gap === " ") && sepChar === ":" ? gap : " ";
      const replaced = `${hour}:${mm}${secPart}${effectiveGap}${ampm}`;
      matches.push({ original: full, replaced });
      return replaced;
    }
  );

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

  if (matches.length === 0 && hasDateContext) {
    updated = updated.replace(
      DATE_AT_CLOCK_FALLBACK_RE,
      (full, hStr, sepChar, mStr, sStr) => {
        const hDec = decodeOcrClockDigits(hStr);
        const mDec = decodeOcrClockDigits(mStr);
        if (!/^\d{1,2}$/.test(hDec) || !/^\d{2}$/.test(mDec)) return full;
        const hNum = Number(hDec);
        const mNum = Number(mDec);
        if (hNum < 0 || hNum > 23 || mNum < 0 || mNum > 59) return full;
        if (sStr) {
          const sDec = decodeOcrClockDigits(sStr);
          if (!/^\d{2}$/.test(sDec) || Number(sDec) < 0 || Number(sDec) > 59) return full;
        }
        if (!sepChar && hStr.length + mStr.length !== 3 && hStr.length + mStr.length !== 4) {
          return full;
        }
        const targetHour = clockMode === "12h" ? h12 : h24;
        const hour = hStr.length === 2 ? pad2(targetHour) : String(targetHour);
        const secPart = sStr ? `:${ss}` : "";
        const replaced = `${hour}:${mm}${secPart}`;
        matches.push({ original: full, replaced });
        return replaced;
      }
    );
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
  /((?:[-+]?\s*)?(?:₹|Rs\.?|INR|USD|EUR|GBP|\$|€|£)\s*[-+]?\s*)([\d,]+(?:\.\d{1,2})?)(?![A-Za-z])/gi;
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
  region: {
    id: string;
    text: string;
    x?: number;
    y?: number;
    width?: number;
    height?: number;
  };
  text: string;
}

const BANK_WITHDRAWAL_LABEL_RE = /\bbank\s*withdrawal\b/i;
const REQUESTED_LABEL_RE = /^\s*requested(?:\s+amount)?\s*:?\s*$/i;
const FEE_LABEL_RE = /\bfee(?:s)?\s*(?:\(\s*(\d+(?:\.\d+)?)\s*%\s*\))?/i;
const CREDITED_LABEL_RE = /^\s*(?:net\s+)?credit(?:ed)?(?:\s+amount)?\s*:?\s*$/i;

export type WithdrawalRoleKey = "primary" | "requested" | "fee" | "credited";

interface BreakdownAmtEntry {
  idx: number;
  id: string;
  origText: string;
  curText: string;
  origMatch: NonNullable<ReturnType<typeof findAmountMatchInText>>;
  cents: number;
  hasCoords: boolean;
  x: number;
  y: number;
  w: number;
  h: number;
  cx: number;
  cy: number;
}

export interface WithdrawalBreakdown {
  feeRate: number;
  roles: Partial<Record<WithdrawalRoleKey, BreakdownAmtEntry>> & {
    requested: BreakdownAmtEntry;
  };
  roleByRegionId: Map<string, WithdrawalRoleKey>;
  roleLabels: Record<WithdrawalRoleKey, string>;
}

export function parseAmountCents(numStr: string): number | null {
  const clean = numStr.replace(/,/g, "").trim();
  if (!clean) return null;
  const parsed = Number(clean);
  if (!Number.isFinite(parsed)) return null;
  return Math.round(parsed * 100);
}

export function formatAmountCents(
  cents: number,
  template: string,
  prefix = "",
  forceDecimals = true
): string {
  const absCents = Math.abs(Math.round(cents));
  const whole = Math.floor(absCents / 100);
  const frac = absCents % 100;
  const useComma = template.includes(",");
  const pLower = prefix.toLowerCase();
  const isInr =
    prefix.includes("₹") ||
    pLower.includes("rs") ||
    pLower.includes("inr") ||
    /\d+,\d{2},\d{3}/.test(template);

  const rawWhole = String(whole);
  let wholeStr = rawWhole;
  if (useComma && rawWhole.length > 3) {
    if (isInr) {
      const head = rawWhole.slice(0, -3);
      const tail = rawWhole.slice(-3);
      wholeStr = `${head.replace(/\B(?=(\d{2})+(?!\d))/g, ",")},${tail}`;
    } else {
      wholeStr = whole.toLocaleString("en-US");
    }
  }

  const hadDot = template.includes(".");
  if (hadDot || forceDecimals || frac !== 0) {
    return `${wholeStr}.${String(frac).padStart(2, "0")}`;
  }
  return wholeStr;
}

const AMOUNT_BUCKETS: ReadonlyArray<[number, number]> = [
  [500, 2999],
  [3000, 7999],
  [8000, 14999],
  [15000, 24999],
  [25000, 34999],
  [35000, 49999],
];

function generateLinkedWithdrawalCents(
  origReqStr: string,
  _origCredStr: string | null,
  _feeRate: number,
  rng: () => number = Math.random
): number {
  const origCents = parseAmountCents(origReqStr) ?? 3594700;
  const preserveWholeRupees =
    !origReqStr.includes(".") || origReqStr.endsWith(".00");
  for (let attempt = 0; attempt < 12; attempt++) {
    const [lo, hi] =
      AMOUNT_BUCKETS[Math.floor(rng() * AMOUNT_BUCKETS.length)] ?? AMOUNT_BUCKETS[2];
    const whole = lo + Math.floor(rng() * (hi - lo + 1));
    const frac = preserveWholeRupees ? 0 : Math.floor(rng() * 100);
    const cents = whole * 100 + frac;
    if (cents !== origCents) return cents;
  }
  return origCents >= 50000 && origCents < 5000000 ? origCents : 1250000;
}

export function detectWithdrawalBreakdown(
  regions: RegionTextLike[]
): WithdrawalBreakdown | null {
  const amtEntries: BreakdownAmtEntry[] = [];
  regions.forEach((item, idx) => {
    const match = findAmountMatchInText(item.region.text, true);
    if (!match) return;
    const cents = parseAmountCents(match.originalAmount);
    if (cents === null || cents <= 0) return;
    const hasCoords =
      typeof item.region.x === "number" && typeof item.region.y === "number";
    const x = item.region.x ?? 0;
    const y = item.region.y ?? 0;
    const w = item.region.width ?? 0;
    const h = item.region.height ?? 0;
    amtEntries.push({
      idx,
      id: item.region.id,
      origText: item.region.text,
      curText: item.text,
      origMatch: match,
      cents,
      hasCoords,
      x,
      y,
      w,
      h,
      cx: x + w / 2,
      cy: y + h / 2,
    });
  });

  if (amtEntries.length < 2) return null;

  interface LabelBox {
    idx: number;
    hasCoords: boolean;
    x: number;
    y: number;
    w: number;
    h: number;
    cx: number;
    cy: number;
  }
  let reqLbl: LabelBox | null = null;
  let feeLbl: LabelBox | null = null;
  let credLbl: LabelBox | null = null;
  let bankLbl: LabelBox | null = null;
  let feeRate = 10;

  regions.forEach((item, idx) => {
    const txt = item.region.text.trim();
    if (!txt) return;
    const hasCoords =
      typeof item.region.x === "number" && typeof item.region.y === "number";
    const x = item.region.x ?? 0;
    const y = item.region.y ?? 0;
    const w = item.region.width ?? 0;
    const h = item.region.height ?? 0;
    const info: LabelBox = { idx, hasCoords, x, y, w, h, cx: x + w / 2, cy: y + h / 2 };

    if (!reqLbl && REQUESTED_LABEL_RE.test(txt)) {
      reqLbl = info;
    } else if (!feeLbl) {
      const fm = FEE_LABEL_RE.exec(txt);
      if (fm && txt.length <= 24) {
        feeLbl = info;
        if (fm[1]) {
          const parsed = Number(fm[1]);
          if (Number.isFinite(parsed) && parsed > 0 && parsed < 100) {
            feeRate = parsed;
          }
        }
      }
    }
    if (!credLbl && CREDITED_LABEL_RE.test(txt)) {
      credLbl = info;
    }
    if (
      !bankLbl &&
      BANK_WITHDRAWAL_LABEL_RE.test(txt) &&
      !txt.toLowerCase().includes("via")
    ) {
      bankLbl = info;
    }
  });

  if (!reqLbl && !feeLbl && !credLbl) return null;

  const pickBelow = (
    lbl: LabelBox | null,
    exclude: Set<string>
  ): BreakdownAmtEntry | null => {
    if (!lbl) return null;
    if (lbl.hasCoords) {
      // First check same horizontal row to the right (Withdrawal History layout)
      const rowCands: Array<{ score: number; entry: BreakdownAmtEntry }> = [];
      for (const a of amtEntries) {
        if (exclude.has(a.id) || !a.hasCoords) continue;
        const maxH = Math.max(lbl.h, a.h, 16);
        if (Math.abs(a.cy - lbl.cy) <= maxH * 0.65 && a.x > lbl.x) {
          rowCands.push({
            score: Math.abs(a.cy - lbl.cy) + a.x * 0.005,
            entry: a,
          });
        }
      }
      if (rowCands.length > 0) {
        rowCands.sort((a, b) => a.score - b.score);
        return rowCands[0].entry;
      }

      const cands: Array<{ score: number; entry: BreakdownAmtEntry }> = [];
      for (const a of amtEntries) {
        if (exclude.has(a.id) || !a.hasCoords) continue;
        const dy = a.y - lbl.y;
        const maxH = Math.max(lbl.h, a.h, 16);
        if (dy < -maxH * 0.25 || dy > maxH * 4.5) continue;
        const dx = Math.min(Math.abs(a.cx - lbl.cx), Math.abs(a.x - lbl.x));
        const tolX = Math.max(lbl.w, a.w, 80) * 1.15;
        if (dx <= tolX) {
          cands.push({ score: Math.abs(dy) + dx * 0.5, entry: a });
        }
      }
      if (cands.length > 0) {
        cands.sort((a, b) => a.score - b.score);
        return cands[0].entry;
      }
    }
    return (
      amtEntries.find(
        (a) => !exclude.has(a.id) && a.idx > lbl.idx && a.idx - lbl.idx <= 5
      ) ?? null
    );
  };

  const used = new Set<string>();
  const reqEntry = pickBelow(reqLbl, used);
  if (reqEntry) used.add(reqEntry.id);
  const feeEntry = pickBelow(feeLbl, used);
  if (feeEntry) used.add(feeEntry.id);
  let credEntry = pickBelow(credLbl, used);
  if (credEntry) used.add(credEntry.id);

  if (!reqEntry || (!feeEntry && !credEntry)) return null;

  let primaryEntry: BreakdownAmtEntry | null = null;
  if (bankLbl && (bankLbl as LabelBox).hasCoords) {
    const b = bankLbl as LabelBox;
    const rowCands: Array<{ score: number; entry: BreakdownAmtEntry }> = [];
    for (const a of amtEntries) {
      if (used.has(a.id) || !a.hasCoords) continue;
      const maxH = Math.max(b.h, a.h, 16);
      if (Math.abs(a.cy - b.cy) <= maxH * 1.35 && a.x > b.x) {
        rowCands.push({
          score: Math.abs(a.cy - b.cy) + a.x * 0.01,
          entry: a,
        });
      }
    }
    if (rowCands.length > 0) {
      rowCands.sort((a, b) => a.score - b.score);
      primaryEntry = rowCands[0].entry;
      used.add(primaryEntry.id);
    }
  }
  if (!primaryEntry) {
    primaryEntry =
      amtEntries.find(
        (a) => !used.has(a.id) && Math.abs(a.cents - reqEntry.cents) <= 1
      ) ?? null;
    if (primaryEntry) used.add(primaryEntry.id);
  }
  // Withdrawal History layout: top big amount above "To: <Name>" is the final NET CREDITED amount
  if (!credEntry && feeEntry) {
    const expectedNet = reqEntry.cents - feeEntry.cents;
    credEntry =
      amtEntries.find(
        (a) => !used.has(a.id) && Math.abs(a.cents - expectedNet) <= 200
      ) ?? null;
    if (credEntry) {
      used.add(credEntry.id);
    } else if (!primaryEntry && reqEntry.hasCoords) {
      const aboveCands = amtEntries
        .filter((a) => !used.has(a.id) && a.hasCoords && a.y < reqEntry.y)
        .sort((a, b) => a.y - b.y);
      if (aboveCands.length > 0) {
        credEntry = aboveCands[0];
        used.add(credEntry.id);
      }
    }
  }

  const roles: WithdrawalBreakdown["roles"] = { requested: reqEntry };
  const roleByRegionId = new Map<string, WithdrawalRoleKey>([
    [reqEntry.id, "requested"],
  ]);
  if (primaryEntry) {
    roles.primary = primaryEntry;
    roleByRegionId.set(primaryEntry.id, "primary");
  }
  if (feeEntry) {
    roles.fee = feeEntry;
    roleByRegionId.set(feeEntry.id, "fee");
  }
  if (credEntry) {
    roles.credited = credEntry;
    roleByRegionId.set(credEntry.id, "credited");
  }

  const roleLabels: Record<WithdrawalRoleKey, string> = {
    primary: "Bank Withdrawal",
    requested: "Requested",
    fee: `Fee (${feeRate}%)`,
    credited: "Credited",
  };

  return { feeRate, roles, roleByRegionId, roleLabels };
}

export function computeLinkedWithdrawalUpdates(
  regions: RegionTextLike[],
  opts: {
    useCurrentText?: boolean;
    reqCents?: number;
    editedRegionId?: string;
    editedText?: string;
    rng?: () => number;
  } = {}
): {
  breakdown: WithdrawalBreakdown;
  updates: Map<string, string>;
  metaByRegionId: Map<
    string,
    { prefix: string; original: string; current: string; roleLabel: string }
  >;
} | null {
  const breakdown = detectWithdrawalBreakdown(regions);
  if (!breakdown) return null;

  let nextReqCents: number | null =
    typeof opts.reqCents === "number" ? opts.reqCents : null;

  if (nextReqCents === null && opts.editedRegionId && opts.editedText !== undefined) {
    const editedRole = breakdown.roleByRegionId.get(opts.editedRegionId);
    if (editedRole !== "primary" && editedRole !== "requested") {
      return null;
    }
    const found = findAmountMatchInText(opts.editedText, true);
    if (!found) return null;
    const parsed = parseAmountCents(found.originalAmount);
    if (parsed === null || parsed <= 0) return null;
    nextReqCents = parsed;
  }

  if (nextReqCents === null) {
    const anchor = breakdown.roles.primary ?? breakdown.roles.requested;
    const cred = breakdown.roles.credited ?? null;
    nextReqCents = generateLinkedWithdrawalCents(
      anchor.origMatch.originalAmount,
      cred ? cred.origMatch.originalAmount : null,
      breakdown.feeRate,
      opts.rng ?? Math.random
    );
  }

  const feeCents = Math.round((nextReqCents * breakdown.feeRate) / 100);
  const credCents = Math.max(0, nextReqCents - feeCents);
  const centsByRole: Record<WithdrawalRoleKey, number> = {
    primary: nextReqCents,
    requested: nextReqCents,
    fee: feeCents,
    credited: credCents,
  };

  const updates = new Map<string, string>();
  const metaByRegionId = new Map<
    string,
    { prefix: string; original: string; current: string; roleLabel: string }
  >();

  for (const rkey of ["primary", "requested", "fee", "credited"] as const) {
    const entry = breakdown.roles[rkey];
    if (!entry) continue;
    const srcText =
      opts.editedRegionId === entry.id && opts.editedText !== undefined
        ? opts.editedText
        : opts.useCurrentText
          ? entry.curText
          : entry.origText;
    const found = findAmountMatchInText(srcText, true) ?? entry.origMatch;
    const formatted = formatAmountCents(
      centsByRole[rkey],
      entry.origMatch.originalAmount,
      found.prefix,
      entry.origMatch.originalAmount.includes(".")
    );
    if (opts.editedRegionId !== entry.id) {
      updates.set(
        entry.id,
        srcText.slice(0, found.startIndex) + formatted + srcText.slice(found.endIndex)
      );
    }
    metaByRegionId.set(entry.id, {
      prefix: found.prefix,
      original: entry.origMatch.originalAmount,
      current: formatted,
      roleLabel: breakdown.roleLabels[rkey],
    });
  }

  return { breakdown, updates, metaByRegionId };
}

const BALANCE_CONTEXT_RE =
  /\b(?:aval\.?\s*bal(?:ance)?|avl\.?\s*bal(?:ance)?|available\s+bal(?:ance)?|closing\s+bal(?:ance)?|curr(?:ent)?\s+bal(?:ance)?|total\s+bal(?:ance)?|bal(?:ance)?)\b/i;
const TX_CREDITED_CONTEXT_RE =
  /\b(?:credited|credit|received|transferred|paid|deposited|payout|withdrawal|sent)\b/i;

function generateBalanceGreaterThanCents(
  minCents: number,
  templateStr: string,
  rng: () => number = Math.random
): number {
  const base = Math.max(0, Math.round(minCents));
  const preserveWhole = !templateStr.includes(".") || templateStr.endsWith(".00");
  const maxCapCents = preserveWhole ? 4999900 : 4999999;
  if (base < maxCapCents - 1000) {
    const headroomWhole = Math.floor((maxCapCents - base) / 100);
    const minExtraWhole = Math.min(
      Math.max(150, Math.floor((base * 0.08) / 100)),
      Math.max(1, Math.floor(headroomWhole / 2))
    );
    const extraWhole =
      Math.max(1, minExtraWhole) +
      Math.floor(rng() * Math.max(1, Math.max(1, headroomWhole) - Math.max(1, minExtraWhole) + 1));
    const extraFrac = preserveWhole ? 0 : Math.floor(rng() * 100);
    let cand = base + extraWhole * 100 + extraFrac;
    if (cand >= 5000000) cand = base + extraWhole * 100;
    return cand > base && cand < 5000000 ? cand : Math.min(maxCapCents, base + 50000);
  }

  const minExtra = Math.max(15000, Math.round(base * 0.08));
  const maxExtra = Math.max(minExtra + 50000, Math.round(Math.max(base, 100000) * 0.75));
  const minWhole = Math.max(1, Math.floor(minExtra / 100));
  const maxWhole = Math.max(minWhole + 1, Math.floor(maxExtra / 100));
  const extraWhole = minWhole + Math.floor(rng() * (maxWhole - minWhole + 1));
  const extraFrac = preserveWhole ? 0 : Math.floor(rng() * 100);
  const cand = base + extraWhole * 100 + extraFrac;
  return cand > base ? cand : base + 50000;
}

export interface WithdrawalProofRoles {
  txTargetId: string | null;
  duplicateTxIds: Set<string>;
  balanceIds: Set<string>;
}

export function detectWithdrawalProofRoles(
  regions: RegionTextLike[],
  allowStandaloneDecimal: boolean
): WithdrawalProofRoles {
  const amtEntries: Array<{
    idx: number;
    id: string;
    origAmount: string;
    isBalance: boolean;
    isTxHint: boolean;
  }> = [];

  regions.forEach((item, idx) => {
    const txt = item.region.text;
    const found = findAmountMatchInText(txt, allowStandaloneDecimal);
    if (!found) return;
    const prevTxt = idx > 0 ? regions[idx - 1].region.text : "";
    const isBalance =
      BALANCE_CONTEXT_RE.test(txt) || BALANCE_CONTEXT_RE.test(prevTxt);
    const isTxHint =
      !isBalance &&
      (TX_CREDITED_CONTEXT_RE.test(txt) || TX_CREDITED_CONTEXT_RE.test(prevTxt));
    amtEntries.push({
      idx,
      id: item.region.id,
      origAmount: found.originalAmount,
      isBalance,
      isTxHint,
    });
  });

  const nonBal = amtEntries.filter((e) => !e.isBalance);
  const txTarget =
    nonBal.find((e) => e.isTxHint) ?? nonBal[0] ?? amtEntries[0] ?? null;
  const txOrigCents = txTarget ? parseAmountCents(txTarget.origAmount) : null;

  const balanceIds = new Set<string>(
    amtEntries
      .filter((e) => e.isBalance && (!txTarget || e.id !== txTarget.id))
      .map((e) => e.id)
  );
  const duplicateTxIds = new Set<string>(
    nonBal
      .filter((e) => {
        if (!txTarget || e.id === txTarget.id || txOrigCents === null) return false;
        const c = parseAmountCents(e.origAmount);
        return c !== null && Math.floor(c / 100) === Math.floor(txOrigCents / 100);
      })
      .map((e) => e.id)
  );
  return {
    txTargetId: txTarget?.id ?? null,
    duplicateTxIds,
    balanceIds,
  };
}

export function extractCreditedCentsFromRegions(
  regions: RegionTextLike[]
): number | null {
  const extracted = extractCurrentSmartFields(regions);
  const credItem =
    extracted.amounts.find((a) => a.roleLabel?.toLowerCase() === "credited") ??
    extracted.amounts[extracted.amounts.length - 1];
  if (!credItem) return null;
  return parseAmountCents(credItem.currentValue);
}

export function applyCreditedOverrideToWithdrawalRegions(
  regions: RegionTextLike[],
  creditedCents: number,
  rng: () => number = Math.random
): Map<string, string> {
  const hasExplicitAmount = regions.some(
    (r) => findAmountMatchInText(r.region.text, false) !== null
  );
  const proofRoles = detectWithdrawalProofRoles(regions, !hasExplicitAmount);
  const updates = new Map<string, string>();

  for (const item of regions) {
    const rid = item.region.id;
    const cur = item.text;
    const found = findAmountMatchInText(cur, !hasExplicitAmount);
    if (!found) continue;

    if (rid === proofRoles.txTargetId || proofRoles.duplicateTxIds.has(rid)) {
      const hasDec = found.originalAmount.includes(".");
      const targetCents =
        rid === proofRoles.txTargetId || hasDec
          ? creditedCents
          : Math.round(creditedCents / 100) * 100;
      const nextNum = formatAmountCents(
        targetCents,
        found.originalAmount,
        found.prefix,
        hasDec
      );
      const nextText =
        cur.slice(0, found.startIndex) + nextNum + cur.slice(found.endIndex);
      if (nextText !== cur) updates.set(rid, nextText);
    } else if (proofRoles.balanceIds.has(rid)) {
      const balCents = generateBalanceGreaterThanCents(
        creditedCents,
        found.originalAmount,
        rng
      );
      const nextBal = formatAmountCents(
        balCents,
        found.originalAmount,
        found.prefix,
        found.originalAmount.includes(".")
      );
      const nextText =
        cur.slice(0, found.startIndex) + nextBal + cur.slice(found.endIndex);
      if (nextText !== cur) updates.set(rid, nextText);
    }
  }
  return updates;
}

/**
 * Inspect original OCR regions for Date, Time, and Amount fields and compute live
 * updated values (today's date, current system time, random same-digit amount + 10% fee math).
 */
export function buildSmartFieldPlan(
  regions: RegionTextLike[],
  now: Date = new Date(),
  rng: () => number = Math.random,
  overrideCreditedCents: number | null = null
): {
  extracted: ExtractedSmartFields;
  regionTextUpdates: Map<string, string>;
} {
  const dates: DetectedFieldItem[] = [];
  const times: DetectedFieldItem[] = [];
  const amounts: DetectedFieldItem[] = [];
  const names: DetectedFieldItem[] = [];
  const regionTextUpdates = new Map<string, string>();
  const clockMode = detectDocumentClockMode(regions.map((r) => r.region.text));
  const hasExplicitAmount = regions.some(
    (r) => findAmountMatchInText(r.region.text, false) !== null
  );
  const linkedPlan =
    overrideCreditedCents === null
      ? computeLinkedWithdrawalUpdates(regions, { rng })
      : null;
  const proofRoles =
    overrideCreditedCents !== null
      ? detectWithdrawalProofRoles(regions, !hasExplicitAmount)
      : { txTargetId: null, duplicateTxIds: new Set<string>(), balanceIds: new Set<string>() };

  for (const item of regions) {
    const origText = item.region.text;
    let nextText = origText;

    const nameRes = replaceRecipientName(nextText, rng);
    if (nameRes.match) {
      nextText = nameRes.nextText;
      names.push({
        kind: "name",
        regionId: item.region.id,
        originalValue: nameRes.match.original,
        currentValue: nameRes.match.replaced,
        prefix: nameRes.match.prefix,
      });
    }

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

    const timeRes = replaceTimesWithSystemTime(
      nextText,
      now,
      clockMode,
      dateRes.matches.length > 0
    );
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

    const linkedMeta = linkedPlan?.metaByRegionId.get(item.region.id);
    if (linkedPlan && linkedMeta) {
      if (dateRes.matches.length === 0 && timeRes.matches.length === 0) {
        nextText = linkedPlan.updates.get(item.region.id) ?? nextText;
      } else {
        const curAmt = findAmountMatchInText(nextText, true);
        if (curAmt) {
          nextText =
            nextText.slice(0, curAmt.startIndex) +
            linkedMeta.current +
            nextText.slice(curAmt.endIndex);
        }
      }
      amounts.push({
        kind: "amount",
        regionId: item.region.id,
        originalValue: linkedMeta.original,
        currentValue: linkedMeta.current,
        prefix: linkedMeta.prefix,
        roleLabel: linkedMeta.roleLabel,
      });
    } else if (
      overrideCreditedCents !== null &&
      (item.region.id === proofRoles.txTargetId ||
        proofRoles.duplicateTxIds.has(item.region.id))
    ) {
      const foundTx = findAmountMatchInText(nextText, !hasExplicitAmount);
      if (foundTx) {
        const hasDec = foundTx.originalAmount.includes(".");
        const targetCents =
          item.region.id === proofRoles.txTargetId || hasDec
            ? overrideCreditedCents
            : Math.round(overrideCreditedCents / 100) * 100;
        const nextNum = formatAmountCents(
          targetCents,
          foundTx.originalAmount,
          foundTx.prefix,
          hasDec
        );
        nextText =
          nextText.slice(0, foundTx.startIndex) +
          nextNum +
          nextText.slice(foundTx.endIndex);
        amounts.push({
          kind: "amount",
          regionId: item.region.id,
          originalValue: foundTx.originalAmount,
          currentValue: nextNum,
          prefix: foundTx.prefix,
          roleLabel: "Credited Match",
        });
      }
    } else if (
      overrideCreditedCents !== null &&
      proofRoles.balanceIds.has(item.region.id)
    ) {
      const foundBal = findAmountMatchInText(nextText, !hasExplicitAmount);
      if (foundBal) {
        const balCents = generateBalanceGreaterThanCents(
          overrideCreditedCents,
          foundBal.originalAmount,
          rng
        );
        const nextBal = formatAmountCents(
          balCents,
          foundBal.originalAmount,
          foundBal.prefix,
          foundBal.originalAmount.includes(".")
        );
        nextText =
          nextText.slice(0, foundBal.startIndex) +
          nextBal +
          nextText.slice(foundBal.endIndex);
        amounts.push({
          kind: "amount",
          regionId: item.region.id,
          originalValue: foundBal.originalAmount,
          currentValue: nextBal,
          prefix: foundBal.prefix,
          roleLabel: "Balance (> Credited)",
        });
      }
    } else {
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
    }

    if (nextText !== origText) {
      nextText = nextText
        .replace(/(\b(?:19|20)\d{2})(at|on)(?=\s*\d{1,2}:)/gi, "$1 $2")
        .replace(/(?<![A-Za-z])(at|on)(\d{1,2}:)/gi, "$1 $2");
      regionTextUpdates.set(item.region.id, nextText);
    }
  }

  // Handle numeric DMY dates wrapped across consecutive lines ("... 15-12-" + "2026 ...")
  for (let i = 0; i < regions.length - 1; i++) {
    const ridA = regions[i].region.id;
    const ridB = regions[i + 1].region.id;
    const origA = regions[i].region.text;
    const origB = regions[i + 1].region.text;
    const mA = /(?<![\d/.-])(\d{1,2})([/.-])(\d{1,2})\2\s*$/.exec(origA);
    const mB = /^(\d{2}|\d{4})(?![\d/.-])/.exec(origB);
    if (!mA || !mB) continue;
    const dVal = Number(mA[1]);
    const sepCh = mA[2];
    const mVal = Number(mA[3]);
    if (!isValidDayMonth(dVal, mVal)) continue;
    const yTok = mB[1];
    const ddStr = mA[1].length === 2 ? pad2(now.getDate()) : String(now.getDate());
    const mmStr = mA[3].length === 2 ? pad2(now.getMonth() + 1) : String(now.getMonth() + 1);
    const yyStr = yTok.length === 4 ? String(now.getFullYear()) : String(now.getFullYear()).slice(-2);
    const curA = regionTextUpdates.get(ridA) ?? origA;
    const curB = regionTextUpdates.get(ridB) ?? origB;
    const updA = curA.replace(
      /(?<![\d/.-])(\d{1,2})([/.-])(\d{1,2})\2(\s*)$/,
      (_, _d, sep, _m, trail) => `${ddStr}${sep}${mmStr}${sep}${trail}`
    );
    const updB = curB.replace(/^(\d{2}|\d{4})(?![\d/.-])/, yyStr);
    if (updA !== curA) regionTextUpdates.set(ridA, updA);
    if (updB !== curB) regionTextUpdates.set(ridB, updB);
    dates.push({
      kind: "date",
      regionId: ridA,
      originalValue: `${mA[1]}${sepCh}${mA[3]}${sepCh}${yTok}`,
      currentValue: `${ddStr}${sepCh}${mmStr}${sepCh}${yyStr}`,
      prefix: "",
    });
  }

  return {
    extracted: {
      dates,
      times,
      amounts,
      names,
      linkedWithdrawal: linkedPlan !== null,
    },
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
  const names: DetectedFieldItem[] = [];
  const dummyDate = new Date(2026, 0, 1, 12, 0, 0);
  const hasExplicitAmount = regions.some(
    (r) => findAmountMatchInText(r.region.text, false) !== null
  );
  const breakdown = detectWithdrawalBreakdown(regions);
  const proofRoles =
    breakdown === null
      ? detectWithdrawalProofRoles(regions, !hasExplicitAmount)
      : { txTargetId: null, balanceIds: new Set<string>() };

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

    const origTimes = replaceTimesWithSystemTime(
      item.region.text,
      dummyDate,
      "24h",
      origDates.length > 0
    ).matches;
    const curTimes = replaceTimesWithSystemTime(
      item.text,
      dummyDate,
      "24h",
      curDates.length > 0
    ).matches;
    curTimes.forEach((m, idx) => {
      times.push({
        kind: "time",
        regionId: item.region.id,
        originalValue: origTimes[idx]?.original ?? m.original,
        currentValue: m.original,
        prefix: "",
      });
    });

    const origName = replaceRecipientName(item.region.text, () => 0).match;
    const curName = replaceRecipientName(item.text, () => 0).match;
    if (curName) {
      names.push({
        kind: "name",
        regionId: item.region.id,
        originalValue: origName?.original ?? curName.original,
        currentValue: curName.original,
        prefix: curName.prefix,
      });
    }

    const origAmt = findAmountMatchInText(item.region.text, !hasExplicitAmount);
    const curAmt = findAmountMatchInText(item.text, !hasExplicitAmount);
    if (curAmt) {
      const rkey = breakdown?.roleByRegionId.get(item.region.id);
      let roleLabel = rkey ? breakdown?.roleLabels[rkey] : undefined;
      if (!roleLabel && item.region.id === proofRoles.txTargetId && proofRoles.balanceIds.size > 0) {
        roleLabel = "Credited";
      } else if (!roleLabel && proofRoles.balanceIds.has(item.region.id)) {
        roleLabel = "Balance (> Credited)";
      }
      amounts.push({
        kind: "amount",
        regionId: item.region.id,
        originalValue: origAmt?.originalAmount ?? curAmt.originalAmount,
        currentValue: curAmt.originalAmount,
        prefix: curAmt.prefix,
        roleLabel,
      });
    }
  }

  return {
    dates,
    times,
    amounts,
    names,
    linkedWithdrawal: breakdown !== null,
  };
}
