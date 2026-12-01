"use client";

import { useRouter } from "next/navigation";
import {
  useEffect,
  useMemo,
  useState,
  useTransition,
  type KeyboardEvent,
  type MouseEvent,
  type PointerEvent as ReactPointerEvent,
} from "react";

import {
  createAndAssignRoiSetAction,
  getScreenshotCaptureSessionAction,
  sendScreenshotCaptureInputAction,
  startRoiPreviewAction,
  stopScreenshotCaptureAction,
  updateRoiSetAction,
} from "@/lib/actions";
import type {
  CaptureConfig,
  RoiInput,
  RoiName,
  RoiSet,
  ScreenshotCaptureInput,
  ScreenshotCaptureSession,
} from "@/lib/api";
import { formatRoiName } from "@/lib/format";

export interface RoiEditorGame {
  id: number;
  name: string;
  game_provider_id: number;
  roi_set_id: number | null;
}

export interface RoiEditorProps {
  game: RoiEditorGame;
  roiSets: RoiSet[];
  config: CaptureConfig;
}

interface Rect {
  x: number;
  y: number;
  width: number;
  height: number;
}

type RectMap = Partial<Record<RoiName, Rect>>;

interface RegionDefinition {
  name: RoiName;
  label: string;
}

interface DragState {
  startX: number;
  startY: number;
  x: number;
  y: number;
}

const REGIONS: readonly RegionDefinition[] = [
  { name: "canvas", label: "Canvas" },
  { name: "spin_button", label: "Spin button" },
  { name: "balance", label: "Balance" },
  { name: "bet", label: "Bet" },
  { name: "win", label: "Win" },
];

const MIN_REGION_PX = 4;
const CREATE_NEW_SET = "__create_new__";
const STATUS_POLL_MS = 1500;
const PREVIEW_POLL_MS = 500;
const ACTIVE_STATUSES = new Set(["starting", "running"]);

/** Narrow a provider ROI name to one the editor knows how to draw. */
function isRoiName(value: string): value is RoiName {
  return REGIONS.some((region) => region.name === value);
}

/** Convert one ROI set into the editor's rectangle map. */
function rectsFromSet(roiSet: RoiSet | undefined): RectMap {
  const rects: RectMap = {};
  for (const roi of roiSet?.rois ?? []) {
    if (!isRoiName(roi.name)) {
      continue;
    }
    rects[roi.name] = {
      x: roi.x,
      y: roi.y,
      width: roi.width,
      height: roi.height,
    };
  }
  return rects;
}

/** Return the ROI set the editor should start on. */
function resolveInitialSet(
  roiSets: RoiSet[],
  preferredId: number | null,
): RoiSet | undefined {
  if (preferredId !== null) {
    const preferred = roiSets.find((roiSet) => roiSet.id === preferredId);
    if (preferred) {
      return preferred;
    }
  }
  return roiSets[0];
}

/** Explain what the server browser is doing in the preview area. */
function previewStatus(session: ScreenshotCaptureSession | null): string {
  if (!session) {
    return "Starting the server browser and loading the game…";
  }
  switch (session.status) {
    case "starting":
      return "Starting the server browser and loading the game…";
    case "running":
      return session.preview_available
        ? ""
        : "Waiting for the game to render…";
    case "completed":
      return "Preview finished.";
    case "cancelled":
      return "Preview stopped.";
    case "failed":
      return session.error ?? "The live preview could not be started.";
  }
}

/**
 * Draws ROI regions over a live preview rendered by the server browser.
 *
 * The provider page is opened by Playwright as a top-level page instead of
 * inside an iframe. Many casino providers reject cross-origin iframe ancestors,
 * which left the old embedded preview blank even though the same URL worked in
 * a normal Chrome tab. The preview is streamed as JPEG frames at the same
 * viewport used for screenshot capture, so drawn pixel offsets match captured
 * frames exactly.
 */
