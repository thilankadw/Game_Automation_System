"use client";

import {
  useCallback,
  useEffect,
  useId,
  useState,
  type FormEvent,
} from "react";

import { ArrowLeftIcon, ArrowRightIcon } from "@/components/icons";
import { Modal } from "@/components/modal";

export interface ScreenshotLightboxProps {
  apiBaseUrl: string;
  gameName: string;
  initialIndex: number;
  onClose: () => void;
  screenshots: string[];
  sessionId: string;
}

/**
 * Displays one screenshot at a time with previous, next, and jump controls.
 *
 * Arrow keys move between frames unless the jump field has focus, so typing a
 * frame number never also navigates the carousel. Navigation wraps around at
 * both ends, and the current frame can still be opened in a new tab.
 */
export function ScreenshotLightbox({
  apiBaseUrl,
  gameName,
  initialIndex,
  onClose,
  screenshots,
  sessionId,
}: ScreenshotLightboxProps) {
  const total = screenshots.length;
  const [index, setIndex] = useState(() =>
    Math.min(Math.max(initialIndex, 0), Math.max(total - 1, 0)),
  );
  const [jumpValue, setJumpValue] = useState(String(index + 1));
  const jumpId = useId();

  const show = useCallback(
    (next: number) => {
      if (total === 0) {
        return;
      }
      setIndex(((next % total) + total) % total);
    },
    [total],
  );

  useEffect(() => {
    setJumpValue(String(index + 1));
  }, [index]);

  useEffect(() => {
    if (total <= 1) {
      return;
    }

    const handleKeyDown = (event: KeyboardEvent) => {
      const target = event.target;
      if (
        target instanceof HTMLElement &&
        ["INPUT", "SELECT", "TEXTAREA"].includes(target.tagName)
      ) {
        return;
      }
      if (event.key === "ArrowLeft") {
        event.preventDefault();
        setIndex((current) => (current - 1 + total) % total);
      } else if (event.key === "ArrowRight") {
        event.preventDefault();
        setIndex((current) => (current + 1) % total);
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [total]);

  if (total === 0) {
    return null;
  }

  const source = screenshots[index];

  const handleJump = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const requested = Number.parseInt(jumpValue, 10);
    if (Number.isNaN(requested)) {
      setJumpValue(String(index + 1));
      return;
    }
    const target = Math.min(Math.max(requested, 1), total) - 1;
    setIndex(target);
    setJumpValue(String(target + 1));
  };

  return (
    <Modal
      description={`${gameName} · Session ${sessionId.slice(0, 8)}`}
      onClose={onClose}
      size="wide"
      title={`Spin ${index + 1} of ${total}`}
    >
      <div className="screenshot-lightbox">
        <div className="screenshot-lightbox-stage">
          <button
            aria-label="Previous screenshot"
            className="screenshot-lightbox-nav screenshot-lightbox-nav-previous"
            disabled={total <= 1}
            onClick={() => show(index - 1)}
            type="button"
          >
            <ArrowLeftIcon />
          </button>
          {/* Screenshots are served by the API on a separate origin. */}
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            alt={`Spin ${index + 1} of ${total} for ${gameName}`}
            className="screenshot-lightbox-image"
            src={`${apiBaseUrl}${source}`}
          />
          <button
            aria-label="Next screenshot"
            className="screenshot-lightbox-nav screenshot-lightbox-nav-next"
            disabled={total <= 1}
            onClick={() => show(index + 1)}
            type="button"
          >
            <ArrowRightIcon />
          </button>
        </div>
        <div className="screenshot-lightbox-footer">
          <span className="screenshot-lightbox-counter">
            {index + 1} / {total}
          </span>
          <form className="screenshot-lightbox-jump" onSubmit={handleJump}>
            <label className="form-label" htmlFor={jumpId}>
              Go to
            </label>
            <input
              className="input"
              id={jumpId}
              inputMode="numeric"
              max={total}
              min={1}
              onChange={(event) => setJumpValue(event.target.value)}
              type="number"
              value={jumpValue}
            />
            <button className="button button-sm" type="submit">
              Go
            </button>
          </form>
          <a
            className="button button-ghost button-sm"
            href={`${apiBaseUrl}${source}`}
            rel="noreferrer"
            target="_blank"
          >
            Open original
          </a>
        </div>
      </div>
    </Modal>
  );
}
