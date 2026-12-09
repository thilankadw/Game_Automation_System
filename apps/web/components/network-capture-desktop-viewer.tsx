"use client";

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent,
} from "react";

interface NetworkCaptureDesktopViewerProps {
  sessionId: string;
  onUnavailable: (sessionId: string) => void;
  /**
   * Same-origin path the noVNC WebSocket connects to; the session ID is
   * appended. Next.js rewrites it to the API's desktop relay. Defaults to
   * network capture; web extraction passes its own path.
   */
  desktopPath?: string;
  /** localStorage key for the user's chosen viewer width. */
  sizeStorageKey?: string;
}

const DEFAULT_DESKTOP_PATH = "/network-capture-desktop";
const DEFAULT_SIZE_STORAGE_KEY = "network-capture-desktop-width";
const MIN_WIDTH = 320;
const KEYBOARD_STEP = 40;

function readStoredWidth(storageKey: string): number | null {
  try {
    const value = Number(window.localStorage.getItem(storageKey));
    return Number.isFinite(value) && value >= MIN_WIDTH ? value : null;
  } catch {
    return null;
  }
}

function storeWidth(storageKey: string, width: number | null) {
  try {
    if (width === null) {
      window.localStorage.removeItem(storageKey);
    } else {
      window.localStorage.setItem(storageKey, String(Math.round(width)));
    }
  } catch {
    // Storage can be unavailable (private mode, blocked); sizing still works.
  }
}

