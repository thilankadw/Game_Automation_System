"use client";

/* eslint-disable @next/next/no-img-element */

import Link from "next/link";
import { useRouter } from "next/navigation";

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type MouseEvent,
  type PointerEvent as ReactPointerEvent,
} from "react";

import {
  getScreenshotCaptureSessionAction,
  refreshScreenshotCaptureRoisAction,
  sendScreenshotCaptureInputAction,
  stopScreenshotCaptureAction,
  updateRoiSetAction,
} from "@/lib/actions";
import type {
  CaptureConfig,
  RoiInput,
  RoiName,
  RoiSet,
  ScreenshotCaptureSession,
} from "@/lib/api";
import { formatRoiName } from "@/lib/format";

interface ScreenshotCaptureScreenProps {
  gameId: number;
  gameName: string;
  captureConfig: CaptureConfig;
  roiSet: RoiSet | null;
  sessionId: string;
}

interface RoiRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

type RoiRectMap = Partial<Record<RoiName, RoiRect>>;

interface RoiDrag {
  startX: number;
  startY: number;
  x: number;
  y: number;
}

const ROI_NAMES: readonly RoiName[] = [
  "canvas",
  "spin_button",
  "balance",
  "bet",
  "win",
];
const ACTIVE_STATUSES = new Set(["starting", "running"]);
const STATUS_POLL_MS = 1500;
const PREVIEW_POLL_MS = 500;

function statusCopy(session: ScreenshotCaptureSession): string {
  switch (session.status) {
    case "starting":
      return "Starting browser and loading the game…";
    case "running":
      return `Capturing spin ${Math.min(session.completed_spins + 1, session.total_spins)} of ${session.total_spins}…`;
    case "completed":
      return `Finished ${session.completed_spins} of ${session.total_spins} spins.`;
    case "cancelled":
      return `Stopped after ${session.completed_spins} of ${session.total_spins} spins.`;
    case "failed":
      return "Capture failed.";
  }
}

/**
 * Displays the server browser preview and forwards user input during capture.
 */
