"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState, useTransition } from "react";

import type { ActionResult } from "@/lib/action-result";
import {
  type GameProcessSnapshot,
  getGameProcessesAction,
  stopOcrRunAction,
  stopRoiCaptureAction,
  stopScreenshotCaptureAction,
} from "@/lib/actions";
import type {
  OcrRun,
  RoiCaptureSession,
  ScreenshotCaptureSession,
} from "@/lib/api";
import { formatDateTime, formatNumber } from "@/lib/format";

/** How often to refresh while work is running. */
const ACTIVE_POLL_INTERVAL_MS = 2000;

/** How often to check for work started in another tab or window. */
const IDLE_POLL_INTERVAL_MS = 5000;

type ProcessKind = "capture" | "ocr" | "roi";

interface ProcessProgress {
  value: number;
  max: number;
  label: string;
}

interface ProcessItem {
  key: string;
  kind: ProcessKind;
  kindLabel: string;
  state: string;
  title: string;
  detail: string;
  meta: string;
  progress: ProcessProgress | null;
  thumbnail: string | null;
  viewHref?: string;
  stopLabel: string;
  onStop: () => void;
}

interface GameProcessStatusProps {
  gameId: number;
  apiBaseUrl: string;
  initialCaptures: ScreenshotCaptureSession[];
  initialOcrRuns: OcrRun[];
  initialRoiSessions: RoiCaptureSession[];
}

/** Count every process represented by a snapshot. */
function countProcesses(snapshot: GameProcessSnapshot): number {
  return (
    snapshot.captures.length +
    snapshot.ocrRuns.length +
    snapshot.roiSessions.length
  );
}

/** Build the visible process cards from one snapshot. */
function buildItems(
  snapshot: GameProcessSnapshot,
  apiBaseUrl: string,
  stopProcess: (key: string, stop: () => Promise<ActionResult>) => void,
): ProcessItem[] {
  const captures: ProcessItem[] = snapshot.captures.map((session) => {
    const starting = session.status === "starting";
    const total = Math.max(1, session.total_spins);
    const completed = Math.min(session.completed_spins, total);

    return {
      key: `capture-${session.id}`,
      kind: "capture",
      kindLabel: "Screenshot capture",
      state: starting ? "Starting" : "Running",
      title: `Session ${session.id.slice(0, 8)}`,
      detail: starting
        ? "Launching Chrome and loading the game."
        : `Capturing spin ${Math.min(completed + 1, total)} of ${formatNumber(
            session.total_spins,
          )}.`,
      meta: `${formatNumber(completed)} / ${formatNumber(
        session.total_spins,
      )} spins · ${session.spin_wait_seconds}s wait · started ${formatDateTime(
        session.created_at,
      )}`,
      progress: {
        value: completed,
        max: total,
        label: `${formatNumber(completed)} / ${formatNumber(
          session.total_spins,
        )} frames`,
      },
      thumbnail: session.latest_screenshot
        ? `${apiBaseUrl}${session.latest_screenshot}`
        : null,
      stopLabel: "Stop capture",
      onStop: () =>
        stopProcess(`capture-${session.id}`, () =>
          stopScreenshotCaptureAction(session.id),
        ),
    };
  });

  const ocrRuns: ProcessItem[] = snapshot.ocrRuns.map((run) => {
    const starting = run.status === "starting";
    const total = Math.max(1, run.total_spins);
    const processed = Math.min(run.processed_spins, total);

    return {
      key: `ocr-${run.id}`,
      kind: "ocr",
      kindLabel: "OCR extraction",
      state: starting ? "Starting" : "Running",
      title: `Session ${run.session_id.slice(0, 8)}`,
      detail: starting
        ? "Starting the OCR engine."
        : `Reading spin ${Math.min(processed + 1, total)} of ${formatNumber(
            run.total_spins,
          )}.`,
      meta: `${formatNumber(run.recognized_spins)} recognized · ${formatNumber(
        processed,
      )} / ${formatNumber(run.total_spins)} frames · started ${formatDateTime(
        run.created_at,
      )}`,
      progress: {
        value: processed,
        max: total,
        label: `${formatNumber(processed)} / ${formatNumber(
          run.total_spins,
        )} frames`,
      },
      thumbnail: null,
      viewHref: `/games/${run.game_id}/ocr?run=${encodeURIComponent(run.id)}`,
      stopLabel: "Stop OCR",
      onStop: () =>
        stopProcess(`ocr-${run.id}`, () =>
          stopOcrRunAction(run.game_id, run.id),
        ),
    };
  });

  const roiSessions: ProcessItem[] = snapshot.roiSessions.map((session) => ({
    key: `roi-${session.id}`,
    kind: "roi",
    kindLabel: "ROI capture",
    state: "Window open",
    title: `Session ${session.id.slice(0, 8)}`,
    detail: "Chrome is open for playing spins and drawing ROI regions.",
    meta: `Started ${formatDateTime(session.created_at)} · ${session.url}`,
    progress: null,
    thumbnail: null,
    stopLabel: "Close window",
    onStop: () =>
      stopProcess(`roi-${session.id}`, () =>
        stopRoiCaptureAction(session.id),
      ),
  }));

  return [...captures, ...ocrRuns, ...roiSessions];
}

/**
 * Shows work that is currently running for a game.
 *
 * The component polls through a server action because the browser cannot call
 * the API directly. It renders nothing while the game is idle, then refreshes
 * the surrounding page once the last process stops so captured frames and OCR
 * readings appear without a manual reload.
 */