export function NetworkCaptureDesktopViewer({
  sessionId,
  onUnavailable,
  desktopPath = DEFAULT_DESKTOP_PATH,
  sizeStorageKey = DEFAULT_SIZE_STORAGE_KEY,
}: NetworkCaptureDesktopViewerProps) {
  const frameRef = useRef<HTMLDivElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const dragRef = useRef<{ startX: number; startWidth: number } | null>(null);
  const [connected, setConnected] = useState(false);
  // Shape of the remote framebuffer, so the viewer has no letterboxing.
  // Falls back to 16:9 until the first frame arrives.
  const [aspectRatio, setAspectRatio] = useState("16 / 9");
  // null = fit to the card; a number = width in px chosen by the user.
  const [customWidth, setCustomWidth] = useState<number | null>(null);
  const [isResizing, setIsResizing] = useState(false);

  // Read the saved size after mount so server and client markup match.
  useEffect(() => {
    setCustomWidth(readStoredWidth(sizeStorageKey));
  }, [sizeStorageKey]);

  useEffect(() => {
    let disposed = false;
    let remoteDesktop: import("@novnc/novnc").default | null = null;
    let canvasObserver: MutationObserver | null = null;

    // noVNC keeps the canvas `width`/`height` attributes equal to the remote
    // framebuffer size (CSS size is the scaled one), so read them directly.
    const syncAspectRatio = () => {
      const canvas = containerRef.current?.querySelector("canvas");
      if (!disposed && canvas && canvas.width > 1 && canvas.height > 1) {
        setAspectRatio(`${canvas.width} / ${canvas.height}`);
      }
    };

    void import("@novnc/novnc")
      .then(({ default: RFB }) => {
        const container = containerRef.current;
        if (disposed || !container) {
          return;
        }

        const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
        const url = `${protocol}//${window.location.host}${desktopPath}/${encodeURIComponent(sessionId)}`;
        remoteDesktop = new RFB(container, url, {
          wsProtocols: ["binary"],
        });
        remoteDesktop.scaleViewport = true;
        remoteDesktop.resizeSession = false;
        remoteDesktop.viewOnly = false;
        canvasObserver = new MutationObserver(syncAspectRatio);
        canvasObserver.observe(container, {
          attributes: true,
          attributeFilter: ["width", "height"],
          subtree: true,
        });
        remoteDesktop.addEventListener("connect", () => {
          setConnected(true);
          syncAspectRatio();
        });
        remoteDesktop.addEventListener("disconnect", () => {
          if (!disposed) {
            onUnavailable(sessionId);
          }
        });
        remoteDesktop.addEventListener("securityfailure", () => {
          if (!disposed) {
            onUnavailable(sessionId);
          }
        });
      })
      .catch(() => {
        if (!disposed) {
          onUnavailable(sessionId);
        }
      });

    return () => {
      disposed = true;
      canvasObserver?.disconnect();
      remoteDesktop?.disconnect();
    };
  }, [desktopPath, onUnavailable, sessionId]);

  /** Clamps a width to the allowed range; full card width means "fit". */
  const normalizeWidth = useCallback((width: number): number | null => {
    const maxWidth = frameRef.current?.clientWidth ?? width;
    const clamped = Math.max(MIN_WIDTH, Math.min(maxWidth, width));
    return clamped >= maxWidth - 1 ? null : clamped;
  }, []);

  const applyWidth = useCallback(
    (width: number | null, persist: boolean) => {
      const next = width === null ? null : normalizeWidth(width);
      setCustomWidth(next);
      if (persist) {
        storeWidth(sizeStorageKey, next);
      }
    },
    [normalizeWidth, sizeStorageKey],
  );

  const currentWidth = () =>
    containerRef.current?.getBoundingClientRect().width ??
    frameRef.current?.clientWidth ??
    MIN_WIDTH;

  const startResize = (event: PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) {
      return;
    }
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    dragRef.current = { startX: event.clientX, startWidth: currentWidth() };
    setIsResizing(true);
  };

  const moveResize = (event: PointerEvent<HTMLDivElement>) => {
    const drag = dragRef.current;
    if (!drag) {
      return;
    }
    // The view is centred, so it grows on both sides: double the pointer delta.
    applyWidth(drag.startWidth + (event.clientX - drag.startX) * 2, false);
  };

  const endResize = (event: PointerEvent<HTMLDivElement>) => {
    if (!dragRef.current) {
      return;
    }
    dragRef.current = null;
    setIsResizing(false);
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
    storeWidth(
      sizeStorageKey,
      customWidth === null ? null : normalizeWidth(customWidth),
    );
  };

  const resizeWithKeyboard = (event: KeyboardEvent<HTMLDivElement>) => {
    const width = currentWidth();
    if (event.key === "ArrowLeft" || event.key === "ArrowDown") {
      event.preventDefault();
      applyWidth(width - KEYBOARD_STEP, true);
    } else if (event.key === "ArrowRight" || event.key === "ArrowUp") {
      event.preventDefault();
      applyWidth(width + KEYBOARD_STEP, true);
    } else if (event.key === "Home") {
      event.preventDefault();
      applyWidth(MIN_WIDTH, true);
    } else if (event.key === "End" || event.key === "Enter") {
      event.preventDefault();
      applyWidth(null, true);
    }
  };

  return (
    <div
      className="network-capture-desktop-frame"
      data-resizing={isResizing ? "true" : undefined}
      ref={frameRef}
    >
      <div
        className="network-capture-desktop-sizer"
        data-sized={customWidth === null ? "fit" : "custom"}
        style={customWidth === null ? undefined : { width: `${customWidth}px` }}
      >
        <div
          aria-label="Full server browser desktop"
          className="network-capture-desktop-screen"
          ref={containerRef}
          role="application"
          style={{ aspectRatio }}
        >
          {!connected ? (
            <div className="network-capture-desktop-status" role="status">
              Connecting to the server browser…
            </div>
          ) : null}
        </div>
        <div
          aria-label="Resize browser view. Arrow keys change size, Enter fits to the card."
          aria-orientation="vertical"
          aria-valuemax={100}
          aria-valuemin={0}
          aria-valuenow={
            customWidth === null || !frameRef.current
              ? 100
              : Math.round((customWidth / frameRef.current.clientWidth) * 100)
          }
          className="network-capture-desktop-resize"
          onDoubleClick={() => applyWidth(null, true)}
          onKeyDown={resizeWithKeyboard}
          onPointerCancel={endResize}
          onPointerDown={startResize}
          onPointerMove={moveResize}
          onPointerUp={endResize}
          role="separator"
          tabIndex={0}
          title="Drag to resize · double-click to fit"
        />
      </div>
    </div>
  );
}
