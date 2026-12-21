export type CleanupMode =
  | "solid_fill"
  | "stroke_telea"
  | "full_telea"
  | "navier_stokes";

export const CLEANUP_LABELS: Record<CleanupMode, string> = {
  solid_fill: "Solid Fill",
  stroke_telea: "Stroke Telea",
  full_telea: "Full Telea",
  navier_stokes: "Navier-Stokes",
};

export interface OcrPoint {
  x: number;
  y: number;
}

export type FontWeightNumeric = "400" | "500" | "600" | "700";

export interface OcrRegion {
  id: string;
  index: number;
  text: string;
  score: number;
  pos: OcrPoint[];
  x: number;
  y: number;
  width: number;
  height: number;
  posW: number;
  posH: number;
  angle: number;
  center: OcrPoint;
  isManual?: boolean;
  capHeight?: number;
  sizeGroupId?: string;
  inferredFontSize?: number;
  inferredFontWeight?: "normal" | "bold";
  inferredWeightNumeric?: number;
}

export interface ColorCandidate {
  hex: string;
  rgb: [number, number, number];
  count: number;
  ratio: number;
}

export interface PatchRect {
  x: number;
  y: number;
  width: number;
  height: number;
  innerLeft: number;
  innerTop: number;
  innerWidth: number;
  innerHeight: number;
  featherPadding: number;
  angle: number;
}

export interface RegionAnalysis {
  inkBounds?: {
    x: number;
    y: number;
    width: number;
    height: number;
  };
  tightBounds: {
    x: number;
    y: number;
    width: number;
    height: number;
  };
  patchRect: PatchRect;
  otsuThreshold: number;
  isSimpleBg: boolean;
  bgStd: number;
  inkDensity?: number;
  inferredFontSize?: number;
  inferredFontWeight?: "normal" | "bold";
  inferredWeightNumeric?: number;
  fgColors: ColorCandidate[];
  bgColors: ColorCandidate[];
  contrastRatio: number;
  recommendedMode: CleanupMode;
  originalCrop: string;
  candidates: Record<CleanupMode, string>;
}

export interface RegionEditorState {
  region: OcrRegion;
  activated: boolean;
  analyzing: boolean;
  analysis?: RegionAnalysis;
  featheredCandidates?: Record<CleanupMode, string>;
  selectedMode: CleanupMode;
  text: string;
  fillColor: string;
  fontFamily: string;
  fontSize: number;
  charSpacing: number;
  fontWeight: FontWeightNumeric;
  baseLeft: number;
  baseWidth: number;
  fontStyle: "normal" | "italic";
  textAlign: "left" | "center" | "right";
}

export type ScheduleMode = "quota" | "daily" | "interval" | "once";
export type ProcessingMode = "single" | "dual";

export interface QuotaRule {
  startTime: string;
  endTime: string;
  time?: string;
  count: number;
  enabled?: boolean;
  appFile?: string;
}

export interface QuotaRuleProgress {
  ruleKey?: string;
  startTime?: string;
  endTime?: string;
  time: string;
  count: number;
  enabled?: boolean;
  appFile?: string;
  intervalMinutes?: number;
  sent: number;
  remaining: number;
  status: "done" | "active" | "queued" | "passed" | "disabled";
  nextTriggerAt: string | null;
}

export interface PoolItem {
  id: number;
  relPath: string;
  filename: string;
  tag: string;
  usedInLoop: boolean;
}

export interface AutomationRunRecord {
  id: string;
  mode?: ProcessingMode;
  timestamp: string;
  sourceFile: string;
  sourceCategory?: string;
  sourceImageId?: number | null;
  backupOriginalPath: string;
  secondarySourceFile?: string;
  secondarySourceRelPath?: string;
  secondaryImageId?: number | null;
  editedPath: string;
  editedFile: string;
  updatedCount: number;
  dateSummary: string;
  timeSummary: string;
  amountSummary: string;
  creditedCents?: number | null;
  regionOverrides?: Record<string, string>;
  appOverrides?: Record<string, string>;
  withdrawalOverrides?: Record<string, string>;
  telegramStatus: "sent" | "skipped" | "error";
  telegramMessage: string;
  telegramMessageId: number | null;
}

export interface TelegramRecipient {
  userId: string;
  username: string;
  enabled: boolean;
  ready?: boolean;
}

export interface AutomationStatus {
  config: {
    enabled: boolean;
    scheduleMode: ScheduleMode;
    processingMode?: ProcessingMode;
    fixedApplicationFile?: string;
    resolvedFixedAppFile?: string | null;
    triggerTimes: string[];
    intervalMinutes: number;
    runAt: string;
    quotaRules?: QuotaRule[];
    inboxDir: string;
    backupDir: string;
    telegramChatId: string;
    targetUserId: string;
    targetUsername: string;
    recipients?: TelegramRecipient[];
    adminUserIds: string[];
    hasBotToken: boolean;
    botTokenMasked: string;
    autoLoadInUi: boolean;
  };
  quotaPlan?: {
    date: string;
    activeRuleTime: string | null;
    rules: QuotaRuleProgress[];
  };
  queue: {
    count: number;
    categories?: Record<string, number>;
    applicationFiles?: string[];
    withdrawalFiles?: string[];
    applicationItems?: PoolItem[];
    withdrawalItems?: PoolItem[];
    nextFiles: string[];
    cycleRemainingCount: number;
    cycleNumber: number;
    nextPick: string | null;
    withdrawalCycleRemainingCount?: number;
    withdrawalCycleNumber?: number;
    nextWithdrawalPick?: string | null;
  };
  serverTime: string;
  nextTriggerAt: string | null;
  botUsername?: string;
  telegramPollerError?: string;
  lastRun: AutomationRunRecord | null;
  history: AutomationRunRecord[];
}