export function RoiEditor({ game, roiSets, config }: RoiEditorProps) {
  const router = useRouter();

  const initialSet = resolveInitialSet(roiSets, game.roi_set_id);
  const [availableSets, setAvailableSets] = useState(roiSets);
  const [selectedSetId, setSelectedSetId] = useState(() =>
    initialSet ? String(initialSet.id) : CREATE_NEW_SET,
  );
  const [newSetName, setNewSetName] = useState("");
  const [rects, setRects] = useState<RectMap>(() => rectsFromSet(initialSet));
  const [activeType, setActiveType] = useState<RoiName>("canvas");
  const [mode, setMode] = useState<"play" | "draw">("play");
  const [drag, setDrag] = useState<DragState | null>(null);
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [isPending, startTransition] = useTransition();

  const [session, setSession] = useState<ScreenshotCaptureSession | null>(null);
  const [previewFrame, setPreviewFrame] = useState(0);
  const [previewRun, setPreviewRun] = useState(0);

  const selectedSet = useMemo(
    () =>
      availableSets.find((roiSet) => String(roiSet.id) === selectedSetId),
    [availableSets, selectedSetId],
  );

  const activeSessionId = session?.id ?? null;
  const isActive = session ? ACTIVE_STATUSES.has(session.status) : false;

  useEffect(() => {
    let cancelled = false;
    let startedSessionId: string | null = null;

    const start = async () => {
      const result = await startRoiPreviewAction(game.id);
      if (cancelled) {
        if (result.ok) {
          void stopScreenshotCaptureAction(result.session.id);
        }
        return;
      }
      if (!result.ok) {
        setError(result.error);
        return;
      }
      startedSessionId = result.session.id;
      setSession(result.session);
    };

    void start();

    return () => {
      cancelled = true;
      if (startedSessionId) {
        void stopScreenshotCaptureAction(startedSessionId);
      }
    };
  }, [game.id, previewRun]);

  useEffect(() => {
    if (!activeSessionId || !isActive) {
      return;
    }
    const interval = window.setInterval(async () => {
      const result = await getScreenshotCaptureSessionAction(activeSessionId);
      if (!result.ok) {
        setError(result.error);
        return;
      }
      setSession(result.session);
      if (result.session.status === "failed") {
        setError(result.session.error ?? "The live preview failed.");
      }
    }, STATUS_POLL_MS);
    return () => window.clearInterval(interval);
  }, [activeSessionId, isActive]);

  useEffect(() => {
    if (!isActive) {
      return;
    }
    const interval = window.setInterval(() => {
      setPreviewFrame((frame) => frame + 1);
    }, PREVIEW_POLL_MS);
    return () => window.clearInterval(interval);
  }, [isActive]);

  const selectSet = (roiSetId: string) => {
    setSelectedSetId(roiSetId);
    if (roiSetId !== CREATE_NEW_SET) {
      const next = availableSets.find(
        (roiSet) => String(roiSet.id) === roiSetId,
      );
      setRects(rectsFromSet(next));
    }
    setStatus(null);
    setError(null);
  };

  const clearRegion = (name: RoiName) => {
    setRects((current) => {
      const next = { ...current };
      delete next[name];
      return next;
    });
  };

  const retryPreview = () => {
    setError(null);
    setSession(null);
    setPreviewFrame(0);
    setPreviewRun((run) => run + 1);
  };

  /** Convert a pointer position into capture-viewport pixels. */
  const toViewportPoint = (event: ReactPointerEvent<SVGSVGElement>) => {
    const bounds = event.currentTarget.getBoundingClientRect();
    const scaleX = bounds.width > 0 ? bounds.width / config.width : 1;
    const scaleY = bounds.height > 0 ? bounds.height / config.height : 1;
    const x = Math.max(
      0,
      Math.min(config.width, (event.clientX - bounds.left) / scaleX),
    );
    const y = Math.max(
      0,
      Math.min(config.height, (event.clientY - bounds.top) / scaleY),
    );
    return { x, y };
  };

  const onPointerDown = (event: ReactPointerEvent<SVGSVGElement>) => {
    if (mode !== "draw" || event.button !== 0) {
      return;
    }
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    const point = toViewportPoint(event);
    setDrag({
      startX: point.x,
      startY: point.y,
      x: point.x,
      y: point.y,
    });
  };

  const onPointerMove = (event: ReactPointerEvent<SVGSVGElement>) => {
    if (!drag) {
      return;
    }
    const point = toViewportPoint(event);
    setDrag((current) =>
      current ? { ...current, x: point.x, y: point.y } : current,
    );
  };

  const onPointerUp = (event: ReactPointerEvent<SVGSVGElement>) => {
    if (!drag) {
      return;
    }
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }

    const point = toViewportPoint(event);
    const left = Math.min(drag.startX, point.x);
    const top = Math.min(drag.startY, point.y);
    const width = Math.abs(point.x - drag.startX);
    const height = Math.abs(point.y - drag.startY);
    setDrag(null);

    if (width < MIN_REGION_PX || height < MIN_REGION_PX) {
      setStatus("Drag a larger area to record a region.");
      return;
    }

    setRects((current) => ({
      ...current,
      [activeType]: {
        x: Math.round(left),
        y: Math.round(top),
        width: Math.round(width),
        height: Math.round(height),
      },
    }));
    setStatus(null);
  };

  const cancelDrag = () => {
    setDrag(null);
  };

  const sendInput = async (input: ScreenshotCaptureInput) => {
    if (!activeSessionId) {
      return;
    }
    const result = await sendScreenshotCaptureInputAction(
      activeSessionId,
      input,
    );
    if (!result.ok) {
      setError(result.error);
    }
  };

  const forwardClick = (event: MouseEvent<HTMLDivElement>) => {
    if (!isActive || mode !== "play" || !activeSessionId) {
      return;
    }
    const bounds = event.currentTarget.getBoundingClientRect();
    if (!bounds.width || !bounds.height) {
      return;
    }
    const x = (event.clientX - bounds.left) / bounds.width;
    const y = (event.clientY - bounds.top) / bounds.height;
    if (x >= 0 && x <= 1 && y >= 0 && y <= 1) {
      void sendInput({ action: "click", x, y });
    }
  };

  const forwardKey = (event: KeyboardEvent<HTMLDivElement>) => {
    if (
      !isActive ||
      mode !== "play" ||
      !activeSessionId ||
      event.repeat ||
      event.ctrlKey ||
      event.altKey ||
      event.metaKey
    ) {
      return;
    }
    if (event.key === " ") {
      event.preventDefault();
      void sendInput({ action: "press", key: "Space" });
      return;
    }
    if (event.key.length === 1) {
      event.preventDefault();
      void sendInput({ action: "type", text: event.key });
      return;
    }
    const supportedKeys = new Set([
      "ArrowDown",
      "ArrowLeft",
      "ArrowRight",
      "ArrowUp",
      "Backspace",
      "Delete",
      "End",
      "Enter",
      "Escape",
      "Home",
      "PageDown",
      "PageUp",
      "Tab",
    ]);
    if (supportedKeys.has(event.key)) {
      event.preventDefault();
      void sendInput({ action: "press", key: event.key });
    }
  };

  const save = () => {
    if (isPending) {
      return;
    }

    const rois: RoiInput[] = REGIONS.flatMap((region) => {
      const rect = rects[region.name];
      if (!rect) {
        return [];
      }
      return [{ name: region.name, ...rect }];
    });

    if (rois.length === 0) {
      setError("Draw at least one region before saving.");
      return;
    }

    setError(null);
    setStatus("Saving…");

    startTransition(async () => {
      if (selectedSetId === CREATE_NEW_SET) {
        const result = await createAndAssignRoiSetAction(game.id, {
          name: newSetName.trim() || undefined,
          rois,
        });
        if (!result.ok) {
          setStatus(null);
          setError(result.error);
          return;
        }
        setAvailableSets((current) => [...current, result.roiSet]);
        setSelectedSetId(String(result.roiSet.id));
        setNewSetName("");
        setStatus(`Saved ${rois.length} region(s) to ${result.roiSet.name}.`);
        router.refresh();
        return;
      }

      if (!selectedSet) {
        setStatus(null);
        setError("Select an ROI set to save into.");
        return;
      }

      const result = await updateRoiSetAction(selectedSet.id, {
        name: selectedSet.name,
        rois,
      });
      if (!result.ok) {
        setStatus(null);
        setError(result.error);
        return;
      }
      setStatus(`Saved ${rois.length} region(s) to ${selectedSet.name}.`);
      router.refresh();
    });
  };

  const dragRect: Rect | null = drag
    ? {
        x: Math.min(drag.startX, drag.x),
        y: Math.min(drag.startY, drag.y),
        width: Math.abs(drag.x - drag.startX),
        height: Math.abs(drag.y - drag.startY),
      }
    : null;

  const previewUrl =
    session?.preview_available
      ? `/capture-preview/${encodeURIComponent(session.id)}/preview?frame=${previewFrame}`
      : null;
  const previewMessage =
    !session && error ? error : previewStatus(session);
  const showRetry =
    !session
      ? error !== null
      : session.status === "failed" || session.status === "cancelled";

  return (
    <div className="roi-editor">
      <aside className="roi-editor-panel">
        <section className="roi-editor-section">
          <p className="roi-editor-label">Mode</p>
          <div className="roi-editor-modes" role="group" aria-label="Editor mode">
            <button
              aria-pressed={mode === "draw"}
              className="button button-sm"
              onClick={() => setMode("draw")}
              type="button"
            >
              Draw ROI
            </button>
            <button
              aria-pressed={mode === "play"}
              className="button button-sm"
              onClick={() => setMode("play")}
              type="button"
            >
              Play spins
            </button>
          </div>
          <p className="roi-editor-hint">
            {mode === "draw"
              ? "Drag over the live preview to mark the selected region."
              : "Click the live preview to start the game or play spins. Switch to Draw ROI when ready."}
          </p>
        </section>

        <section className="roi-editor-section">
          <label className="roi-editor-label" htmlFor="roi-region-type">
            Region
          </label>
          <select
            className="input"
            id="roi-region-type"
            onChange={(event) => setActiveType(event.target.value as RoiName)}
            value={activeType}
          >
            {REGIONS.map((region) => (
              <option key={region.name} value={region.name}>
                {region.label}
              </option>
            ))}
          </select>
        </section>

        <section className="roi-editor-section">
          <p className="roi-editor-label">Regions</p>
          <div className="roi-editor-list">
            {REGIONS.map((region) => {
              const rect = rects[region.name];
              return (
                <div className="roi-editor-row" key={region.name}>
                  <span className="roi-region-name" data-roi={region.name}>
                    {region.label}
                  </span>
                  <span className="roi-editor-coords">
                    {rect
                      ? `${rect.x},${rect.y} · ${rect.width}×${rect.height}`
                      : "not set"}
                  </span>
                  <button
                    aria-label={`Clear ${region.label}`}
                    className="roi-editor-clear"
                    disabled={!rect}
                    onClick={() => clearRegion(region.name)}
                    type="button"
                  >
                    ×
                  </button>
                </div>
              );
            })}
          </div>
        </section>

        <section className="roi-editor-section">
          <label className="roi-editor-label" htmlFor="roi-set-select">
            Save into ROI set
          </label>
          <select
            className="input"
            id="roi-set-select"
            onChange={(event) => selectSet(event.target.value)}
            value={selectedSetId}
          >
            {availableSets.map((roiSet) => (
              <option key={roiSet.id} value={String(roiSet.id)}>
                Update {roiSet.name}
              </option>
            ))}
            <option value={CREATE_NEW_SET}>Create a new ROI set…</option>
          </select>
          {selectedSetId === CREATE_NEW_SET ? (
            <input
              aria-label="New ROI set name"
              className="input"
              maxLength={255}
              onChange={(event) => setNewSetName(event.target.value)}
              placeholder="Set name (optional; defaults to Option N)"
              value={newSetName}
            />
          ) : null}
          {selectedSetId === CREATE_NEW_SET ? (
            <p className="roi-editor-empty">
              Creating a new set will assign it to {game.name}; existing sets
              remain unchanged.
            </p>
          ) : null}
        </section>

        <div className="roi-editor-actions">
          <button
            className="button button-primary"
            disabled={isPending || (!selectedSet && selectedSetId !== CREATE_NEW_SET)}
            onClick={save}
            type="button"
          >
            {isPending ? "Saving…" : "Save ROIs"}
          </button>
          {showRetry ? (
            <button
              className="button button-ghost"
              onClick={retryPreview}
              type="button"
            >
              Retry live preview
            </button>
          ) : null}
        </div>

        {error ? (
          <p className="form-error" role="alert">
            {error}
          </p>
        ) : null}
        {status ? (
          <p className="roi-editor-status" aria-live="polite">
            {status}
          </p>
        ) : null}
      </aside>

      <div className="roi-editor-stage-wrap">
        <div
          className="roi-editor-stage"
          style={{ aspectRatio: `${config.width} / ${config.height}` }}
        >
          {previewUrl ? (
            <div
              aria-label={`Live server preview of ${game.name}. ${
                mode === "draw"
                  ? "Drag to draw the selected ROI."
                  : "Click the game to interact, then type to enter text."
              }`}
              className="roi-live-preview"
              data-mode={mode}
              onClick={forwardClick}
              onKeyDown={forwardKey}
              role="application"
              tabIndex={0}
            >
              {/* The preview is a server-rendered frame, not a static asset. */}
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img alt={`Live preview of ${game.name}`} src={previewUrl} />
              <svg
                aria-hidden="true"
                className="roi-preview-overlay"
                onPointerCancel={cancelDrag}
                onPointerDown={onPointerDown}
                onPointerMove={onPointerMove}
                onPointerUp={onPointerUp}
                preserveAspectRatio="none"
                viewBox={`0 0 ${config.width} ${config.height}`}
              >
                {REGIONS.map((region) => {
                  const rect = rects[region.name];
                  if (!rect) {
                    return null;
                  }
                  return (
                    <g data-roi={region.name} key={region.name}>
                      <rect
                        className="capture-roi-rect"
                        height={rect.height}
                        width={rect.width}
                        x={rect.x}
                        y={rect.y}
                      />
                      <text
                        className="capture-roi-label"
                        x={rect.x + 3}
                        y={Math.max(14, rect.y + 14)}
                      >
                        {formatRoiName(region.name)}
                      </text>
                    </g>
                  );
                })}
                {dragRect ? (
                  <rect
                    className="capture-roi-rect capture-roi-rect-draft"
                    height={dragRect.height}
                    width={dragRect.width}
                    x={dragRect.x}
                    y={dragRect.y}
                  />
                ) : null}
              </svg>
            </div>
          ) : (
            <div
              aria-live="polite"
              className="roi-editor-preview-placeholder"
            >
              <p>{previewMessage || "Waiting for the game to render…"}</p>
              {showRetry ? (
                <button
                  className="button button-sm"
                  onClick={retryPreview}
                  type="button"
                >
                  Retry
                </button>
              ) : null}
            </div>
          )}
        </div>
        <p className="roi-editor-caption">
          Live server preview at {config.width}×{config.height}. Clicks are sent
          to the server browser; switch to Draw ROI before dragging.
        </p>
      </div>
    </div>
  );
}
