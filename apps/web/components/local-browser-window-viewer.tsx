"use client";

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type MouseEvent,
} from "react";

import type { ScreenshotCaptureInput } from "@/lib/api";

interface LocalBrowserWindowViewerProps {
  sessionId: string;
  onUnavailable: (sessionId: string) => void;
}

const FORWARDED_KEYS = new Set([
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

/**
 * Mirrors and controls the headed Chrome window that a local (Windows) API
 * opened.
 *
 * There is no virtual display on Windows, so the API captures the real Chrome
 * window, title bar, address bar, and window buttons included, and streams it
 * as JPEG frames. Clicks, wheel scrolls, and keys on the mirror are sent back
 * over the same socket, using the network capture preview's message format,
 * and the API delivers them to that window without bringing it to the front.
 */
export function LocalBrowserWindowViewer({
  sessionId,
  onUnavailable,
}: LocalBrowserWindowViewerProps) {
  const [frameUrl, setFrameUrl] = useState<string | null>(null);
  const [aspectRatio, setAspectRatio] = useState("16 / 10");
  const [inputError, setInputError] = useState<string | null>(null);
  const objectUrlRef = useRef<string | null>(null);
  const socketRef = useRef<WebSocket | null>(null);
  const imageRef = useRef<HTMLImageElement | null>(null);
  const screenRef = useRef<HTMLDivElement | null>(null);
  const inputSequenceRef = useRef(0);

  useEffect(() => {
    let disposed = false;
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const socket = new WebSocket(
      `${protocol}//${window.location.host}/web-extraction-window/${encodeURIComponent(sessionId)}`,
    );
    socket.binaryType = "blob";
    socketRef.current = socket;
    socket.onmessage = (event: MessageEvent<Blob | string>) => {
      if (disposed) {
        return;
      }
      if (typeof event.data === "string") {
        try {
          const message = JSON.parse(event.data) as {
            type?: string;
            ok?: boolean;
            error?: string;
          };
          if (message.type === "input_result") {
            setInputError(
              message.ok === false
                ? `Could not forward input: ${message.error ?? "Unknown error"}`
                : null,
            );
          }
        } catch {
          // Ignore malformed control messages; frames keep streaming.
        }
        return;
      }
      const nextUrl = URL.createObjectURL(event.data);
      if (objectUrlRef.current) {
        URL.revokeObjectURL(objectUrlRef.current);
      }
      objectUrlRef.current = nextUrl;
      setFrameUrl(nextUrl);
    };
    socket.onclose = (event) => {
      if (socketRef.current === socket) {
        socketRef.current = null;
      }
      if (!disposed && event.code !== 1000) {
        onUnavailable(sessionId);
      }
    };

    return () => {
      disposed = true;
      if (socketRef.current === socket) {
        socketRef.current = null;
      }
      socket.close(1000);
      if (objectUrlRef.current) {
        URL.revokeObjectURL(objectUrlRef.current);
        objectUrlRef.current = null;
      }
    };
  }, [onUnavailable, sessionId]);

  const sendInput = useCallback((input: ScreenshotCaptureInput) => {
    const socket = socketRef.current;
    if (!socket || socket.readyState !== WebSocket.OPEN) {
      setInputError("The browser window connection is not ready for input.");
      return;
    }
    socket.send(
      JSON.stringify({
        type: "input",
        id: ++inputSequenceRef.current,
        payload: input,
      }),
    );
  }, []);

  /** Normalized 0-1 position of a pointer over the mirrored frame. */
  const framePosition = useCallback(
    (clientX: number, clientY: number): { x: number; y: number } | null => {
      const bounds = imageRef.current?.getBoundingClientRect();
      if (!bounds?.width || !bounds.height) {
        return null;
      }
      const x = (clientX - bounds.left) / bounds.width;
      const y = (clientY - bounds.top) / bounds.height;
      return x >= 0 && x <= 1 && y >= 0 && y <= 1 ? { x, y } : null;
    },
    [],
  );

  const forwardClick = (event: MouseEvent<HTMLDivElement>) => {
    event.currentTarget.focus();
    const position = framePosition(event.clientX, event.clientY);
    if (position) {
      sendInput({ action: "click", ...position });
    }
  };

  const forwardKey = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.repeat || event.ctrlKey || event.altKey || event.metaKey) {
      return;
    }
    if (event.key === " ") {
      event.preventDefault();
      sendInput({ action: "press", key: "Space" });
    } else if (event.key.length === 1) {
      event.preventDefault();
      sendInput({ action: "type", text: event.key });
    } else if (FORWARDED_KEYS.has(event.key)) {
      event.preventDefault();
      sendInput({ action: "press", key: event.key });
    }
  };

  // React's onWheel is passive, so register a listener that can stop the
  // page itself from scrolling while the pointer is over the mirror.
  useEffect(() => {
    const screen = screenRef.current;
    if (!screen) {
      return;
    }
    const onWheel = (event: WheelEvent) => {
      const position = framePosition(event.clientX, event.clientY);
      if (!position || (event.deltaX === 0 && event.deltaY === 0)) {
        return;
      }
      event.preventDefault();
      const scale = event.deltaMode === WheelEvent.DOM_DELTA_LINE ? 40 : 1;
      sendInput({
        action: "scroll",
        ...position,
        delta_x: Math.max(-2000, Math.min(2000, event.deltaX * scale)),
        delta_y: Math.max(-2000, Math.min(2000, event.deltaY * scale)),
      });
    };
    screen.addEventListener("wheel", onWheel, { passive: false });
    return () => screen.removeEventListener("wheel", onWheel);
  }, [framePosition, sendInput]);

  return (
    <>
      <div
        aria-label="Interactive mirror of the local Chrome window used by the extraction"
        className="network-capture-desktop-screen"
        onClick={forwardClick}
        onKeyDown={forwardKey}
        ref={screenRef}
        role="application"
        style={{ aspectRatio, cursor: frameUrl ? "default" : undefined }}
        tabIndex={0}
      >
        {frameUrl ? (
          <img
            alt=""
            draggable={false}
            onLoad={(event) => {
              const image = event.currentTarget;
              if (image.naturalWidth > 1 && image.naturalHeight > 1) {
                setAspectRatio(`${image.naturalWidth} / ${image.naturalHeight}`);
              }
            }}
            ref={imageRef}
            src={frameUrl}
            style={{ display: "block", height: "100%", width: "100%" }}
          />
        ) : (
          <div className="network-capture-desktop-status" role="status">
            Connecting to the local browser window…
          </div>
        )}
      </div>
      {inputError ? (
        <p className="form-error" role="alert">
          {inputError}
        </p>
      ) : null}
    </>
  );
}
