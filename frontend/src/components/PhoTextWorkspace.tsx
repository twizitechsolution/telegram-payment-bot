"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Canvas, FabricImage, Textbox } from "fabric";
import {
  AlignCenter,
  AlignLeft,
  AlignRight,
  Banknote,
  Bold,
  Calendar,
  CalendarClock,
  Clock,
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
  RefreshCw,
  RotateCcw,
  ScanText,
  Send,
  Shuffle,
  SquareDashedMousePointer,
  Upload,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import {
  calibrateTextboxPlacement,
  computeSymmetricExpandedBox,
  ensureRobotoLoaded,
} from "@/lib/calibrateTextbox";
import { featherAllCandidates, getAvailableFonts } from "@/lib/featherPatch";
import {
  buildSmartFieldPlan,
  detectDocumentClockMode,
  extractCurrentSmartFields,
  findAmountMatchInText,
  replaceAmountWithRandom,
  replaceDatesWithSystemDate,
  replaceTimesWithSystemTime,
} from "@/lib/smartFields";
import {
  CLEANUP_LABELS,
  type AutomationRunRecord,
  type AutomationStatus,
  type CleanupMode,
  type FontWeightNumeric,
  type OcrRegion,
  type RegionAnalysis,
  type RegionEditorState,
  type ScheduleMode,
} from "@/lib/types";

const API_BASE =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, "") ?? "http://127.0.0.1:8000";

type TaggedTextbox = Textbox & { regionId?: string };

interface ImageSourceMeta {
  isSample: boolean;
  fileName: string;
  dataUrl: string;
  naturalWidth: number;
  naturalHeight: number;
}

function estimateTextboxFontSize(region: OcrRegion): number {
  if (region.inferredFontSize && region.inferredFontSize > 8) {
    return region.inferredFontSize;
  }
  return Math.max(11, Math.round(region.posH * 0.96));
}

function resolveNumericWeight(
  numeric?: number,
  fallback?: "normal" | "bold"
): FontWeightNumeric {
  if (numeric !== undefined) {
    if (numeric >= 650) return "700";
    if (numeric >= 550) return "600";
    if (numeric >= 450) return "500";
    return "400";
  }
  return fallback === "bold" ? "700" : "400";
}

function applySymmetricTextboxWidth(
  tb: Textbox,
  baseLeft: number,
  baseWidth: number,
  maxImageWidth: number
): void {
  const txt = tb.text ?? "";
  if (txt.includes("\n")) return;
  tb.set("width", 10000);
  tb.initDimensions();
  const needed = Math.ceil(tb.calcTextWidth() + 10);
  const align =
    tb.textAlign === "center" || tb.textAlign === "right"
      ? tb.textAlign
      : "left";
  const nextBox = computeSymmetricExpandedBox(
    baseLeft,
    baseWidth,
    needed,
    maxImageWidth,
    align
  );
  tb.set({
    left: nextBox.left,
    width: nextBox.width,
  });
  tb.initDimensions();
}

function fileToDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(new Error("Could not read selected file"));
    reader.readAsDataURL(file);
  });
}

function loadHtmlImage(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.crossOrigin = "anonymous";
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error("Failed to decode image"));
    img.src = src;
  });
}

