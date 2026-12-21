"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlignCenter,
  AlignLeft,
  AlignRight,
  Banknote,
  Bold,
  Calendar,
  CalendarClock,
  Check,
  Clock,
  Columns2,
  Download,
  Eye,
  EyeOff,
  FolderArchive,
  FolderInput,
  Italic,
  KeyRound,
  Layers,
  MousePointer2,
  PanelRightClose,
  PanelRightOpen,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  ScanText,
  Send,
  Shuffle,
  SquareDashedMousePointer,
  Trash2,
  Upload,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { getAvailableFonts } from "@/lib/featherPatch";
import {
  API_BASE,
  loadHtmlImage,
  useDocumentCanvasSlot,
} from "@/hooks/useDocumentCanvasSlot";
import {
  applyCreditedOverrideToWithdrawalRegions,
  computeLinkedWithdrawalUpdates,
  detectDocumentClockMode,
  extractCreditedCentsFromRegions,
  extractCurrentSmartFields,
  findAmountMatchInText,
  replaceAmountWithRandom,
  replaceDatesWithSystemDate,
  replaceRecipientName,
  replaceTimesWithSystemTime,
  type DetectedFieldItem,
} from "@/lib/smartFields";
import {
  CLEANUP_LABELS,
  type AutomationRunRecord,
  type AutomationStatus,
  type CleanupMode,
  type ProcessingMode,
  type QuotaRule,
  type RegionEditorState,
  type ScheduleMode,
  type TelegramRecipient,
} from "@/lib/types";

function computeAppTimestampFromWithdrawal(withdrawalDt: Date): Date {
  const offsetSecs = 300 + Math.floor(Math.random() * 301); // 5 to 10 minutes earlier
  return new Date(withdrawalDt.getTime() - offsetSecs * 1000);
}

async function composeDualExportDataUrl(
  leftUrl: string,
  rightUrl: string,
  format: "png" | "jpeg"
): Promise<string> {
  const [leftImg, rightImg] = await Promise.all([
    loadHtmlImage(leftUrl),
    loadHtmlImage(rightUrl),
  ]);
  let lw = leftImg.naturalWidth;
  let lh = leftImg.naturalHeight;
  let rw = rightImg.naturalWidth;
  let rh = rightImg.naturalHeight;

  if (Math.max(lh, rh) / Math.max(1, Math.min(lh, rh)) > 1.45) {
    const targetH = Math.max(
      Math.min(lh, rh),
      Math.min(Math.max(lh, rh), Math.round(Math.min(lh, rh) * 1.25))
    );
    if (lh !== targetH) {
      lw = Math.max(1, Math.round(lw * (targetH / lh)));
      lh = targetH;
    }
    if (rh !== targetH) {
      rw = Math.max(1, Math.round(rw * (targetH / rh)));
      rh = targetH;
    }
  }

  const gap = 18;
  const pad = 16;
  const innerH = Math.max(lh, rh);
  const canvas = document.createElement("canvas");
  canvas.width = lw + rw + gap + pad * 2;
  canvas.height = innerH + pad * 2;
  const ctx = canvas.getContext("2d");
  if (!ctx) return leftUrl;

  ctx.fillStyle = "#f8fafc";
  ctx.fillRect(0, 0, canvas.width, canvas.height);

  const ly = pad + Math.floor((innerH - lh) / 2);
  const ry = pad + Math.floor((innerH - rh) / 2);
  ctx.drawImage(leftImg, pad, ly, lw, lh);

  ctx.fillStyle = "#dae0e6";
  ctx.fillRect(pad + lw + Math.floor(gap / 2) - 1, pad, 2, innerH);

  ctx.drawImage(rightImg, pad + lw + gap, ry, rw, rh);
  return canvas.toDataURL(
    format === "jpeg" ? "image/jpeg" : "image/png",
    format === "jpeg" ? 0.94 : 1
  );
}

