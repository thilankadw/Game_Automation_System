"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { ArrowRightIcon } from "@/components/icons";
import {
  getOcrRunAction,
  startOcrRunAction,
  stopOcrRunAction,
} from "@/lib/actions";
import type { OcrRun, StoredScreenshotSession } from "@/lib/api";
import { formatDateTime, formatNumber } from "@/lib/format";

interface OcrRunScreenProps {
  gameId: number;
  initialRun: OcrRun | null;
  sessions: StoredScreenshotSession[];
}

const ACTIVE_STATUSES = new Set(["starting", "running"]);
const POLL_INTERVAL_MS = 1000;

function statusCopy(run: OcrRun): string {
  switch (run.status) {
    case "starting":
      return "Starting the OCR engine…";
    case "running":
      return `Reading frame ${Math.min(run.processed_spins + 1, run.total_spins)} of ${formatNumber(run.total_spins)}…`;
    case "completed":
      return `Read ${formatNumber(run.recognized_spins)} of ${formatNumber(run.total_spins)} frames.`;
    case "cancelled":
      return `Stopped after ${formatNumber(run.processed_spins)} of ${formatNumber(run.total_spins)} frames.`;
    case "failed":
      return "OCR extraction stopped because of an error.";
  }
}

/** Displays live OCR progress and controls for one background extraction. */
export function OcrRunScreen({
  gameId,
  initialRun,
  sessions,
}: OcrRunScreenProps) {
  const router = useRouter();
  const [run, setRun] = useState(initialRun);
  const [selectedSessionId, setSelectedSessionId] = useState(
    sessions[0]?.id ?? "",
  );
  const [error, setError] = useState<string | null>(null);
  const [isStopping, setIsStopping] = useState(false);
  const [isStarting, setIsStarting] = useState(false);
  const isActive = run ? ACTIVE_STATUSES.has(run.status) : false;
  const selectedSession = sessions.find(
    (session) => session.id === selectedSessionId,
  );

  const refreshRun = useCallback(async () => {
    if (!run) {
      return;
    }
    const result = await getOcrRunAction(gameId, run.id);
    if (!result.ok) {
      setError(result.error);
      return;
    }
    setError(null);
    setRun(result.run);
  }, [gameId, run?.id]);

  useEffect(() => {
    if (!isActive) {
      return;
    }
    const interval = window.setInterval(() => {
      void refreshRun();
    }, POLL_INTERVAL_MS);
    return () => window.clearInterval(interval);
  }, [isActive, refreshRun]);

  useEffect(() => {
    if (run && !isActive) {
      router.refresh();
    }
  }, [isActive, router, run]);

  const start = async () => {
    setIsStarting(true);
    setError(null);
    const result = await startOcrRunAction(gameId, selectedSessionId);
    setIsStarting(false);
    if (!result.ok) {
      setError(result.error);
      return;
    }
    setRun(result.run);
    router.replace(
      `/games/${gameId}/ocr?run=${encodeURIComponent(result.run.id)}`,
    );
  };

  const stop = async () => {
    if (!run) {
      return;
    }
    setIsStopping(true);
    setError(null);
    const result = await stopOcrRunAction(gameId, run.id);
    setIsStopping(false);
    if (!result.ok) {
      setError(result.error);
      return;
    }
    await refreshRun();
  };

  const progress = Math.min(
    100,
    Math.round(
      ((run?.processed_spins ?? 0) / Math.max(1, run?.total_spins ?? 0)) * 100,
    ),
  );

  return (
    <section className="capture-screen">
      {!run ? (
        <section className="card">
          <div className="card-header">
            <div className="card-title-group">
              <h2 className="card-title">Choose screenshot session</h2>
              <p className="card-subtitle">
                OCR will read balance, bet, and win from each frame using this
                game&apos;s saved ROIs.
              </p>
            </div>
            <span className="badge badge-muted">
              {formatNumber(sessions.length)} sessions
            </span>
          </div>
          <div className="card-body">
            {error ? (
              <p className="form-error" role="alert">
                {error}
              </p>
            ) : null}
            {sessions.length > 0 ? (
              <>
                <div className="form-field">
                  <label className="form-label" htmlFor="ocr-session">
                    Screenshot session
                  </label>
                  <select
                    className="input"
                    id="ocr-session"
                    onChange={(event) =>
                      setSelectedSessionId(event.target.value)
                    }
                    value={selectedSessionId}
                  >
                    {sessions.map((session) => (
                      <option key={session.id} value={session.id}>
                        Session {session.id.slice(0, 8)} ·{" "}
                        {formatNumber(session.screenshot_count)} frames ·{" "}
                        {formatDateTime(session.created_at)}
                      </option>
                    ))}
                  </select>
                </div>
                {selectedSession ? (
                  <p className="form-hint">
                    {selectedSession.width}×{selectedSession.height} ·{" "}
                    {formatNumber(selectedSession.screenshot_count)} frames
                  </p>
                ) : null}
                <div className="form-actions">
                  <button
                    className="button button-primary"
                    disabled={!selectedSessionId || isStarting}
                    onClick={start}
                    type="button"
                  >
                    {isStarting ? "Starting OCR…" : "Start OCR"}
                  </button>
                </div>
              </>
            ) : (
              <p className="form-hint">
                Capture screenshots for this game before starting OCR.
              </p>
            )}
          </div>
        </section>
      ) : (
        <>
          <div className="capture-screen-toolbar">
            <div className="capture-status">
              <strong aria-live="polite">{statusCopy(run)}</strong>
              <div
                aria-valuemax={run.total_spins}
                aria-valuemin={0}
                aria-valuenow={run.processed_spins}
                className="capture-progress"
                role="progressbar"
              >
                <span
                  className="capture-progress-bar"
                  style={{ width: `${progress}%` }}
                />
              </div>
              <span className="capture-meta">
                {formatNumber(run.processed_spins)} /{" "}
                {formatNumber(run.total_spins)} frames ·{" "}
                {formatNumber(run.recognized_spins)} recognized
              </span>
            </div>
            <div className="capture-screen-actions">
              <Link className="button button-ghost" href={`/games/${gameId}`}>
                Back to game
              </Link>
              {isActive ? (
                <button
                  className="button button-danger"
                  disabled={isStopping}
                  onClick={stop}
                  type="button"
                >
                  {isStopping ? "Stopping…" : "Stop OCR"}
                </button>
              ) : (
                <Link className="button" href={`/games/${gameId}/spin-data`}>
                  View extracted data <ArrowRightIcon />
                </Link>
              )}
            </div>
          </div>

          <section className="card">
            <div className="card-header">
              <div className="card-title-group">
                <h2 className="card-title">Extraction details</h2>
                <p className="card-subtitle">
                  Screenshot session {run.session_id.slice(0, 8)} · ROI set{" "}
                  {run.roi_set_name}
                </p>
              </div>
              <span
                className={
                  run.status === "completed"
                    ? "badge badge-accent"
                    : run.status === "failed"
                      ? "badge badge-danger"
                      : run.status === "cancelled"
                        ? "badge badge-muted"
                        : "badge badge-accent"
                }
              >
                {run.status}
              </span>
            </div>
            <div className="card-body">
              {error ? (
                <p className="form-error" role="alert">
                  {error}
                </p>
              ) : null}
              {run.error ? (
                <p className="form-error" role="alert">
                  {run.error}
                </p>
              ) : null}
              <p className="form-hint">
                OCR reads balance, bet, and win from each stored screenshot and
                saves recognized values to this session&apos;s spin data.
              </p>
            </div>
          </section>
        </>
      )}
    </section>
  );
}