export default function PhoTextWorkspace() {
  const stageContainerRef = useRef<HTMLDivElement | null>(null);
  const canvasElRef = useRef<HTMLCanvasElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const fabricRef = useRef<Canvas | null>(null);
  const baseImageRef = useRef<FabricImage | null>(null);
  const textboxMapRef = useRef<Map<string, TaggedTextbox>>(new Map());
  const patchMapRef = useRef<Map<string, FabricImage>>(new Map());
  const regionsRef = useRef<RegionEditorState[]>([]);
  const imageMetaRef = useRef<ImageSourceMeta | null>(null);

  const toolModeRef = useRef<"select" | "draw">("select");
  const showGuidesRef = useRef<boolean>(false);
  const ocrProviderRef = useRef<"local" | "openai">("local");
  const byoApiKeyRef = useRef<string>("");
  const documentFontRef = useRef<string | null>(null);
  const docSessionRef = useRef<number>(0);
  const hoveredIdRef = useRef<string | null>(null);
  const drawDraftRef = useRef<{
    active: boolean;
    startX: number;
    startY: number;
    curX: number;
    curY: number;
  }>({ active: false, startX: 0, startY: 0, curX: 0, curY: 0 });

  const [imageMeta, setImageMeta] = useState<ImageSourceMeta | null>(null);
  const [regions, setRegions] = useState<RegionEditorState[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [toolMode, setToolMode] = useState<"select" | "draw">("select");
  const [showGuides, setShowGuides] = useState<boolean>(false);
  const [comparingOriginal, setComparingOriginal] = useState<boolean>(false);
  const [inspectorOpen, setInspectorOpen] = useState<boolean>(true);
  const [zoomFactor, setZoomFactor] = useState<number>(1);
  const [fitScale, setFitScale] = useState<number>(1);

  const [ocrLoading, setOcrLoading] = useState<boolean>(true);
  const [hasExported, setHasExported] = useState<boolean>(false);
  const [exportNotice, setExportNotice] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [isDragOver, setIsDragOver] = useState<boolean>(false);
  const [availableFonts, setAvailableFonts] = useState<string[]>([
    "Roboto",
    "Public Sans",
    "Arial",
    "Georgia",
    "JetBrains Mono",
  ]);
  const [exportFormat, setExportFormat] = useState<"png" | "jpeg">("png");

  // Optional BYO API key hook (local offline RapidOCR remains default)
  const [engineDrawerOpen, setEngineDrawerOpen] = useState<boolean>(false);
  const [ocrProvider, setOcrProvider] = useState<"local" | "openai">("local");
  const [byoApiKey, setByoApiKey] = useState<string>("");

  // Folder queue scheduler + backup + Telegram automation panel state
  const [autoDrawerOpen, setAutoDrawerOpen] = useState<boolean>(false);
  const [autoStatus, setAutoStatus] = useState<AutomationStatus | null>(null);
  const [autoEnabled, setAutoEnabled] = useState<boolean>(false);
  const [autoMode, setAutoMode] = useState<ScheduleMode>("daily");
  const [autoTimesText, setAutoTimesText] = useState<string>("09:00");
  const [autoIntervalMins, setAutoIntervalMins] = useState<number>(60);
  const [autoRunAt, setAutoRunAt] = useState<string>("");
  const [autoInboxDir, setAutoInboxDir] = useState<string>("");
  const [autoBackupDir, setAutoBackupDir] = useState<string>("");
  const [autoTelegramToken, setAutoTelegramToken] = useState<string>("");
  const [autoTargetUserId, setAutoTargetUserId] = useState<string>("");
  const [autoTargetUsername, setAutoTargetUsername] = useState<string>("");
  const [autoAdminIdsText, setAutoAdminIdsText] = useState<string>("");
  const [autoLoadInUi, setAutoLoadInUi] = useState<boolean>(true);
  const [autoBusy, setAutoBusy] = useState<boolean>(false);
  const [autoNotice, setAutoNotice] = useState<string | null>(null);
  const seenAutoRunIdRef = useRef<string | null>(null);
  const seenServerTargetUidRef = useRef<string>("");
  const autoInitDoneRef = useRef<boolean>(false);

  const syncRegions = useCallback(
    (updater: (prev: RegionEditorState[]) => RegionEditorState[]) => {
      const next = updater(regionsRef.current);
      regionsRef.current = next;
      setRegions(next);
    },
    []
  );

  const computeFitScale = useCallback(
    (natW: number, natH: number): number => {
      const el = stageContainerRef.current;
      if (!el || natW <= 0 || natH <= 0) return 1;
      const availW = Math.max(240, el.clientWidth - 48);
      const availH = Math.max(240, el.clientHeight - 48);
      return Math.min(1, availW / natW, availH / natH);
    },
    []
  );

  const applyCanvasViewportScale = useCallback(
    (scale: number, natW: number, natH: number) => {
      const canvas = fabricRef.current;
      if (!canvas) return;
      canvas.setZoom(scale);
      canvas.setDimensions({
        width: Math.max(1, Math.round(natW * scale)),
        height: Math.max(1, Math.round(natH * scale)),
      });
      canvas.calcOffset();
      canvas.requestRenderAll();
    },
    []
  );

  const restackCanvasLayers = useCallback((canvas: Canvas) => {
    const base = baseImageRef.current;
    if (base) {
      canvas.sendObjectToBack(base);
    }
    let idx = base ? 1 : 0;
    for (const patch of patchMapRef.current.values()) {
      canvas.moveObjectTo(patch, idx);
      idx += 1;
    }
    for (const tb of textboxMapRef.current.values()) {
      canvas.bringObjectToFront(tb);
    }
  }, []);

  const placePatchOnCanvas = useCallback(
    async (
      regionId: string,
      featheredUrl: string,
      analysis: RegionAnalysis
    ) => {
      const canvas = fabricRef.current;
      if (!canvas) return;

      const existing = patchMapRef.current.get(regionId);
      if (existing) {
        canvas.remove(existing);
        patchMapRef.current.delete(regionId);
      }

      const patchImg = await FabricImage.fromURL(featheredUrl, {
        crossOrigin: "anonymous",
      });
      const pr = analysis.patchRect;
      patchImg.set({
        left: pr.x,
        top: pr.y,
        angle: pr.angle,
        originX: "left",
        originY: "top",
        selectable: false,
        evented: false,
        hasBorders: false,
        hasControls: false,
        objectCaching: false,
      });

      patchMapRef.current.set(regionId, patchImg);
      canvas.add(patchImg);
      restackCanvasLayers(canvas);
      canvas.requestRenderAll();
    },
    [restackCanvasLayers]
  );

  const activateRegion = useCallback(
    async (
      regionId: string,
      opts?: { overrideText?: string; silentFocus?: boolean }
    ) => {
      const current = regionsRef.current.find((r) => r.region.id === regionId);
      const meta = imageMetaRef.current;
      const canvas = fabricRef.current;
      if (!current || !meta || !canvas || current.analyzing) {
        return;
      }

      if (current.activated) {
        if (opts?.overrideText !== undefined && opts.overrideText !== current.text) {
          const tb = textboxMapRef.current.get(regionId);
          if (tb) {
            tb.set("text", opts.overrideText);
            applySymmetricTextboxWidth(
              tb,
              current.baseLeft,
              current.baseWidth,
              meta.naturalWidth
            );
            tb.setCoords();
            if (!opts.silentFocus) {
              canvas.setActiveObject(tb);
            }
            canvas.requestRenderAll();
          }
          syncRegions((prev) =>
            prev.map((item) =>
              item.region.id === regionId
                ? { ...item, text: opts.overrideText! }
                : item
            )
          );
        }
        return;
      }

      syncRegions((prev) =>
        prev.map((item) =>
          item.region.id === regionId ? { ...item, analyzing: true } : item
        )
      );
      setErrorMsg(null);

      try {
        const resp = await fetch(`${API_BASE}/api/region/analyze`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            useSample: meta.isSample,
            imageBase64: meta.isSample ? undefined : meta.dataUrl,
            x: current.region.x,
            y: current.region.y,
            width: current.region.width,
            height: current.region.height,
            angle: current.region.angle,
            text: current.region.text,
          }),
        });

        if (!resp.ok) {
          const detail = await resp.text();
          throw new Error(detail || `Analysis failed (${resp.status})`);
        }

        const analysis: RegionAnalysis = await resp.json();
        const featheredCandidates = await featherAllCandidates(
          analysis.candidates,
          analysis.patchRect
        );
        const chosenMode = analysis.recommendedMode;
        const primaryFg = analysis.fgColors[0]?.hex ?? "#111827";

        await placePatchOnCanvas(
          regionId,
          featheredCandidates[chosenMode],
          analysis
        );

        await ensureRobotoLoaded();

        const tb = textboxMapRef.current.get(regionId);
        let appliedFontSize = estimateTextboxFontSize(current.region);
        let appliedFontFamily = current.fontFamily;
        let appliedCharSpacing = current.charSpacing;
        let appliedWeight: FontWeightNumeric = resolveNumericWeight(
          current.region.inferredWeightNumeric ?? analysis.inferredWeightNumeric,
          current.region.inferredFontWeight ?? analysis.inferredFontWeight
        );
        let appliedBaseLeft = current.baseLeft;
        let appliedBaseWidth = current.baseWidth;

        if (tb) {
          const inkBox = analysis.inkBounds ?? analysis.tightBounds;
          const baseSize =
            current.region.inferredFontSize ??
            analysis.inferredFontSize ??
            Math.max(11, Math.round(inkBox.height * 1.15));

          // Snap to any already-calibrated sibling line in the same typography cluster
          const siblingSameBand = regionsRef.current.find(
            (r) =>
              r.activated &&
              r.region.id !== regionId &&
              ((current.region.sizeGroupId &&
                r.region.sizeGroupId === current.region.sizeGroupId) ||
                Math.abs(
                  (r.region.inferredFontSize ?? r.fontSize) -
                    (current.region.inferredFontSize ?? baseSize)
                ) <= 2.5)
          );

          const placement = calibrateTextboxPlacement({
            text: current.region.text,
            inkBounds: inkBox,
            initialFontSize: baseSize,
            initialWeightNumeric: Number(appliedWeight),
            capHeight: current.region.capHeight,
            targetInkDensity: analysis.inkDensity,
            lockedFontFamily: documentFontRef.current ?? undefined,
            siblingParagraphSize: siblingSameBand?.fontSize,
          });

          if (!documentFontRef.current) {
            documentFontRef.current = placement.fontFamily;
          }

          appliedFontSize = placement.fontSize;
          appliedFontFamily = placement.fontFamily;
          appliedCharSpacing = placement.charSpacing;
          appliedWeight = placement.fontWeight;
          appliedBaseLeft = placement.left;
          appliedBaseWidth = placement.width;

          tb.set({
            fill: primaryFg,
            left: placement.left,
            top: placement.top,
            width: placement.width,
            fontFamily: appliedFontFamily,
            fontSize: appliedFontSize,
            fontWeight: appliedWeight,
            charSpacing: appliedCharSpacing,
            padding: 6,
            editable: true,
            hasBorders: true,
            hasControls: true,
            lockMovementX: false,
            lockMovementY: false,
            lockScalingX: true,
            lockScalingY: true,
            borderColor: "#0052cc",
            cornerColor: "#0052cc",
            cornerStrokeColor: "#ffffff",
            cornerStyle: "circle",
            cornerSize: 8,
            transparentCorners: false,
            hoverCursor: "move",
          });
          // Only expose left/right margin resize and rotation handles so fontSize never warps
          tb.setControlsVisibility({
            tl: false,
            tr: false,
            bl: false,
            br: false,
            mt: false,
            mb: false,
            ml: true,
            mr: true,
            mtr: true,
          });
          if (opts?.overrideText !== undefined && opts.overrideText !== current.region.text) {
            tb.set("text", opts.overrideText);
          }
          applySymmetricTextboxWidth(
            tb,
            appliedBaseLeft,
            appliedBaseWidth,
            meta.naturalWidth
          );
          tb.setCoords();
          restackCanvasLayers(canvas);
          if (!opts?.silentFocus) {
            canvas.setActiveObject(tb);
          }
          canvas.requestRenderAll();
        }

        const resolvedText = opts?.overrideText ?? current.text;
        syncRegions((prev) =>
          prev.map((item) =>
            item.region.id === regionId
              ? {
                  ...item,
                  text: resolvedText,
                  activated: true,
                  analyzing: false,
                  analysis,
                  featheredCandidates,
                  selectedMode: chosenMode,
                  fillColor: primaryFg,
                  fontFamily: appliedFontFamily,
                  fontSize: appliedFontSize,
                  charSpacing: appliedCharSpacing,
                  fontWeight: appliedWeight,
                  baseLeft: appliedBaseLeft,
                  baseWidth: appliedBaseWidth,
                }
              : item
          )
        );
      } catch (err) {
        const msg =
          err instanceof Error ? err.message : "Failed to analyze text region";
        setErrorMsg(msg);
        syncRegions((prev) =>
          prev.map((item) =>
            item.region.id === regionId ? { ...item, analyzing: false } : item
          )
        );
      }
    },
    [placePatchOnCanvas, restackCanvasLayers, syncRegions]
  );

  const createTextboxForRegion = useCallback(
    (region: OcrRegion, initialFill = "rgba(0,0,0,0)"): TaggedTextbox => {
      const fontSize = estimateTextboxFontSize(region);
      const fontWeight = resolveNumericWeight(
        region.inferredWeightNumeric,
        region.inferredFontWeight
      );
      const tb = new Textbox(region.text, {
        left: region.x,
        top: region.y,
        width: Math.max(32, region.width + 10),
        fontSize,
        fontFamily: "Roboto",
        fontWeight,
        fontStyle: "normal",
        textAlign: "left",
        angle: region.angle,
        padding: 6,
        fill: initialFill,
        selectable: true,
        evented: true,
        editable: false,
        hasBorders: false,
        hasControls: false,
        lockMovementX: true,
        lockMovementY: true,
        objectCaching: false,
        hoverCursor: "pointer",
      }) as TaggedTextbox;
      tb.regionId = region.id;
      return tb;
    },
    []
  );

  const loadWorkspaceDocument = useCallback(
    async (opts: {
      isSample: boolean;
      fileName: string;
      file?: File;
      dataUrl?: string;
      presetOverrides?: Record<string, string>;
    }) => {
      const canvas = fabricRef.current;
      if (!canvas) return;

      const mySession = ++docSessionRef.current;
      setOcrLoading(true);
      setHasExported(false);
      setErrorMsg(null);
      setSelectedId(null);
      setComparingOriginal(false);
      documentFontRef.current = null;
      hoveredIdRef.current = null;

      try {
        let resolvedUrl = opts.dataUrl ?? "";
        if (opts.isSample) {
          resolvedUrl = `${API_BASE}/api/sample?ts=${Date.now()}`;
        } else if (opts.file) {
          resolvedUrl = await fileToDataUrl(opts.file);
        }

        const htmlImg = await loadHtmlImage(resolvedUrl);
        const natW = htmlImg.naturalWidth;
        const natH = htmlImg.naturalHeight;

        // Paint the base image immediately so the proof plate never sits blank while OCR runs.
        canvas.clear();
        textboxMapRef.current.clear();
        patchMapRef.current.clear();
        const baseImg = await FabricImage.fromURL(resolvedUrl, {
          crossOrigin: "anonymous",
        });
        baseImg.set({
          left: 0,
          top: 0,
          originX: "left",
          originY: "top",
          selectable: false,
          evented: false,
          hasBorders: false,
          hasControls: false,
        });
        baseImageRef.current = baseImg;
        canvas.add(baseImg);

        const immediateMeta: ImageSourceMeta = {
          isSample: opts.isSample,
          fileName: opts.fileName,
          dataUrl: resolvedUrl,
          naturalWidth: natW,
          naturalHeight: natH,
        };
        imageMetaRef.current = immediateMeta;
        setImageMeta(immediateMeta);
        const computedFit = computeFitScale(natW, natH);
        setFitScale(computedFit);
        setZoomFactor(1);
        applyCanvasViewportScale(computedFit, natW, natH);

        const activeProvider = ocrProviderRef.current;
        const activeKey = byoApiKeyRef.current.trim();
        const form = new FormData();
        form.append("provider", activeProvider);
        if (opts.isSample) {
          form.append("use_sample", "true");
        } else if (opts.file) {
          form.append("file", opts.file);
        } else {
          const blob = await (await fetch(resolvedUrl)).blob();
          form.append("file", blob, opts.fileName);
        }

        const headers: Record<string, string> = {};
        if (activeProvider === "openai" && activeKey) {
          headers["X-Api-Key"] = activeKey;
        }

        const ocrResp = await fetch(`${API_BASE}/api/ocr`, {
          method: "POST",
          headers,
          body: form,
        });

        if (!ocrResp.ok) {
          const detail = await ocrResp.text();
          throw new Error(detail || `OCR request failed (${ocrResp.status})`);
        }

        const ocrJson: { width: number; height: number; regions: OcrRegion[] } =
          await ocrResp.json();

        const nextStates: RegionEditorState[] = ocrJson.regions.map((reg) => {
          const tb = createTextboxForRegion(reg);
          textboxMapRef.current.set(reg.id, tb);
          canvas.add(tb);
          return {
            region: reg,
            activated: false,
            analyzing: false,
            selectedMode: "stroke_telea",
            text: reg.text,
            fillColor: "#111827",
            fontFamily: "Roboto",
            fontSize: estimateTextboxFontSize(reg),
            charSpacing: 0,
            fontWeight: resolveNumericWeight(
              reg.inferredWeightNumeric,
              reg.inferredFontWeight
            ),
            baseLeft: reg.x,
            baseWidth: Math.max(32, reg.width + 10),
            fontStyle: "normal",
            textAlign: "left",
          };
        });

        syncRegions(() => nextStates);
        restackCanvasLayers(canvas);

        // Automatically replace detected Date, Time (system clock), and Amount (random same digits)
        const smartPlan = buildSmartFieldPlan(nextStates, new Date());
        const targetUpdates = new Map<string, string>(smartPlan.regionTextUpdates);
        if (opts.presetOverrides) {
          for (const [rid, txt] of Object.entries(opts.presetOverrides)) {
            targetUpdates.set(rid, txt);
          }
        }
        if (targetUpdates.size > 0) {
          for (const [rid, nextText] of targetUpdates.entries()) {
            if (docSessionRef.current !== mySession) return;
            await activateRegion(rid, { overrideText: nextText, silentFocus: true });
          }
          if (docSessionRef.current !== mySession) return;
          canvas.discardActiveObject();
          canvas.requestRenderAll();
          const firstKeyId =
            smartPlan.extracted.dates[0]?.regionId ??
            smartPlan.extracted.times[0]?.regionId ??
            smartPlan.extracted.amounts[0]?.regionId ??
            null;
          if (firstKeyId) {
            setSelectedId(firstKeyId);
          }
        }
      } catch (err) {
        const msg =
          err instanceof Error
            ? err.message
            : "Could not reach local Python OCR backend on port 8000";
        setErrorMsg(msg);
      } finally {
        setOcrLoading(false);
      }
    },
    [
      activateRegion,
      applyCanvasViewportScale,
      computeFitScale,
      createTextboxForRegion,
      restackCanvasLayers,
      syncRegions,
    ]
  );

  // Initialize Fabric.js Canvas once on mount
  useEffect(() => {
    const el = canvasElRef.current;
    if (!el) return;

    const canvas = new Canvas(el, {
      enableRetinaScaling: false,
      preserveObjectStacking: true,
      selection: false,
    });
    fabricRef.current = canvas;

    const handleSelection = (e: { selected?: Array<unknown> }) => {
      const target = e.selected?.[0] as TaggedTextbox | undefined;
      if (!target?.regionId) return;
      const rid = target.regionId;
      setSelectedId(rid);
      void activateRegion(rid);
    };

    canvas.on("selection:created", handleSelection);
    canvas.on("selection:updated", handleSelection);
    canvas.on("selection:cleared", () => {
      setSelectedId(null);
    });

    canvas.on("object:scaling", (opt) => {
      const target = opt.target as TaggedTextbox | undefined;
      if (target?.regionId) {
        target.set({ scaleX: 1, scaleY: 1 });
        target.setCoords();
      }
    });

    canvas.on("text:changed", (opt) => {
      const target = opt.target as TaggedTextbox | undefined;
      if (!target?.regionId) return;
      const rid = target.regionId;
      const nextText = target.text ?? "";
      const natW = imageMetaRef.current?.naturalWidth ?? 2000;
      const curState = regionsRef.current.find((r) => r.region.id === rid);
      if (curState) {
        applySymmetricTextboxWidth(
          target,
          curState.baseLeft,
          curState.baseWidth,
          natW
        );
      }
      target.setCoords();
      syncRegions((prev) =>
        prev.map((item) =>
          item.region.id === rid ? { ...item, text: nextText } : item
        )
      );
    });

    canvas.on("mouse:over", (opt) => {
      const target = opt.target as TaggedTextbox | undefined;
      if (target?.regionId) {
        hoveredIdRef.current = target.regionId;
        canvas.requestRenderAll();
      }
    });

    canvas.on("mouse:out", () => {
      if (hoveredIdRef.current) {
        hoveredIdRef.current = null;
        canvas.requestRenderAll();
      }
    });

    canvas.on("mouse:down", (opt) => {
      if (toolModeRef.current !== "draw") return;
      const pt = canvas.getScenePoint(opt.e);
      drawDraftRef.current = {
        active: true,
        startX: pt.x,
        startY: pt.y,
        curX: pt.x,
        curY: pt.y,
      };
      canvas.requestRenderAll();
    });

    canvas.on("mouse:move", (opt) => {
      if (!drawDraftRef.current.active) return;
      const pt = canvas.getScenePoint(opt.e);
      drawDraftRef.current.curX = pt.x;
      drawDraftRef.current.curY = pt.y;
      canvas.requestRenderAll();
    });

    canvas.on("mouse:up", () => {
      if (!drawDraftRef.current.active) return;
      const { startX, startY, curX, curY } = drawDraftRef.current;
      drawDraftRef.current.active = false;
      const x = Math.min(startX, curX);
      const y = Math.min(startY, curY);
      const w = Math.abs(curX - startX);
      const h = Math.abs(curY - startY);
      canvas.requestRenderAll();
      if (w < 14 || h < 10) return;

      const idx = regionsRef.current.length;
      const id = `manual_${Date.now()}`;
      const newRegion: OcrRegion = {
        id,
        index: idx,
        text: "Edited Text",
        score: 1.0,
        pos: [
          { x, y },
          { x: x + w, y },
          { x: x + w, y: y + h },
          { x, y: y + h },
        ],
        x,
        y,
        width: w,
        height: h,
        posW: w,
        posH: h,
        angle: 0,
        center: { x: x + w / 2, y: y + h / 2 },
        isManual: true,
      };

      const tb = createTextboxForRegion(newRegion);
      textboxMapRef.current.set(id, tb);
      canvas.add(tb);

      syncRegions((prev) => [
        ...prev,
        {
          region: newRegion,
          activated: false,
          analyzing: false,
          selectedMode: "stroke_telea",
          text: newRegion.text,
          fillColor: "#111827",
          fontFamily: documentFontRef.current ?? "Roboto",
          fontSize: estimateTextboxFontSize(newRegion),
          charSpacing: 0,
          fontWeight: "400",
          baseLeft: newRegion.x,
          baseWidth: Math.max(32, newRegion.width + 10),
          fontStyle: "normal",
          textAlign: "left",
        },
      ]);

      toolModeRef.current = "select";
      setToolMode("select");
      canvas.defaultCursor = "default";
      canvas.forEachObject((obj) => {
        if ((obj as TaggedTextbox).regionId) {
          obj.selectable = true;
          obj.evented = true;
        }
      });
      setSelectedId(id);
      void activateRegion(id);
    });

    // Render subtle discovery guides for unactivated transparent overlays + manual draw rect
    canvas.on("after:render", () => {
      const ctx = canvas.getContext();
      const zoom = canvas.getZoom();
      ctx.save();
      ctx.scale(zoom, zoom);

      for (const item of regionsRef.current) {
        const isHover = hoveredIdRef.current === item.region.id;
        const shouldDraw =
          (!item.activated && showGuidesRef.current) ||
          (!item.activated && isHover);
        if (!shouldDraw) continue;

        ctx.save();
        ctx.strokeStyle = isHover ? "#0052cc" : "rgba(0, 82, 204, 0.35)";
        ctx.lineWidth = (isHover ? 1.75 : 1) / zoom;
        ctx.setLineDash(isHover ? [] : [4 / zoom, 3 / zoom]);
        ctx.fillStyle = isHover
          ? "rgba(0, 82, 204, 0.08)"
          : "rgba(0, 82, 204, 0.02)";
        ctx.fillRect(
          item.region.x,
          item.region.y,
          item.region.width,
          item.region.height
        );
        ctx.strokeRect(
          item.region.x,
          item.region.y,
          item.region.width,
          item.region.height
        );
        ctx.restore();
      }

      if (drawDraftRef.current.active) {
        const { startX, startY, curX, curY } = drawDraftRef.current;
        const dx = Math.min(startX, curX);
        const dy = Math.min(startY, curY);
        const dw = Math.abs(curX - startX);
        const dh = Math.abs(curY - startY);
        ctx.strokeStyle = "#0052cc";
        ctx.lineWidth = 1.5 / zoom;
        ctx.setLineDash([5 / zoom, 3 / zoom]);
        ctx.fillStyle = "rgba(0, 82, 204, 0.1)";
        ctx.fillRect(dx, dy, dw, dh);
        ctx.strokeRect(dx, dy, dw, dh);
      }

      // Draw crisp cobalt monospace coordinate badge above the active edited region
      const activeObj = canvas.getActiveObject() as TaggedTextbox | undefined;
      if (activeObj?.regionId) {
        const activeState = regionsRef.current.find(
          (item) => item.region.id === activeObj.regionId
        );
        if (activeState?.activated) {
          const left = activeObj.left ?? 0;
          const top = activeObj.top ?? 0;
          const pad = activeObj.padding ?? 0;
          const boxW = Math.round(activeObj.getScaledWidth());
          const boxH = Math.round(activeObj.getScaledHeight());
          const label = `x:${Math.round(left)} y:${Math.round(top)} · ${boxW}×${boxH}`;
          const fontPx = 11 / zoom;
          ctx.font = `600 ${fontPx}px "JetBrains Mono", ui-monospace, monospace`;
          const textW = ctx.measureText(label).width;
          const pillW = textW + 10 / zoom;
          const pillH = 18 / zoom;
          const bx = left - pad;
          const by = Math.max(0, top - pad - pillH - 2 / zoom);
          ctx.fillStyle = "#0052cc";
          ctx.fillRect(bx, by, pillW, pillH);
          ctx.fillStyle = "#ffffff";
          ctx.textBaseline = "middle";
          ctx.fillText(label, bx + 5 / zoom, by + pillH / 2);
        }
      }

      ctx.restore();
    });

    void ensureRobotoLoaded();
    void getAvailableFonts().then(setAvailableFonts);
    void loadWorkspaceDocument({
      isSample: true,
      fileName: "sample-plate.png",
    });

    return () => {
      void canvas.dispose();
      fabricRef.current = null;
    };
  }, [activateRegion, createTextboxForRegion, loadWorkspaceDocument, syncRegions]);

  const loadRunSourceIntoEditor = useCallback(
    async (run: AutomationRunRecord) => {
      try {
        const resp = await fetch(`${API_BASE}/api/automation/run/${run.id}/source`);
        if (!resp.ok) return;
        const blob = await resp.blob();
        const file = new File([blob], run.sourceFile, {
          type: blob.type || "image/png",
        });
        await loadWorkspaceDocument({
          isSample: false,
          fileName: run.sourceFile,
          file,
          presetOverrides: run.regionOverrides,
        });
      } catch {
        // Ignore transient fetch errors while loading scheduled image
      }
    },
    [loadWorkspaceDocument]
  );

  // Poll backend automation status for live queue count and newly triggered runs
  useEffect(() => {
    let active = true;
    const poll = async () => {
      try {
        const resp = await fetch(`${API_BASE}/api/automation/status`);
        if (!resp.ok || !active) return;
        const st: AutomationStatus = await resp.json();
        if (!active) return;
        setAutoStatus(st);

        if (!autoInitDoneRef.current) {
          autoInitDoneRef.current = true;
          seenAutoRunIdRef.current = st.lastRun?.id ?? null;
          seenServerTargetUidRef.current = st.config.targetUserId || st.config.telegramChatId || "";
          setAutoEnabled(st.config.enabled);
          setAutoMode(st.config.scheduleMode);
          setAutoTimesText(st.config.triggerTimes.join(", "));
          setAutoIntervalMins(st.config.intervalMinutes);
          setAutoRunAt(st.config.runAt);
          setAutoInboxDir(st.config.inboxDir);
          setAutoBackupDir(st.config.backupDir);
          setAutoTargetUserId(seenServerTargetUidRef.current);
          setAutoTargetUsername(st.config.targetUsername || "");
          setAutoAdminIdsText((st.config.adminUserIds || []).join(", "));
          setAutoLoadInUi(st.config.autoLoadInUi);
          return;
        }

        const srvUid = st.config.targetUserId || st.config.telegramChatId || "";
        if (srvUid && srvUid !== seenServerTargetUidRef.current) {
          seenServerTargetUidRef.current = srvUid;
          setAutoTargetUserId(srvUid);
        }

        if (st.lastRun && st.lastRun.id !== seenAutoRunIdRef.current) {
          seenAutoRunIdRef.current = st.lastRun.id;
          setAutoNotice(
            `Triggered ${st.lastRun.sourceFile} · Telegram: ${st.lastRun.telegramStatus}`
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
  }, [loadRunSourceIntoEditor]);

  // Keep stage fit scale responsive on resize
  useEffect(() => {
    const handleResize = () => {
      const meta = imageMetaRef.current;
      if (!meta) return;
      const nextFit = computeFitScale(meta.naturalWidth, meta.naturalHeight);
      setFitScale(nextFit);
      applyCanvasViewportScale(
        nextFit * zoomFactor,
        meta.naturalWidth,
        meta.naturalHeight
      );
    };
    window.addEventListener("resize", handleResize);
    return () => window.removeEventListener("resize", handleResize);
  }, [applyCanvasViewportScale, computeFitScale, zoomFactor]);

  // Toggle Hold-to-Compare original pixels without altering saved edits
  useEffect(() => {
    const canvas = fabricRef.current;
    if (!canvas) return;
    for (const patch of patchMapRef.current.values()) {
      patch.visible = !comparingOriginal;
    }
    for (const item of regionsRef.current) {
      if (item.activated) {
        const tb = textboxMapRef.current.get(item.region.id);
        if (tb) {
          tb.opacity = comparingOriginal ? 0 : 1;
        }
      }
    }
    canvas.requestRenderAll();
  }, [comparingOriginal]);

  const handleToggleToolMode = (mode: "select" | "draw") => {
    toolModeRef.current = mode;
    setToolMode(mode);
    const canvas = fabricRef.current;
    if (!canvas) return;
    canvas.discardActiveObject();
    canvas.forEachObject((obj) => {
      if ((obj as TaggedTextbox).regionId) {
        obj.selectable = mode === "select";
        obj.evented = mode === "select";
      }
    });
    canvas.defaultCursor = mode === "draw" ? "crosshair" : "default";
    canvas.requestRenderAll();
  };

  const handleToggleGuides = () => {
    const next = !showGuides;
    showGuidesRef.current = next;
    setShowGuides(next);
    fabricRef.current?.requestRenderAll();
  };

  const handleZoomChange = (nextFactor: number) => {
    const clamped = Math.max(0.4, Math.min(2.5, Number(nextFactor.toFixed(2))));
    setZoomFactor(clamped);
    const meta = imageMetaRef.current;
    if (meta) {
      applyCanvasViewportScale(
        fitScale * clamped,
        meta.naturalWidth,
        meta.naturalHeight
      );
    }
  };

  const selectedRegion = useMemo(
    () => regions.find((r) => r.region.id === selectedId) ?? null,
    [regions, selectedId]
  );

  const smartFields = useMemo(
    () => extractCurrentSmartFields(regions),
    [regions]
  );

  const handleSyncAllKeyFields = async () => {
    const now = new Date();
    const clockMode = detectDocumentClockMode(
      regionsRef.current.map((r) => r.region.text)
    );
    const hasExplicitAmount = regionsRef.current.some(
      (r) => findAmountMatchInText(r.region.text, false) !== null
    );
    for (const item of regionsRef.current) {
      let next = item.text;
      next = replaceDatesWithSystemDate(next, now).nextText;
      next = replaceTimesWithSystemTime(next, now, clockMode).nextText;
      next = replaceAmountWithRandom(next, Math.random, !hasExplicitAmount).nextText;
      if (next !== item.text || !item.activated) {
        if (next !== item.text) {
          await activateRegion(item.region.id, {
            overrideText: next,
            silentFocus: true,
          });
        }
      }
    }
    fabricRef.current?.requestRenderAll();
  };

  const handleRandomizeAmount = async (regionId: string) => {
    const target = regionsRef.current.find((r) => r.region.id === regionId);
    if (!target) return;
    const hasExplicitAmount = regionsRef.current.some(
      (r) => findAmountMatchInText(r.region.text, false) !== null
    );
    const res = replaceAmountWithRandom(target.text, Math.random, !hasExplicitAmount);
    if (res.match) {
      await activateRegion(regionId, {
        overrideText: res.nextText,
        silentFocus: false,
      });
      setSelectedId(regionId);
    }
  };

  const handleSaveAutomationConfig = async (clearToken = false) => {
    setAutoBusy(true);
    setAutoNotice(null);
    setErrorMsg(null);
    try {
      const resp = await fetch(`${API_BASE}/api/automation/config`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          enabled: autoEnabled,
          scheduleMode: autoMode,
          triggerTimes: autoTimesText,
          intervalMinutes: autoIntervalMins,
          runAt: autoRunAt,
          inboxDir: autoInboxDir,
          backupDir: autoBackupDir,
          telegramBotToken: clearToken ? "" : autoTelegramToken || undefined,
          clearBotToken: clearToken,
          targetUserId: autoTargetUserId,
          targetUsername: autoTargetUsername,
          adminUserIds: autoAdminIdsText,
          autoLoadInUi: autoLoadInUi,
        }),
      });
      const body = await resp.json();
      if (!resp.ok) {
        throw new Error(body.detail || `Save failed (${resp.status})`);
      }
      setAutoStatus(body as AutomationStatus);
      setAutoTelegramToken("");
      setAutoNotice(
        body.config.enabled
          ? `Schedule saved · Next trigger: ${body.nextTriggerAt ?? "Pending"}`
          : "Schedule saved (paused)"
      );
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to save schedule");
    } finally {
      setAutoBusy(false);
    }
  };

  const handleRunNextQueuedNow = async () => {
    setAutoBusy(true);
    setAutoNotice(null);
    setErrorMsg(null);
    try {
      const resp = await fetch(`${API_BASE}/api/automation/run-now`, {
        method: "POST",
      });
      const body = await resp.json();
      if (!resp.ok) {
        throw new Error(body.detail || `Run failed (${resp.status})`);
      }
      if (body.status) {
        setAutoStatus(body.status as AutomationStatus);
      }
      if (!body.ok) {
        setAutoNotice(body.detail || "No images found in queue folder.");
        return;
      }
      const run: AutomationRunRecord = body.run;
      seenAutoRunIdRef.current = run.id;
      setAutoNotice(
        `Processed ${run.sourceFile} · Saved backup · Telegram: ${run.telegramStatus}`
      );
      if (autoLoadInUi) {
        await loadRunSourceIntoEditor(run);
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to process queued image");
    } finally {
      setAutoBusy(false);
    }
  };

  const handleTestTelegramBot = async () => {
    setAutoBusy(true);
    setAutoNotice(null);
    setErrorMsg(null);
    try {
      const resp = await fetch(`${API_BASE}/api/automation/test-telegram`, {
        method: "POST",
      });
      const body = await resp.json();
      if (!resp.ok) {
        // Re-fetch status so botUsername / poller details show immediately even on warning
        const stResp = await fetch(`${API_BASE}/api/automation/status`);
        if (stResp.ok) {
          setAutoStatus((await stResp.json()) as AutomationStatus);
        }
        throw new Error(body.detail || `Telegram test failed (${resp.status})`);
      }
      setAutoNotice(body.detail || "Telegram test message sent!");
      const stResp = await fetch(`${API_BASE}/api/automation/status`);
      if (stResp.ok) {
        const nextSt = (await stResp.json()) as AutomationStatus;
        setAutoStatus(nextSt);
        const srvUid = nextSt.config.targetUserId || "";
        if (srvUid) {
          seenServerTargetUidRef.current = srvUid;
          setAutoTargetUserId(srvUid);
        }
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Telegram verification failed");
    } finally {
      setAutoBusy(false);
    }
  };

  const handleResetRandomCycle = async () => {
    setAutoBusy(true);
    setAutoNotice(null);
    setErrorMsg(null);
    try {
      const resp = await fetch(`${API_BASE}/api/automation/reset-cycle`, {
        method: "POST",
      });
      const body = await resp.json();
      if (!resp.ok) {
        throw new Error(body.detail || `Reset cycle failed (${resp.status})`);
      }
      setAutoStatus(body as AutomationStatus);
      setAutoNotice(`Cycle #${body.queue.cycleNumber} reshuffled (${body.queue.cycleRemainingCount} remaining)`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to reset cycle");
    } finally {
      setAutoBusy(false);
    }
  };

  const handleSelectFromList = (regionId: string) => {
    const canvas = fabricRef.current;
    const tb = textboxMapRef.current.get(regionId);
    setSelectedId(regionId);
    if (canvas && tb) {
      if (toolMode === "draw") {
        handleToggleToolMode("select");
      }
      canvas.setActiveObject(tb);
      canvas.requestRenderAll();
    }
    void activateRegion(regionId);
  };

  const handleSwitchCleanupMode = async (mode: CleanupMode) => {
    if (!selectedRegion?.analysis || !selectedRegion.featheredCandidates) return;
    const rid = selectedRegion.region.id;
    const url = selectedRegion.featheredCandidates[mode];
    await placePatchOnCanvas(rid, url, selectedRegion.analysis);
    syncRegions((prev) =>
      prev.map((item) =>
        item.region.id === rid ? { ...item, selectedMode: mode } : item
      )
    );
  };

  const updateActiveTextboxProp = (
    patch: Partial<
      Pick<
        RegionEditorState,
        "text" | "fillColor" | "fontFamily" | "fontSize" | "fontWeight" | "fontStyle" | "textAlign"
      >
    >
  ) => {
    if (!selectedRegion) return;
    const rid = selectedRegion.region.id;
    const tb = textboxMapRef.current.get(rid);
    const canvas = fabricRef.current;

    if (tb) {
      if (patch.text !== undefined) {
        tb.set("text", patch.text);
        const natW = imageMetaRef.current?.naturalWidth ?? 2000;
        applySymmetricTextboxWidth(
          tb,
          selectedRegion.baseLeft,
          selectedRegion.baseWidth,
          natW
        );
      }
      if (patch.fillColor !== undefined) tb.set("fill", patch.fillColor);
      if (patch.fontFamily !== undefined) tb.set("fontFamily", patch.fontFamily);
      if (patch.fontSize !== undefined) tb.set("fontSize", patch.fontSize);
      if (patch.fontWeight !== undefined) tb.set("fontWeight", patch.fontWeight);
      if (patch.fontStyle !== undefined) tb.set("fontStyle", patch.fontStyle);
      if (patch.textAlign !== undefined) tb.set("textAlign", patch.textAlign);
      tb.setCoords();
      canvas?.requestRenderAll();
    }

    syncRegions((prev) =>
      prev.map((item) =>
        item.region.id === rid ? { ...item, ...patch } : item
      )
    );
  };

  const handleResetRegion = () => {
    if (!selectedRegion) return;
    const rid = selectedRegion.region.id;
    const canvas = fabricRef.current;
    if (!canvas) return;

    const patch = patchMapRef.current.get(rid);
    if (patch) {
      canvas.remove(patch);
      patchMapRef.current.delete(rid);
    }

    const tb = textboxMapRef.current.get(rid);
    if (tb) {
      if (selectedRegion.region.isManual) {
        canvas.remove(tb);
        textboxMapRef.current.delete(rid);
        syncRegions((prev) => prev.filter((item) => item.region.id !== rid));
        setSelectedId(null);
        canvas.requestRenderAll();
        return;
      }

      const orig = selectedRegion.region;
      const origSize = estimateTextboxFontSize(orig);
      tb.set({
        text: orig.text,
        left: orig.x,
        top: orig.y,
        width: Math.max(32, orig.width + 10),
        fontSize: origSize,
        fontFamily: "Roboto",
        charSpacing: 0,
        fontWeight: resolveNumericWeight(
          orig.inferredWeightNumeric,
          orig.inferredFontWeight
        ),
        fontStyle: "normal",
        textAlign: "left",
        angle: orig.angle,
        fill: "rgba(0,0,0,0)",
        editable: false,
        hasBorders: false,
        hasControls: false,
        lockMovementX: true,
        lockMovementY: true,
        hoverCursor: "pointer",
      });
      tb.setCoords();
      canvas.discardActiveObject();
      canvas.requestRenderAll();
    }

    syncRegions((prev) =>
      prev.map((item) =>
        item.region.id === rid
          ? {
              ...item,
              activated: false,
              text: item.region.text,
              fontSize: estimateTextboxFontSize(item.region),
              fontFamily: "Roboto",
              charSpacing: 0,
              fontWeight: resolveNumericWeight(
                item.region.inferredWeightNumeric,
                item.region.inferredFontWeight
              ),
              baseLeft: item.region.x,
              baseWidth: Math.max(32, item.region.width + 10),
              fontStyle: "normal",
              textAlign: "left",
              fillColor: "#111827",
            }
          : item
      )
    );
  };

  const handleExport = () => {
    const canvas = fabricRef.current;
    const meta = imageMetaRef.current;
    if (!canvas || !meta) return;

    // Synchronously restore hidden original layers even if comparingOriginal was held
    for (const patch of patchMapRef.current.values()) {
      patch.visible = true;
    }
    for (const item of regionsRef.current) {
      if (item.activated) {
        const tb = textboxMapRef.current.get(item.region.id);
        if (tb) tb.opacity = 1;
      }
    }
    if (comparingOriginal) {
      setComparingOriginal(false);
    }

    const prevSelected = canvas.getActiveObject();
    const prevZoom = canvas.getZoom();
    const prevW = canvas.getWidth();
    const prevH = canvas.getHeight();
    const prevGuides = showGuidesRef.current;

    showGuidesRef.current = false;
    canvas.discardActiveObject();
    canvas.setZoom(1);
    canvas.setDimensions({
      width: meta.naturalWidth,
      height: meta.naturalHeight,
    });
    canvas.renderAll();

    const dataUrl = canvas.toDataURL({
      format: exportFormat,
      quality: exportFormat === "jpeg" ? 0.94 : 1,
      multiplier: 1,
    });

    showGuidesRef.current = prevGuides;
    canvas.setZoom(prevZoom);
    canvas.setDimensions({ width: prevW, height: prevH });
    if (prevSelected) {
      canvas.setActiveObject(prevSelected);
    }
    canvas.renderAll();

    const baseName = meta.fileName.replace(/\.[^.]+$/, "") || "photext-edit";
    const ext = exportFormat === "jpeg" ? "jpg" : "png";
    const outName = `${baseName}-edited.${ext}`;
    const link = document.createElement("a");
    link.href = dataUrl;
    link.download = outName;
    link.click();
    setHasExported(true);
    setExportNotice(`Exported ${outName}`);
    window.setTimeout(() => setExportNotice(null), 3500);
  };

  const handleFilePicked = (file: File | undefined) => {
    if (!file) return;
    if (!file.type.startsWith("image/")) {
      setErrorMsg("Please select a PNG, JPEG, or WebP raster image.");
      return;
    }
    void loadWorkspaceDocument({
      isSample: false,
      fileName: file.name,
      file,
    });
  };

  const editedCount = regions.filter((r) => r.activated).length;
  const anyAnalyzing = regions.some((r) => r.analyzing);
  const currentStep = hasExported
    ? "Export"
    : editedCount > 0
      ? "Cleanup"
      : regions.length > 0
        ? "Regions"
        : "Upload";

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
              Regions ({regions.length})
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
          <input
            ref={fileInputRef}
            type="file"
            accept="image/png,image/jpeg,image/webp"
            hidden
            onChange={(e) => {
              handleFilePicked(e.target.files?.[0]);
              e.target.value = "";
            }}
          />
          <button
            type="button"
            className="btn btn-dark"
            onClick={() => fileInputRef.current?.click()}
            disabled={ocrLoading}
          >
            <Upload size={15} />
            <span>
              Upload<span className="hide-xs"> Image</span>
            </span>
          </button>
          <button
            type="button"
            className="btn btn-dark"
            onClick={() => {
              if (!imageMetaRef.current) return;
              void loadWorkspaceDocument({
                isSample: imageMetaRef.current.isSample,
                fileName: imageMetaRef.current.fileName,
                dataUrl: imageMetaRef.current.dataUrl,
              });
            }}
            disabled={ocrLoading || !imageMeta}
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
            className="btn btn-primary"
            onClick={handleExport}
            disabled={ocrLoading || !imageMeta}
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
        <section className="automation-drawer" aria-label="Schedule and Telegram automation">
          <div className="auto-top-row">
            <div className="auto-inline">
              <strong style={{ fontSize: 13 }}>Folder Automation &amp; Telegram Schedule</strong>
              <label className="auto-inline" style={{ cursor: "pointer" }}>
                <input
                  type="checkbox"
                  checked={autoEnabled}
                  onChange={(e) => setAutoEnabled(e.target.checked)}
                />
                <span>Enable automatic trigger</span>
              </label>
              <label className="auto-inline" style={{ cursor: "pointer" }}>
                <input
                  type="checkbox"
                  checked={autoLoadInUi}
                  onChange={(e) => setAutoLoadInUi(e.target.checked)}
                />
                <span>Load triggered image into workspace</span>
              </label>
            </div>
            <div className="auto-inline">
              {autoNotice && (
                <span className="status-pill status-ready">{autoNotice}</span>
              )}
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => void handleSaveAutomationConfig(false)}
                disabled={autoBusy}
              >
                <span>Save Schedule</span>
              </button>
              <button
                type="button"
                className="btn btn-light"
                onClick={() => void handleRunNextQueuedNow()}
                disabled={autoBusy}
              >
                <Play size={13} />
                <span>Run Next Now</span>
              </button>
              <button
                type="button"
                className="btn btn-light"
                onClick={() => void handleResetRandomCycle()}
                disabled={autoBusy}
                title="Reshuffle a fresh non-repeating cycle"
              >
                <Shuffle size={13} />
                <span>Reset Cycle</span>
              </button>
            </div>
          </div>

          <div className="auto-grid">
            <div className="auto-group">
              <h3 className="auto-group-title">
                <CalendarClock size={13} />
                <span>Trigger Timing</span>
              </h3>
              <label className="auto-field-label">
                <span>Schedule Mode</span>
                <select
                  aria-label="Schedule mode"
                  className="select-input"
                  value={autoMode}
                  onChange={(e) => setAutoMode(e.target.value as ScheduleMode)}
                >
                  <option value="daily">Daily trigger time(s) (24h HH:MM)</option>
                  <option value="interval">Repeat every N minutes</option>
                  <option value="once">Specific date &amp; time (once)</option>
                </select>
              </label>
              {autoMode === "daily" && (
                <label className="auto-field-label">
                  <span>Trigger times (comma-separated HH:MM)</span>
                  <input
                    type="text"
                    aria-label="Daily trigger times"
                    className="text-input"
                    placeholder="09:00, 17:30"
                    value={autoTimesText}
                    onChange={(e) => setAutoTimesText(e.target.value)}
                  />
                </label>
              )}
              {autoMode === "interval" && (
                <label className="auto-field-label">
                  <span>Interval (minutes)</span>
                  <input
                    type="number"
                    aria-label="Interval minutes"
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
                  <span>Trigger date &amp; time</span>
                  <input
                    type="datetime-local"
                    aria-label="One-time trigger date and time"
                    className="text-input"
                    value={autoRunAt}
                    onChange={(e) => setAutoRunAt(e.target.value)}
                  />
                </label>
              )}
            </div>

            <div className="auto-group">
              <h3 className="auto-group-title">
                <FolderInput size={13} />
                <span>Reference Queue &amp; Backup Folders</span>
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
                  Backup folder (stores originals &amp; edited outputs)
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

            <div className="auto-group">
              <h3 className="auto-group-title">
                <Send size={13} />
                <span>Telegram Recipient &amp; Bot</span>
              </h3>
              <label className="auto-field-label">
                <span>Bot Token (@BotFather — manage all settings in Telegram)</span>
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
              <div className="auto-inline">
                <label className="auto-field-label" style={{ flex: 1 }}>
                  <span>Recipient User ID</span>
                  <input
                    type="text"
                    aria-label="Target user ID"
                    className="text-input"
                    placeholder="e.g. 123456789"
                    value={autoTargetUserId}
                    onChange={(e) => setAutoTargetUserId(e.target.value)}
                  />
                </label>
                <label className="auto-field-label" style={{ flex: 1 }}>
                  <span>Recipient @username</span>
                  <input
                    type="text"
                    aria-label="Target Telegram username"
                    className="text-input"
                    placeholder="e.g. @username"
                    value={autoTargetUsername}
                    onChange={(e) => setAutoTargetUsername(e.target.value)}
                  />
                </label>
              </div>
              <div className="auto-inline" style={{ alignItems: "flex-end" }}>
                <label className="auto-field-label" style={{ flex: 1 }}>
                  <span>Allowed Admin User ID(s) (optional, auto-claimed on /start)</span>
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
                    title="Remove saved Telegram bot token"
                  >
                    Clear Token
                  </button>
                )}
              </div>
            </div>
          </div>

          <div className="auto-meta-strip">
            <span>
              Pool: {autoStatus?.queue.count ?? 0} file(s) · Cycle #
              {autoStatus?.queue.cycleNumber ?? 0} (
              {autoStatus?.queue.cycleRemainingCount ?? 0} left)
              {autoStatus?.botUsername ? ` · Bot: @${autoStatus.botUsername}` : ""}
              {autoStatus?.telegramPollerError
                ? ` · Poller: ${autoStatus.telegramPollerError}`
                : ""}
            </span>
            <span>
              Server: {autoStatus?.serverTime ?? "--"} · Next trigger:{" "}
              {autoStatus?.nextTriggerAt ?? "Paused"}
            </span>
            {autoStatus?.lastRun && (
              <span className="auto-inline">
                <span>
                  Last: {autoStatus.lastRun.sourceFile} ({autoStatus.lastRun.timestamp}) ·
                  Telegram: {autoStatus.lastRun.telegramStatus}
                </span>
                <button
                  type="button"
                  className="icon-btn"
                  style={{ height: 22, fontSize: 11 }}
                  onClick={() => void loadRunSourceIntoEditor(autoStatus.lastRun!)}
                >
                  Load in Editor
                </button>
              </span>
            )}
          </div>
        </section>
      )}

      {errorMsg && (
        <div className="error-banner" role="alert">
          <span>{errorMsg}</span>
          <button
            type="button"
            className="btn btn-light"
            onClick={() => setErrorMsg(null)}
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
              {ocrLoading ? (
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
                {Math.round(fitScale * zoomFactor * 100)}%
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
            className={`stage-viewport ${isDragOver ? "is-drag-over" : ""}`}
            onDragOver={(e) => {
              e.preventDefault();
              setIsDragOver(true);
            }}
            onDragLeave={() => setIsDragOver(false)}
            onDrop={(e) => {
              e.preventDefault();
              setIsDragOver(false);
              handleFilePicked(e.dataTransfer.files?.[0]);
            }}
          >
            <div className="proof-plate">
              <canvas ref={canvasElRef} />
            </div>
          </div>

          <div className="stage-footer">
            <span>
              {imageMeta
                ? `${imageMeta.fileName} · ${imageMeta.naturalWidth}×${imageMeta.naturalHeight} px`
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
                          onClick={() => void handleSwitchCleanupMode("solid_fill")}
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
                            onClick={() => void handleSwitchCleanupMode(mode)}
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
                      onClick={handleResetRegion}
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
                {regions.length > 0 && (
                  <button
                    type="button"
                    className="icon-btn"
                    onClick={() => void handleSyncAllKeyFields()}
                    title="Sync live system date & time and generate a new random amount"
                  >
                    <RefreshCw size={12} />
                    <span>Sync Now</span>
                  </button>
                )}
              </div>

              {ocrLoading ? (
                <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  <div className="skeleton-box" style={{ height: 28 }} />
                  <div className="skeleton-box" style={{ height: 28 }} />
                  <div className="skeleton-box" style={{ height: 28 }} />
                </div>
              ) : (
                <>
                  <div className="smart-fields-stack">
                    <div className="smart-field-block">
                      <h3 className="smart-field-heading">
                        <Calendar size={13} />
                        <span>Date</span>
                      </h3>
                      {smartFields.dates.length === 0 ? (
                        <p className="smart-field-empty">No date detected</p>
                      ) : (
                        smartFields.dates.map((d, idx) => (
                          <div key={`${d.regionId}-d-${idx}`} className="smart-field-row">
                            <button
                              type="button"
                              className={`smart-field-btn ${
                                selectedId === d.regionId ? "active" : ""
                              }`}
                              onClick={() => handleSelectFromList(d.regionId)}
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
                      {smartFields.times.length === 0 ? (
                        <p className="smart-field-empty">No time detected</p>
                      ) : (
                        smartFields.times.map((t, idx) => (
                          <div key={`${t.regionId}-t-${idx}`} className="smart-field-row">
                            <button
                              type="button"
                              className={`smart-field-btn ${
                                selectedId === t.regionId ? "active" : ""
                              }`}
                              onClick={() => handleSelectFromList(t.regionId)}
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
                      <h3 className="smart-field-heading">
                        <Banknote size={13} />
                        <span>Amount</span>
                      </h3>
                      {smartFields.amounts.length === 0 ? (
                        <p className="smart-field-empty">No amount detected</p>
                      ) : (
                        smartFields.amounts.map((a, idx) => (
                          <div key={`${a.regionId}-a-${idx}`} className="smart-field-row">
                            <button
                              type="button"
                              className={`smart-field-btn ${
                                selectedId === a.regionId ? "active" : ""
                              }`}
                              onClick={() => handleSelectFromList(a.regionId)}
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
                              title="Generate new random same-digit amount"
                              onClick={() => void handleRandomizeAmount(a.regionId)}
                            >
                              <Shuffle size={12} />
                            </button>
                          </div>
                        ))
                      )}
                    </div>
                  </div>

                  {regions.length > 0 && (
                    <details className="other-regions-drawer">
                      <summary className="other-regions-summary">
                        All text lines ({regions.length})
                      </summary>
                      <div className="region-list" style={{ marginTop: 6 }}>
                        {regions.map((item, idx) => (
                          <button
                            key={item.region.id}
                            type="button"
                            className={`region-row ${
                              selectedId === item.region.id ? "active" : ""
                            }`}
                            onClick={() => handleSelectFromList(item.region.id)}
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
