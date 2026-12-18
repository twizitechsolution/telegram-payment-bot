"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Canvas, FabricImage, Textbox } from "fabric";
import {
  calibrateTextboxPlacement,
  computeSymmetricExpandedBox,
  ensureRobotoLoaded,
} from "@/lib/calibrateTextbox";
import { featherAllCandidates } from "@/lib/featherPatch";
import { buildSmartFieldPlan } from "@/lib/smartFields";
import type {
  CleanupMode,
  FontWeightNumeric,
  OcrRegion,
  RegionAnalysis,
  RegionEditorState,
} from "@/lib/types";

export const API_BASE =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, "") ?? "http://127.0.0.1:8000";

export type TaggedTextbox = Textbox & { regionId?: string };

export interface ImageSourceMeta {
  isSample: boolean;
  fileName: string;
  dataUrl: string;
  naturalWidth: number;
  naturalHeight: number;
}

export function estimateTextboxFontSize(region: OcrRegion): number {
  if (region.inferredFontSize && region.inferredFontSize > 8) {
    return region.inferredFontSize;
  }
  return Math.max(11, Math.round(region.posH * 0.96));
}

export function resolveNumericWeight(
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

export function applySymmetricTextboxWidth(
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

export function fileToDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(new Error("Could not read selected file"));
    reader.readAsDataURL(file);
  });
}

export function loadHtmlImage(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.crossOrigin = "anonymous";
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error("Failed to decode image"));
    img.src = src;
  });
}

export interface LoadDocumentOptions {
  isSample: boolean;
  fileName: string;
  file?: File;
  dataUrl?: string;
  presetOverrides?: Record<string, string>;
  overrideCreditedCents?: number | null;
  now?: Date;
}

export interface UseDocumentCanvasSlotOptions {
  slotId: string;
  stageContainerRef: React.RefObject<HTMLDivElement | null>;
  toolModeRef: React.MutableRefObject<"select" | "draw">;
  showGuidesRef: React.MutableRefObject<boolean>;
  ocrProviderRef: React.MutableRefObject<"local" | "openai">;
  byoApiKeyRef: React.MutableRefObject<string>;
  viewportFraction?: number;
  autoLoadSample?: boolean;
  onFocusSlot?: (slotId: string) => void;
  onToolModeReset?: () => void;
  onTextEdited?: (
    regionId: string,
    nextText: string,
    nextRegions: RegionEditorState[]
  ) => void;
}

/**
 * Reusable single-canvas controller backing both Single mode (1 full-stage canvas)
 * and Dual mode (left Application Proof + right Withdrawal Proof canvases).
 */
