"use client";

import { useEffect, useRef, useState } from "react";

interface NetworkCaptureDesktopViewerProps {
  sessionId: string;
  onUnavailable: (sessionId: string) => void;
}

export function NetworkCaptureDesktopViewer({
  sessionId,
  onUnavailable,
}: NetworkCaptureDesktopViewerProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [connected, setConnected] = useState(false);

  useEffect(() => {
    let disposed = false;
    let remoteDesktop: import("@novnc/novnc").default | null = null;

    void import("@novnc/novnc")
      .then(({ default: RFB }) => {
        const container = containerRef.current;
        if (disposed || !container) {
          return;
        }

        const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
        const url = `${protocol}//${window.location.host}/network-capture-desktop/${encodeURIComponent(sessionId)}`;
        remoteDesktop = new RFB(container, url, {
          wsProtocols: ["binary"],
        });
        remoteDesktop.scaleViewport = true;
        remoteDesktop.resizeSession = false;
        remoteDesktop.viewOnly = false;
        remoteDesktop.addEventListener("connect", () => setConnected(true));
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
      remoteDesktop?.disconnect();
    };
  }, [onUnavailable, sessionId]);

  return (
    <div
      aria-label="Full server browser desktop"
      className="network-capture-desktop-screen"
      ref={containerRef}
      role="application"
    >
      {!connected ? (
        <div className="network-capture-desktop-status" role="status">
          Connecting to the server browser…
        </div>
      ) : null}
    </div>
  );
}