export function GameProcessStatus({
  gameId,
  apiBaseUrl,
  initialCaptures,
  initialOcrRuns,
  initialRoiSessions,
}: GameProcessStatusProps) {
  const router = useRouter();
  const [snapshot, setSnapshot] = useState<GameProcessSnapshot>({
    captures: initialCaptures,
    ocrRuns: initialOcrRuns,
    roiSessions: initialRoiSessions,
  });
  const snapshotRef = useRef(snapshot);
  const [error, setError] = useState<string | null>(null);
  const [pendingKey, setPendingKey] = useState<string | null>(null);
  const [, startTransition] = useTransition();

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;

    const apply = (next: GameProcessSnapshot) => {
      const hadActive = countProcesses(snapshotRef.current) > 0;
      const nextCount = countProcesses(next);
      snapshotRef.current = next;
      setSnapshot(next);

      if (hadActive && nextCount === 0) {
        router.refresh();
      }
    };

    async function poll() {
      const result = await getGameProcessesAction(gameId);
      if (cancelled) {
        return;
      }

      if (result.ok) {
        setError(null);
        apply({
          captures: result.captures,
          ocrRuns: result.ocrRuns,
          roiSessions: result.roiSessions,
        });
      } else {
        setError(result.error);
      }

      timer = setTimeout(
        poll,
        countProcesses(snapshotRef.current) > 0
          ? ACTIVE_POLL_INTERVAL_MS
          : IDLE_POLL_INTERVAL_MS,
      );
    }

    timer = setTimeout(
      poll,
      countProcesses(snapshotRef.current) > 0
        ? ACTIVE_POLL_INTERVAL_MS
        : IDLE_POLL_INTERVAL_MS,
    );

    return () => {
      cancelled = true;
      if (timer !== undefined) {
        clearTimeout(timer);
      }
    };
  }, [gameId, router]);

  const stopProcess = (
    key: string,
    stop: () => Promise<ActionResult>,
  ) => {
    setPendingKey(key);
    setError(null);

    startTransition(async () => {
      const result = await stop();

      if (!result.ok) {
        setError(result.error);
        setPendingKey(null);
        return;
      }

      const current = snapshotRef.current;
      const next: GameProcessSnapshot = {
        captures: current.captures.filter(
          (session) => `capture-${session.id}` !== key,
        ),
        ocrRuns: current.ocrRuns.filter((run) => `ocr-${run.id}` !== key),
        roiSessions: current.roiSessions.filter(
          (session) => `roi-${session.id}` !== key,
        ),
      };

      const hadActive = countProcesses(current) > 0;
      snapshotRef.current = next;
      setSnapshot(next);
      setPendingKey(null);

      if (hadActive && countProcesses(next) === 0) {
        router.refresh();
      }
    });
  };

  const items = buildItems(snapshot, apiBaseUrl, stopProcess);

  if (items.length === 0) {
    return null;
  }

  return (
    <section
      aria-label="Running processes"
      className="process-banner"
      data-count={items.length}
    >
      <header className="process-banner-header">
        <span aria-hidden="true" className="process-pulse" />
        <div className="process-banner-copy">
          <p className="process-banner-eyebrow">Live activity</p>
          <h2 aria-live="polite" className="process-banner-title">
            {items.length} process{items.length === 1 ? "" : "es"} running
          </h2>
        </div>
        <span className="badge badge-accent process-banner-badge">
          Auto-updating
        </span>
      </header>

      <div className="process-list">
        {items.map((item) => {
          const percent = item.progress
            ? Math.round((item.progress.value / item.progress.max) * 100)
            : 0;

          return (
            <article
              className="process-item"
              data-kind={item.kind}
              key={item.key}
            >
              {item.thumbnail ? (
                // The capture preview is decorative; the text below names the
                // run and its progress.
                // eslint-disable-next-line @next/next/no-img-element
                <img
                  alt=""
                  className="process-thumb"
                  src={item.thumbnail}
                />
              ) : null}

              <div className="process-item-body">
                <div className="process-item-top">
                  <span className="process-kind">{item.kindLabel}</span>
                  <span className="process-state">{item.state}</span>
                </div>
                <p className="process-item-title">{item.title}</p>
                <p className="process-item-detail">{item.detail}</p>

                {item.progress ? (
                  <div
                    aria-label={item.progress.label}
                    aria-valuemax={item.progress.max}
                    aria-valuemin={0}
                    aria-valuenow={item.progress.value}
                    className="process-progress"
                    role="progressbar"
                  >
                    <span style={{ width: `${percent}%` }} />
                  </div>
                ) : null}

                <div className="process-item-footer">
                  <p className="process-meta">{item.meta}</p>
                  <div className="process-item-actions">
                    {item.viewHref ? (
                      <Link
                        className="button button-sm"
                        href={item.viewHref}
                      >
                        Open
                      </Link>
                    ) : null}
                    <button
                      className="button button-sm process-stop"
                      disabled={pendingKey === item.key}
                      onClick={item.onStop}
                      type="button"
                    >
                      {pendingKey === item.key ? "Stopping…" : item.stopLabel}
                    </button>
                  </div>
                </div>
              </div>
            </article>
          );
        })}
      </div>

      {error ? (
        <p className="process-error" role="alert">
          {error}
        </p>
      ) : null}
    </section>
  );
}