export default function PhoTextWorkspace() {
  const stageContainerRef = useRef<HTMLDivElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const appPaneFileRef = useRef<HTMLInputElement | null>(null);
  const withdPaneFileRef = useRef<HTMLInputElement | null>(null);

  const toolModeRef = useRef<"select" | "draw">("select");
  const showGuidesRef = useRef<boolean>(false);
  const ocrProviderRef = useRef<"local" | "openai">("local");
  const byoApiKeyRef = useRef<string>("");

  const [workspaceMode, setWorkspaceMode] = useState<ProcessingMode>("dual");
  const workspaceModeRef = useRef<ProcessingMode>("dual");
  workspaceModeRef.current = workspaceMode;
  const [activePane, setActivePane] = useState<"app" | "withdrawal">("app");

  const [toolMode, setToolMode] = useState<"select" | "draw">("select");
  const [showGuides, setShowGuides] = useState<boolean>(false);
  const [comparingOriginal, setComparingOriginal] = useState<boolean>(false);
  const [inspectorOpen, setInspectorOpen] = useState<boolean>(true);
  const [zoomFactor, setZoomFactor] = useState<number>(1);
  const [hasExported, setHasExported] = useState<boolean>(false);
  const [exportNotice, setExportNotice] = useState<string | null>(null);
  const [dragTarget, setDragTarget] = useState<"app" | "withdrawal" | null>(null);
  const [availableFonts, setAvailableFonts] = useState<string[]>([
    "Roboto",
    "Public Sans",
    "Arial",
    "Georgia",
    "JetBrains Mono",
  ]);
  const [exportFormat, setExportFormat] = useState<"png" | "jpeg">("png");

  const [engineDrawerOpen, setEngineDrawerOpen] = useState<boolean>(false);
  const [ocrProvider, setOcrProvider] = useState<"local" | "openai">("local");
  const [byoApiKey, setByoApiKey] = useState<string>("");

  const [autoDrawerOpen, setAutoDrawerOpen] = useState<boolean>(false);
  const [autoTab, setAutoTab] = useState<"folders" | "schedule" | "telegram">("folders");
  const [autoStatus, setAutoStatus] = useState<AutomationStatus | null>(null);
  const autoStatusRef = useRef<AutomationStatus | null>(null);
  autoStatusRef.current = autoStatus;
  const dualPairSeqRef = useRef<number>(0);
  const appPoolUploadRef = useRef<HTMLInputElement | null>(null);
  const withdPoolUploadRef = useRef<HTMLInputElement | null>(null);
  const [autoEnabled, setAutoEnabled] = useState<boolean>(false);
  const [autoMode, setAutoMode] = useState<ScheduleMode>("quota");
  const [autoProcessingMode, setAutoProcessingMode] =
    useState<ProcessingMode>("dual");
  const [autoFixedAppFile, setAutoFixedAppFile] = useState<string>("");
  const [autoTimesText, setAutoTimesText] = useState<string>("09:00");
  const [autoIntervalMins, setAutoIntervalMins] = useState<number>(60);
  const [autoRunAt, setAutoRunAt] = useState<string>("");
  const [autoQuotaRules, setAutoQuotaRules] = useState<QuotaRule[]>([
    { startTime: "10:00", endTime: "12:00", time: "12:00", count: 5, enabled: true },
    { startTime: "12:00", endTime: "16:00", time: "16:00", count: 4, enabled: true },
  ]);
  const [newQuotaStartTime, setNewQuotaStartTime] = useState<string>("10:00");
  const [newQuotaEndTime, setNewQuotaEndTime] = useState<string>("12:00");
  const [newQuotaCount, setNewQuotaCount] = useState<number>(10);
  const [newQuotaAppFile, setNewQuotaAppFile] = useState<string>("");
  const [autoInboxDir, setAutoInboxDir] = useState<string>("");
  const [autoBackupDir, setAutoBackupDir] = useState<string>("");
  const [autoTelegramToken, setAutoTelegramToken] = useState<string>("");
  const [autoRecipients, setAutoRecipients] = useState<TelegramRecipient[]>([]);
  const [newRecipientUid, setNewRecipientUid] = useState<string>("");
  const [newRecipientUname, setNewRecipientUname] = useState<string>("");
  const [autoAdminIdsText, setAutoAdminIdsText] = useState<string>("");
  const [autoLoadInUi, setAutoLoadInUi] = useState<boolean>(true);
  const [autoBusy, setAutoBusy] = useState<boolean>(false);
  const [pushBusy, setPushBusy] = useState<boolean>(false);
  const [autoNotice, setAutoNotice] = useState<string | null>(null);

  const seenAutoRunIdRef = useRef<string | null>(null);
  const seenServerRecipientsRef = useRef<string>("");
  const autoInitDoneRef = useRef<boolean>(false);

  const withdrawalSlotRef = useRef<ReturnType<typeof useDocumentCanvasSlot> | null>(
    null
  );
  const appSlotRef = useRef<ReturnType<typeof useDocumentCanvasSlot> | null>(null);

  const syncWithdrawalFromAppRegions = useCallback(
    async (appRegs: RegionEditorState[], nowOverride?: Date) => {
      const wSlot = withdrawalSlotRef.current;
      if (
        workspaceModeRef.current !== "dual" ||
        !wSlot ||
        wSlot.regionsRef.current.length === 0
      ) {
        return;
      }
      const creditedCents = extractCreditedCentsFromRegions(appRegs);
      const nextUpdates = new Map<string, string>();
      const workingWithd = wSlot.regionsRef.current.map((item) => ({
        ...item,
      }));

      if (nowOverride) {
        const wClock = detectDocumentClockMode(
          workingWithd.map((r) => r.region.text)
        );
        for (const item of workingWithd) {
          let next = item.text;
          const dRes = replaceDatesWithSystemDate(next, nowOverride);
          next = dRes.nextText;
          next = replaceTimesWithSystemTime(
            next,
            nowOverride,
            wClock,
            dRes.matches.length > 0
          ).nextText;
          if (next !== item.text) {
            item.text = next;
            nextUpdates.set(item.region.id, next);
          }
        }
      }

      if (creditedCents !== null) {
        const credUpdates = applyCreditedOverrideToWithdrawalRegions(
          workingWithd,
          creditedCents,
          Math.random
        );
        for (const [rid, txt] of credUpdates.entries()) {
          nextUpdates.set(rid, txt);
        }
      }

      if (nextUpdates.size > 0) {
        await wSlot.applyRegionTextOverrides(nextUpdates);
      }
    },
    []
  );

  const handleAppTextChanged = useCallback(
    (rid: string, nextText: string, updatedRegions: RegionEditorState[]) => {
      const linked = computeLinkedWithdrawalUpdates(updatedRegions, {
        useCurrentText: true,
        editedRegionId: rid,
        editedText: nextText,
      });
      if (linked && linked.updates.size > 0 && appSlotRef.current) {
        void (async () => {
          await appSlotRef.current!.applyRegionTextOverrides(linked.updates);
          await syncWithdrawalFromAppRegions(appSlotRef.current!.regionsRef.current);
        })();
      } else {
        void syncWithdrawalFromAppRegions(updatedRegions);
      }
    },
    [syncWithdrawalFromAppRegions]
  );

  const appSlot = useDocumentCanvasSlot({
    slotId: "app",
    stageContainerRef,
    toolModeRef,
    showGuidesRef,
    ocrProviderRef,
    byoApiKeyRef,
    viewportFraction: workspaceMode === "dual" ? 0.48 : 1,
    autoLoadSample: true,
    onFocusSlot: (slotId) => {
      if (slotId === "app") {
        setActivePane("app");
        withdrawalSlotRef.current?.clearSelection();
      }
    },
    onToolModeReset: () => setToolMode("select"),
    onTextEdited: handleAppTextChanged,
  });
  appSlotRef.current = appSlot;

  const withdrawalSlot = useDocumentCanvasSlot({
    slotId: "withdrawal",
    stageContainerRef,
    toolModeRef,
    showGuidesRef,
    ocrProviderRef,
    byoApiKeyRef,
    viewportFraction: 0.48,
    autoLoadSample: false,
    onFocusSlot: (slotId) => {
      if (slotId === "withdrawal") {
        setActivePane("withdrawal");
        appSlotRef.current?.clearSelection();
      }
    },
    onToolModeReset: () => setToolMode("select"),
  });
  withdrawalSlotRef.current = withdrawalSlot;

  useEffect(() => {
    void getAvailableFonts().then(setAvailableFonts);
  }, []);

  // Recompute responsive canvas zoom whenever inspector toggle, resize, or single/dual mode changes
  useEffect(() => {
    const frac = workspaceMode === "dual" ? 0.48 : 1;
    appSlotRef.current?.recomputeScale(zoomFactor, frac);
    if (workspaceMode === "dual") {
      withdrawalSlotRef.current?.recomputeScale(zoomFactor, 0.48);
    }
  }, [workspaceMode, zoomFactor, inspectorOpen]);

  useEffect(() => {
    const handleResize = () => {
      const frac = workspaceModeRef.current === "dual" ? 0.48 : 1;
      appSlotRef.current?.recomputeScale(zoomFactor, frac);
      if (workspaceModeRef.current === "dual") {
        withdrawalSlotRef.current?.recomputeScale(zoomFactor, 0.48);
      }
    };
    window.addEventListener("resize", handleResize);
    return () => window.removeEventListener("resize", handleResize);
  }, [zoomFactor]);

  // Toggle Hold-to-Compare original pixels across active canvases
  useEffect(() => {
    appSlotRef.current?.syncHoldOriginal(comparingOriginal);
    if (workspaceModeRef.current === "dual") {
      withdrawalSlotRef.current?.syncHoldOriginal(comparingOriginal);
    }
  }, [comparingOriginal]);

  const fetchPoolImageAsFile = useCallback(async (relPath: string): Promise<File> => {
    const resp = await fetch(
      `${API_BASE}/api/automation/pool-image?file=${encodeURIComponent(relPath)}`,
      { cache: "no-store" }
    );
    if (!resp.ok) {
      throw new Error(`Could not load queued proof '${relPath}'`);
    }
    const blob = await resp.blob();
    const baseName = relPath.split("/").pop() || "proof.jpg";
    return new File([blob], baseName, { type: blob.type || "image/jpeg" });
  }, []);

  const loadDualPairFromServer = useCallback(
    async (
      statusOverride?: AutomationStatus | null,
      options?: { advancePreview?: boolean }
    ) => {
      const mySeq = ++dualPairSeqRef.current;
      let st = statusOverride ?? (options?.advancePreview ? null : autoStatusRef.current);
      if (!st) {
        try {
          const resp = await fetch(`${API_BASE}/api/automation/status`, {
            cache: "no-store",
          });
          if (resp.ok) {
            st = (await resp.json()) as AutomationStatus;
            setAutoStatus(st);
          }
        } catch {
          st = autoStatusRef.current;
        }
      }
      if (!st || dualPairSeqRef.current !== mySeq) return;

      const appRel = st.config.resolvedFixedAppFile;
      const withdPool = st.queue.withdrawalFiles ?? [];
      let withdRel = st.queue.nextWithdrawalPick;
      if (options?.advancePreview && withdPool.length > 1) {
        const curRightName = withdrawalSlotRef.current?.imageMetaRef.current?.fileName;
        const curIdx = curRightName
          ? withdPool.findIndex((rel) => (rel.split("/").pop() || rel) === curRightName)
          : -1;
        withdRel =
          curIdx >= 0
            ? withdPool[(curIdx + 1) % withdPool.length]
            : withdRel || withdPool[0];
      }
      const syncNow = new Date();
      const appNow = computeAppTimestampFromWithdrawal(syncNow);
      let credCents: number | null = extractCreditedCentsFromRegions(
        appSlotRef.current?.regionsRef.current ?? []
      );

      if (appRel) {
        try {
          const appFile = await fetchPoolImageAsFile(appRel);
          if (dualPairSeqRef.current !== mySeq) return;
          const loadedApp = await appSlotRef.current?.loadDocument({
            isSample: false,
            fileName: appFile.name,
            file: appFile,
            now: appNow,
          });
          if (dualPairSeqRef.current !== mySeq) return;
          if (loadedApp) {
            credCents = extractCreditedCentsFromRegions(loadedApp);
          }
        } catch {
          // Ignore missing app file
        }
      }

      if (dualPairSeqRef.current !== mySeq) return;
      if (withdRel) {
        try {
          const withdFile = await fetchPoolImageAsFile(withdRel);
          if (dualPairSeqRef.current !== mySeq) return;
          await withdrawalSlotRef.current?.loadDocument({
            isSample: false,
            fileName: withdFile.name,
            file: withdFile,
            now: syncNow,
            overrideCreditedCents: credCents,
          });
        } catch {
          // Ignore missing withdrawal file
        }
      }
    },
    [fetchPoolImageAsFile]
  );

  const handleSwitchWorkspaceMode = useCallback(
    async (nextMode: ProcessingMode) => {
      setWorkspaceMode(nextMode);
      workspaceModeRef.current = nextMode;
      setAutoProcessingMode(nextMode);
      setHasExported(false);

      if (nextMode === "single") {
        setActivePane("app");
      } else {
        const appIsSample = appSlotRef.current?.imageMetaRef.current?.isSample ?? true;
        const withdEmpty = !withdrawalSlotRef.current?.imageMetaRef.current;
        const curStatus = autoStatusRef.current;
        if (appIsSample) {
          void loadDualPairFromServer(curStatus);
        } else if (withdEmpty && curStatus?.queue.nextWithdrawalPick) {
          try {
            const wFile = await fetchPoolImageAsFile(curStatus.queue.nextWithdrawalPick);
            const cred = extractCreditedCentsFromRegions(
              appSlotRef.current?.regionsRef.current ?? []
            );
            await withdrawalSlotRef.current?.loadDocument({
              isSample: false,
              fileName: wFile.name,
              file: wFile,
              overrideCreditedCents: cred,
            });
          } catch {
            // Optional server preload
          }
        }
      }

      try {
        const resp = await fetch(`${API_BASE}/api/automation/config`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ processingMode: nextMode }),
        });
        if (resp.ok) {
          const body = (await resp.json()) as AutomationStatus;
          setAutoStatus(body);
        }
      } catch {
        // Offline / validation fallback safe
      }
    },
    [fetchPoolImageAsFile, loadDualPairFromServer]
  );

  const loadRunSourceIntoEditor = useCallback(
    async (run: AutomationRunRecord) => {
      try {
        if (run.mode === "dual" && run.secondarySourceFile) {
          setWorkspaceMode("dual");
          workspaceModeRef.current = "dual";
          setAutoProcessingMode("dual");
          const [resp1, resp2] = await Promise.all([
            fetch(`${API_BASE}/api/automation/run/${run.id}/source`),
            fetch(`${API_BASE}/api/automation/run/${run.id}/secondary_source`),
          ]);
          if (resp1.ok) {
            const b1 = await resp1.blob();
            const f1 = new File([b1], run.sourceFile, { type: b1.type || "image/png" });
            await appSlotRef.current?.loadDocument({
              isSample: false,
              fileName: run.sourceFile,
              file: f1,
              presetOverrides: run.appOverrides ?? run.regionOverrides,
            });
          }
          if (resp2.ok) {
            const b2 = await resp2.blob();
            const f2 = new File([b2], run.secondarySourceFile, {
              type: b2.type || "image/png",
            });
            await withdrawalSlotRef.current?.loadDocument({
              isSample: false,
              fileName: run.secondarySourceFile,
              file: f2,
              presetOverrides: run.withdrawalOverrides,
            });
          }
          return;
        }

        const resp = await fetch(`${API_BASE}/api/automation/run/${run.id}/source`);
        if (!resp.ok) return;
        const blob = await resp.blob();
        const file = new File([blob], run.sourceFile, {
          type: blob.type || "image/png",
        });
        await appSlotRef.current?.loadDocument({
          isSample: false,
          fileName: run.sourceFile,
          file,
          presetOverrides: run.regionOverrides,
        });
      } catch {
        // Ignore transient fetch errors while loading scheduled image
      }
    },
    []
  );

  const normalizeRecipientsFromStatus = (st: AutomationStatus): TelegramRecipient[] => {
    if (Array.isArray(st.config.recipients)) {
      return st.config.recipients.map((r) => ({
        userId: String(r.userId || ""),
        username: String(r.username || ""),
        enabled: r.enabled !== false,
        ready: Boolean(r.userId || r.ready),
      }));
    }
    const uid = st.config.targetUserId || st.config.telegramChatId || "";
    const uname = st.config.targetUsername || "";
    if (!uid && !uname) return [];
    return [{ userId: uid, username: uname, enabled: true, ready: Boolean(uid) }];
  };

  const recipientsSig = (list: TelegramRecipient[]): string =>
    JSON.stringify(list.map((r) => [r.userId, r.username, r.enabled]));

  // Poll backend automation status for queue counts and triggered runs
  useEffect(() => {
    let active = true;
    const poll = async () => {
      try {
        const resp = await fetch(`${API_BASE}/api/automation/status`);
        if (!resp.ok || !active) return;
        const st: AutomationStatus = await resp.json();
        if (!active) return;
        setAutoStatus(st);

        const srvRecipients = normalizeRecipientsFromStatus(st);
        const srvSig = recipientsSig(srvRecipients);

        if (!autoInitDoneRef.current) {
          autoInitDoneRef.current = true;
          seenAutoRunIdRef.current = st.lastRun?.id ?? null;
          seenServerRecipientsRef.current = srvSig;
          setAutoEnabled(st.config.enabled);
          setAutoMode(st.config.scheduleMode);
          const srvPMode = st.config.processingMode ?? "single";
          setAutoProcessingMode(srvPMode);
          setWorkspaceMode(srvPMode);
          workspaceModeRef.current = srvPMode;
          setAutoFixedAppFile(st.config.fixedApplicationFile || "");
          setAutoTimesText(st.config.triggerTimes.join(", "));
          setAutoIntervalMins(st.config.intervalMinutes);
          setAutoRunAt(st.config.runAt);
          if (Array.isArray(st.config.quotaRules)) {
            setAutoQuotaRules(st.config.quotaRules);
          }
          setAutoInboxDir(st.config.inboxDir);
          setAutoBackupDir(st.config.backupDir);
          setAutoRecipients(srvRecipients);
          setAutoAdminIdsText((st.config.adminUserIds || []).join(", "));
          setAutoLoadInUi(st.config.autoLoadInUi);
          if (srvPMode === "dual") {
            void loadDualPairFromServer(st);
          }
          return;
        }

        if (srvSig !== seenServerRecipientsRef.current) {
          seenServerRecipientsRef.current = srvSig;
          setAutoRecipients((prev) => {
            if (prev.length === 0 || prev.length !== srvRecipients.length) {
              return srvRecipients;
            }
            return prev.map((local, idx) => {
              const srv = srvRecipients[idx];
              if (!srv) return local;
              if (
                !local.userId &&
                srv.userId &&
                local.username.toLowerCase() === srv.username.toLowerCase()
              ) {
                return { ...local, userId: srv.userId, ready: srv.ready };
              }
              return local;
            });
          });
        }

        if (st.lastRun && st.lastRun.id !== seenAutoRunIdRef.current) {
          seenAutoRunIdRef.current = st.lastRun.id;
          setAutoNotice(
            `Triggered ${st.lastRun.sourceFile}${
              st.lastRun.secondarySourceFile ? ` + ${st.lastRun.secondarySourceFile}` : ""
            } · Telegram: ${st.lastRun.telegramStatus}`
          );
          if (st.config.autoLoadInUi) {
            void loadRunSourceIntoEditor(st.lastRun);
          }
        }
      } catch {
        // Backend unreachable or restarting
      }
    };

    void poll();
    const timer = window.setInterval(() => {
      void poll();
    }, 4000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [loadDualPairFromServer, loadRunSourceIntoEditor]);

  const activeSlot =
    workspaceMode === "dual" && activePane === "withdrawal"
      ? withdrawalSlot
      : appSlot;

  const selectedRegion = useMemo(
    () =>
      activeSlot.regions.find((r) => r.region.id === activeSlot.selectedId) ??
      null,
    [activeSlot.regions, activeSlot.selectedId]
  );

  const appSmartFields = useMemo(
    () => extractCurrentSmartFields(appSlot.regions),
    [appSlot.regions]
  );

  const withdSmartFields = useMemo(
    () => extractCurrentSmartFields(withdrawalSlot.regions),
    [withdrawalSlot.regions]
  );

  const handleToggleToolMode = (mode: "select" | "draw") => {
    toolModeRef.current = mode;
    setToolMode(mode);
    appSlot.syncToolMode(mode);
    if (workspaceMode === "dual") {
      withdrawalSlot.syncToolMode(mode);
    }
  };

  const handleToggleGuides = () => {
    const next = !showGuides;
    showGuidesRef.current = next;
    setShowGuides(next);
    appSlot.requestRenderAll();
    if (workspaceMode === "dual") {
      withdrawalSlot.requestRenderAll();
    }
  };

  const handleZoomChange = (nextFactor: number) => {
    const clamped = Math.max(0.4, Math.min(2.5, Number(nextFactor.toFixed(2))));
    setZoomFactor(clamped);
    const frac = workspaceMode === "dual" ? 0.48 : 1;
    appSlot.recomputeScale(clamped, frac);
    if (workspaceMode === "dual") {
      withdrawalSlot.recomputeScale(clamped, 0.48);
    }
  };

  const handleSyncAllKeyFields = async () => {
    const now = new Date();
    const targetSlot =
      workspaceMode === "dual" ? appSlot : activeSlot;
    const clockMode = detectDocumentClockMode(
      targetSlot.regionsRef.current.map((r) => r.region.text)
    );
    const hasExplicitAmount = targetSlot.regionsRef.current.some(
      (r) => findAmountMatchInText(r.region.text, false) !== null
    );
    const linkedPlan = computeLinkedWithdrawalUpdates(
      targetSlot.regionsRef.current,
      { useCurrentText: true, rng: Math.random }
    );

    const appNow = workspaceMode === "dual" ? computeAppTimestampFromWithdrawal(now) : now;
    const nextOverrides = new Map<string, string>();
    for (const item of targetSlot.regionsRef.current) {
      let next = item.text;
      next = replaceRecipientName(next, Math.random).nextText;
      const dRes = replaceDatesWithSystemDate(next, appNow);
      next = dRes.nextText;
      next = replaceTimesWithSystemTime(
        next,
        appNow,
        clockMode,
        dRes.matches.length > 0
      ).nextText;
      const linkedMeta = linkedPlan?.metaByRegionId.get(item.region.id);
      if (linkedPlan && linkedMeta) {
        if (dRes.matches.length === 0 && next === item.text) {
          next = linkedPlan.updates.get(item.region.id) ?? next;
        } else {
          const curAmt = findAmountMatchInText(next, true);
          if (curAmt) {
            next =
              next.slice(0, curAmt.startIndex) +
              linkedMeta.current +
              next.slice(curAmt.endIndex);
          }
        }
      } else {
        next = replaceAmountWithRandom(
          next,
          Math.random,
          !hasExplicitAmount
        ).nextText;
      }
      if (next !== item.text) {
        nextOverrides.set(item.region.id, next);
      }
    }

    if (nextOverrides.size > 0) {
      await targetSlot.applyRegionTextOverrides(nextOverrides);
    }

    if (workspaceMode === "dual") {
      await syncWithdrawalFromAppRegions(appSlot.regionsRef.current, now);
    }
  };

  const handleRandomizeAmount = async (
    regionId: string,
    slotName: "app" | "withdrawal" = "app"
  ) => {
    const slot = slotName === "withdrawal" ? withdrawalSlot : appSlot;
    const target = slot.regionsRef.current.find((r) => r.region.id === regionId);
    if (!target) return;

    const linkedPlan = computeLinkedWithdrawalUpdates(slot.regionsRef.current, {
      useCurrentText: true,
      rng: Math.random,
    });
    if (linkedPlan && linkedPlan.breakdown.roleByRegionId.has(regionId)) {
      await slot.applyRegionTextOverrides(linkedPlan.updates);
      slot.focusRegion(regionId);
      if (slotName === "app" && workspaceMode === "dual") {
        await syncWithdrawalFromAppRegions(slot.regionsRef.current);
      }
      return;
    }

    if (slotName === "withdrawal" && workspaceMode === "dual") {
      // On Withdrawal Proof in Dual mode, re-roll Balance > Credited (or Credited via App)
      const credCents = extractCreditedCentsFromRegions(appSlot.regionsRef.current);
      if (credCents !== null) {
        await syncWithdrawalFromAppRegions(appSlot.regionsRef.current);
        slot.focusRegion(regionId);
        return;
      }
    }

    const hasExplicitAmount = slot.regionsRef.current.some(
      (r) => findAmountMatchInText(r.region.text, false) !== null
    );
    const res = replaceAmountWithRandom(
      target.text,
      Math.random,
      !hasExplicitAmount
    );
    if (res.match) {
      await slot.activateRegion(regionId, {
        overrideText: res.nextText,
        silentFocus: false,
      });
      slot.setSelectedId(regionId);
    }
  };

  const handleRandomizeName = async (
    regionId: string,
    slotName: "app" | "withdrawal" = "app"
  ) => {
    const slot = slotName === "withdrawal" ? withdrawalSlot : appSlot;
    const target = slot.regionsRef.current.find((r) => r.region.id === regionId);
    if (!target) return;
    const nRes = replaceRecipientName(target.text, Math.random);
    if (nRes.match) {
      await slot.activateRegion(regionId, {
        overrideText: nRes.nextText,
        silentFocus: false,
      });
      slot.setSelectedId(regionId);
    }
  };

  const updateActiveTextboxProp = (
    patch: Partial<
      Pick<
        RegionEditorState,
        | "text"
        | "fillColor"
        | "fontFamily"
        | "fontSize"
        | "fontWeight"
        | "fontStyle"
        | "textAlign"
      >
    >
  ) => {
    if (!selectedRegion) return;
    const rid = selectedRegion.region.id;
    const nextRegs = activeSlot.updateActiveTextboxProp(rid, patch);
    if (patch.text !== undefined && activeSlot.slotId === "app") {
      handleAppTextChanged(rid, patch.text, nextRegs);
    }
  };

  const persistConfigPatch = async (
    patch: Record<string, unknown>,
    noticeText?: string
  ) => {
    setAutoBusy(true);
    setAutoNotice(null);
    try {
      const resp = await fetch(`${API_BASE}/api/automation/config`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patch),
      });
      const body = await resp.json();
      if (!resp.ok) {
        throw new Error(body.detail || `Update failed (${resp.status})`);
      }
      const nextSt = body as AutomationStatus;
      setAutoStatus(nextSt);
      if (Array.isArray(nextSt.config.quotaRules)) {
        setAutoQuotaRules(nextSt.config.quotaRules);
      }
      const nextRecipients = normalizeRecipientsFromStatus(nextSt);
      seenServerRecipientsRef.current = recipientsSig(nextRecipients);
      setAutoRecipients(nextRecipients);
      if (nextSt.config.fixedApplicationFile !== undefined) {
        setAutoFixedAppFile(nextSt.config.fixedApplicationFile);
      }
      if (noticeText) {
        setAutoNotice(noticeText);
      }
    } catch (err) {
      appSlot.setErrorMsg(
        err instanceof Error ? err.message : "Failed to update automation config"
      );
    } finally {
      setAutoBusy(false);
    }
  };

  const mergeDraftIntoRecipients = (): {
    list: TelegramRecipient[];
    addedDraft: boolean;
  } => {
    const uid = newRecipientUid.trim();
    const uname = newRecipientUname.trim();
    if (!uid && !uname) {
      return { list: autoRecipients, addedDraft: false };
    }
    return {
      list: [...autoRecipients, { userId: uid, username: uname, enabled: true }],
      addedDraft: true,
    };
  };

  const handleSaveAutomationConfig = async (
    clearToken = false,
    resetQuotaProgress = false
  ) => {
    const { list: mergedRecipients, addedDraft } = mergeDraftIntoRecipients();
    setAutoBusy(true);
    setAutoNotice(null);
    try {
      const resp = await fetch(`${API_BASE}/api/automation/config`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          enabled: autoEnabled,
          scheduleMode: autoMode,
          processingMode: autoProcessingMode,
          fixedApplicationFile: autoFixedAppFile,
          triggerTimes: autoTimesText,
          intervalMinutes: autoIntervalMins,
          runAt: autoRunAt,
          quotaRules: autoQuotaRules,
          resetQuotaProgress,
          inboxDir: autoInboxDir,
          backupDir: autoBackupDir,
          telegramBotToken: clearToken ? undefined : autoTelegramToken,
          clearBotToken: clearToken,
          recipients: mergedRecipients,
          adminUserIds: autoAdminIdsText,
          autoLoadInUi,
        }),
      });
      const body = await resp.json();
      if (!resp.ok) {
        throw new Error(body.detail || `Save failed (${resp.status})`);
      }
      const nextSt = body as AutomationStatus;
      setAutoStatus(nextSt);
      if (Array.isArray(nextSt.config.quotaRules)) {
        setAutoQuotaRules(nextSt.config.quotaRules);
      }
      const syncedRecipients = normalizeRecipientsFromStatus(nextSt);
      seenServerRecipientsRef.current = recipientsSig(syncedRecipients);
      setAutoRecipients(syncedRecipients);
      if (addedDraft) {
        setNewRecipientUid("");
        setNewRecipientUname("");
      }
      setWorkspaceMode(autoProcessingMode);
      workspaceModeRef.current = autoProcessingMode;
      setAutoTelegramToken("");
      setAutoNotice(
        resetQuotaProgress ? "Today's quota counters reset." : "Settings saved."
      );
    } catch (err) {
      appSlot.setErrorMsg(
        err instanceof Error ? err.message : "Failed to save schedule"
      );
    } finally {
      setAutoBusy(false);
    }
  };

  const handlePoolUploadFiles = async (
    files: FileList | null,
    category: "Application Payment" | "Withdrawal Payment"
  ) => {
    if (!files || files.length === 0) return;
    setAutoBusy(true);
    setAutoNotice(null);
    try {
      const form = new FormData();
      form.append("category", category);
      for (const f of Array.from(files)) {
        form.append("files", f);
      }
      const resp = await fetch(`${API_BASE}/api/automation/pool/upload`, {
        method: "POST",
        body: form,
      });
      const body = await resp.json();
      if (!resp.ok) {
        throw new Error(body.detail || `Upload failed (${resp.status})`);
      }
      if (body.status) {
        setAutoStatus(body.status as AutomationStatus);
      }
      const count = Array.isArray(body.uploaded) ? body.uploaded.length : 1;
      setAutoNotice(`Added ${count} image(s) to ${category}.`);
    } catch (err) {
      appSlot.setErrorMsg(
        err instanceof Error ? err.message : "Folder upload failed"
      );
    } finally {
      setAutoBusy(false);
    }
  };

  const handleDeletePoolFile = async (relPath: string) => {
    setAutoBusy(true);
    setAutoNotice(null);
    try {
      const resp = await fetch(
        `${API_BASE}/api/automation/pool-image?file=${encodeURIComponent(relPath)}`,
        { method: "DELETE" }
      );
      const body = await resp.json();
      if (!resp.ok) {
        throw new Error(body.detail || `Delete failed (${resp.status})`);
      }
      if (body.status) {
        const nextSt = body.status as AutomationStatus;
        setAutoStatus(nextSt);
        setAutoFixedAppFile(nextSt.config.fixedApplicationFile || "");
      }
      setAutoNotice(`Removed ${relPath.split("/").pop()}.`);
    } catch (err) {
      appSlot.setErrorMsg(
        err instanceof Error ? err.message : "Delete failed"
      );
    } finally {
      setAutoBusy(false);
    }
  };

  const handlePushCurrentToTelegram = async () => {
    if (comparingOriginal) {
      setComparingOriginal(false);
    }
    const leftCap =
      workspaceMode === "dual"
        ? appSlot.captureCleanDataUrl("png")
        : activeSlot.captureCleanDataUrl("png");
    if (!leftCap) return;
    const rightCap =
      workspaceMode === "dual"
        ? withdrawalSlot.captureCleanDataUrl("png")
        : null;

    setPushBusy(true);
    setAutoNotice(null);
    try {
      const resp = await fetch(`${API_BASE}/api/automation/push-current`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          leftImageBase64: leftCap.dataUrl,
          leftFileName: leftCap.meta.fileName || "application-proof.png",
          rightImageBase64: rightCap?.dataUrl ?? null,
          rightFileName: rightCap?.meta.fileName || "withdrawal-proof.png",
        }),
      });
      const body = await resp.json();
      if (!resp.ok || !body.ok) {
        throw new Error(
          body.telegramMessage || body.detail || "Telegram push failed"
        );
      }
      const label = rightCap
        ? "Sent Dual album to Telegram"
        : "Sent image to Telegram";
      setExportNotice(`${label} (${body.telegramMessage})`);
      setAutoNotice(`${label}.`);
      window.setTimeout(() => setExportNotice(null), 4000);
    } catch (err) {
      appSlot.setErrorMsg(
        err instanceof Error ? err.message : "Could not send to Telegram"
      );
    } finally {
      setPushBusy(false);
    }
  };

  const handleAddQuotaRule = async () => {
    const timeRe = /^([01]?\d|2[0-3]):[0-5]\d$/;
    if (!timeRe.test(newQuotaStartTime.trim()) || !timeRe.test(newQuotaEndTime.trim())) {
      appSlot.setErrorMsg("Enter valid 24h start and end times like 10:00 and 12:00.");
      return;
    }
    const [sh, sm] = newQuotaStartTime.trim().split(":");
    const [eh, em] = newQuotaEndTime.trim().split(":");
    const startTime = `${String(Number(sh)).padStart(2, "0")}:${sm}`;
    const endTime = `${String(Number(eh)).padStart(2, "0")}:${em}`;
    if (Number(eh) * 60 + Number(em) <= Number(sh) * 60 + Number(sm)) {
      appSlot.setErrorMsg("End time must be after start time (e.g. 10:00 to 12:00).");
      return;
    }
    const count = Math.max(1, Math.min(100, Math.round(Number(newQuotaCount) || 1)));
    const key = `${startTime}-${endTime}`;
    const merged = [
      ...autoQuotaRules.filter((r) => `${r.startTime || "00:00"}-${r.endTime || r.time}` !== key),
      { startTime, endTime, time: endTime, count, enabled: true, appFile: newQuotaAppFile },
    ].sort((a, b) =>
      `${a.startTime || "00:00"}-${a.endTime || a.time}`.localeCompare(
        `${b.startTime || "00:00"}-${b.endTime || b.time}`
      )
    );
    setAutoQuotaRules(merged);
    await persistConfigPatch(
      { scheduleMode: "quota", quotaRules: merged },
      `Added schedule: ${startTime} → ${endTime} (${count} images).`
    );
    setAutoMode("quota");
  };

  const handleToggleQuotaRule = async (ruleKey: string, nextEnabled: boolean) => {
    const next = autoQuotaRules.map((r) =>
      `${r.startTime || "00:00"}-${r.endTime || r.time}` === ruleKey
        ? { ...r, enabled: nextEnabled }
        : r
    );
    setAutoQuotaRules(next);
    await persistConfigPatch(
      { scheduleMode: "quota", quotaRules: next },
      `Schedule ${ruleKey} ${nextEnabled ? "activated" : "paused"}.`
    );
  };

  const handleChangeQuotaAppFile = async (ruleKey: string, appFile: string) => {
    const next = autoQuotaRules.map((r) =>
      `${r.startTime || "00:00"}-${r.endTime || r.time}` === ruleKey
        ? { ...r, appFile }
        : r
    );
    setAutoQuotaRules(next);
    const label = appFile ? appFile.split("/").pop() || appFile : "App #1";
    await persistConfigPatch(
      { scheduleMode: "quota", quotaRules: next },
      `Schedule ${ruleKey} → ${label}.`
    );
  };

  const handleRemoveQuotaRule = async (ruleKey: string) => {
    const next = autoQuotaRules.filter(
      (r) => `${r.startTime || "00:00"}-${r.endTime || r.time}` !== ruleKey
    );
    setAutoQuotaRules(next);
    if (next.length > 0) {
      await persistConfigPatch(
        { scheduleMode: "quota", quotaRules: next },
        `Removed ${ruleKey} schedule.`
      );
    }
  };

  const handleAddRecipientSlot = async () => {
    const uid = newRecipientUid.trim();
    const uname = newRecipientUname.trim();
    if (!uid && !uname) {
      appSlot.setErrorMsg("Enter a Telegram User ID or @username first.");
      return;
    }
    const next = [...autoRecipients, { userId: uid, username: uname, enabled: true }];
    await persistConfigPatch(
      { recipients: next },
      `Added recipient slot ${uname || uid}.`
    );
    setNewRecipientUid("");
    setNewRecipientUname("");
  };

  const handleToggleRecipientSlot = async (idx: number) => {
    const next = autoRecipients.map((slot, i) =>
      i === idx ? { ...slot, enabled: !slot.enabled } : slot
    );
    setAutoRecipients(next);
    await persistConfigPatch({ recipients: next });
  };

  const handleRemoveRecipientSlot = async (idx: number) => {
    const target = autoRecipients[idx];
    const next = autoRecipients.filter((_, i) => i !== idx);
    setAutoRecipients(next);
    await persistConfigPatch(
      { recipients: next },
      `Removed recipient ${target?.username || target?.userId || `#${idx + 1}`}.`
    );
  };

  const handleRunNextQueuedNow = async () => {
    setAutoBusy(true);
    setAutoNotice(null);
    try {
      const resp = await fetch(`${API_BASE}/api/automation/run-now`, {
        method: "POST",
      });
      const body = await resp.json();
      if (body.status) {
        setAutoStatus(body.status as AutomationStatus);
      }
      if (!body.ok) {
        setAutoNotice(body.detail || "No reference image available.");
        return;
      }
      const run: AutomationRunRecord = body.run;
      seenAutoRunIdRef.current = run.id;
      setAutoNotice(
        `Processed ${run.sourceFile}${
          run.secondarySourceFile ? ` + ${run.secondarySourceFile}` : ""
        } · Telegram: ${run.telegramStatus}`
      );
      await loadRunSourceIntoEditor(run);
    } catch (err) {
      appSlot.setErrorMsg(
        err instanceof Error ? err.message : "Failed to run queued image"
      );
    } finally {
      setAutoBusy(false);
    }
  };

  const handleResetRandomCycle = async () => {
    setAutoBusy(true);
    setAutoNotice(null);
    try {
      const resp = await fetch(`${API_BASE}/api/automation/reset-cycle`, {
        method: "POST",
      });
      if (resp.ok) {
        setAutoStatus((await resp.json()) as AutomationStatus);
        setAutoNotice("Fresh random cycle reshuffled.");
      }
    } finally {
      setAutoBusy(false);
    }
  };

  const handleTestTelegramBot = async () => {
    const { list: mergedRecipients, addedDraft } = mergeDraftIntoRecipients();
    setAutoBusy(true);
    setAutoNotice(null);
    try {
      const cfgResp = await fetch(`${API_BASE}/api/automation/config`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          processingMode: autoProcessingMode,
          telegramBotToken: autoTelegramToken || undefined,
          recipients: mergedRecipients,
          adminUserIds: autoAdminIdsText,
        }),
      });
      const cfgBody = await cfgResp.json();
      if (!cfgResp.ok) {
        throw new Error(cfgBody.detail || "Invalid Telegram recipient settings");
      }
      if (addedDraft) {
        setNewRecipientUid("");
        setNewRecipientUname("");
      }
      const resp = await fetch(`${API_BASE}/api/automation/test-telegram`, {
        method: "POST",
      });
      const body = await resp.json();
      if (!resp.ok) {
        throw new Error(body.detail || "Telegram test failed");
      }
      const stResp = await fetch(`${API_BASE}/api/automation/status`);
      if (stResp.ok) {
        const nextSt = (await stResp.json()) as AutomationStatus;
        setAutoStatus(nextSt);
        const syncedRecipients = normalizeRecipientsFromStatus(nextSt);
        seenServerRecipientsRef.current = recipientsSig(syncedRecipients);
        setAutoRecipients(syncedRecipients);
      }
      setAutoTelegramToken("");
      setAutoNotice(body.detail || "Test message sent.");
    } catch (err) {
      appSlot.setErrorMsg(
        err instanceof Error ? err.message : "Telegram test failed"
      );
    } finally {
      setAutoBusy(false);
    }
  };

  const handleExport = async () => {
    if (comparingOriginal) {
      setComparingOriginal(false);
    }
    const ext = exportFormat === "jpeg" ? "jpg" : "png";

    if (workspaceMode === "dual") {
      const leftCap = appSlot.captureCleanDataUrl(exportFormat);
      const rightCap = withdrawalSlot.captureCleanDataUrl(exportFormat);
      if (leftCap && rightCap) {
        const combinedUrl = await composeDualExportDataUrl(
          leftCap.dataUrl,
          rightCap.dataUrl,
          exportFormat
        );
        const outName = `dual-payment-proof-edited.${ext}`;
        const link = document.createElement("a");
        link.href = combinedUrl;
        link.download = outName;
        link.click();
        setHasExported(true);
        setExportNotice(`Exported ${outName}`);
        window.setTimeout(() => setExportNotice(null), 3500);
        return;
      }
    }

    const singleCap = activeSlot.captureCleanDataUrl(exportFormat);
    if (!singleCap) return;
    const baseName =
      singleCap.meta.fileName.replace(/\.[^.]+$/, "") || "photext-edit";
    const outName = `${baseName}-edited.${ext}`;
    const link = document.createElement("a");
    link.href = singleCap.dataUrl;
    link.download = outName;
    link.click();
    setHasExported(true);
    setExportNotice(`Exported ${outName}`);
    window.setTimeout(() => setExportNotice(null), 3500);
  };

  const handleFilePickedForSlot = async (
    file: File | undefined,
    pane: "app" | "withdrawal"
  ) => {
    if (!file) return;
    if (!file.type.startsWith("image/")) {
      appSlot.setErrorMsg("Please select a PNG, JPEG, or WebP raster image.");
      return;
    }
    setActivePane(pane);
    setHasExported(false);
    if (pane === "app") {
      const loaded = await appSlot.loadDocument({
        isSample: false,
        fileName: file.name,
        file,
      });
      if (loaded && workspaceMode === "dual") {
        await syncWithdrawalFromAppRegions(loaded);
      }
    } else {
      const credCents = extractCreditedCentsFromRegions(appSlot.regionsRef.current);
      await withdrawalSlot.loadDocument({
        isSample: false,
        fileName: file.name,
        file,
        overrideCreditedCents: credCents,
      });
    }
  };

  const anyLoading =
    appSlot.ocrLoading || (workspaceMode === "dual" && withdrawalSlot.ocrLoading);
  const anyAnalyzing =
    appSlot.regions.some((r) => r.analyzing) ||
    (workspaceMode === "dual" && withdrawalSlot.regions.some((r) => r.analyzing));
  const editedCount =
    appSlot.regions.filter((r) => r.activated).length +
    (workspaceMode === "dual"
      ? withdrawalSlot.regions.filter((r) => r.activated).length
      : 0);
  const totalRegionCount =
    appSlot.regions.length +
    (workspaceMode === "dual" ? withdrawalSlot.regions.length : 0);
  const activeError = appSlot.errorMsg || withdrawalSlot.errorMsg;

  const currentStep = hasExported
    ? "Export"
    : editedCount > 0
      ? "Cleanup"
      : totalRegionCount > 0
        ? "Regions"
        : "Upload";

  const renderFieldGroup = (
    titlePrefix: string | null,
    slotName: "app" | "withdrawal",
    fields: {
      dates: DetectedFieldItem[];
      times: DetectedFieldItem[];
      amounts: DetectedFieldItem[];
      names?: DetectedFieldItem[];
      linkedWithdrawal?: boolean;
    },
    currentSelectedId: string | null,
    isCurrentSlot: boolean
  ) => (
    <div className="smart-fields-stack">
      {titlePrefix && (
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            paddingBottom: 2,
            borderBottom: "1px solid var(--hairline-soft)",
          }}
        >
          <span style={{ fontSize: 12, fontWeight: 600, color: "var(--ink)" }}>
            {titlePrefix}
          </span>
          <span className="section-meta">
            {slotName === "app" ? "Fixed Base" : "Linked to Credited"}
          </span>
        </div>
      )}

      <div className="smart-field-block">
        <h3 className="smart-field-heading">
          <Calendar size={13} />
          <span>Date</span>
        </h3>
        {fields.dates.length === 0 ? (
          <p className="smart-field-empty">No date detected</p>
        ) : (
          fields.dates.map((d, idx) => (
            <div key={`${slotName}-${d.regionId}-d-${idx}`} className="smart-field-row">
              <button
                type="button"
                className={`smart-field-btn ${
                  isCurrentSlot && currentSelectedId === d.regionId ? "active" : ""
                }`}
                onClick={() => {
                  const s = slotName === "withdrawal" ? withdrawalSlot : appSlot;
                  s.focusRegion(d.regionId);
                }}
              >
                <span className="smart-field-val">{d.currentValue}</span>
                {d.originalValue !== d.currentValue && (
                  <span className="smart-field-orig">was {d.originalValue}</span>
                )}
              </button>
            </div>
          ))
        )}
      </div>

      <div className="smart-field-block">
        <h3 className="smart-field-heading">
          <Clock size={13} />
          <span>Time</span>
        </h3>
        {fields.times.length === 0 ? (
          <p className="smart-field-empty">No time detected</p>
        ) : (
          fields.times.map((t, idx) => (
            <div key={`${slotName}-${t.regionId}-t-${idx}`} className="smart-field-row">
              <button
                type="button"
                className={`smart-field-btn ${
                  isCurrentSlot && currentSelectedId === t.regionId ? "active" : ""
                }`}
                onClick={() => {
                  const s = slotName === "withdrawal" ? withdrawalSlot : appSlot;
                  s.focusRegion(t.regionId);
                }}
              >
                <span className="smart-field-val">{t.currentValue}</span>
                {t.originalValue !== t.currentValue && (
                  <span className="smart-field-orig">was {t.originalValue}</span>
                )}
              </button>
            </div>
          ))
        )}
      </div>

      <div className="smart-field-block">
        <h3 className="smart-field-heading" style={{ justifyContent: "space-between" }}>
          <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
            <Banknote size={13} />
            <span>Amount</span>
          </span>
          {fields.linkedWithdrawal ? (
            <span className="section-meta" style={{ fontWeight: 500 }}>
              10% fee linked
            </span>
          ) : (
            slotName === "withdrawal" &&
            workspaceMode === "dual" && (
              <span className="section-meta" style={{ fontWeight: 500 }}>
                Credited match
              </span>
            )
          )}
        </h3>
        {fields.amounts.length === 0 ? (
          <p className="smart-field-empty">No amount detected</p>
        ) : (
          fields.amounts.map((a, idx) => (
            <div key={`${slotName}-${a.regionId}-a-${idx}`} className="smart-field-row">
              <button
                type="button"
                className={`smart-field-btn ${
                  isCurrentSlot && currentSelectedId === a.regionId ? "active" : ""
                }`}
                title={a.roleLabel ? `${a.roleLabel}` : undefined}
                onClick={() => {
                  const s = slotName === "withdrawal" ? withdrawalSlot : appSlot;
                  s.focusRegion(a.regionId);
                }}
              >
                <span className="smart-field-val">
                  {a.prefix ? `${a.prefix} ` : ""}
                  {a.currentValue}
                </span>
                {a.originalValue !== a.currentValue && (
                  <span className="smart-field-orig">was {a.originalValue}</span>
                )}
              </button>
              <button
                type="button"
                className="icon-btn"
                aria-label="Randomize amount"
                title={
                  a.roleLabel
                    ? `Re-roll ${a.roleLabel}`
                    : "Generate new random amount"
                }
                onClick={() => void handleRandomizeAmount(a.regionId, slotName)}
              >
                <Shuffle size={12} />
              </button>
            </div>
          ))
        )}
      </div>

      {(fields.names?.length ?? 0) > 0 && (
        <div className="smart-field-block">
          <h3 className="smart-field-heading">
            <span>Recipient (To:)</span>
          </h3>
          {(fields.names ?? []).map((n, idx) => (
            <div key={`${slotName}-${n.regionId}-n-${idx}`} className="smart-field-row">
              <button
                type="button"
                className={`smart-field-btn ${
                  isCurrentSlot && currentSelectedId === n.regionId ? "active" : ""
                }`}
                onClick={() => {
                  const s = slotName === "withdrawal" ? withdrawalSlot : appSlot;
                  s.focusRegion(n.regionId);
                }}
              >
                <span className="smart-field-val">
                  {n.prefix ? `${n.prefix} ` : ""}
                  {n.currentValue}
                </span>
                {n.originalValue !== n.currentValue && (
                  <span className="smart-field-orig">was {n.originalValue}</span>
                )}
              </button>
              <button
                type="button"
                className="icon-btn"
                aria-label="Randomize recipient name"
                title="Generate new recipient name"
                onClick={() => void handleRandomizeName(n.regionId, slotName)}
              >
                <Shuffle size={12} />
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar-left">
          <div className="brand-mark">
            <ScanText size={18} strokeWidth={2} />
            <h1 className="brand-title">PhoText Local</h1>
          </div>
          <nav className="workflow-crumb" aria-label="Workflow stage">
            <span className={`workflow-step ${currentStep === "Upload" ? "active" : ""}`}>
              Upload
            </span>
            <span>/</span>
            <span className={`workflow-step ${currentStep === "Regions" ? "active" : ""}`}>
              Regions ({totalRegionCount})
            </span>
            <span>/</span>
            <span className={`workflow-step ${currentStep === "Cleanup" ? "active" : ""}`}>
              Cleanup ({editedCount})
            </span>
            <span>/</span>
            <span className={`workflow-step ${currentStep === "Export" ? "active" : ""}`}>
              Export
            </span>
          </nav>
        </div>

        <div className="topbar-actions">
          <div className="mode-segmented" role="group" aria-label="Workspace processing mode">
            <button
              type="button"
              className={`mode-seg-btn ${workspaceMode === "single" ? "active" : ""}`}
              onClick={() => void handleSwitchWorkspaceMode("single")}
              title="Single image editing mode"
            >
              Single
            </button>
            <button
              type="button"
              className={`mode-seg-btn ${workspaceMode === "dual" ? "active" : ""}`}
              onClick={() => void handleSwitchWorkspaceMode("dual")}
              title="Simultaneous Dual Proof mode (Application Payment + Withdrawal Payment)"
            >
              <Columns2 size={12} style={{ verticalAlign: "-1px", marginRight: 4 }} />
              Dual
            </button>
          </div>

          <input
            ref={fileInputRef}
            type="file"
            accept="image/png,image/jpeg,image/webp"
            hidden
            onChange={(e) => {
              void handleFilePickedForSlot(
                e.target.files?.[0],
                workspaceMode === "dual" ? activePane : "app"
              );
              e.target.value = "";
            }}
          />
          <input
            ref={appPaneFileRef}
            type="file"
            accept="image/png,image/jpeg,image/webp"
            hidden
            onChange={(e) => {
              void handleFilePickedForSlot(e.target.files?.[0], "app");
              e.target.value = "";
            }}
          />
          <input
            ref={withdPaneFileRef}
            type="file"
            accept="image/png,image/jpeg,image/webp"
            hidden
            onChange={(e) => {
              void handleFilePickedForSlot(e.target.files?.[0], "withdrawal");
              e.target.value = "";
            }}
          />

          <button
            type="button"
            className="btn btn-dark"
            onClick={() => fileInputRef.current?.click()}
            disabled={anyLoading}
          >
            <Upload size={15} />
            <span>
              Upload<span className="hide-xs"> Image</span>
            </span>
          </button>

          {workspaceMode === "dual" && (
            <button
              type="button"
              className="btn btn-dark"
              onClick={() => void loadDualPairFromServer(null, { advancePreview: true })}
              disabled={anyLoading}
              title="Load fixed Application Payment + next looped Withdrawal Payment"
            >
              <Layers size={15} />
              <span className="hide-xs">Load Pair</span>
            </button>
          )}

          <button
            type="button"
            className="btn btn-dark"
            onClick={() => {
              const meta = activeSlot.imageMetaRef.current;
              if (!meta) return;
              const now = new Date();
              if (workspaceMode === "dual" && activeSlot.slotId === "withdrawal") {
                const credCents = extractCreditedCentsFromRegions(
                  appSlot.regionsRef.current
                );
                void withdrawalSlot.loadDocument({
                  isSample: meta.isSample,
                  fileName: meta.fileName,
                  dataUrl: meta.dataUrl,
                  now,
                  overrideCreditedCents: credCents,
                });
                return;
              }
              void (async () => {
                const loaded = await activeSlot.loadDocument({
                  isSample: meta.isSample,
                  fileName: meta.fileName,
                  dataUrl: meta.dataUrl,
                  now,
                });
                if (loaded && workspaceMode === "dual" && activeSlot.slotId === "app") {
                  await syncWithdrawalFromAppRegions(loaded, now);
                }
              })();
            }}
            disabled={anyLoading || !activeSlot.imageMeta}
            title="Re-run OCR"
          >
            <RotateCcw size={15} />
            <span className="hide-xs">Re-run OCR</span>
          </button>

          <button
            type="button"
            className={`btn btn-dark ${autoDrawerOpen ? "is-active" : ""}`}
            onClick={() => {
              setAutoDrawerOpen((v) => !v);
              setEngineDrawerOpen(false);
            }}
            title="Manage folder queue, trigger schedule & Telegram delivery"
          >
            <CalendarClock size={15} />
            <span className="hide-xs">Schedule</span>
            <span className={`queue-dot ${autoStatus?.config.enabled ? "on" : ""}`} />
            {autoStatus && (
              <span className="section-meta" style={{ color: "inherit" }}>
                ({autoStatus.queue.count})
              </span>
            )}
          </button>

          <button
            type="button"
            className={`btn btn-dark ${engineDrawerOpen ? "is-active" : ""}`}
            onClick={() => {
              setEngineDrawerOpen((v) => !v);
              setAutoDrawerOpen(false);
            }}
            title="Configure OCR engine or optional BYO API key"
          >
            <KeyRound size={15} />
            <span className="hide-xs">
              {ocrProvider === "local" ? "Offline OCR" : "Cloud OCR"}
            </span>
          </button>

          <select
            aria-label="Export format"
            className="btn btn-dark"
            value={exportFormat}
            onChange={(e) => setExportFormat(e.target.value as "png" | "jpeg")}
          >
            <option value="png">PNG</option>
            <option value="jpeg">JPEG</option>
          </select>

          <button
            type="button"
            className="btn btn-dark"
            onClick={() => void handlePushCurrentToTelegram()}
            disabled={anyLoading || pushBusy || !appSlot.imageMeta}
            title={
              workspaceMode === "dual"
                ? "Push current edited Application + Withdrawal pair attached together to Telegram"
                : "Push current edited canvas to Telegram"
            }
          >
            <Send size={14} />
            <span>{pushBusy ? "Sending..." : "Send to TG"}</span>
          </button>

          <button
            type="button"
            className="btn btn-primary"
            onClick={() => void handleExport()}
            disabled={anyLoading || !appSlot.imageMeta}
          >
            <Download size={15} />
            <span>Export</span>
          </button>
        </div>
      </header>

      {engineDrawerOpen && (
        <div className="byo-panel">
          <strong>OCR Engine:</strong>
          <label style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
            <input
              type="radio"
              name="ocrProvider"
              checked={ocrProvider === "local"}
              onChange={() => {
                ocrProviderRef.current = "local";
                setOcrProvider("local");
              }}
            />
            Local Offline (RapidOCR ONNX)
          </label>
          <label style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
            <input
              type="radio"
              name="ocrProvider"
              checked={ocrProvider === "openai"}
              onChange={() => {
                ocrProviderRef.current = "openai";
                setOcrProvider("openai");
              }}
            />
            Optional BYO OpenAI Vision Key
          </label>
          {ocrProvider === "openai" && (
            <input
              type="password"
              className="text-input"
              style={{ width: 260, padding: "4px 8px" }}
              placeholder="sk-... (never stored on disk)"
              value={byoApiKey}
              onChange={(e) => {
                byoApiKeyRef.current = e.target.value;
                setByoApiKey(e.target.value);
              }}
            />
          )}
        </div>
      )}

      {autoDrawerOpen && (
        <section className="automation-drawer" aria-label="Folders, schedule and Telegram controls">
          <input
            ref={appPoolUploadRef}
            type="file"
            multiple
            accept="image/png,image/jpeg,image/webp"
            hidden
            onChange={(e) => {
              void handlePoolUploadFiles(e.target.files, "Application Payment");
              e.target.value = "";
            }}
          />
          <input
            ref={withdPoolUploadRef}
            type="file"
            multiple
            accept="image/png,image/jpeg,image/webp"
            hidden
            onChange={(e) => {
              void handlePoolUploadFiles(e.target.files, "Withdrawal Payment");
              e.target.value = "";
            }}
          />

          <div className="auto-top-row">
            <div className="auto-inline">
              <div className="auto-tabs" role="tablist" aria-label="Automation panels">
                <button
                  type="button"
                  role="tab"
                  aria-selected={autoTab === "folders"}
                  className={`auto-tab-btn ${autoTab === "folders" ? "active" : ""}`}
                  onClick={() => setAutoTab("folders")}
                >
                  Folders ({autoStatus?.queue.count ?? 0})
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={autoTab === "schedule"}
                  className={`auto-tab-btn ${autoTab === "schedule" ? "active" : ""}`}
                  onClick={() => setAutoTab("schedule")}
                >
                  Schedule &amp; Quotas
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={autoTab === "telegram"}
                  className={`auto-tab-btn ${autoTab === "telegram" ? "active" : ""}`}
                  onClick={() => setAutoTab("telegram")}
                >
                  Telegram
                </button>
              </div>
              {autoNotice && (
                <span className="status-pill status-ready">{autoNotice}</span>
              )}
            </div>

            <div className="auto-inline">
              <button
                type="button"
                className="btn btn-light"
                onClick={() => void handleRunNextQueuedNow()}
                disabled={autoBusy}
                title="Auto-pick from folders, edit & push live test to Telegram"
              >
                <Play size={13} />
                <span>Auto Test → TG</span>
              </button>
              <button
                type="button"
                className="btn btn-light"
                onClick={() => void handlePushCurrentToTelegram()}
                disabled={anyLoading || pushBusy || !appSlot.imageMeta}
                title="Push the currently edited workspace image(s) to Telegram"
              >
                <Send size={13} />
                <span>Send Canvas → TG</span>
              </button>
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => void handleSaveAutomationConfig(false)}
                disabled={autoBusy}
              >
                <span>Save Settings</span>
              </button>
            </div>
          </div>

          {autoTab === "folders" && (
            <div className="folder-split-grid">
              <div className="folder-card">
                <div className="folder-card-head">
                  <div>
                    <strong style={{ fontSize: 12 }}>Application Payment</strong>
                    <div className="section-meta">
                      Image 1 · Pick #1/#2 in Schedule ({autoStatus?.queue.categories?.["Application Payment"] ?? 0})
                    </div>
                  </div>
                  <button
                    type="button"
                    className="btn btn-primary"
                    style={{ height: 28, fontSize: 12 }}
                    onClick={() => appPoolUploadRef.current?.click()}
                    disabled={autoBusy}
                  >
                    <Upload size={12} />
                    <span>+ Add Image</span>
                  </button>
                </div>

                {(autoStatus?.queue.applicationFiles ?? []).length === 0 ? (
                  <p className="smart-field-empty">No Application Payment images yet.</p>
                ) : (
                  <div className="folder-file-list">
                    {(
                      autoStatus?.queue.applicationItems ??
                      (autoStatus?.queue.applicationFiles ?? []).map((rel, i) => ({
                        id: i + 1,
                        relPath: rel,
                        filename: rel.split("/").pop() || rel,
                        tag: rel,
                        usedInLoop: false,
                      }))
                    ).map((item) => {
                      const rel = item.relPath;
                      const fname = item.filename;
                      return (
                        <div key={rel} className="folder-file-row">
                          <span
                            className="status-pill"
                            style={{ minWidth: 32, textAlign: "center", fontWeight: 700 }}
                          >
                            #{item.id}
                          </span>
                          <img
                            src={`${API_BASE}/api/automation/pool-image?file=${encodeURIComponent(rel)}`}
                            alt={fname}
                            className="folder-thumb"
                          />
                          <span className="folder-file-name" title={fname}>
                            {fname}
                          </span>
                          <button
                            type="button"
                            className="icon-btn"
                            aria-label={`Delete ${fname}`}
                            title={`Delete ${fname}`}
                            onClick={() => void handleDeletePoolFile(rel)}
                            disabled={autoBusy}
                          >
                            <Trash2 size={12} />
                          </button>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>

              <div className="folder-card">
                <div className="folder-card-head">
                  <div>
                    <strong style={{ fontSize: 12 }}>Withdrawal Payment</strong>
                    <div className="section-meta">
                      Image 2 · Random Loop ({autoStatus?.queue.categories?.["Withdrawal Payment"] ?? 0} ·{" "}
                      {autoStatus?.queue.withdrawalCycleRemainingCount ?? 0} left)
                    </div>
                  </div>
                  <div className="auto-inline">
                    <button
                      type="button"
                      className="btn btn-light"
                      style={{ height: 28, fontSize: 12 }}
                      onClick={() => void handleResetRandomCycle()}
                      disabled={autoBusy}
                      title="Reshuffle loop"
                    >
                      <Shuffle size={12} />
                      <span>Reset Loop</span>
                    </button>
                    <button
                      type="button"
                      className="btn btn-primary"
                      style={{ height: 28, fontSize: 12 }}
                      onClick={() => withdPoolUploadRef.current?.click()}
                      disabled={autoBusy}
                    >
                      <Upload size={12} />
                      <span>+ Add Image</span>
                    </button>
                  </div>
                </div>

                {(autoStatus?.queue.withdrawalFiles ?? []).length === 0 ? (
                  <p className="smart-field-empty">No Withdrawal Payment images yet.</p>
                ) : (
                  <div className="folder-file-list">
                    {(
                      autoStatus?.queue.withdrawalItems ??
                      (autoStatus?.queue.withdrawalFiles ?? []).map((rel, i) => ({
                        id: i + 1,
                        relPath: rel,
                        filename: rel.split("/").pop() || rel,
                        tag: rel,
                        usedInLoop: false,
                      }))
                    ).map((item) => {
                      const rel = item.relPath;
                      const fname = item.filename;
                      return (
                        <div key={rel} className="folder-file-row">
                          <span
                            className="status-pill"
                            style={{ minWidth: 32, textAlign: "center", fontWeight: 700 }}
                          >
                            #{item.id}
                          </span>
                          <img
                            src={`${API_BASE}/api/automation/pool-image?file=${encodeURIComponent(rel)}`}
                            alt={fname}
                            className="folder-thumb"
                          />
                          <span className="folder-file-name" title={fname}>
                            {fname}
                          </span>
                          <span
                            className={`status-pill ${item.usedInLoop ? "" : "status-ready"}`}
                            style={{ fontSize: 10 }}
                            title={
                              item.usedInLoop
                                ? "Already sent in current loop"
                                : "Remaining in current loop"
                            }
                          >
                            {item.usedInLoop ? "Used" : "In Loop"}
                          </span>
                          <button
                            type="button"
                            className="icon-btn"
                            aria-label={`Delete ${fname}`}
                            title={`Delete ${fname}`}
                            onClick={() => void handleDeletePoolFile(rel)}
                            disabled={autoBusy}
                          >
                            <Trash2 size={12} />
                          </button>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            </div>
          )}

          {autoTab === "schedule" && (
            <div className="auto-grid" style={{ gridTemplateColumns: "1fr 1.25fr" }}>
              <div className="auto-group">
                <h3 className="auto-group-title">
                  <CalendarClock size={13} />
                  <span>Automation Mode</span>
                </h3>
                <div className="auto-inline">
                  <label className="auto-inline" style={{ cursor: "pointer" }}>
                    <input
                      type="checkbox"
                      checked={autoEnabled}
                      onChange={(e) => setAutoEnabled(e.target.checked)}
                    />
                    <span>Enable automatic triggers</span>
                  </label>
                  <label className="auto-inline" style={{ cursor: "pointer" }}>
                    <input
                      type="checkbox"
                      checked={autoLoadInUi}
                      onChange={(e) => setAutoLoadInUi(e.target.checked)}
                    />
                    <span>Auto-load in editor</span>
                  </label>
                </div>
                <div className="auto-inline">
                  <select
                    aria-label="Schedule processing mode"
                    className="select-input"
                    value={autoProcessingMode}
                    onChange={(e) =>
                      setAutoProcessingMode(e.target.value as ProcessingMode)
                    }
                  >
                    <option value="dual">Dual Paired Mode (App + Withdrawal)</option>
                    <option value="single">Single Image Mode</option>
                  </select>
                  <select
                    aria-label="Trigger schedule type"
                    className="select-input"
                    value={autoMode}
                    onChange={(e) => setAutoMode(e.target.value as ScheduleMode)}
                  >
                    <option value="quota">Daily Schedule</option>
                    <option value="daily">Daily at fixed time(s)</option>
                    <option value="interval">Every N minutes</option>
                    <option value="once">One-time date &amp; time</option>
                  </select>
                </div>
                {autoMode === "daily" && (
                  <label className="auto-field-label">
                    <span>Trigger times (HH:MM, comma-separated)</span>
                    <input
                      type="text"
                      aria-label="Daily trigger times"
                      className="text-input"
                      value={autoTimesText}
                      onChange={(e) => setAutoTimesText(e.target.value)}
                      placeholder="09:00, 14:30, 21:00"
                    />
                  </label>
                )}
                {autoMode === "interval" && (
                  <label className="auto-field-label">
                    <span>Interval (minutes)</span>
                    <input
                      type="number"
                      min={1}
                      max={10080}
                      className="text-input"
                      value={autoIntervalMins}
                      onChange={(e) =>
                        setAutoIntervalMins(Math.max(1, Number(e.target.value) || 1))
                      }
                    />
                  </label>
                )}
                {autoMode === "once" && (
                  <label className="auto-field-label">
                    <span>Run once at local time</span>
                    <input
                      type="datetime-local"
                      className="text-input"
                      value={autoRunAt}
                      onChange={(e) => setAutoRunAt(e.target.value)}
                    />
                  </label>
                )}
              </div>

              <div className="auto-group">
                <div className="folder-card-head">
                  <h3 className="auto-group-title">
                    <Clock size={13} />
                    <span>Daily Schedule (Auto-Divided)</span>
                  </h3>
                  <button
                    type="button"
                    className="icon-btn"
                    style={{ height: 24, fontSize: 11, padding: "0 8px" }}
                    onClick={() => void handleSaveAutomationConfig(false, true)}
                    disabled={autoBusy}
                  >
                    Reset Today&apos;s Count
                  </button>
                </div>
                <div className="quota-list">
                  {autoQuotaRules.map((rule) => {
                    const st = rule.startTime || "00:00";
                    const et = rule.endTime || rule.time || "23:59";
                    const rKey = `${st}-${et}`;
                    const isEnabled = rule.enabled !== false;
                    const live = autoStatus?.quotaPlan?.rules.find(
                      (p) => (p.ruleKey ? p.ruleKey === rKey : p.time === et)
                    );
                    const [sh, sm] = st.split(":").map(Number);
                    const [eh, em] = et.split(":").map(Number);
                    const winMins = Math.max(1, (eh * 60 + em) - (sh * 60 + sm));
                    const everyMins =
                      live?.intervalMinutes ??
                      Math.round((winMins / Math.max(1, rule.count)) * 10) / 10;
                    const stateNote = !isEnabled
                      ? "Inactive"
                      : live
                        ? live.status === "done"
                          ? `${live.sent}/${live.count} done`
                          : live.status === "passed"
                            ? `${live.sent}/${live.count} passed`
                            : live.nextTriggerAt
                              ? `${live.sent}/${live.count} · next ${live.nextTriggerAt.slice(11, 16)}`
                              : `${live.sent}/${live.count}`
                        : `0/${rule.count}`;
                    return (
                      <div key={rKey} className="quota-row">
                        <input
                          type="checkbox"
                          aria-label={`Toggle schedule ${rKey}`}
                          checked={isEnabled}
                          onChange={(e) => void handleToggleQuotaRule(rKey, e.target.checked)}
                          disabled={autoBusy}
                          title={isEnabled ? "Active (click to pause)" : "Inactive (click to activate)"}
                        />
                        <span style={{ fontWeight: 600, opacity: isEnabled ? 1 : 0.55 }}>
                          {st} → {et}
                        </span>
                        <span className="section-meta">
                          {rule.count} img ({everyMins}m)
                        </span>
                        <select
                          aria-label={`Application proof for ${rKey}`}
                          className="select-input"
                          style={{ height: 24, fontSize: 11, width: "auto", maxWidth: 130, padding: "0 4px" }}
                          value={rule.appFile || ""}
                          onChange={(e) => void handleChangeQuotaAppFile(rKey, e.target.value)}
                          disabled={autoBusy}
                        >
                          <option value="">App #1 (default)</option>
                          {(
                            autoStatus?.queue.applicationItems ??
                            (autoStatus?.queue.applicationFiles ?? []).map((rel, i) => ({
                              id: i + 1,
                              relPath: rel,
                              filename: rel.split("/").pop() || rel,
                            }))
                          ).map((appIt) => (
                            <option key={appIt.relPath} value={appIt.relPath}>
                              #{appIt.id} · {appIt.filename.slice(0, 14)}
                            </option>
                          ))}
                        </select>
                        <span
                          className={`status-pill ${isEnabled ? "status-ready" : ""}`}
                          style={{ marginLeft: "auto" }}
                        >
                          {stateNote}
                        </span>
                        <button
                          type="button"
                          className="icon-btn"
                          aria-label={`Remove schedule ${rKey}`}
                          onClick={() => void handleRemoveQuotaRule(rKey)}
                          disabled={autoBusy || autoQuotaRules.length <= 1}
                        >
                          <Trash2 size={12} />
                        </button>
                      </div>
                    );
                  })}
                </div>
                <div className="auto-inline" style={{ marginTop: 4 }}>
                  <input
                    type="time"
                    aria-label="Schedule start time"
                    className="text-input"
                    style={{ width: 105 }}
                    value={newQuotaStartTime}
                    onChange={(e) => setNewQuotaStartTime(e.target.value)}
                  />
                  <span className="section-meta">to</span>
                  <input
                    type="time"
                    aria-label="Schedule end time"
                    className="text-input"
                    style={{ width: 105 }}
                    value={newQuotaEndTime}
                    onChange={(e) => setNewQuotaEndTime(e.target.value)}
                  />
                  <input
                    type="number"
                    aria-label="Schedule image count"
                    min={1}
                    max={100}
                    className="text-input"
                    style={{ width: 64 }}
                    value={newQuotaCount}
                    onChange={(e) =>
                      setNewQuotaCount(Math.max(1, Math.min(100, Number(e.target.value) || 1)))
                    }
                  />
                  <select
                    aria-label="New schedule application proof"
                    className="select-input"
                    style={{ height: 30, fontSize: 12, width: "auto", maxWidth: 140 }}
                    value={newQuotaAppFile}
                    onChange={(e) => setNewQuotaAppFile(e.target.value)}
                  >
                    <option value="">App #1 (default)</option>
                    {(
                      autoStatus?.queue.applicationItems ??
                      (autoStatus?.queue.applicationFiles ?? []).map((rel, i) => ({
                        id: i + 1,
                        relPath: rel,
                        filename: rel.split("/").pop() || rel,
                      }))
                    ).map((appIt) => (
                      <option key={appIt.relPath} value={appIt.relPath}>
                        #{appIt.id} · {appIt.filename.slice(0, 14)}
                      </option>
                    ))}
                  </select>
                  <button
                    type="button"
                    className="btn btn-light"
                    style={{ height: 30 }}
                    onClick={() => void handleAddQuotaRule()}
                    disabled={autoBusy}
                  >
                    <Plus size={12} />
                    <span>Add Schedule</span>
                  </button>
                </div>
              </div>
            </div>
          )}

          {autoTab === "telegram" && (
            <div className="auto-grid" style={{ gridTemplateColumns: "1.4fr 1fr" }}>
              <div className="auto-group">
                <h3 className="auto-group-title">
                  <Send size={13} />
                  <span>Telegram Recipient &amp; Bot</span>
                </h3>
                <label className="auto-field-label">
                  <span>Bot Token (@BotFather)</span>
                  <input
                    type="password"
                    aria-label="Telegram bot token"
                    className="text-input"
                    placeholder={
                      autoStatus?.config.hasBotToken
                        ? `Saved (${autoStatus.config.botTokenMasked}) — enter to update`
                        : "123456:ABC-DEF..."
                    }
                    value={autoTelegramToken}
                    onChange={(e) => setAutoTelegramToken(e.target.value)}
                  />
                </label>
                <div className="recipient-head">
                  <span className="control-label">
                    Target Recipients ({autoRecipients.length})
                  </span>
                  <span className="meta-line">
                    {autoRecipients.filter((r) => r.enabled && r.userId.trim()).length} ready
                    {autoRecipients.some((r) => r.enabled && !r.userId.trim() && r.username.trim())
                      ? ` · ${
                          autoRecipients.filter(
                            (r) => r.enabled && !r.userId.trim() && r.username.trim()
                          ).length
                        } pending /start`
                      : ""}
                  </span>
                </div>

                {autoRecipients.length > 0 && (
                  <div className="recipient-list">
                    {autoRecipients.map((slot, idx) => {
                      const slotReady = Boolean(slot.userId.trim());
                      const hasUnameOnly = !slotReady && Boolean(slot.username.trim());
                      return (
                        <div key={`rec-slot-${idx}`} className="recipient-row">
                          <input
                            type="checkbox"
                            checked={slot.enabled}
                            onChange={() => void handleToggleRecipientSlot(idx)}
                            aria-label={`Enable recipient slot ${idx + 1}`}
                            title="Include this recipient slot when sending"
                            disabled={autoBusy}
                          />
                          <span className="recipient-slot-tag">Slot #{idx + 1}</span>
                          <input
                            type="text"
                            aria-label={`Recipient slot ${idx + 1} user ID`}
                            className="text-input recipient-input"
                            placeholder="User ID"
                            value={slot.userId}
                            onChange={(e) =>
                              setAutoRecipients((prev) =>
                                prev.map((row, i) =>
                                  i === idx ? { ...row, userId: e.target.value } : row
                                )
                              )
                            }
                          />
                          <input
                            type="text"
                            aria-label={`Recipient slot ${idx + 1} username`}
                            className="text-input recipient-input"
                            placeholder="@username"
                            value={slot.username}
                            onChange={(e) =>
                              setAutoRecipients((prev) =>
                                prev.map((row, i) =>
                                  i === idx ? { ...row, username: e.target.value } : row
                                )
                              )
                            }
                          />
                          <span
                            className={`status-pill ${
                              !slot.enabled
                                ? ""
                                : slotReady
                                  ? "status-ready"
                                  : "status-busy"
                            }`}
                            style={{ fontSize: 10, padding: "2px 6px", flexShrink: 0 }}
                          >
                            {!slot.enabled
                              ? "Paused"
                              : slotReady
                                ? "Ready"
                                : hasUnameOnly
                                  ? "Needs /start"
                                  : "Empty"}
                          </span>
                          <button
                            type="button"
                            className="btn-icon-xs"
                            aria-label={`Delete recipient slot ${idx + 1}`}
                            title="Delete recipient slot"
                            disabled={autoBusy}
                            onClick={() => void handleRemoveRecipientSlot(idx)}
                          >
                            <Trash2 size={12} />
                          </button>
                        </div>
                      );
                    })}
                  </div>
                )}

                <div className="auto-inline">
                  <input
                    type="text"
                    aria-label="New recipient user ID"
                    className="text-input"
                    style={{ flex: 1, minWidth: 96 }}
                    placeholder="Add User ID (optional)"
                    value={newRecipientUid}
                    onChange={(e) => setNewRecipientUid(e.target.value)}
                  />
                  <input
                    type="text"
                    aria-label="New recipient username"
                    className="text-input"
                    style={{ flex: 1, minWidth: 96 }}
                    placeholder="Add @username"
                    value={newRecipientUname}
                    onChange={(e) => setNewRecipientUname(e.target.value)}
                  />
                  <button
                    type="button"
                    className="btn btn-light"
                    disabled={autoBusy}
                    onClick={() => void handleAddRecipientSlot()}
                  >
                    <Plus size={12} />
                    <span>Add Slot</span>
                  </button>
                </div>
                <div className="auto-inline" style={{ alignItems: "flex-end" }}>
                  <label className="auto-field-label" style={{ flex: 1 }}>
                    <span>Allowed Admin User ID(s)</span>
                    <input
                      type="text"
                      aria-label="Allowed admin user IDs"
                      className="text-input"
                      placeholder="Auto-locks on first /start"
                      value={autoAdminIdsText}
                      onChange={(e) => setAutoAdminIdsText(e.target.value)}
                    />
                  </label>
                  <button
                    type="button"
                    className="btn btn-light"
                    onClick={() => void handleTestTelegramBot()}
                    disabled={autoBusy}
                  >
                    <Send size={12} />
                    <span>Test Bot</span>
                  </button>
                  {autoStatus?.config.hasBotToken && (
                    <button
                      type="button"
                      className="btn btn-light"
                      onClick={() => void handleSaveAutomationConfig(true)}
                      disabled={autoBusy}
                    >
                      Clear Token
                    </button>
                  )}
                </div>
              </div>

              <div className="auto-group">
                <h3 className="auto-group-title">
                  <FolderInput size={13} />
                  <span>Local Backup Paths</span>
                </h3>
                <label className="auto-field-label">
                  <span>Reference images inbox folder</span>
                  <input
                    type="text"
                    aria-label="Reference images inbox folder"
                    className="text-input"
                    value={autoInboxDir}
                    onChange={(e) => setAutoInboxDir(e.target.value)}
                  />
                </label>
                <label className="auto-field-label">
                  <span>
                    <FolderArchive size={11} style={{ verticalAlign: "-1px", marginRight: 4 }} />
                    Backup folder (stores edited outputs)
                  </span>
                  <input
                    type="text"
                    aria-label="Backup folder path"
                    className="text-input"
                    value={autoBackupDir}
                    onChange={(e) => setAutoBackupDir(e.target.value)}
                  />
                </label>
              </div>
            </div>
          )}

          <div className="auto-meta-strip">
            <span>
              Pool: {autoStatus?.queue.count ?? 0} file(s) (App:{" "}
              {autoStatus?.queue.categories?.["Application Payment"] ?? 0} · Withd:{" "}
              {autoStatus?.queue.categories?.["Withdrawal Payment"] ?? 0}) ·{" "}
              {autoProcessingMode === "dual"
                ? `Withd Loop #${autoStatus?.queue.withdrawalCycleNumber ?? 0} (${
                    autoStatus?.queue.withdrawalCycleRemainingCount ?? 0
                  } left)`
                : `Cycle #${autoStatus?.queue.cycleNumber ?? 0} (${
                    autoStatus?.queue.cycleRemainingCount ?? 0
                  } left)`}
              {autoStatus?.botUsername ? ` · Bot: @${autoStatus.botUsername}` : ""}
            </span>
            <span>
              Server: {autoStatus?.serverTime ?? "--"} · Next trigger:{" "}
              {autoStatus?.nextTriggerAt ?? "Paused"}
            </span>
            {autoStatus?.lastRun && (
              <span className="auto-inline">
                <span>
                  Last: {autoStatus.lastRun.sourceFile}
                  {autoStatus.lastRun.secondarySourceFile
                    ? ` + ${autoStatus.lastRun.secondarySourceFile}`
                    : ""}{" "}
                  · TG: {autoStatus.lastRun.telegramStatus}
                </span>
                <button
                  type="button"
                  className="icon-btn"
                  style={{ height: 22, fontSize: 11 }}
                  onClick={() => void loadRunSourceIntoEditor(autoStatus.lastRun!)}
                >
                  Load
                </button>
              </span>
            )}
          </div>
        </section>
      )}

      {activeError && (
        <div className="error-banner" role="alert">
          <span>{activeError}</span>
          <button
            type="button"
            className="btn btn-light"
            onClick={() => {
              appSlot.setErrorMsg(null);
              withdrawalSlot.setErrorMsg(null);
            }}
          >
            Dismiss
          </button>
        </div>
      )}

      <main
        className={`workspace-grid ${inspectorOpen ? "" : "inspector-collapsed"}`}
      >
        <section className="stage-column">
          <div className="stage-subbar">
            <div className="stage-tools">
              <button
                type="button"
                className={`btn btn-light ${toolMode === "select" ? "is-active" : ""}`}
                onClick={() => handleToggleToolMode("select")}
              >
                <MousePointer2 size={14} />
                <span>
                  Select<span className="hide-xs"> Text</span>
                </span>
              </button>
              <button
                type="button"
                className={`btn btn-light ${toolMode === "draw" ? "is-active" : ""}`}
                onClick={() => handleToggleToolMode("draw")}
              >
                <SquareDashedMousePointer size={14} />
                <span>
                  Draw<span className="hide-xs"> Region</span>
                </span>
              </button>
              <button
                type="button"
                className={`btn btn-light ${showGuides ? "is-active" : ""}`}
                onClick={handleToggleGuides}
              >
                <Layers size={14} />
                <span>
                  <span className="hide-xs">{showGuides ? "Hide " : "Show "}</span>Guides
                </span>
              </button>
              <button
                type="button"
                className={`btn btn-light ${comparingOriginal ? "is-active" : ""}`}
                onPointerDown={() => setComparingOriginal(true)}
                onPointerUp={() => setComparingOriginal(false)}
                onPointerLeave={() => setComparingOriginal(false)}
                onBlur={() => setComparingOriginal(false)}
                onKeyDown={(e) => {
                  if (e.key === " " || e.key === "Enter") setComparingOriginal(true);
                }}
                onKeyUp={() => setComparingOriginal(false)}
                disabled={editedCount === 0}
                title="Hold to view untouched original pixels"
              >
                {comparingOriginal ? <EyeOff size={14} /> : <Eye size={14} />}
                <span>
                  <span className="hide-xs">Hold </span>Original
                </span>
              </button>
            </div>

            <div className="stage-tools">
              {anyLoading ? (
                <span className="status-pill status-busy">Detecting text...</span>
              ) : anyAnalyzing ? (
                <span className="status-pill status-busy">
                  Running Otsu + 4-mode Inpaint...
                </span>
              ) : exportNotice ? (
                <span className="status-pill status-ready">{exportNotice}</span>
              ) : (
                <span className="status-pill status-ready">Local Ready</span>
              )}

              <button
                type="button"
                className="icon-btn"
                aria-label="Zoom out"
                onClick={() => handleZoomChange(zoomFactor - 0.15)}
              >
                <ZoomOut size={14} />
              </button>
              <button
                type="button"
                className="icon-btn"
                onClick={() => handleZoomChange(1)}
                style={{ fontFamily: "var(--font-mono)", fontSize: 11 }}
              >
                {Math.round(activeSlot.fitScale * zoomFactor * 100)}%
              </button>
              <button
                type="button"
                className="icon-btn"
                aria-label="Zoom in"
                onClick={() => handleZoomChange(zoomFactor + 0.15)}
              >
                <ZoomIn size={14} />
              </button>
              <button
                type="button"
                className="icon-btn"
                aria-label={inspectorOpen ? "Collapse inspector" : "Open inspector"}
                onClick={() => setInspectorOpen((v) => !v)}
              >
                {inspectorOpen ? (
                  <PanelRightClose size={15} />
                ) : (
                  <PanelRightOpen size={15} />
                )}
              </button>
            </div>
          </div>

          <div
            ref={stageContainerRef}
            className={`stage-viewport ${dragTarget ? "is-drag-over" : ""}`}
            onDragOver={(e) => {
              e.preventDefault();
              setDragTarget(workspaceMode === "dual" ? activePane : "app");
            }}
            onDragLeave={() => setDragTarget(null)}
            onDrop={(e) => {
              e.preventDefault();
              const target = workspaceMode === "dual" ? activePane : "app";
              setDragTarget(null);
              void handleFilePickedForSlot(e.dataTransfer.files?.[0], target);
            }}
          >
            <div
              className={
                workspaceMode === "dual"
                  ? "dual-stage-grid"
                  : "single-stage-wrap"
              }
            >
              <div
                className={`dual-pane ${
                  workspaceMode === "dual" && activePane === "app"
                    ? "is-focused"
                    : ""
                }`}
                onClick={() => {
                  if (workspaceMode === "dual") {
                    setActivePane("app");
                  }
                }}
                onDragOver={(e) => {
                  if (workspaceMode !== "dual") return;
                  e.preventDefault();
                  e.stopPropagation();
                  setDragTarget("app");
                }}
                onDrop={(e) => {
                  if (workspaceMode !== "dual") return;
                  e.preventDefault();
                  e.stopPropagation();
                  setDragTarget(null);
                  void handleFilePickedForSlot(e.dataTransfer.files?.[0], "app");
                }}
              >
                <div
                  className="dual-pane-bar"
                  style={{ display: workspaceMode === "dual" ? "flex" : "none" }}
                >
                  <span>
                    <strong>Application Payment</strong> · Fixed (Left)
                  </span>
                  <button
                    type="button"
                    className="icon-btn"
                    onClick={(e) => {
                      e.stopPropagation();
                      appPaneFileRef.current?.click();
                    }}
                  >
                    <Upload size={11} />
                    <span>Upload App</span>
                  </button>
                </div>
                <div className="proof-plate">
                  <canvas ref={appSlot.canvasElRef} />
                </div>
              </div>

              <div
                className={`dual-pane ${
                  activePane === "withdrawal" ? "is-focused" : ""
                }`}
                style={{ display: workspaceMode === "dual" ? "flex" : "none" }}
                onClick={() => setActivePane("withdrawal")}
                onDragOver={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  setDragTarget("withdrawal");
                }}
                onDrop={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  setDragTarget(null);
                  void handleFilePickedForSlot(
                    e.dataTransfer.files?.[0],
                    "withdrawal"
                  );
                }}
              >
                <div className="dual-pane-bar">
                  <span>
                    <strong>Withdrawal Payment</strong> · Credited Match (Right)
                  </span>
                  <button
                    type="button"
                    className="icon-btn"
                    onClick={(e) => {
                      e.stopPropagation();
                      withdPaneFileRef.current?.click();
                    }}
                  >
                    <Upload size={11} />
                    <span>Upload Withdrawal</span>
                  </button>
                </div>
                <div
                  className="proof-plate"
                  style={{
                    display: withdrawalSlot.imageMeta ? "block" : "none",
                  }}
                >
                  <canvas ref={withdrawalSlot.canvasElRef} />
                </div>
                {!withdrawalSlot.imageMeta && (
                  <div className="dual-empty-card">
                    <strong>Withdrawal Proof Slot</strong>
                    <span>
                      Upload a Withdrawal SMS/UPI image here or load one from your
                      Withdrawal Payment folder.
                    </span>
                    <div className="auto-inline">
                      <button
                        type="button"
                        className="btn btn-primary"
                        onClick={(e) => {
                          e.stopPropagation();
                          withdPaneFileRef.current?.click();
                        }}
                      >
                        <Upload size={13} />
                        <span>Upload Withdrawal</span>
                      </button>
                      {autoStatus?.queue.nextWithdrawalPick && (
                        <button
                          type="button"
                          className="btn btn-light"
                          onClick={(e) => {
                            e.stopPropagation();
                            void loadDualPairFromServer();
                          }}
                        >
                          Load Next Loop
                        </button>
                      )}
                    </div>
                  </div>
                )}
              </div>
            </div>
          </div>

          <div className="stage-footer">
            <span>
              {workspaceMode === "dual"
                ? `Dual · L: ${appSlot.imageMeta?.fileName ?? "none"} | R: ${
                    withdrawalSlot.imageMeta?.fileName ?? "empty"
                  }`
                : appSlot.imageMeta
                  ? `${appSlot.imageMeta.fileName} · ${appSlot.imageMeta.naturalWidth}×${appSlot.imageMeta.naturalHeight} px`
                  : "Drop an image anywhere on the pasteboard"}
            </span>
            <span>
              {selectedRegion?.analysis
                ? `Otsu threshold ${selectedRegion.analysis.otsuThreshold} · ${
                    selectedRegion.analysis.isSimpleBg ? "Uniform" : "Textured"
                  } BG (std ${selectedRegion.analysis.bgStd})`
                : "Click any word on the image to separate ink & restore background"}
            </span>
          </div>
        </section>

        {inspectorOpen && (
          <aside className="inspector-rail" aria-label="Text and cleanup inspector">
            {!selectedRegion ? (
              <div className="empty-inspector">
                <strong>No region selected</strong>
                <p style={{ marginTop: 6 }}>
                  Click any text inside the proof image (or pick a row below) to run
                  Otsu foreground separation and generate the 4 local background cleanup
                  candidates.
                </p>
              </div>
            ) : (
              <>
                <div className="inspector-section">
                  <div className="section-header">
                    <h2 className="section-title">Color Separation (Otsu)</h2>
                    <span className="section-meta">
                      {selectedRegion.analysis
                        ? `WCAG ${selectedRegion.analysis.contrastRatio}:1`
                        : "Analyzing..."}
                    </span>
                  </div>
                  {selectedRegion.analyzing || !selectedRegion.analysis ? (
                    <div className="skeleton-box" />
                  ) : (
                    <>
                      <div className="swatch-pair">
                        <button
                          type="button"
                          className="swatch-btn active"
                          onClick={() =>
                            updateActiveTextboxProp({
                              fillColor:
                                selectedRegion.analysis!.fgColors[0]?.hex ?? "#111827",
                            })
                          }
                        >
                          <span
                            className="swatch-chip"
                            style={{ background: selectedRegion.fillColor }}
                          />
                          <span>Ink {selectedRegion.fillColor.toUpperCase()}</span>
                        </button>
                        <button
                          type="button"
                          className="swatch-btn"
                          onClick={() =>
                            void activeSlot.selectCleanupMode(
                              selectedRegion.region.id,
                              "solid_fill"
                            )
                          }
                          title="Apply solid background fill"
                        >
                          <span
                            className="swatch-chip"
                            style={{
                              background:
                                selectedRegion.analysis.bgColors[0]?.hex ?? "#ffffff",
                            }}
                          />
                          <span>
                            BG{" "}
                            {(
                              selectedRegion.analysis.bgColors[0]?.hex ?? "#ffffff"
                            ).toUpperCase()}
                          </span>
                        </button>
                      </div>
                      {selectedRegion.analysis.fgColors.length > 1 && (
                        <div className="alt-swatches">
                          <span className="section-meta">Ink candidates:</span>
                          {selectedRegion.analysis.fgColors.map((c) => (
                            <button
                              key={c.hex}
                              type="button"
                              aria-label={`Set ink color ${c.hex}`}
                              className={`alt-chip-btn ${
                                selectedRegion.fillColor.toLowerCase() ===
                                c.hex.toLowerCase()
                                  ? "active"
                                  : ""
                              }`}
                              style={{ background: c.hex }}
                              onClick={() =>
                                updateActiveTextboxProp({ fillColor: c.hex })
                              }
                            />
                          ))}
                        </div>
                      )}
                    </>
                  )}
                </div>

                <div className="inspector-section">
                  <div className="section-header">
                    <h2 className="section-title">Background Cleanup</h2>
                    <span className="section-meta">4 local modes</span>
                  </div>
                  {selectedRegion.analyzing || !selectedRegion.analysis ? (
                    <div className="cleanup-grid">
                      <div className="skeleton-box" />
                      <div className="skeleton-box" />
                      <div className="skeleton-box" />
                      <div className="skeleton-box" />
                    </div>
                  ) : (
                    <div className="cleanup-grid">
                      {(
                        [
                          "solid_fill",
                          "stroke_telea",
                          "full_telea",
                          "navier_stokes",
                        ] as CleanupMode[]
                      ).map((mode) => {
                        const isSelected = selectedRegion.selectedMode === mode;
                        const thumbUrl = selectedRegion.analysis!.candidates[mode];
                        return (
                          <button
                            key={mode}
                            type="button"
                            className={`cleanup-card ${isSelected ? "selected" : ""}`}
                            onClick={() =>
                              void activeSlot.selectCleanupMode(
                                selectedRegion.region.id,
                                mode
                              )
                            }
                          >
                            <img
                              src={thumbUrl}
                              alt={`${CLEANUP_LABELS[mode]} preview`}
                              className="cleanup-thumb"
                            />
                            <div className="cleanup-name-row">
                              <span>{CLEANUP_LABELS[mode]}</span>
                              {selectedRegion.analysis!.recommendedMode === mode && (
                                <span className="section-meta">Auto</span>
                              )}
                            </div>
                          </button>
                        );
                      })}
                    </div>
                  )}
                </div>

                <div className="inspector-section">
                  <div className="section-header">
                    <h2 className="section-title">Live Textbox</h2>
                    <button
                      type="button"
                      className="icon-btn"
                      onClick={() => activeSlot.resetRegion(selectedRegion.region.id)}
                    >
                      <RotateCcw size={12} />
                      <span>Reset</span>
                    </button>
                  </div>

                  <textarea
                    aria-label="Edit text content"
                    className="text-input"
                    rows={2}
                    value={selectedRegion.text}
                    onChange={(e) =>
                      updateActiveTextboxProp({ text: e.target.value })
                    }
                  />

                  <div className="controls-row">
                    <select
                      aria-label="Font family"
                      className="select-input"
                      value={selectedRegion.fontFamily}
                      onChange={(e) =>
                        updateActiveTextboxProp({ fontFamily: e.target.value })
                      }
                    >
                      {availableFonts.map((f) => (
                        <option key={f} value={f}>
                          {f}
                        </option>
                      ))}
                    </select>
                    <input
                      aria-label="Font size"
                      type="number"
                      min={8}
                      max={240}
                      step={0.5}
                      className="text-input"
                      value={selectedRegion.fontSize}
                      onChange={(e) =>
                        updateActiveTextboxProp({
                          fontSize: Math.max(8, Number(e.target.value) || 12),
                        })
                      }
                    />
                  </div>

                  <div className="toolbar-inline">
                    <input
                      aria-label="Text color picker"
                      type="color"
                      value={selectedRegion.fillColor}
                      onChange={(e) =>
                        updateActiveTextboxProp({ fillColor: e.target.value })
                      }
                      style={{
                        width: 34,
                        height: 30,
                        border: "1px solid var(--hairline)",
                        borderRadius: 4,
                        padding: 2,
                        cursor: "pointer",
                      }}
                    />
                    <button
                      type="button"
                      aria-label="Bold"
                      aria-pressed={Number(selectedRegion.fontWeight) >= 600}
                      className={`icon-btn ${
                        Number(selectedRegion.fontWeight) >= 600 ? "active" : ""
                      }`}
                      onClick={() =>
                        updateActiveTextboxProp({
                          fontWeight:
                            Number(selectedRegion.fontWeight) >= 600 ? "400" : "700",
                        })
                      }
                    >
                      <Bold size={14} />
                    </button>
                    <button
                      type="button"
                      aria-label="Italic"
                      aria-pressed={selectedRegion.fontStyle === "italic"}
                      className={`icon-btn ${
                        selectedRegion.fontStyle === "italic" ? "active" : ""
                      }`}
                      onClick={() =>
                        updateActiveTextboxProp({
                          fontStyle:
                            selectedRegion.fontStyle === "italic"
                              ? "normal"
                              : "italic",
                        })
                      }
                    >
                      <Italic size={14} />
                    </button>
                    <button
                      type="button"
                      aria-label="Align left"
                      className={`icon-btn ${
                        selectedRegion.textAlign === "left" ? "active" : ""
                      }`}
                      onClick={() => updateActiveTextboxProp({ textAlign: "left" })}
                    >
                      <AlignLeft size={14} />
                    </button>
                    <button
                      type="button"
                      aria-label="Align center"
                      className={`icon-btn ${
                        selectedRegion.textAlign === "center" ? "active" : ""
                      }`}
                      onClick={() =>
                        updateActiveTextboxProp({ textAlign: "center" })
                      }
                    >
                      <AlignCenter size={14} />
                    </button>
                    <button
                      type="button"
                      aria-label="Align right"
                      className={`icon-btn ${
                        selectedRegion.textAlign === "right" ? "active" : ""
                      }`}
                      onClick={() => updateActiveTextboxProp({ textAlign: "right" })}
                    >
                      <AlignRight size={14} />
                    </button>
                  </div>
                </div>
              </>
            )}

            <div className="inspector-section" style={{ flex: 1 }}>
              <div className="section-header">
                <h2 className="section-title">Detected Regions</h2>
                {totalRegionCount > 0 && (
                  <button
                    type="button"
                    className="icon-btn"
                    onClick={() => void handleSyncAllKeyFields()}
                    title="Sync live system date & time and recalculate linked amounts"
                  >
                    <RefreshCw size={12} />
                    <span>Sync Now</span>
                  </button>
                )}
              </div>

              {anyLoading ? (
                <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  <div className="skeleton-box" style={{ height: 28 }} />
                  <div className="skeleton-box" style={{ height: 28 }} />
                  <div className="skeleton-box" style={{ height: 28 }} />
                </div>
              ) : (
                <>
                  {renderFieldGroup(
                    workspaceMode === "dual" ? "App Proof (Left)" : null,
                    "app",
                    appSmartFields,
                    appSlot.selectedId,
                    activePane === "app"
                  )}

                  {workspaceMode === "dual" && withdrawalSlot.regions.length > 0 && (
                    <div style={{ marginTop: 14 }}>
                      {renderFieldGroup(
                        "Withdrawal Proof (Right)",
                        "withdrawal",
                        withdSmartFields,
                        withdrawalSlot.selectedId,
                        activePane === "withdrawal"
                      )}
                    </div>
                  )}

                  {activeSlot.regions.length > 0 && (
                    <details className="other-regions-drawer">
                      <summary className="other-regions-summary">
                        All text lines ({activeSlot.regions.length})
                      </summary>
                      <div className="region-list" style={{ marginTop: 6 }}>
                        {activeSlot.regions.map((item, idx) => (
                          <button
                            key={item.region.id}
                            type="button"
                            className={`region-row ${
                              activeSlot.selectedId === item.region.id ? "active" : ""
                            }`}
                            onClick={() => activeSlot.focusRegion(item.region.id)}
                          >
                            <span className="region-text">
                              {String(idx + 1).padStart(2, "0")} · {item.text}
                            </span>
                            {item.activated && (
                              <span className="region-badge edited">Edited</span>
                            )}
                            <span className="region-coords">
                              {Math.round(item.region.x)}, {Math.round(item.region.y)}
                            </span>
                          </button>
                        ))}
                      </div>
                    </details>
                  )}
                </>
              )}
            </div>
          </aside>
        )}
      </main>
    </div>
  );
}
