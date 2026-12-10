"use client";

import { useCallback, useEffect, useMemo, useState, useTransition } from "react";

import { LocalBrowserWindowViewer } from "@/components/local-browser-window-viewer";
import { NetworkCaptureDesktopViewer } from "@/components/network-capture-desktop-viewer";
import {
  getGameCatalogScrapeAction,
  getGameCatalogScrapesAction,
  setGameCatalogScrapeOptionsAction,
  startGameCatalogScrapeAction,
  stopGameCatalogScrapeAction,
} from "@/lib/actions";
import type {
  GameCatalogScrape,
  GameCatalogScrapeInput,
  GameCatalogScrapeStatus,
  GameCatalogScrapeSummary,
} from "@/lib/api";
import { formatDateTime } from "@/lib/format";

const DEFAULT_INPUT: GameCatalogScrapeInput = {
  url: "https://allspins.com/en/games/category/slots",
  games_container: "div#gamesList",
  game_item:
    "div.gameItemJs.group.relative.flex.h-full.cursor-pointer.flex-col.gap-1",
  title_selector: "p",
  auto_scroll: true,
  load_more: true,
  load_more_selector: "",
};

const INPUT_ID = "web-extraction-form";
/** Matches the API's limit, the same as network capture. */
const MAX_PARALLEL_EXTRACTIONS = 50;
const LIST_POLL_MS = 2_000;
const DETAIL_POLL_MS = 1_500;
const PAGE_SIZE = 10;

const ACTIVE_STATUSES: ReadonlySet<GameCatalogScrapeStatus> = new Set([
  "starting",
  "running",
]);

const STATUS_LABELS: Record<GameCatalogScrapeStatus, string> = {
  starting: "Starting",
  running: "Extracting",
  completed: "Completed",
  failed: "Failed",
  cancelled: "Cancelled",
};

function isActive(session: { status: GameCatalogScrapeStatus }): boolean {
  return ACTIVE_STATUSES.has(session.status);
}

/** Replaces or inserts a session, keeping the list newest first. */
function upsertSummary(
  sessions: GameCatalogScrapeSummary[],
  session: GameCatalogScrapeSummary,
): GameCatalogScrapeSummary[] {
  const others = sessions.filter((item) => item.id !== session.id);
  return [session, ...others].sort((a, b) =>
    b.created_at.localeCompare(a.created_at),
  );
}

function toSummary(session: GameCatalogScrape): GameCatalogScrapeSummary {
  const { titles, ...summary } = session;
  return { ...summary, value_count: titles.length };
}

function hostOf(url: string): string {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}

/**
 * Configure selectors and run up to 50 web extractions in parallel.
 *
 * Each run has its own server-side browser. The list shows every active and
 * recent run; the selected run shows its live browser (full desktop on
 * Linux, the local Chrome window on Windows), its values, and a download.
 */
