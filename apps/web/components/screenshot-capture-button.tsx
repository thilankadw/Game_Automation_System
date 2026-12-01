"use client";

import { useRouter } from "next/navigation";
import { useState, useTransition } from "react";

import { startScreenshotCaptureAction } from "@/lib/actions";

export interface ScreenshotCaptureButtonProps {
  gameId: number;
  gameName: string;
  triggerClassName?: string;
}

/**
 * Starts a screenshot run and opens its dedicated live capture page.
 */
export function ScreenshotCaptureButton({
  gameId,
  gameName,
  triggerClassName = "button button-sm",
}: ScreenshotCaptureButtonProps) {
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);
  const [isStarting, startTransition] = useTransition();

  const start = () => {
    setError(null);
    startTransition(async () => {
      const result = await startScreenshotCaptureAction(gameId);

      if (!result.ok) {
        setError(result.error);
        return;
      }

      router.push(
        `/games/${gameId}/capture?session=${encodeURIComponent(result.session.id)}`,
      );
    });
  };

  return (
    <span className="capture-trigger">
      <button
        aria-label={`Capture screenshots for ${gameName}`}
        className={triggerClassName}
        disabled={isStarting}
        onClick={start}
        type="button"
      >
        {isStarting ? "Starting…" : "Capture"}
      </button>
      {error ? (
        <span className="form-error" role="alert">
          {error}
        </span>
      ) : null}
    </span>
  );
}
