"use client";

import { useCallback, useEffect, useState, useTransition } from "react";

import { LocalBrowserWindowViewer } from "@/components/local-browser-window-viewer";
import { NetworkCaptureDesktopViewer } from "@/components/network-capture-desktop-viewer";
import {
  getGameCatalogScrapeAction,
  startGameCatalogScrapeAction,
  stopGameCatalogScrapeAction,
} from "@/lib/actions";
import type {
  GameCatalogScrape,
  GameCatalogScrapeInput,
  GameCatalogScrapeStatus,
} from "@/lib/api";

const DEFAULT_INPUT: GameCatalogScrapeInput = {
  url: "https://allspins.com/en/games/category/slots",
  games_container: "div#gamesList",
  game_item:
    "div.gameItemJs.group.relative.flex.h-full.cursor-pointer.flex-col.gap-1",
  title_selector: "p",
};

const INPUT_ID = "web-extraction-form";

const ACTIVE_STATUSES: ReadonlySet<GameCatalogScrapeStatus> = new Set([
  "starting",
  "running",
]);

/**
 * Configure selectors, run an extraction, and download the selected text.
 */
export function GameCatalogScraper() {
  const [input, setInput] = useState(DEFAULT_INPUT);
  const [session, setSession] = useState<GameCatalogScrape | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [isPending, startTransition] = useTransition();
  const [isStopping, startStopping] = useTransition();
  const sessionId = session?.id ?? null;
  const active = session !== null && ACTIVE_STATUSES.has(session.status);
  // Session whose live view disconnected, so the viewer is not reopened.
  const [desktopFallbackSessionId, setDesktopFallbackSessionId] = useState<
    string | null
  >(null);
  const showDesktop = Boolean(
    active &&
      session?.desktop_available &&
      desktopFallbackSessionId !== sessionId,
  );
  const showLocalWindow = Boolean(
    active &&
      !showDesktop &&
      session?.window_available &&
      desktopFallbackSessionId !== sessionId,
  );
  const markDesktopUnavailable = useCallback((id: string) => {
    setDesktopFallbackSessionId(id);
  }, []);

  const updateInput = (field: keyof GameCatalogScrapeInput, value: string) => {
    setInput((current) => ({ ...current, [field]: value }));
  };

  useEffect(() => {
    if (!sessionId || !active) {
      return;
    }

    let current = true;
    const poll = async () => {
      const result = await getGameCatalogScrapeAction(sessionId);
      if (!current) {
        return;
      }
      if (!result.ok) {
        setError(result.error);
        return;
      }
      setError(null);
      setSession(result.session);
    };

    const timer = window.setInterval(poll, 1_500);
    return () => {
      current = false;
      window.clearInterval(timer);
    };
  }, [active, sessionId]);

  const start = () => {
    setError(null);
    startTransition(async () => {
      const result = await startGameCatalogScrapeAction(input);
      if (!result.ok) {
        setError(result.error);
        return;
      }
      setSession(result.session);
    });
  };

  const stop = () => {
    if (!sessionId) {
      return;
    }
    startStopping(async () => {
      const result = await stopGameCatalogScrapeAction(sessionId);
      if (!result.ok) {
        setError(result.error);
        return;
      }
      const latest = await getGameCatalogScrapeAction(sessionId);
      if (!latest.ok) {
        setError(latest.error);
        return;
      }
      setSession(latest.session);
    });
  };

  const downloadTitles = () => {
    if (!session || session.titles.length === 0) {
      return;
    }

    const blob = new Blob([session.titles.join(",")], {
      type: "text/plain;charset=utf-8",
    });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = "extracted_data.txt";
    anchor.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1_000);
  };

  return (
    <section aria-label="Web data extraction" className="card">
      <form
        id={INPUT_ID}
        onSubmit={(event) => {
          event.preventDefault();
          start();
        }}
      >
        <div className="card-header">
          <div className="card-title-group">
            <h2 className="card-title">Extraction settings</h2>
            <p className="card-subtitle">
              The full Chrome window is mirrored here while a run is active:
              a private server desktop on Linux, or the Chrome window on
              this machine when running locally on Windows.
            </p>
          </div>
          <div className="page-actions">
            {active ? (
              <button
                className="button button-danger"
                disabled={isPending || isStopping}
                onClick={stop}
                type="button"
              >
                {isStopping ? "Stopping…" : "Stop extraction"}
              </button>
            ) : null}
            <button
              className="button button-primary"
              disabled={active || isPending}
              form={INPUT_ID}
              type="submit"
            >
              {isPending
                ? "Starting…"
                : active
                  ? "Extracting…"
                  : "Start extraction"}
            </button>
          </div>
        </div>

        <div className="card-body">
          {error ? (
            <p className="form-error" role="alert">
              {error}
            </p>
          ) : null}

          <div className="catalog-config-grid">
            <div className="form-field">
              <label className="form-label" htmlFor="extraction-url">
                Page URL
              </label>
              <input
                autoComplete="url"
                className="input"
                disabled={active || isPending}
                id="extraction-url"
                maxLength={2048}
                onChange={(event) => updateInput("url", event.target.value)}
                required
                type="url"
                value={input.url}
              />
            </div>
            <div className="form-field">
              <label className="form-label" htmlFor="games-container">
                Container CSS selector
              </label>
              <input
                className="input"
                disabled={active || isPending}
                id="games-container"
                maxLength={500}
                onChange={(event) =>
                  updateInput("games_container", event.target.value)
                }
                required
                value={input.games_container}
              />
            </div>
            <div className="form-field">
              <label className="form-label" htmlFor="game-item">
                Item CSS selector
              </label>
              <input
                className="input"
                disabled={active || isPending}
                id="game-item"
                maxLength={500}
                onChange={(event) => updateInput("game_item", event.target.value)}
                required
                value={input.game_item}
              />
            </div>
            <div className="form-field">
              <label className="form-label" htmlFor="title-selector">
                Text CSS selector
              </label>
              <input
                className="input"
                disabled={active || isPending}
                id="title-selector"
                maxLength={500}
                onChange={(event) =>
                  updateInput("title_selector", event.target.value)
                }
                required
                value={input.title_selector}
              />
            </div>
          </div>

          {session ? (
            <>
              <p aria-live="polite" className="catalog-scrape-status">
                <span className="badge badge-accent">
                  {session.status === "starting"
                    ? "Starting"
                    : session.status === "running"
                      ? "Extracting"
                      : session.status}
                </span>
                {ACTIVE_STATUSES.has(session.status)
                  ? `${session.titles.length} values found so far. Keeps searching until you press Stop extraction.`
                  : session.status === "completed"
                    ? `${session.titles.length} values extracted`
                    : session.error ?? "The extraction was stopped."}
              </p>

              {showDesktop && sessionId ? (
                <figure className="capture-screen-browser">
                  <NetworkCaptureDesktopViewer
                    desktopPath="/web-extraction-desktop"
                    key={sessionId}
                    onUnavailable={markDesktopUnavailable}
                    sessionId={sessionId}
                    sizeStorageKey="web-extraction-desktop-width"
                  />
                  <figcaption>
                    Full server browser view. Use Chrome&apos;s window
                    controls and interact directly with the remote browser;
                    scrolling here can change what the extraction sees.
                  </figcaption>
                </figure>
              ) : showLocalWindow && sessionId ? (
                <figure className="capture-screen-browser">
                  <LocalBrowserWindowViewer
                    key={sessionId}
                    onUnavailable={markDesktopUnavailable}
                    sessionId={sessionId}
                  />
                  <figcaption>
                    Live view of the Chrome window on this machine. Click,
                    scroll, and type here to use the browser, including its
                    address bar and window buttons; scrolling can change what
                    the extraction sees.
                  </figcaption>
                </figure>
              ) : active && desktopFallbackSessionId === sessionId ? (
                <p className="form-hint" role="status">
                  The live browser view disconnected. The extraction keeps
                  running on the server.
                </p>
              ) : null}

              {(active || session.status === "completed") &&
              session.titles.length > 0 ? (
                <>
                  <div className="catalog-results-header">
                    <h3 className="card-title">
                      {active ? "Values found so far" : "Extracted values"}
                    </h3>
                    <button
                      className="button button-sm"
                      onClick={downloadTitles}
                      type="button"
                    >
                      Download .txt
                    </button>
                  </div>
                  <ol className="catalog-title-list">
                    {session.titles.map((title, index) => (
                      <li key={`${index}-${title}`}>{title}</li>
                    ))}
                  </ol>
                </>
              ) : null}
            </>
          ) : (
            <p className="form-hint">
              Enter a public page URL and CSS selectors to extract matching
              text.
            </p>
          )}
        </div>
      </form>
    </section>
  );
}