export function GameCatalogScraper() {
  const [input, setInput] = useState(DEFAULT_INPUT);
  const [sessions, setSessions] = useState<GameCatalogScrapeSummary[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [selected, setSelected] = useState<GameCatalogScrape | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [stoppingIds, setStoppingIds] = useState<ReadonlySet<string>>(
    () => new Set(),
  );
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(0);
  const [isPending, startTransition] = useTransition();
  // Session whose live view disconnected, so the viewer is not reopened.
  const [desktopFallbackSessionId, setDesktopFallbackSessionId] = useState<
    string | null
  >(null);

  const activeSessions = sessions.filter(isActive);
  const atLimit = activeSessions.length >= MAX_PARALLEL_EXTRACTIONS;
  const selectedActive = selected !== null && isActive(selected);
  const showDesktop = Boolean(
    selectedActive &&
      selected?.desktop_available &&
      desktopFallbackSessionId !== selectedId,
  );
  const showLocalWindow = Boolean(
    selectedActive &&
      !showDesktop &&
      selected?.window_available &&
      desktopFallbackSessionId !== selectedId,
  );
  const markDesktopUnavailable = useCallback((id: string) => {
    setDesktopFallbackSessionId(id);
  }, []);

  const refreshList = useCallback(async () => {
    const result = await getGameCatalogScrapesAction();
    if (result.ok) {
      setSessions(result.sessions);
    } else {
      setError(result.error);
    }
  }, []);

  // Keep the run list current; cheap because it carries no values.
  useEffect(() => {
    let current = true;
    const poll = async () => {
      const result = await getGameCatalogScrapesAction();
      if (current && result.ok) {
        setSessions(result.sessions);
      }
    };
    void poll();
    const timer = window.setInterval(poll, LIST_POLL_MS);
    return () => {
      current = false;
      window.clearInterval(timer);
    };
  }, []);

  // Load the selected run in full, and keep polling it while it runs.
  useEffect(() => {
    if (!selectedId) {
      setSelected(null);
      return;
    }
    let current = true;
    let timer: number | null = null;
    const load = async () => {
      const result = await getGameCatalogScrapeAction(selectedId);
      if (!current) {
        return;
      }
      if (!result.ok) {
        setError(result.error);
        return;
      }
      setSelected(result.session);
      if (isActive(result.session)) {
        timer = window.setTimeout(load, DETAIL_POLL_MS);
      }
    };
    void load();
    return () => {
      current = false;
      if (timer !== null) {
        window.clearTimeout(timer);
      }
    };
  }, [selectedId]);

  const updateInput = (
    field: Exclude<keyof GameCatalogScrapeInput, "auto_scroll" | "load_more">,
    value: string,
  ) => {
    setInput((current) => ({ ...current, [field]: value }));
  };

  const [togglingOption, setTogglingOption] = useState(false);
  const toggleOption = async (
    session: GameCatalogScrape,
    option: "auto_scroll" | "load_more",
  ) => {
    const change = { [option]: !session[option] };
    setTogglingOption(true);
    // Show the new state right away; the next poll confirms it.
    setSelected({ ...session, ...change });
    const result = await setGameCatalogScrapeOptionsAction(session.id, change);
    setTogglingOption(false);
    if (!result.ok) {
      setSelected({ ...session });
      setError(result.error);
      return;
    }
    setSessions((current) =>
      current.map((item) =>
        item.id === session.id ? { ...item, ...change } : item,
      ),
    );
  };

  const start = () => {
    setError(null);
    startTransition(async () => {
      const result = await startGameCatalogScrapeAction(input);
      if (!result.ok) {
        setError(result.error);
        return;
      }
      setSessions((current) => upsertSummary(current, toSummary(result.session)));
      setSelected(result.session);
      setSelectedId(result.session.id);
      setPage(0);
    });
  };

  const stop = async (sessionId: string) => {
    setStoppingIds((current) => new Set(current).add(sessionId));
    const result = await stopGameCatalogScrapeAction(sessionId);
    setStoppingIds((current) => {
      const next = new Set(current);
      next.delete(sessionId);
      return next;
    });
    if (!result.ok) {
      setError(result.error);
      return;
    }
    await refreshList();
    if (sessionId === selectedId) {
      const latest = await getGameCatalogScrapeAction(sessionId);
      if (latest.ok) {
        setSelected(latest.session);
      }
    }
  };

  const stopAll = () => {
    setError(null);
    void Promise.all(
      activeSessions
        .filter((session) => !stoppingIds.has(session.id))
        .map((session) => stop(session.id)),
    );
  };

  const downloadTitles = () => {
    if (!selected || selected.titles.length === 0) {
      return;
    }
    const blob = new Blob([selected.titles.join(",")], {
      type: "text/plain;charset=utf-8",
    });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `extracted_data_${hostOf(selected.url)}_${selected.id.slice(0, 8)}.txt`;
    anchor.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1_000);
  };

  const filteredSessions = useMemo(() => {
    const query = search.trim().toLowerCase();
    if (!query) {
      return sessions;
    }
    return sessions.filter(
      (session) =>
        session.url.toLowerCase().includes(query) ||
        session.id.includes(query) ||
        session.status.includes(query),
    );
  }, [search, sessions]);
  const pageCount = Math.max(1, Math.ceil(filteredSessions.length / PAGE_SIZE));
  const currentPage = Math.min(page, pageCount - 1);
  const visibleSessions = filteredSessions.slice(
    currentPage * PAGE_SIZE,
    (currentPage + 1) * PAGE_SIZE,
  );

  return (
    <>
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
                Up to {MAX_PARALLEL_EXTRACTIONS} extractions run in parallel,
                each in its own browser, and keep searching until stopped.{" "}
                {activeSessions.length} of {MAX_PARALLEL_EXTRACTIONS} running.
              </p>
            </div>
            <div className="page-actions">
              <button
                className="button button-primary"
                disabled={isPending || atLimit}
                form={INPUT_ID}
                type="submit"
              >
                {isPending
                  ? "Starting…"
                  : atLimit
                    ? `${MAX_PARALLEL_EXTRACTIONS} running`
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
                  disabled={isPending}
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
                  disabled={isPending}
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
                  disabled={isPending}
                  id="game-item"
                  maxLength={500}
                  onChange={(event) =>
                    updateInput("game_item", event.target.value)
                  }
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
                  disabled={isPending}
                  id="title-selector"
                  maxLength={500}
                  onChange={(event) =>
                    updateInput("title_selector", event.target.value)
                  }
                  required
                  value={input.title_selector}
                />
              </div>
              <div className="form-field">
                <label className="form-label" htmlFor="load-more-selector">
                  Load more button CSS selector (optional)
                </label>
                <input
                  className="input"
                  disabled={isPending || !input.load_more}
                  id="load-more-selector"
                  maxLength={500}
                  onChange={(event) =>
                    updateInput("load_more_selector", event.target.value)
                  }
                  placeholder="Detect “Load more” / “Show more” automatically"
                  value={input.load_more_selector}
                />
              </div>
            </div>
            <label className="ocr-toggle-cell">
              <input
                checked={input.auto_scroll}
                disabled={isPending}
                onChange={(event) =>
                  setInput((current) => ({
                    ...current,
                    auto_scroll: event.target.checked,
                  }))
                }
                type="checkbox"
              />
              <span>
                Automatic scrolling (turn off to scroll the live browser
                yourself; can be changed while a run is active)
              </span>
            </label>
            <label className="ocr-toggle-cell">
              <input
                checked={input.load_more}
                disabled={isPending}
                onChange={(event) =>
                  setInput((current) => ({
                    ...current,
                    load_more: event.target.checked,
                  }))
                }
                type="checkbox"
              />
              <span>
                Click the load more button when no new items appear (can be
                changed while a run is active)
              </span>
            </label>
            <p className="form-hint">
              Change the URL or selectors and press Start again to run another
              extraction alongside the ones already running.
            </p>
          </div>
        </form>
      </section>

      {sessions.length > 0 ? (
        <section aria-label="Web extractions" className="card">
          <div className="card-header">
            <div className="card-title-group">
              <h2 className="card-title">Extractions</h2>
              <p className="card-subtitle">
                {activeSessions.length} running · {sessions.length} in total
              </p>
            </div>
            {activeSessions.length > 1 ? (
              <div className="page-actions">
                <button
                  className="button button-danger"
                  onClick={stopAll}
                  type="button"
                >
                  Stop all
                </button>
              </div>
            ) : null}
          </div>
          <div className="network-capture-filters">
            <label className="network-capture-filter">
              <span className="form-label">Search</span>
              <input
                className="input"
                onChange={(event) => {
                  setSearch(event.target.value);
                  setPage(0);
                }}
                placeholder="URL, status, or run ID"
                type="search"
                value={search}
              />
            </label>
          </div>
          <div className="table-wrap">
            {visibleSessions.length > 0 ? (
              <table className="data-table">
                <thead>
                  <tr>
                    <th scope="col">Page</th>
                    <th scope="col">Started</th>
                    <th scope="col">Status</th>
                    <th scope="col">Values</th>
                    <th className="table-actions" scope="col">
                      Action
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {visibleSessions.map((session) => {
                    const stopping = stoppingIds.has(session.id);
                    return (
                      <tr
                        aria-selected={session.id === selectedId}
                        key={session.id}
                      >
                        <td title={session.url}>{hostOf(session.url)}</td>
                        <td>{formatDateTime(session.created_at)}</td>
                        <td title={session.warning ?? undefined}>
                          {stopping
                            ? "Stopping…"
                            : isActive(session) && session.warning
                              ? "Waiting for page"
                              : isActive(session) && !session.auto_scroll
                                ? "Extracting (manual scroll)"
                                : STATUS_LABELS[session.status]}
                        </td>
                        <td>{session.value_count}</td>
                        <td className="table-actions">
                          <button
                            className="button button-sm button-primary"
                            disabled={session.id === selectedId}
                            onClick={() => setSelectedId(session.id)}
                            type="button"
                          >
                            {session.id === selectedId ? "Viewing" : "View"}
                          </button>
                          {isActive(session) ? (
                            <button
                              className="button button-sm button-danger"
                              disabled={stopping}
                              onClick={() => void stop(session.id)}
                              type="button"
                            >
                              {stopping ? "Stopping…" : "Stop"}
                            </button>
                          ) : null}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            ) : (
              <p className="form-hint">No extractions match this search.</p>
            )}
          </div>
          {pageCount > 1 ? (
            <div className="page-actions">
              <button
                className="button button-sm"
                disabled={currentPage === 0}
                onClick={() => setPage(currentPage - 1)}
                type="button"
              >
                Previous
              </button>
              <span className="form-hint">
                Page {currentPage + 1} of {pageCount}
              </span>
              <button
                className="button button-sm"
                disabled={currentPage >= pageCount - 1}
                onClick={() => setPage(currentPage + 1)}
                type="button"
              >
                Next
              </button>
            </div>
          ) : null}
        </section>
      ) : null}

      {selected ? (
        <section aria-label="Selected extraction" className="card">
          <div className="card-header">
            <div className="card-title-group">
              <h2 className="card-title">{hostOf(selected.url)}</h2>
              <p className="card-subtitle" title={selected.url}>
                {selected.url}
              </p>
            </div>
            <div className="page-actions">
              {selectedActive ? (
                <div className="ocr-toggle-cell">
                  <button
                    aria-checked={selected.auto_scroll}
                    aria-label="Automatic scrolling"
                    className="toggle"
                    disabled={togglingOption}
                    onClick={() => void toggleOption(selected, "auto_scroll")}
                    role="switch"
                    type="button"
                  >
                    <span className="toggle-thumb" />
                  </button>
                  <span>
                    Auto-scroll {selected.auto_scroll ? "on" : "off"}
                  </span>
                </div>
              ) : null}
              {selectedActive ? (
                <div
                  className="ocr-toggle-cell"
                  title={
                    selected.load_more_selector
                      ? `Button: ${selected.load_more_selector}`
                      : "Detects “Load more” / “Show more” buttons"
                  }
                >
                  <button
                    aria-checked={selected.load_more}
                    aria-label="Click load more button"
                    className="toggle"
                    disabled={togglingOption}
                    onClick={() => void toggleOption(selected, "load_more")}
                    role="switch"
                    type="button"
                  >
                    <span className="toggle-thumb" />
                  </button>
                  <span>Load more {selected.load_more ? "on" : "off"}</span>
                </div>
              ) : null}
              {selected.titles.length > 0 ? (
                <button
                  className="button button-sm"
                  onClick={downloadTitles}
                  type="button"
                >
                  Download .txt
                </button>
              ) : null}
              {selectedActive ? (
                <button
                  className="button button-danger"
                  disabled={stoppingIds.has(selected.id)}
                  onClick={() => void stop(selected.id)}
                  type="button"
                >
                  {stoppingIds.has(selected.id)
                    ? "Stopping…"
                    : "Stop extraction"}
                </button>
              ) : null}
            </div>
          </div>
          <div className="card-body">
            <p aria-live="polite" className="catalog-scrape-status">
              <span className="badge badge-accent">
                {STATUS_LABELS[selected.status]}
              </span>
              {selectedActive
                ? selected.auto_scroll
                  ? `${selected.titles.length} values found so far. Keeps searching until you press Stop extraction.`
                  : `${selected.titles.length} values found so far. Automatic scrolling is off: scroll the live browser to load more.`
                : selected.status === "completed"
                  ? `${selected.titles.length} values extracted`
                  : (selected.error ?? "The extraction was stopped.")}
            </p>
            {selected.notice ? (
              <p className="form-hint" role="status">
                {selected.notice}
              </p>
            ) : null}
            {selectedActive && selected.warning ? (
              <p className="roi-editor-warning" role="status">
                {selected.warning}
              </p>
            ) : null}

            {showDesktop ? (
              <figure className="capture-screen-browser">
                <NetworkCaptureDesktopViewer
                  desktopPath="/web-extraction-desktop"
                  key={selected.id}
                  onUnavailable={markDesktopUnavailable}
                  sessionId={selected.id}
                  sizeStorageKey="web-extraction-desktop-width"
                />
                <figcaption>
                  Full server browser view. Use Chrome&apos;s window controls
                  and interact directly with the remote browser; scrolling
                  here can change what the extraction sees.
                </figcaption>
              </figure>
            ) : showLocalWindow ? (
              <figure className="capture-screen-browser">
                <LocalBrowserWindowViewer
                  key={selected.id}
                  onUnavailable={markDesktopUnavailable}
                  sessionId={selected.id}
                />
                <figcaption>
                  Live view of the Chrome window on this machine. Click,
                  scroll, and type here to use the browser, including its
                  address bar and window buttons; scrolling can change what
                  the extraction sees.
                </figcaption>
              </figure>
            ) : selectedActive && desktopFallbackSessionId === selected.id ? (
              <p className="form-hint" role="status">
                The live browser view disconnected. The extraction keeps
                running on the server.
              </p>
            ) : null}

            {selected.titles.length > 0 ? (
              <>
                <div className="catalog-results-header">
                  <h3 className="card-title">
                    {selectedActive ? "Values found so far" : "Extracted values"}
                  </h3>
                </div>
                <ol className="catalog-title-list">
                  {selected.titles.map((title, index) => (
                    <li key={`${index}-${title}`}>{title}</li>
                  ))}
                </ol>
              </>
            ) : null}
          </div>
        </section>
      ) : null}
    </>
  );
}