export function useDocumentCanvasSlot(opts: UseDocumentCanvasSlotOptions) {
  const {
    slotId,
    stageContainerRef,
    toolModeRef,
    showGuidesRef,
    ocrProviderRef,
    byoApiKeyRef,
    viewportFraction = 1,
    autoLoadSample = false,
  } = opts;

  const canvasElRef = useRef<HTMLCanvasElement | null>(null);
  const fabricRef = useRef<Canvas | null>(null);
  const baseImageRef = useRef<FabricImage | null>(null);
  const textboxMapRef = useRef<Map<string, TaggedTextbox>>(new Map());
  const patchMapRef = useRef<Map<string, FabricImage>>(new Map());
  const regionsRef = useRef<RegionEditorState[]>([]);
  const imageMetaRef = useRef<ImageSourceMeta | null>(null);
  const documentFontRef = useRef<string | null>(null);
  const docSessionRef = useRef<number>(0);
  const loadAbortRef = useRef<AbortController | null>(null);
  const hoveredIdRef = useRef<string | null>(null);
  const pendingLoadRef = useRef<LoadDocumentOptions | null>(null);
  const viewportFractionRef = useRef<number>(viewportFraction);
  viewportFractionRef.current = viewportFraction;

  const onFocusSlotRef = useRef(opts.onFocusSlot);
  onFocusSlotRef.current = opts.onFocusSlot;
  const onToolModeResetRef = useRef(opts.onToolModeReset);
  onToolModeResetRef.current = opts.onToolModeReset;
  const onTextEditedRef = useRef(opts.onTextEdited);
  onTextEditedRef.current = opts.onTextEdited;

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
  const [fitScale, setFitScale] = useState<number>(1);
  const [ocrLoading, setOcrLoading] = useState<boolean>(autoLoadSample);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const syncRegions = useCallback(
    (updater: (prev: RegionEditorState[]) => RegionEditorState[]) => {
      const next = updater(regionsRef.current);
      regionsRef.current = next;
      setRegions(next);
      return next;
    },
    []
  );

  const computeFitScale = useCallback(
    (natW: number, natH: number, fractionOverride?: number): number => {
      const el = stageContainerRef.current;
      if (!el || natW <= 0 || natH <= 0) return 1;
      const frac = fractionOverride ?? viewportFractionRef.current;
      const availW = Math.max(200, (el.clientWidth - 48) * frac - (frac < 1 ? 12 : 0));
      const availH = Math.max(220, el.clientHeight - (frac < 1 ? 92 : 48));
      return Math.min(1, availW / natW, availH / natH);
    },
    [stageContainerRef]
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

  const recomputeScale = useCallback(
    (zoomFactor: number, fractionOverride?: number) => {
      const meta = imageMetaRef.current;
      if (!meta) return;
      const nextFit = computeFitScale(
        meta.naturalWidth,
        meta.naturalHeight,
        fractionOverride
      );
      setFitScale(nextFit);
      applyCanvasViewportScale(
        nextFit * zoomFactor,
        meta.naturalWidth,
        meta.naturalHeight
      );
    },
    [applyCanvasViewportScale, computeFitScale]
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
      analysis: RegionAnalysis,
      sessionCheck?: number
    ) => {
      const canvas = fabricRef.current;
      if (!canvas) return;

      const patchImg = await FabricImage.fromURL(featheredUrl, {
        crossOrigin: "anonymous",
      });
      if (sessionCheck !== undefined && docSessionRef.current !== sessionCheck) {
        return;
      }

      const existing = patchMapRef.current.get(regionId);
      if (existing) {
        canvas.remove(existing);
        patchMapRef.current.delete(regionId);
      }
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
      actOpts?: { overrideText?: string; silentFocus?: boolean }
    ) => {
      const current = regionsRef.current.find((r) => r.region.id === regionId);
      const meta = imageMetaRef.current;
      const canvas = fabricRef.current;
      if (!current || !meta || !canvas || current.analyzing) {
        return;
      }
      const sessionAtStart = docSessionRef.current;

      if (current.activated) {
        if (
          actOpts?.overrideText !== undefined &&
          actOpts.overrideText !== current.text
        ) {
          const tb = textboxMapRef.current.get(regionId);
          if (tb) {
            tb.set("text", actOpts.overrideText);
            applySymmetricTextboxWidth(
              tb,
              current.baseLeft,
              current.baseWidth,
              meta.naturalWidth
            );
            tb.setCoords();
            if (!actOpts.silentFocus) {
              canvas.setActiveObject(tb);
            }
            canvas.requestRenderAll();
          }
          syncRegions((prev) =>
            prev.map((item) =>
              item.region.id === regionId
                ? { ...item, text: actOpts.overrideText! }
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
          signal: loadAbortRef.current?.signal,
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
        if (docSessionRef.current !== sessionAtStart) return;

        if (!resp.ok) {
          const detail = await resp.text();
          throw new Error(detail || `Analysis failed (${resp.status})`);
        }

        const analysis: RegionAnalysis = await resp.json();
        if (docSessionRef.current !== sessionAtStart) return;
        const featheredCandidates = await featherAllCandidates(
          analysis.candidates,
          analysis.patchRect
        );
        if (docSessionRef.current !== sessionAtStart) return;
        const chosenMode = analysis.recommendedMode;
        const primaryFg = analysis.fgColors[0]?.hex ?? "#111827";

        await placePatchOnCanvas(
          regionId,
          featheredCandidates[chosenMode],
          analysis,
          sessionAtStart
        );
        if (docSessionRef.current !== sessionAtStart) return;

        await ensureRobotoLoaded();
        if (docSessionRef.current !== sessionAtStart) return;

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
          if (
            actOpts?.overrideText !== undefined &&
            actOpts.overrideText !== current.region.text
          ) {
            tb.set("text", actOpts.overrideText);
          }
          applySymmetricTextboxWidth(
            tb,
            appliedBaseLeft,
            appliedBaseWidth,
            meta.naturalWidth
          );
          tb.setCoords();
          restackCanvasLayers(canvas);
          if (!actOpts?.silentFocus) {
            canvas.setActiveObject(tb);
          }
          canvas.requestRenderAll();
        }

        const resolvedText = actOpts?.overrideText ?? current.text;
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
        if (
          docSessionRef.current !== sessionAtStart ||
          (err instanceof Error && err.name === "AbortError")
        ) {
          return;
        }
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

  const loadDocument = useCallback(
    async (
      loadOpts: LoadDocumentOptions
    ): Promise<RegionEditorState[] | null> => {
      const canvas = fabricRef.current;
      if (!canvas) {
        pendingLoadRef.current = loadOpts;
        return null;
      }
      pendingLoadRef.current = null;

      const mySession = ++docSessionRef.current;
      loadAbortRef.current?.abort();
      const controller = new AbortController();
      loadAbortRef.current = controller;
      setOcrLoading(true);
      setErrorMsg(null);
      setSelectedId(null);
      documentFontRef.current = null;
      hoveredIdRef.current = null;

      try {
        let resolvedUrl = loadOpts.dataUrl ?? "";
        if (loadOpts.isSample) {
          resolvedUrl = `${API_BASE}/api/sample?ts=${Date.now()}`;
        } else if (loadOpts.file) {
          resolvedUrl = await fileToDataUrl(loadOpts.file);
          if (docSessionRef.current !== mySession) return null;
        }

        const htmlImg = await loadHtmlImage(resolvedUrl);
        if (docSessionRef.current !== mySession) return null;
        const natW = htmlImg.naturalWidth;
        const natH = htmlImg.naturalHeight;

        const baseImg = await FabricImage.fromURL(resolvedUrl, {
          crossOrigin: "anonymous",
        });
        if (docSessionRef.current !== mySession) return null;

        canvas.clear();
        textboxMapRef.current.clear();
        patchMapRef.current.clear();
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
          isSample: loadOpts.isSample,
          fileName: loadOpts.fileName,
          dataUrl: resolvedUrl,
          naturalWidth: natW,
          naturalHeight: natH,
        };
        imageMetaRef.current = immediateMeta;
        setImageMeta(immediateMeta);
        const computedFit = computeFitScale(natW, natH);
        setFitScale(computedFit);
        applyCanvasViewportScale(computedFit, natW, natH);

        const activeProvider = ocrProviderRef.current;
        const activeKey = byoApiKeyRef.current.trim();
        const form = new FormData();
        form.append("provider", activeProvider);
        if (loadOpts.isSample) {
          form.append("use_sample", "true");
        } else if (loadOpts.file) {
          form.append("file", loadOpts.file);
        } else {
          const blob = await (
            await fetch(resolvedUrl, { signal: controller.signal })
          ).blob();
          if (docSessionRef.current !== mySession) return null;
          form.append("file", blob, loadOpts.fileName);
        }

        const headers: Record<string, string> = {};
        if (activeProvider === "openai" && activeKey) {
          headers["X-Api-Key"] = activeKey;
        }

        const ocrResp = await fetch(`${API_BASE}/api/ocr`, {
          method: "POST",
          headers,
          body: form,
          signal: controller.signal,
        });
        if (docSessionRef.current !== mySession) return null;

        if (!ocrResp.ok) {
          const detail = await ocrResp.text();
          throw new Error(detail || `OCR request failed (${ocrResp.status})`);
        }

        const ocrJson: { width: number; height: number; regions: OcrRegion[] } =
          await ocrResp.json();
        if (docSessionRef.current !== mySession) return null;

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

        const smartPlan = buildSmartFieldPlan(
          nextStates,
          loadOpts.now ?? new Date(),
          Math.random,
          loadOpts.overrideCreditedCents ?? null
        );
        const targetUpdates = new Map<string, string>(smartPlan.regionTextUpdates);
        if (loadOpts.presetOverrides) {
          for (const [rid, txt] of Object.entries(loadOpts.presetOverrides)) {
            targetUpdates.set(rid, txt);
          }
        }
        if (targetUpdates.size > 0) {
          for (const [rid, nextText] of targetUpdates.entries()) {
            if (docSessionRef.current !== mySession) return null;
            await activateRegion(rid, {
              overrideText: nextText,
              silentFocus: true,
            });
          }
          if (docSessionRef.current !== mySession) return null;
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
        return regionsRef.current;
      } catch (err) {
        if (
          docSessionRef.current !== mySession ||
          (err instanceof Error && err.name === "AbortError")
        ) {
          return null;
        }
        const msg =
          err instanceof Error
            ? err.message
            : "Could not reach local Python OCR backend on port 8000";
        setErrorMsg(msg);
        return null;
      } finally {
        if (docSessionRef.current === mySession) {
          setOcrLoading(false);
        }
      }
    },
    [
      activateRegion,
      applyCanvasViewportScale,
      byoApiKeyRef,
      computeFitScale,
      createTextboxForRegion,
      ocrProviderRef,
      restackCanvasLayers,
      syncRegions,
    ]
  );

  // Initialize Fabric Canvas on mount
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
      onFocusSlotRef.current?.(slotId);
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
      const updated = syncRegions((prev) =>
        prev.map((item) =>
          item.region.id === rid ? { ...item, text: nextText } : item
        )
      );
      onTextEditedRef.current?.(rid, nextText, updated);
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
      onFocusSlotRef.current?.(slotId);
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
      onToolModeResetRef.current?.();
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

    const pendingOpts = pendingLoadRef.current;
    if (pendingOpts) {
      pendingLoadRef.current = null;
      void loadDocument(pendingOpts);
    } else if (autoLoadSample) {
      void loadDocument({
        isSample: true,
        fileName: "sample-plate.png",
      });
    }

    return () => {
      loadAbortRef.current?.abort();
      try {
        void canvas.dispose();
      } catch {
        // Ignore teardown if Fabric already moved or detached canvas wrapper.
      }
      fabricRef.current = null;
    };
  }, [
    activateRegion,
    autoLoadSample,
    createTextboxForRegion,
    loadDocument,
    showGuidesRef,
    slotId,
    syncRegions,
    toolModeRef,
  ]);

  const clearSelection = useCallback(() => {
    fabricRef.current?.discardActiveObject();
    fabricRef.current?.requestRenderAll();
    setSelectedId(null);
  }, []);

  const syncHoldOriginal = useCallback((comparingOriginal: boolean) => {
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
  }, []);

  const syncToolMode = useCallback((mode: "select" | "draw") => {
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
  }, []);

  const focusRegion = useCallback(
    (regionId: string) => {
      onFocusSlotRef.current?.(slotId);
      setSelectedId(regionId);
      const canvas = fabricRef.current;
      const tb = textboxMapRef.current.get(regionId);
      if (canvas && tb) {
        canvas.setActiveObject(tb);
        canvas.requestRenderAll();
      }
      void activateRegion(regionId);
    },
    [activateRegion, slotId]
  );

  const selectCleanupMode = useCallback(
    async (regionId: string, mode: CleanupMode) => {
      const target = regionsRef.current.find((r) => r.region.id === regionId);
      if (!target?.analysis || !target.featheredCandidates) return;
      const sessionAtStart = docSessionRef.current;
      const url = target.featheredCandidates[mode];
      await placePatchOnCanvas(regionId, url, target.analysis, sessionAtStart);
      if (docSessionRef.current !== sessionAtStart) return;
      syncRegions((prev) =>
        prev.map((item) =>
          item.region.id === regionId ? { ...item, selectedMode: mode } : item
        )
      );
    },
    [placePatchOnCanvas, syncRegions]
  );

  const applyRegionTextOverrides = useCallback(
    async (overrides: Map<string, string>) => {
      const canvas = fabricRef.current;
      const meta = imageMetaRef.current;
      if (!canvas || !meta) return;
      const sessionAtStart = docSessionRef.current;

      const unactivated: Array<[string, string]> = [];
      for (const [rid, nextText] of overrides.entries()) {
        const curState = regionsRef.current.find((r) => r.region.id === rid);
        if (!curState || curState.text === nextText) continue;
        const tb = textboxMapRef.current.get(rid);
        if (curState.activated && tb) {
          tb.set("text", nextText);
          applySymmetricTextboxWidth(
            tb,
            curState.baseLeft,
            curState.baseWidth,
            meta.naturalWidth
          );
          tb.setCoords();
        } else {
          unactivated.push([rid, nextText]);
        }
      }
      canvas.requestRenderAll();
      syncRegions((prev) =>
        prev.map((item) => {
          const upd = overrides.get(item.region.id);
          return upd !== undefined ? { ...item, text: upd } : item;
        })
      );
      for (const [rid, nextText] of unactivated) {
        if (docSessionRef.current !== sessionAtStart) return;
        await activateRegion(rid, { overrideText: nextText, silentFocus: true });
      }
    },
    [activateRegion, syncRegions]
  );

  const updateActiveTextboxProp = useCallback(
    (
      regionId: string,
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
    ): RegionEditorState[] => {
      const targetState = regionsRef.current.find(
        (r) => r.region.id === regionId
      );
      const tb = textboxMapRef.current.get(regionId);
      const canvas = fabricRef.current;
      const natW = imageMetaRef.current?.naturalWidth ?? 2000;

      if (tb && targetState) {
        if (patch.text !== undefined) {
          tb.set("text", patch.text);
          applySymmetricTextboxWidth(
            tb,
            targetState.baseLeft,
            targetState.baseWidth,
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

      return syncRegions((prev) =>
        prev.map((item) =>
          item.region.id === regionId ? { ...item, ...patch } : item
        )
      );
    },
    [syncRegions]
  );

  const resetRegion = useCallback(
    (regionId: string) => {
      const target = regionsRef.current.find((r) => r.region.id === regionId);
      const canvas = fabricRef.current;
      if (!target || !canvas) return;

      const patch = patchMapRef.current.get(regionId);
      if (patch) {
        canvas.remove(patch);
        patchMapRef.current.delete(regionId);
      }

      const tb = textboxMapRef.current.get(regionId);
      if (tb) {
        if (target.region.isManual) {
          canvas.remove(tb);
          textboxMapRef.current.delete(regionId);
          syncRegions((prev) => prev.filter((item) => item.region.id !== regionId));
          setSelectedId(null);
          canvas.requestRenderAll();
          return;
        }
        const orig = target.region;
        tb.set({
          text: orig.text,
          left: orig.x,
          top: orig.y,
          width: Math.max(32, orig.width + 10),
          fontSize: estimateTextboxFontSize(orig),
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
          item.region.id === regionId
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
    },
    [syncRegions]
  );

  const captureCleanDataUrl = useCallback(
    (format: "png" | "jpeg"): { dataUrl: string; meta: ImageSourceMeta } | null => {
      const canvas = fabricRef.current;
      const meta = imageMetaRef.current;
      if (!canvas || !meta) return null;

      for (const patch of patchMapRef.current.values()) {
        patch.visible = true;
      }
      for (const item of regionsRef.current) {
        if (item.activated) {
          const tb = textboxMapRef.current.get(item.region.id);
          if (tb) tb.opacity = 1;
        }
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
        format,
        quality: format === "jpeg" ? 0.94 : 1,
        multiplier: 1,
      });

      showGuidesRef.current = prevGuides;
      canvas.setZoom(prevZoom);
      canvas.setDimensions({ width: prevW, height: prevH });
      if (prevSelected) {
        canvas.setActiveObject(prevSelected);
      }
      canvas.renderAll();

      return { dataUrl, meta };
    },
    [showGuidesRef]
  );

  return {
    slotId,
    canvasElRef,
    fabricRef,
    regions,
    regionsRef,
    selectedId,
    setSelectedId,
    imageMeta,
    imageMetaRef,
    fitScale,
    ocrLoading,
    errorMsg,
    setErrorMsg,
    loadDocument,
    activateRegion,
    applyRegionTextOverrides,
    updateActiveTextboxProp,
    resetRegion,
    selectCleanupMode,
    focusRegion,
    clearSelection,
    syncHoldOriginal,
    syncToolMode,
    recomputeScale,
    captureCleanDataUrl,
    requestRenderAll: () => fabricRef.current?.requestRenderAll(),
  };
}