export function ScreenshotCaptureScreen({
  gameId,
  gameName,
  captureConfig,
  roiSet,
  sessionId,
}: ScreenshotCaptureScreenProps) {
  const router = useRouter();
  const browserRef = useRef<HTMLDivElement>(null);
  const imageRef = useRef<HTMLImageElement>(null);
  const [session, setSession] = useState<ScreenshotCaptureSession | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [previewFrame, setPreviewFrame] = useState(0);
  const [isStopping, setIsStopping] = useState(false);
  const [isSavingRois, setIsSavingRois] = useState(false);
  const [roiMode, setRoiMode] = useState<"interact" | "draw">("interact");
  const [activeRoiName, setActiveRoiName] =
    useState<RoiName>("spin_button");
  const [roiRects, setRoiRects] = useState<RoiRectMap>(() =>
    Object.fromEntries(
      (roiSet?.rois ?? []).map((roi) => [
        roi.name,
        {
          x: roi.x,
          y: roi.y,
          width: roi.width,
          height: roi.height,
        },
      ]),
    ) as RoiRectMap,
  );
  const [roiDrag, setRoiDrag] = useState<RoiDrag | null>(null);
  const [roiStatus, setRoiStatus] = useState<string | null>(null);

  const isActive = session ? ACTIVE_STATUSES.has(session.status) : false;

  const refreshSession = useCallback(async () => {
    const result = await getScreenshotCaptureSessionAction(sessionId);
    if (!result.ok) {
      setError(result.error);
      return;
    }
    setError(null);
    setSession(result.session);
  }, [sessionId]);

  useEffect(() => {
    void refreshSession();
  }, [refreshSession]);

  useEffect(() => {
    if (!isActive) {
      return;
    }
    const interval = window.setInterval(() => {
      void refreshSession();
    }, STATUS_POLL_MS);
    return () => window.clearInterval(interval);
  }, [isActive, refreshSession]);

  useEffect(() => {
    if (!isActive) {
      return;
    }
    const interval = window.setInterval(() => {
      setPreviewFrame((frame) => frame + 1);
    }, PREVIEW_POLL_MS);
    return () => window.clearInterval(interval);
  }, [isActive]);

  useEffect(() => {
    if (
      session?.status === "completed" ||
      session?.status === "failed" ||
      session?.status === "cancelled"
    ) {
      router.refresh();
    }
  }, [router, session?.status]);

  const sendInput = async (
    input:
      | { action: "click"; x: number; y: number }
      | { action: "press"; key: string }
      | { action: "type"; text: string },
  ) => {
    const result = await sendScreenshotCaptureInputAction(sessionId, input);
    if (!result.ok) {
      setError(result.error);
    }
  };

  const clickBrowser = (event: MouseEvent<HTMLDivElement>) => {
    const image = imageRef.current;
    if (!isActive || roiMode !== "interact" || !image) {
      return;
    }

    const bounds = image.getBoundingClientRect();
    if (!bounds.width || !bounds.height) {
      return;
    }
    const x = (event.clientX - bounds.left) / bounds.width;
    const y = (event.clientY - bounds.top) / bounds.height;
    if (x >= 0 && x <= 1 && y >= 0 && y <= 1) {
      void sendInput({ action: "click", x, y });
    }
    browserRef.current?.focus();
  };

  const forwardKey = (event: KeyboardEvent<HTMLDivElement>) => {
    if (
      !isActive ||
      roiMode !== "interact" ||
      event.repeat ||
      event.ctrlKey ||
      event.altKey ||
      event.metaKey
    ) {
      return;
    }
    if (event.key.length === 1) {
      event.preventDefault();
      void sendInput({ action: "type", text: event.key });
      return;
    }
    if (event.key === " ") {
      event.preventDefault();
      void sendInput({ action: "press", key: "Space" });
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

  const getRoiPoint = (event: ReactPointerEvent<SVGSVGElement>) => {
    const bounds = event.currentTarget.getBoundingClientRect();
    return {
      x: Math.max(
        0,
        Math.min(
          captureConfig.width,
          ((event.clientX - bounds.left) / bounds.width) * captureConfig.width,
        ),
      ),
      y: Math.max(
        0,
        Math.min(
          captureConfig.height,
          ((event.clientY - bounds.top) / bounds.height) *
            captureConfig.height,
        ),
      ),
    };
  };

  const startRoiDrag = (event: ReactPointerEvent<SVGSVGElement>) => {
    if (roiMode !== "draw" || event.button !== 0) {
      return;
    }
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    const point = getRoiPoint(event);
    setRoiDrag({
      startX: point.x,
      startY: point.y,
      x: point.x,
      y: point.y,
    });
  };

  const moveRoiDrag = (event: ReactPointerEvent<SVGSVGElement>) => {
    if (!roiDrag) {
      return;
    }
    const point = getRoiPoint(event);
    setRoiDrag((current) =>
      current ? { ...current, x: point.x, y: point.y } : current,
    );
  };

  const finishRoiDrag = (event: ReactPointerEvent<SVGSVGElement>) => {
    if (!roiDrag) {
      return;
    }
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
    const point = getRoiPoint(event);
    const x = Math.min(roiDrag.startX, point.x);
    const y = Math.min(roiDrag.startY, point.y);
    const width = Math.abs(point.x - roiDrag.startX);
    const height = Math.abs(point.y - roiDrag.startY);
    setRoiDrag(null);
    if (width < 4 || height < 4) {
      setRoiStatus("Drag a larger area to mark an ROI.");
      return;
    }
    setRoiRects((current) => ({
      ...current,
      [activeRoiName]: {
        x: Math.round(x),
        y: Math.round(y),
        width: Math.round(width),
        height: Math.round(height),
      },
    }));
    setRoiStatus(null);
  };

  const saveRois = async () => {
    if (!roiSet) {
      setError("This game has no assigned ROI set to update.");
      return;
    }
    if (!roiRects.spin_button) {
      setRoiStatus("Draw a spin-button ROI before saving.");
      return;
    }

    const rois: RoiInput[] = ROI_NAMES.flatMap((name) => {
      const rect = roiRects[name];
      return rect ? [{ name, ...rect }] : [];
    });

    setIsSavingRois(true);
    setRoiStatus("Saving ROIs…");
    const saved = await updateRoiSetAction(roiSet.id, {
      name: roiSet.name,
      rois,
    });
    if (!saved.ok) {
      setRoiStatus(null);
      setError(saved.error);
      setIsSavingRois(false);
      return;
    }

    if (isActive) {
      const refreshed = await refreshScreenshotCaptureRoisAction(sessionId);
      if (!refreshed.ok) {
        setError(
          `ROIs were saved, but this capture is still using the previous spin-button ROI: ${refreshed.error}`,
        );
        setRoiStatus("Saved for the next capture.");
        setIsSavingRois(false);
        router.refresh();
        return;
      }
    }

    setError(null);
    setRoiStatus(
      isActive
        ? "ROIs saved and applied to the active capture."
        : "ROIs saved for the next capture.",
    );
    setIsSavingRois(false);
    router.refresh();
  };

  const stopCapture = async () => {
    setIsStopping(true);
    const result = await stopScreenshotCaptureAction(sessionId);
    setIsStopping(false);
    if (!result.ok) {
      setError(result.error);
      return;
    }
    await refreshSession();
  };

  const progress = session
    ? Math.min(
        100,
        Math.round(
          (session.completed_spins / Math.max(1, session.total_spins)) * 100,
        ),
      )
    : 0;
  const previewUrl =
    session?.preview_available
      ? `/capture-preview/${encodeURIComponent(session.id)}/preview?frame=${previewFrame}`
      : null;

  return (
    <section className="capture-screen">
      {error ? (
        <p className="form-error" role="alert">
          {error}
        </p>
      ) : null}

      <div className="capture-screen-toolbar">
        <div className="capture-status">
          <strong aria-live="polite">
            {session ? statusCopy(session) : "Connecting to capture…"}
          </strong>
          {session ? (
            <div
              aria-valuemax={session.total_spins}
              aria-valuemin={0}
              aria-valuenow={session.completed_spins}
              className="capture-progress"
              role="progressbar"
            >
              <span
                className="capture-progress-bar"
                style={{ width: `${progress}%` }}
              />
            </div>
          ) : null}
          {session ? (
            <span className="capture-meta">
              {session.completed_spins} / {session.total_spins} spins ·{" "}
              {session.spin_wait_seconds}s wait
            </span>
          ) : null}
        </div>
        <div className="capture-screen-actions">
          <Link className="button button-ghost" href={`/games/${gameId}`}>
            Back to game
          </Link>
          {isActive ? (
            <button
              className="button button-danger"
              disabled={isStopping}
              onClick={stopCapture}
              type="button"
            >
              {isStopping ? "Stopping…" : "Stop capture"}
            </button>
          ) : (
            <Link className="button" href={`/games/${gameId}`}>
              Done
            </Link>
          )}
        </div>
      </div>

      {roiSet ? (
        <section className="capture-roi-tools">
          <div className="capture-roi-toolbar">
            <div className="roi-editor-modes" role="group" aria-label="Capture view mode">
              <button
                aria-pressed={roiMode === "interact"}
                className="button button-sm"
                onClick={() => setRoiMode("interact")}
                type="button"
              >
                Interact
              </button>
              <button
                aria-pressed={roiMode === "draw"}
                className="button button-sm"
                onClick={() => setRoiMode("draw")}
                type="button"
              >
                Draw ROIs
              </button>
            </div>
            <label className="capture-roi-select">
              <span className="roi-editor-label">Region to draw</span>
              <select
                className="input"
                onChange={(event) =>
                  setActiveRoiName(event.target.value as RoiName)
                }
                value={activeRoiName}
              >
                {ROI_NAMES.map((name) => (
                  <option key={name} value={name}>
                    {formatRoiName(name)}
                  </option>
                ))}
              </select>
            </label>
            <button
              className="button button-primary"
              disabled={isSavingRois}
              onClick={saveRois}
              type="button"
            >
              {isSavingRois ? "Saving…" : "Save ROIs"}
            </button>
          </div>
          <div className="capture-roi-list">
            {ROI_NAMES.map((name) => {
              const rect = roiRects[name];
              return (
                <span className="capture-roi-item" data-roi={name} key={name}>
                  {formatRoiName(name)}:{" "}
                  {rect
                    ? `${rect.x},${rect.y} · ${rect.width}×${rect.height}`
                    : "not set"}
                  {rect ? (
                    <button
                      aria-label={`Clear ${formatRoiName(name)} ROI`}
                      className="capture-roi-clear"
                      onClick={() => {
                        setRoiRects((current) => {
                          const next = { ...current };
                          delete next[name];
                          return next;
                        });
                      }}
                      type="button"
                    >
                      ×
                    </button>
                  ) : null}
                </span>
              );
            })}
          </div>
          <p className="capture-meta" aria-live="polite">
            {roiStatus ??
              (roiMode === "draw"
                ? `Drag on the browser preview to set ${formatRoiName(activeRoiName)}.`
                : "Saved ROI rectangles are overlaid on the browser preview.")}
          </p>
        </section>
      ) : (
        <p className="form-error" role="alert">
          No ROI set is assigned to this game.
        </p>
      )}

      <figure className="capture-screen-browser">
        {previewUrl ? (
          <div
            aria-label={`Capture browser view for ${gameName}. ${roiMode === "draw" ? "Drag to draw the selected ROI." : "Click the game to interact, then type to enter text."}`}
            className={`capture-browser-viewport ${roiMode === "draw" ? "is-drawing" : ""}`}
            onClick={clickBrowser}
            onKeyDown={forwardKey}
            ref={browserRef}
            role="application"
            style={{
              aspectRatio: `${captureConfig.width} / ${captureConfig.height}`,
            }}
            tabIndex={0}
          >
            {previewUrl ? (
              <img
                alt={`Live browser view of ${gameName}`}
                ref={imageRef}
                src={previewUrl}
              />
            ) : null}
            <svg
              aria-hidden="true"
              className="capture-roi-overlay"
              data-mode={roiMode}
              onPointerCancel={() => setRoiDrag(null)}
              onPointerDown={startRoiDrag}
              onPointerMove={moveRoiDrag}
              onPointerUp={finishRoiDrag}
              preserveAspectRatio="none"
              viewBox={`0 0 ${captureConfig.width} ${captureConfig.height}`}
            >
              {ROI_NAMES.map((name) => {
                const rect = roiRects[name];
                return rect ? (
                  <g data-roi={name} key={name}>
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
                      {formatRoiName(name)}
                    </text>
                  </g>
                ) : null;
              })}
              {roiDrag ? (
                <rect
                  className="capture-roi-rect capture-roi-rect-draft"
                  height={Math.abs(roiDrag.y - roiDrag.startY)}
                  width={Math.abs(roiDrag.x - roiDrag.startX)}
                  x={Math.min(roiDrag.x, roiDrag.startX)}
                  y={Math.min(roiDrag.y, roiDrag.startY)}
                />
              ) : null}
            </svg>
          </div>
        ) : (
          <div className="capture-screen-placeholder" aria-live="polite">
            {session?.status === "failed"
              ? "The browser preview could not be started."
              : "Starting the server browser and loading the game…"}
          </div>
        )}
        <figcaption>
          {isActive
            ? "Server browser preview · click the game to interact, then type to enter text."
            : "Capture browser view"}
        </figcaption>
      </figure>

      {session?.error ? (
        <p className="form-error" role="alert">
          {session.error}
        </p>
      ) : null}
      {session?.latest_screenshot ? (
        <p className="capture-output">
          Latest saved screenshot: <code>{session.latest_screenshot}</code>
        </p>
      ) : null}
    </section>
  );
}
