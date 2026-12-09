"use client";

/* eslint-disable @next/next/no-img-element */

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  useTransition,
  type CSSProperties,
  type KeyboardEvent,
  type MouseEvent,
} from "react";

import { Modal } from "@/components/modal";
import { NetworkCaptureDesktopViewer } from "@/components/network-capture-desktop-viewer";
import {
  deleteNetworkCaptureLogsAction,
  deleteNetworkCaptureCatalogGameAction,
  deleteNetworkCaptureHistoryAction,
  getNetworkCaptureSessionAction,
  importNetworkCaptureCatalogAction,
  startNetworkCaptureAction,
  stopNetworkCaptureAction,
  updateNetworkCaptureCatalogGameUrlAction,
} from "@/lib/actions";
import type {
  CaptureConfig,
  NetworkCaptureCatalogCsvInput,
  NetworkCaptureCatalogGame,
  NetworkCaptureInput,
  NetworkCaptureSession,
  ScreenshotCaptureInput,
} from "@/lib/api";
import { formatDateTime } from "@/lib/format";

interface NetworkCaptureWorkspaceProps {
  initialCatalogGames: NetworkCaptureCatalogGame[];
  captureConfig: CaptureConfig;
  initialSessions: NetworkCaptureSession[];
  sessionsError: string | null;
}

const ACTIVE_STATUSES = new Set(["starting", "running"]);
const STATUS_POLL_MS = 1500;
const SAVED_SESSION_STATUSES = ["starting", "running", "stopped", "failed"];

interface ImportedGame {
  id: number;
  name: string;
  providerName: string;
  url: string;
}

interface CsvGameRow {
  name: string;
  providerName: string;
  url: string;
}

interface GameDeletionTarget {
  id: number;
  name: string;
}

interface HistoryDeletionTarget {
  scope: "session" | "game" | "all";
  operation: "logs" | "history";
  name: string;
  sessionIds: string[];
}

function parseGamesCsv(csv: string): CsvGameRow[] {
  const rows: string[][] = [];
  let row: string[] = [];
  let value = "";
  let quoted = false;

  for (let index = 0; index < csv.length; index += 1) {
    const character = csv[index];
    if (quoted) {
      if (character === '"' && csv[index + 1] === '"') {
        value += '"';
        index += 1;
      } else if (character === '"') {
        quoted = false;
      } else {
        value += character;
      }
    } else if (character === '"' && value.length === 0) {
      quoted = true;
    } else if (character === ",") {
      row.push(value.trim());
      value = "";
    } else if (character === "\n" || character === "\r") {
      if (character === "\r" && csv[index + 1] === "\n") {
        index += 1;
      }
      row.push(value.trim());
      if (row.some((cell) => cell.length > 0)) {
        rows.push(row);
      }
      row = [];
      value = "";
    } else {
      value += character;
    }
  }
  if (quoted) {
    throw new Error("The CSV has an unclosed quoted field.");
  }
  row.push(value.trim());
  if (row.some((cell) => cell.length > 0)) {
    rows.push(row);
  }
  if (rows.length < 2) {
    throw new Error("The CSV must include a header and at least one game.");
  }

  const headers = rows[0].map((header, index) =>
    (index === 0 ? header.replace(/^\uFEFF/, "") : header)
      .trim()
      .toLowerCase(),
  );
  const nameIndex = headers.indexOf("game_name");
  const providerIndex = headers.indexOf("provider");
  const urlIndex = headers.indexOf("url");
  if (nameIndex < 0 || providerIndex < 0 || urlIndex < 0) {
    throw new Error(
      "The CSV must contain game_name, provider, and url columns.",
    );
  }

  return rows.slice(1).map((cells, index) => {
    const name = cells[nameIndex] ?? "";
    const providerName = cells[providerIndex] ?? "";
    const url = cells[urlIndex] ?? "";
    let parsedUrl: URL;
    try {
      parsedUrl = new URL(url);
    } catch {
      throw new Error(`The game URL on CSV row ${index + 2} is invalid.`);
    }
    if (
      !name ||
      !providerName ||
      !["http:", "https:"].includes(parsedUrl.protocol) ||
      parsedUrl.username ||
      parsedUrl.password
    ) {
      throw new Error(
        `CSV row ${index + 2} needs a game name, provider, and credential-free HTTP(S) URL.`,
      );
    }
    return { name, providerName, url };
  });
}

function upsertSession(
  current: NetworkCaptureSession[],
  session: NetworkCaptureSession,
): NetworkCaptureSession[] {
  return [
    session,
    ...current.filter((item) => item.id !== session.id),
  ].sort(
    (left, right) =>
      new Date(right.created_at).getTime() -
      new Date(left.created_at).getTime(),
  );
}

function getPreviewImageBounds(viewport: HTMLDivElement): DOMRect | null {
  const image = viewport.querySelector("img");
  return image ? image.getBoundingClientRect() : null;
}

function statusLabel(session: NetworkCaptureSession): string {
  switch (session.status) {
    case "starting":
      return "Opening game in the server browser…";
    case "running":
      return "Recording network traffic";
    case "stopped":
      return "Capture stopped";
    case "failed":
      return session.error ?? "Capture failed";
  }
}

/**
 * Starts interactive, server-side game sessions and provides their saved logs.
 */
export function NetworkCaptureWorkspace({
  initialCatalogGames,
  captureConfig,
  initialSessions,
  sessionsError,
}: NetworkCaptureWorkspaceProps) {
  const [sessions, setSessions] = useState(initialSessions);
  const [csvGames, setCsvGames] = useState<ImportedGame[]>(() =>
    initialCatalogGames.map((game) => ({
      id: game.id,
      name: game.name,
      providerName: game.provider_name,
      url: game.url,
    })),
  );
  const [catalogSearch, setCatalogSearch] = useState("");
  const [catalogProviderFilter, setCatalogProviderFilter] = useState("all");
  const [catalogPage, setCatalogPage] = useState(0);
  const [catalogPageSize, setCatalogPageSize] = useState(10);
  const [catalogImportSummary, setCatalogImportSummary] = useState("");
  const [isImporting, setIsImporting] = useState(false);
  const [editingGameId, setEditingGameId] = useState<number | null>(null);
  const [editingUrl, setEditingUrl] = useState("");
  const [updatingGameId, setUpdatingGameId] = useState<number | null>(null);
  const [gameDeletionTarget, setGameDeletionTarget] =
    useState<GameDeletionTarget | null>(null);
  const [gameDeletionError, setGameDeletionError] = useState<string | null>(
    null,
  );
  const [isDeletingGame, setIsDeletingGame] = useState(false);
  const [activeSearch, setActiveSearch] = useState("");
  const [activeSort, setActiveSort] = useState<"newest" | "oldest">("newest");
  const [activePage, setActivePage] = useState(0);
  const [activePageSize, setActivePageSize] = useState(10);
  const [selectedSessionId, setSelectedSessionId] = useState(
    initialSessions.find((session) => ACTIVE_STATUSES.has(session.status))?.id ??
      null,
  );
  const [savedSessionSearch, setSavedSessionSearch] = useState("");
  const [savedGameFilter, setSavedGameFilter] = useState("all");
  const [savedStatusFilter, setSavedStatusFilter] = useState("all");
  const [savedPage, setSavedPage] = useState(0);
  const [savedPageSize, setSavedPageSize] = useState(10);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [desktopFallbackSessionId, setDesktopFallbackSessionId] = useState<
    string | null
  >(null);
  const [error, setError] = useState<string | null>(sessionsError);
  const [deletionTarget, setDeletionTarget] =
    useState<HistoryDeletionTarget | null>(null);
  const [deletionError, setDeletionError] = useState<string | null>(null);
  const [isDeleting, startDeleting] = useTransition();
  const [isStarting, setIsStarting] = useState(false);
  const [isStopping, setIsStopping] = useState(false);
  const previewViewportRef = useRef<HTMLDivElement>(null);
  const previewObjectUrlRef = useRef<string | null>(null);
  const streamSocketRef = useRef<WebSocket | null>(null);
  const inputSequenceRef = useRef(0);
  const sessionsRef = useRef(sessions);
  sessionsRef.current = sessions;
  const lifecycleGenerationRef = useRef(0);

  const selectedSession =
    sessions.find((session) => session.id === selectedSessionId) ?? null;
  const isActive = selectedSession
    ? ACTIVE_STATUSES.has(selectedSession.status)
    : false;
  const showDesktop = Boolean(
    selectedSession?.desktop_available &&
      desktopFallbackSessionId !== selectedSessionId,
  );
  const markDesktopUnavailable = useCallback((sessionId: string) => {
    setDesktopFallbackSessionId(sessionId);
  }, []);

  useEffect(() => {
    const generation = ++lifecycleGenerationRef.current;
    return () => {
      // Ignore React Strict Mode's development-only effect replay.
      window.setTimeout(() => {
        if (lifecycleGenerationRef.current !== generation) {
          return;
        }
        for (const session of sessionsRef.current) {
          if (ACTIVE_STATUSES.has(session.status)) {
            void stopNetworkCaptureAction(session.id);
          }
        }
      }, 0);
    };
  }, []);

  const refreshSessions = useCallback(async () => {
    const activeSessionIds = sessionsRef.current
      .filter((session) => ACTIVE_STATUSES.has(session.status))
      .map((session) => session.id);
    if (activeSessionIds.length === 0) {
      return;
    }
    const results = await Promise.all(
      activeSessionIds.map((sessionId) =>
        getNetworkCaptureSessionAction(sessionId),
      ),
    );
    const updates: NetworkCaptureSession[] = [];
    let refreshError: string | null = null;
    for (const result of results) {
      if (result.ok) {
        updates.push(result.session);
      } else {
        refreshError = result.error;
      }
    }
    setError(refreshError);
    setSessions((current) =>
      updates.reduce(
        (updated, session) => upsertSession(updated, session),
        current,
      ),
    );
  }, []);

  const hasActiveSessions = sessions.some((session) =>
    ACTIVE_STATUSES.has(session.status),
  );
  useEffect(() => {
    if (!hasActiveSessions) {
      return;
    }
    const interval = window.setInterval(() => {
      void refreshSessions();
    }, STATUS_POLL_MS);
    return () => window.clearInterval(interval);
  }, [hasActiveSessions, refreshSessions]);

  useEffect(() => {
    const releasePreview = () => {
      if (previewObjectUrlRef.current) {
        URL.revokeObjectURL(previewObjectUrlRef.current);
        previewObjectUrlRef.current = null;
      }
    };
    const clearPreview = () => {
      releasePreview();
      setPreviewUrl(null);
    };

    if (!selectedSessionId || !isActive || showDesktop) {
      clearPreview();
      return;
    }

    clearPreview();
    let disposed = false;
    let reconnectTimer: number | null = null;
    let socket: WebSocket | null = null;

    const connect = () => {
      if (disposed) {
        return;
      }
      const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
      socket = new WebSocket(
        `${protocol}//${window.location.host}/network-capture-preview/${encodeURIComponent(selectedSessionId)}/stream`,
      );
      socket.binaryType = "blob";
      streamSocketRef.current = socket;

      socket.onmessage = (event: MessageEvent<string | Blob>) => {
        if (typeof event.data === "string") {
          try {
            const message = JSON.parse(event.data) as {
              type?: string;
              ok?: boolean;
              error?: string;
            };
            if (message.type === "input_result" && message.ok === false) {
              setError(`Could not forward game input: ${message.error ?? "Unknown error"}`);
            } else if (message.type === "error") {
              setError(message.error ?? "The live game connection returned an error.");
            }
          } catch (messageError) {
            setError(
              messageError instanceof Error
                ? `Could not read the live game response: ${messageError.message}`
                : "Could not read the live game response.",
            );
          }
          return;
        }

        if (previewObjectUrlRef.current) {
          URL.revokeObjectURL(previewObjectUrlRef.current);
        }
        const nextUrl = URL.createObjectURL(event.data);
        previewObjectUrlRef.current = nextUrl;
        setPreviewUrl(nextUrl);
      };

      socket.onerror = () => {
        setError("Could not connect to the live game preview.");
      };
      socket.onclose = (event) => {
        if (streamSocketRef.current === socket) {
          streamSocketRef.current = null;
        }
        if (disposed) {
          return;
        }
        clearPreview();
        if (event.code === 1000 || event.code === 4404 || event.code === 4409) {
          return;
        }
        setError("The live preview connection was interrupted. Reconnecting…");
        reconnectTimer = window.setTimeout(connect, 1000);
      };
    };

    connect();
    return () => {
      disposed = true;
      if (reconnectTimer !== null) {
        window.clearTimeout(reconnectTimer);
      }
      if (streamSocketRef.current === socket) {
        streamSocketRef.current = null;
      }
      socket?.close(1000);
      releasePreview();
    };
  }, [isActive, selectedSessionId, showDesktop]);

  const start = async (input: NetworkCaptureInput) => {
    setError(null);
    setIsStarting(true);
    try {
      const result = await startNetworkCaptureAction(input);
      if (!result.ok) {
        setError(result.error);
        return;
      }
      viewSession(result.session.id);
      setSessions((current) => upsertSession(current, result.session));
    } catch (startError) {
      setError(
        startError instanceof Error
          ? startError.message
          : "Could not start the network capture.",
      );
    } finally {
      setIsStarting(false);
    }
  };

  const importCsvFile = async (file: File) => {
    setIsImporting(true);
    setCatalogImportSummary("");
    setError(null);
    try {
      const imported = parseGamesCsv(await file.text());
      const result = await importNetworkCaptureCatalogAction(
        imported.map((game): NetworkCaptureCatalogCsvInput => ({
          name: game.name,
          provider_name: game.providerName,
          url: game.url,
        })),
      );
      if (!result.ok) {
        setError(result.error);
        return;
      }

      const persistedGames = result.games.map((game) => ({
        id: game.id,
        name: game.name,
        providerName: game.provider_name,
        url: game.url,
      }));
      setCsvGames((current) => {
        const byId = new Map(current.map((game) => [game.id, game]));
        persistedGames.forEach((game) => byId.set(game.id, game));
        return Array.from(byId.values()).sort(
          (left, right) =>
            left.providerName.localeCompare(right.providerName) ||
            left.name.localeCompare(right.name),
        );
      });
      setCatalogImportSummary(
        `CSV saved to the network capture catalog: ${result.created} created, ${result.updated} URL updates, ${result.unchanged} unchanged.`,
      );
      setCatalogPage(0);
    } catch (importError) {
      setError(
        importError instanceof Error
          ? importError.message
          : "Could not import the selected games CSV.",
      );
    } finally {
      setIsImporting(false);
    }
  };

  const saveGameUrl = async (gameId: number) => {
    setUpdatingGameId(gameId);
    setError(null);
    try {
      const result = await updateNetworkCaptureCatalogGameUrlAction(
        gameId,
        editingUrl,
      );
      if (!result.ok) {
        setError(result.error);
        return;
      }
      setCsvGames((current) =>
        current.map((game) =>
          game.id === gameId ? { ...game, url: result.url } : game,
        ),
      );
      setEditingGameId(null);
      setEditingUrl("");
    } catch (updateError) {
      setError(
        updateError instanceof Error
          ? updateError.message
          : "Could not update the game URL.",
      );
    } finally {
      setUpdatingGameId(null);
    }
  };

  const deleteCatalogGame = async () => {
    if (!gameDeletionTarget) {
      return;
    }
    setIsDeletingGame(true);
    setGameDeletionError(null);
    try {
      const result = await deleteNetworkCaptureCatalogGameAction(
        gameDeletionTarget.id,
      );
      if (!result.ok) {
        setGameDeletionError(result.error);
        return;
      }
      setCsvGames((current) =>
        current.filter((game) => game.id !== gameDeletionTarget.id),
      );
      setGameDeletionTarget(null);
    } catch (deleteError) {
      setGameDeletionError(
        deleteError instanceof Error
          ? deleteError.message
          : "Could not delete the game.",
      );
    } finally {
      setIsDeletingGame(false);
    }
  };

  const stop = async () => {
    if (!selectedSession || !isActive) {
      return;
    }
    setIsStopping(true);
    setError(null);
    try {
      const result = await stopNetworkCaptureAction(selectedSession.id);
      if (!result.ok) {
        const currentSession = await getNetworkCaptureSessionAction(
          selectedSession.id,
        );
        if (
          currentSession.ok &&
          !ACTIVE_STATUSES.has(currentSession.session.status)
        ) {
          setSessions((current) =>
            upsertSession(current, currentSession.session),
          );
          setSelectedSessionId(null);
          return;
        }
        setError(result.error);
        return;
      }
      const stoppedSession = await getNetworkCaptureSessionAction(
        selectedSession.id,
      );
      if (stoppedSession.ok) {
        setSessions((current) =>
          upsertSession(current, stoppedSession.session),
        );
      } else {
        setError(stoppedSession.error);
      }
      setSelectedSessionId(null);
    } catch (stopError) {
      setError(
        stopError instanceof Error
          ? stopError.message
          : "Could not stop the network capture.",
      );
    } finally {
      setIsStopping(false);
    }
  };

  const confirmDeletion = () => {
    const target = deletionTarget;
    if (!target) {
      return;
    }
    setDeletionError(null);
    startDeleting(async () => {
      if (target.operation === "logs") {
        const result = await deleteNetworkCaptureLogsAction(target.sessionIds);
        if (!result.ok) {
          setDeletionError(result.error);
          return;
        }
        setSessions((current) =>
          result.sessions.reduce(upsertSession, current),
        );
      } else {
        const result = await deleteNetworkCaptureHistoryAction(
          target.sessionIds,
        );
        if (!result.ok) {
          setDeletionError(result.error);
          return;
        }
        setSessions((current) =>
          current.filter((session) => !target.sessionIds.includes(session.id)),
        );
        setSelectedSessionId((current) =>
          current && target.sessionIds.includes(current) ? null : current,
        );
      }
      setDeletionTarget(null);
    });
  };

  const closeDeletion = () => {
    if (isDeleting) {
      return;
    }
    setDeletionTarget(null);
    setDeletionError(null);
  };

  const sendInput = useCallback(
    (input: ScreenshotCaptureInput) => {
      if (!selectedSessionId || !isActive) {
        return;
      }
      const socket = streamSocketRef.current;
      if (!socket || socket.readyState !== WebSocket.OPEN) {
        setError("The live game connection is not ready for input.");
        return;
      }
      socket.send(
        JSON.stringify({
          type: "input",
          id: ++inputSequenceRef.current,
          payload: input,
        }),
      );
    },
    [isActive, selectedSessionId],
  );

  const forwardClick = (event: MouseEvent<HTMLDivElement>) => {
    const bounds = getPreviewImageBounds(event.currentTarget);
    if (!isActive || !bounds?.width || !bounds.height) {
      return;
    }
    const x = (event.clientX - bounds.left) / bounds.width;
    const y = (event.clientY - bounds.top) / bounds.height;
    if (x >= 0 && x <= 1 && y >= 0 && y <= 1) {
      void sendInput({ action: "click", x, y });
    }
  };

  const forwardKey = (event: KeyboardEvent<HTMLDivElement>) => {
    if (
      !isActive ||
      event.repeat ||
      event.ctrlKey ||
      event.altKey ||
      event.metaKey
    ) {
      return;
    }
    if (event.key === " ") {
      event.preventDefault();
      void sendInput({ action: "press", key: "Space" });
    } else if (event.key.length === 1) {
      event.preventDefault();
      void sendInput({ action: "type", text: event.key });
    } else if (
      new Set([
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
      ]).has(event.key)
    ) {
      event.preventDefault();
      void sendInput({ action: "press", key: event.key });
    }
  };

  useEffect(() => {
    const viewport = previewViewportRef.current;
    if (!viewport || !selectedSessionId || !isActive) {
      return;
    }

    let pendingScroll: {
      x: number;
      y: number;
      delta_x: number;
      delta_y: number;
    } | null = null;
    let animationFrame: number | null = null;
    const clampDelta = (delta: number) =>
      Math.max(-2000, Math.min(2000, delta));

    const forwardWheel = (event: WheelEvent) => {
      const bounds = getPreviewImageBounds(viewport);
      const viewportBounds = viewport.getBoundingClientRect();
      if (!bounds?.width || !bounds.height || !viewportBounds.height) {
        return;
      }

      const x = (event.clientX - bounds.left) / bounds.width;
      const y = (event.clientY - bounds.top) / bounds.height;
      if (x < 0 || x > 1 || y < 0 || y > 1) {
        return;
      }
      event.preventDefault();

      const multiplier =
        event.deltaMode === WheelEvent.DOM_DELTA_LINE
          ? 16
          : event.deltaMode === WheelEvent.DOM_DELTA_PAGE
            ? viewportBounds.height
            : 1;
      const deltaX = clampDelta(event.deltaX * multiplier);
      const deltaY = clampDelta(event.deltaY * multiplier);
      if (deltaX === 0 && deltaY === 0) {
        return;
      }

      pendingScroll = {
        x,
        y,
        delta_x: clampDelta((pendingScroll?.delta_x ?? 0) + deltaX),
        delta_y: clampDelta((pendingScroll?.delta_y ?? 0) + deltaY),
      };
      if (animationFrame !== null) {
        return;
      }
      animationFrame = window.requestAnimationFrame(() => {
        animationFrame = null;
        const scroll = pendingScroll;
        pendingScroll = null;
        if (scroll) {
          void sendInput({ action: "scroll", ...scroll });
        }
      });
    };

    viewport.addEventListener("wheel", forwardWheel, { passive: false });
    return () => {
      viewport.removeEventListener("wheel", forwardWheel);
      if (animationFrame !== null) {
        window.cancelAnimationFrame(animationFrame);
      }
    };
  }, [isActive, selectedSessionId, sendInput]);

  const normalizedCatalogSearch = catalogSearch.trim().toLowerCase();
  const matchingCatalogGames = csvGames.filter((game) => {
    const matchesSearch =
      !normalizedCatalogSearch ||
      game.name.toLowerCase().includes(normalizedCatalogSearch) ||
      game.providerName.toLowerCase().includes(normalizedCatalogSearch) ||
      game.url.toLowerCase().includes(normalizedCatalogSearch);
    const matchesProvider =
      catalogProviderFilter === "all" ||
      game.providerName === catalogProviderFilter;
    return matchesSearch && matchesProvider;
  });
  const catalogTotalPages = Math.max(
    1,
    Math.ceil(matchingCatalogGames.length / catalogPageSize),
  );
  const currentCatalogPage = Math.min(catalogPage, catalogTotalPages - 1);
  const visibleCatalogGames = matchingCatalogGames.slice(
    currentCatalogPage * catalogPageSize,
    (currentCatalogPage + 1) * catalogPageSize,
  );
  const catalogProviders = Array.from(
    new Set(csvGames.map((game) => game.providerName)),
  ).sort((left, right) => left.localeCompare(right));

  const normalizedActiveSearch = activeSearch.trim().toLowerCase();
  const allActiveSessions = sessions.filter((session) =>
    ACTIVE_STATUSES.has(session.status),
  );
  const matchingActiveSessions = allActiveSessions
    .filter((session) => {
      return (
        !normalizedActiveSearch ||
        session.game_name.toLowerCase().includes(normalizedActiveSearch) ||
        session.provider_name.toLowerCase().includes(normalizedActiveSearch) ||
        session.id.toLowerCase().includes(normalizedActiveSearch)
      );
    })
    .sort((left, right) => {
      const timeDifference =
        new Date(left.created_at).getTime() -
        new Date(right.created_at).getTime();
      return activeSort === "newest" ? -timeDifference : timeDifference;
    });
  const activeTotalPages = Math.max(
    1,
    Math.ceil(matchingActiveSessions.length / activePageSize),
  );
  const currentActivePage = Math.min(activePage, activeTotalPages - 1);
  const visibleActiveSessions = matchingActiveSessions.slice(
    currentActivePage * activePageSize,
    (currentActivePage + 1) * activePageSize,
  );
  const normalizedSavedSearch = savedSessionSearch.trim().toLowerCase();
  const matchingSavedSessions = sessions.filter((session) => {
    const matchesSearch =
      !normalizedSavedSearch ||
      session.game_name.toLowerCase().includes(normalizedSavedSearch) ||
      session.id.toLowerCase().includes(normalizedSavedSearch);
    const matchesGame =
      savedGameFilter === "all" || session.game_name === savedGameFilter;
    const matchesStatus =
      savedStatusFilter === "all" || session.status === savedStatusFilter;
    return matchesSearch && matchesGame && matchesStatus;
  });
  const savedTotalPages = Math.max(
    1,
    Math.ceil(matchingSavedSessions.length / savedPageSize),
  );
  const currentSavedPage = Math.min(savedPage, savedTotalPages - 1);
  const visibleSavedSessions = matchingSavedSessions.slice(
    currentSavedPage * savedPageSize,
    (currentSavedPage + 1) * savedPageSize,
  );
  const firstSavedSession =
    matchingSavedSessions.length === 0
      ? 0
      : currentSavedPage * savedPageSize + 1;
  const lastSavedSession = Math.min(
    (currentSavedPage + 1) * savedPageSize,
    matchingSavedSessions.length,
  );
  const savedGameNames = Array.from(
    new Set(sessions.map((session) => session.game_name)),
  ).sort((left, right) => left.localeCompare(right));
  const sessionsByGame = new Map<string, NetworkCaptureSession[]>();
  for (const session of visibleSavedSessions) {
    const gameSessions = sessionsByGame.get(session.game_name) ?? [];
    gameSessions.push(session);
    sessionsByGame.set(session.game_name, gameSessions);
  }
  const gameGroups = Array.from(sessionsByGame.entries());

  const viewSession = (sessionId: string) => {
    setSelectedSessionId(sessionId);
    window.requestAnimationFrame(() => {
      document
        .getElementById("network-capture-live-preview")
        ?.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  };

  return (
    <div className="network-capture-workspace">
      <section className="capture-roi-tools">
        <div className="capture-roi-toolbar">
          <label className="capture-roi-select">
            <span className="form-label">Import games CSV</span>
            <input
              accept=".csv,text/csv"
              className="input"
              disabled={isStarting || isImporting}
              onChange={(event) => {
                const file = event.target.files?.[0];
                if (!file) {
                  return;
                }
                event.currentTarget.value = "";
                void importCsvFile(file);
              }}
              type="file"
            />
          </label>
          {isImporting ? (
            <p className="capture-meta" role="status">
              Saving CSV games to the network capture catalog…
            </p>
          ) : null}
        </div>
        <p className="capture-meta">
          CSV rows are saved in a catalog separate from OCR games. Re-importing
          the same provider and game updates only its URL. Cookie and
          authorization headers are excluded; URLs and payloads may still
          contain session data.
        </p>
      </section>

      <section className="card">
        <div className="card-header">
          <div className="card-title-group">
            <h2 className="card-title">Network capture catalog</h2>
            <p className="card-subtitle">
              {csvGames.length} saved games. Search, filter by provider, or
              manage game URLs.
            </p>
            {catalogImportSummary ? (
              <p className="capture-meta" role="status">
                {catalogImportSummary}
              </p>
            ) : null}
          </div>
        </div>
        <div className="network-capture-filters">
          <label className="network-capture-filter">
            <span className="form-label">Search</span>
            <input
              className="input"
              onChange={(event) => {
                setCatalogSearch(event.target.value);
                setCatalogPage(0);
              }}
              placeholder="Game, provider, or URL"
              type="search"
              value={catalogSearch}
            />
          </label>
          <label className="network-capture-filter">
            <span className="form-label">Provider</span>
            <select
              className="input"
              onChange={(event) => {
                setCatalogProviderFilter(event.target.value);
                setCatalogPage(0);
              }}
              value={catalogProviderFilter}
            >
              <option value="all">All providers</option>
              {catalogProviders.map((provider) => (
                <option key={provider} value={provider}>
                  {provider}
                </option>
              ))}
            </select>
          </label>
          <label className="network-capture-filter">
            <span className="form-label">Games per page</span>
            <select
              className="input"
              onChange={(event) => {
                setCatalogPageSize(Number(event.target.value));
                setCatalogPage(0);
              }}
              value={catalogPageSize}
            >
              {[10, 25, 50].map((pageSize) => (
                <option key={pageSize} value={pageSize}>
                  {pageSize}
                </option>
              ))}
            </select>
          </label>
          {catalogSearch || catalogProviderFilter !== "all" ? (
            <button
              className="button button-ghost network-capture-clear-filters"
              onClick={() => {
                setCatalogSearch("");
                setCatalogProviderFilter("all");
                setCatalogPage(0);
              }}
              type="button"
            >
              Clear filters
            </button>
          ) : null}
        </div>
        {visibleCatalogGames.length > 0 ? (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Game</th>
                  <th scope="col">Provider</th>
                  <th scope="col">URL</th>
                  <th className="table-actions" scope="col">
                    Actions
                  </th>
                </tr>
              </thead>
              <tbody>
                {visibleCatalogGames.map((game) => {
                  const activeSession = sessions.find(
                    (session) =>
                      ACTIVE_STATUSES.has(session.status) &&
                      session.game_name === game.name &&
                      session.provider_name === game.providerName,
                  );
                  return (
                    <tr key={game.id}>
                      <td>{game.name}</td>
                      <td>{game.providerName}</td>
                      <td>
                        {editingGameId === game.id ? (
                          <input
                            aria-label={`URL for ${game.name}`}
                            className="input"
                            onChange={(event) => setEditingUrl(event.target.value)}
                            type="url"
                            value={editingUrl}
                          />
                        ) : (
                          <span className="network-capture-game-url">
                            {game.url}
                          </span>
                        )}
                      </td>
                      <td className="table-actions">
                        {editingGameId === game.id ? (
                          <div className="network-capture-catalog-actions">
                            <button
                              className="button button-sm button-primary"
                              disabled={updatingGameId === game.id}
                              onClick={() => void saveGameUrl(game.id)}
                              type="button"
                            >
                              {updatingGameId === game.id ? "Saving…" : "Save"}
                            </button>
                            <button
                              className="button button-sm"
                              disabled={updatingGameId === game.id}
                              onClick={() => {
                                setEditingGameId(null);
                                setEditingUrl("");
                              }}
                              type="button"
                            >
                              Cancel
                            </button>
                          </div>
                        ) : (
                          <div className="network-capture-catalog-actions">
                            <button
                              className="button button-sm button-primary"
                              disabled={isStarting}
                              onClick={() => {
                                if (activeSession) {
                                  viewSession(activeSession.id);
                                } else {
                                  void start({
                                    game_name: game.name,
                                    provider_name: game.providerName,
                                    url: game.url,
                                  });
                                }
                              }}
                              type="button"
                            >
                              {isStarting
                                ? "Opening…"
                                : activeSession
                                  ? "View"
                                  : "Open and capture"}
                            </button>
                            <button
                              className="button button-sm"
                              onClick={() => {
                                setEditingGameId(game.id);
                                setEditingUrl(game.url);
                              }}
                              type="button"
                            >
                              Edit URL
                            </button>
                            <button
                              className="button button-sm button-danger"
                              onClick={() => {
                                setGameDeletionError(null);
                                setGameDeletionTarget({
                                  id: game.id,
                                  name: game.name,
                                });
                              }}
                              type="button"
                            >
                              Delete
                            </button>
                          </div>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="network-capture-no-results" role="status">
            {csvGames.length === 0
              ? "No network capture games are saved yet. Upload a CSV to add them to this catalog."
              : "No games match these filters. Try changing or clearing the selected filters."}
          </p>
        )}
        {matchingCatalogGames.length > 0 ? (
          <div className="pagination">
            <p className="pagination-info">
              Showing {currentCatalogPage * catalogPageSize + 1}–
              {Math.min(
                (currentCatalogPage + 1) * catalogPageSize,
                matchingCatalogGames.length,
              )}{" "}
              of {matchingCatalogGames.length} games
            </p>
            <div aria-label="Game catalog pages" className="pagination-links">
              <button
                aria-label="Previous page"
                className="pagination-link"
                disabled={currentCatalogPage === 0}
                onClick={() => setCatalogPage(currentCatalogPage - 1)}
                type="button"
              >
                Previous
              </button>
              <span aria-current="page" className="pagination-link">
                {currentCatalogPage + 1} / {catalogTotalPages}
              </span>
              <button
                aria-label="Next page"
                className="pagination-link"
                disabled={currentCatalogPage >= catalogTotalPages - 1}
                onClick={() => setCatalogPage(currentCatalogPage + 1)}
                type="button"
              >
                Next
              </button>
            </div>
          </div>
        ) : null}
      </section>

      {error ? (
        <p className="form-error" role="alert">
          {error}
        </p>
      ) : null}

      {captureConfig.headless && isActive ? (
        <p className="roi-editor-warning" role="status">
          The API browser is headless. Some providers may show a blank game or
          block interaction in this mode.
        </p>
      ) : null}

      {selectedSession ? (
        <section className="network-capture-live">
          <div
            className="capture-screen-toolbar"
            id="network-capture-live-preview"
          >
            <div className="capture-status">
              <strong>{statusLabel(selectedSession)}</strong>
              <p className="capture-meta">
                {selectedSession.game_name} · {selectedSession.record_count}{" "}
                records · session {selectedSession.id}
              </p>
            </div>
            <div className="capture-screen-actions">
              {isActive ? (
                <button
                  className="button button-danger"
                  disabled={isStopping}
                  onClick={() => void stop()}
                  type="button"
                >
                  {isStopping ? "Stopping…" : "Stop capture"}
                </button>
              ) : null}
            </div>
          </div>

          {selectedSession.warning ? (
            <p className="roi-editor-warning" role="status">
              {selectedSession.warning}
            </p>
          ) : null}

          {isActive ? (
            <figure className="capture-screen-browser">
              {showDesktop ? (
                <NetworkCaptureDesktopViewer
                  key={selectedSession.id}
                  onUnavailable={markDesktopUnavailable}
                  sessionId={selectedSession.id}
                />
              ) : (
                <div
                  aria-label="Interactive game preview"
                  className="capture-browser-viewport network-capture-browser-viewport"
                  onClick={forwardClick}
                  onKeyDown={forwardKey}
                  ref={previewViewportRef}
                  role="application"
                  style={
                    {
                      aspectRatio: `${captureConfig.width} / ${captureConfig.height}`,
                      "--preview-aspect": `${captureConfig.width} / ${captureConfig.height}`,
                    } as CSSProperties
                  }
                  tabIndex={0}
                >
                  {previewUrl ? (
                    <img alt="" src={previewUrl} />
                  ) : (
                    <div className="capture-screen-placeholder">
                      Waiting for the game preview…
                    </div>
                  )}
                </div>
              )}
              <figcaption>
                {showDesktop
                  ? "Full server browser view. Use Chrome's window controls and interact directly with the remote browser."
                  : desktopFallbackSessionId === selectedSession.id
                    ? "The full browser view disconnected. Interacting with the game preview instead."
                    : "Click and scroll the live preview to interact with the game. Keyboard input is forwarded while the preview is focused."}
              </figcaption>
            </figure>
          ) : (
            <p className="capture-meta">
              Started {formatDateTime(selectedSession.created_at)}
              {selectedSession.finished_at
                ? ` · finished ${formatDateTime(selectedSession.finished_at)}`
                : ""}
            </p>
          )}
        </section>
      ) : null}

      {allActiveSessions.length > 0 ? (
        <section className="card">
          <div className="card-header">
            <div className="card-title-group">
              <h2 className="card-title">Active captures</h2>
              <p className="card-subtitle">
                Showing {matchingActiveSessions.length} of{" "}
                {allActiveSessions.length} running or starting captures.
              </p>
            </div>
          </div>
          <div className="network-capture-filters">
            <label className="network-capture-filter">
              <span className="form-label">Search</span>
              <input
                className="input"
                onChange={(event) => {
                  setActiveSearch(event.target.value);
                  setActivePage(0);
                }}
                placeholder="Game, provider, or session ID"
                type="search"
                value={activeSearch}
              />
            </label>
            <label className="network-capture-filter">
              <span className="form-label">Played time</span>
              <select
                className="input"
                onChange={(event) => {
                  setActiveSort(event.target.value as "newest" | "oldest");
                  setActivePage(0);
                }}
                value={activeSort}
              >
                <option value="newest">Most recent first</option>
                <option value="oldest">Oldest first</option>
              </select>
            </label>
            <label className="network-capture-filter">
              <span className="form-label">Captures per page</span>
              <select
                className="input"
                onChange={(event) => {
                  setActivePageSize(Number(event.target.value));
                  setActivePage(0);
                }}
                value={activePageSize}
              >
                {[5, 10, 20].map((pageSize) => (
                  <option key={pageSize} value={pageSize}>
                    {pageSize}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <div className="table-wrap">
            {visibleActiveSessions.length > 0 ? (
              <table className="data-table">
                <thead>
                  <tr>
                    <th scope="col">Game</th>
                    <th scope="col">Provider</th>
                    <th scope="col">Played time</th>
                    <th scope="col">Status</th>
                    <th scope="col">Records</th>
                    <th className="table-actions" scope="col">
                      Action
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {visibleActiveSessions.map((session) => (
                    <tr key={session.id}>
                      <td>{session.game_name}</td>
                      <td>{session.provider_name}</td>
                      <td>{formatDateTime(session.created_at)}</td>
                      <td>{session.status}</td>
                      <td>{session.record_count}</td>
                      <td className="table-actions">
                        <button
                          className="button button-sm button-primary"
                          onClick={() => viewSession(session.id)}
                          type="button"
                        >
                          View
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <p className="network-capture-no-results" role="status">
                No active captures match this search.
              </p>
            )}
          </div>
          {matchingActiveSessions.length > 0 ? (
            <div className="pagination">
              <p className="pagination-info">
                Showing {currentActivePage * activePageSize + 1}–
                {Math.min(
                  (currentActivePage + 1) * activePageSize,
                  matchingActiveSessions.length,
                )}{" "}
                of {matchingActiveSessions.length} captures
              </p>
              <div
                aria-label="Active capture pages"
                className="pagination-links"
              >
                <button
                  aria-label="Previous page"
                  className="pagination-link"
                  disabled={currentActivePage === 0}
                  onClick={() => setActivePage(currentActivePage - 1)}
                  type="button"
                >
                  Previous
                </button>
                <span aria-current="page" className="pagination-link">
                  {currentActivePage + 1} / {activeTotalPages}
                </span>
                <button
                  aria-label="Next page"
                  className="pagination-link"
                  disabled={currentActivePage >= activeTotalPages - 1}
                  onClick={() => setActivePage(currentActivePage + 1)}
                  type="button"
                >
                  Next
                </button>
              </div>
            </div>
          ) : null}
        </section>
      ) : null}

      <section className="card">
        <div className="card-header">
          <div className="card-title-group">
            <h2 className="card-title">Saved capture sessions</h2>
            <p className="card-subtitle">
              {sessions.length} saved{" "}
              {sessions.length === 1 ? "session" : "sessions"} · filter by game,
              status, or session ID.
            </p>
          </div>
          {sessions.length > 0 ? (
            <button
              className="button button-sm button-danger"
              onClick={() => {
                setDeletionError(null);
                setDeletionTarget({
                  scope: "all",
                  operation: "history",
                  name: "all games",
                  sessionIds: sessions.map((session) => session.id),
                });
              }}
              type="button"
            >
              Delete all history ({sessions.length})
            </button>
          ) : null}
        </div>
        {sessions.length === 0 ? (
          <p className="empty-state-description">
            No network capture sessions have been saved yet.
          </p>
        ) : (
          <>
            <div className="network-capture-filters">
              <label className="network-capture-filter">
                <span className="form-label">Search</span>
                <input
                  className="input"
                  onChange={(event) => {
                    setSavedSessionSearch(event.target.value);
                    setSavedPage(0);
                  }}
                  placeholder="Game name or session ID"
                  type="search"
                  value={savedSessionSearch}
                />
              </label>
              <label className="network-capture-filter">
                <span className="form-label">Game</span>
                <select
                  className="input"
                  onChange={(event) => {
                    setSavedGameFilter(event.target.value);
                    setSavedPage(0);
                  }}
                  value={savedGameFilter}
                >
                  <option value="all">All games</option>
                  {savedGameNames.map((gameName) => (
                    <option key={gameName} value={gameName}>
                      {gameName}
                    </option>
                  ))}
                </select>
              </label>
              <label className="network-capture-filter">
                <span className="form-label">Status</span>
                <select
                  className="input"
                  onChange={(event) => {
                    setSavedStatusFilter(event.target.value);
                    setSavedPage(0);
                  }}
                  value={savedStatusFilter}
                >
                  <option value="all">All statuses</option>
                  {SAVED_SESSION_STATUSES.map((status) => (
                    <option key={status} value={status}>
                      {status.charAt(0).toUpperCase() + status.slice(1)}
                    </option>
                  ))}
                </select>
              </label>
              <label className="network-capture-filter">
                <span className="form-label">Sessions per page</span>
                <select
                  className="input"
                  onChange={(event) => {
                    setSavedPageSize(Number(event.target.value));
                    setSavedPage(0);
                  }}
                  value={savedPageSize}
                >
                  {[5, 10, 20].map((pageSize) => (
                    <option key={pageSize} value={pageSize}>
                      {pageSize}
                    </option>
                  ))}
                </select>
              </label>
              {savedSessionSearch ||
              savedGameFilter !== "all" ||
              savedStatusFilter !== "all" ? (
                <button
                  className="button button-ghost network-capture-clear-filters"
                  onClick={() => {
                    setSavedSessionSearch("");
                    setSavedGameFilter("all");
                    setSavedStatusFilter("all");
                    setSavedPage(0);
                  }}
                  type="button"
                >
                  Clear filters
                </button>
              ) : null}
            </div>
            {gameGroups.length === 0 ? (
              <p className="network-capture-no-results" role="status">
                No sessions match these filters. Try changing or clearing the
                selected filters.
              </p>
            ) : (
              <div className="network-capture-game-groups">
                {gameGroups.map(([gameName, gameSessions]) => {
                  const gameHistorySessions = sessions.filter(
                    (session) => session.game_name === gameName,
                  );
                  const gameLogSessions = gameHistorySessions.filter(
                    (session) => !session.logs_deleted,
                  );
                  return (
                    <section
                      className="network-capture-game-group"
                      key={gameName}
                    >
                      <div className="network-capture-game-group-header">
                        <h3>{gameName}</h3>
                        <div className="network-capture-session-actions">
                          <button
                            className="button button-sm button-danger"
                            disabled={gameLogSessions.length === 0}
                            onClick={() => {
                              setDeletionError(null);
                              setDeletionTarget({
                                scope: "game",
                                operation: "logs",
                                name: gameName,
                                sessionIds: gameLogSessions.map(
                                  (session) => session.id,
                                ),
                              });
                            }}
                            type="button"
                          >
                            {gameLogSessions.length > 0
                              ? `Delete game logs (${gameLogSessions.length})`
                              : "Logs deleted"}
                          </button>
                          <button
                            className="button button-sm button-danger"
                            disabled={gameHistorySessions.length === 0}
                            onClick={() => {
                              setDeletionError(null);
                              setDeletionTarget({
                                scope: "game",
                                operation: "history",
                                name: gameName,
                                sessionIds: gameHistorySessions.map(
                                  (session) => session.id,
                                ),
                              });
                            }}
                            type="button"
                          >
                            {gameHistorySessions.length > 0
                              ? `Delete game history (${gameHistorySessions.length})`
                              : "History deleted"}
                          </button>
                        </div>
                      </div>
                      <div className="table-wrap">
                        <table className="data-table">
                          <thead>
                                <tr>
                                  <th scope="col">Session</th>
                                  <th scope="col">Log files</th>
                                  <th className="table-actions" scope="col">
                                    Actions
                                  </th>
                                </tr>
                          </thead>
                          <tbody>
                                {gameSessions.map((session) => (
                                  <tr key={session.id}>
                                    <td>
                                      <div>{formatDateTime(session.created_at)}</div>
                                      <span className="capture-meta">
                                        {session.status} · {session.record_count}{" "}
                                        records
                                      </span>
                                    </td>
                                    <td>
                                      {session.log_files.length > 0 ? (
                                        <details className="network-capture-files">
                                          <summary>
                                            Show {session.log_files.length} log{" "}
                                            {session.log_files.length === 1
                                              ? "file"
                                              : "files"}
                                          </summary>
                                          <ul className="network-capture-session-files">
                                            {session.log_files.map((filename) => (
                                              <li key={filename}>{filename}</li>
                                            ))}
                                          </ul>
                                        </details>
                                      ) : (
                                        <span className="capture-meta">
                                          {session.logs_deleted
                                            ? "Logs deleted"
                                            : "No log files yet"}
                                        </span>
                                      )}
                                    </td>
                                    <td className="table-actions">
                                      <div className="network-capture-session-actions">
                                        {session.logs_deleted ? (
                                          <span className="badge badge-muted">
                                            History retained
                                          </span>
                                        ) : (
                                          <a
                                            className="button button-sm"
                                            download
                                            href={`/network-capture-logs/${encodeURIComponent(session.id)}`}
                                          >
                                            Download session
                                          </a>
                                        )}
                                        <button
                                          className="button button-sm button-danger"
                                          disabled={session.logs_deleted}
                                          onClick={() => {
                                            setDeletionError(null);
                                            setDeletionTarget({
                                              scope: "session",
                                              operation: "logs",
                                              name: gameName,
                                              sessionIds: [session.id],
                                            });
                                          }}
                                          type="button"
                                        >
                                          {session.logs_deleted
                                            ? "Logs deleted"
                                            : "Delete logs"}
                                        </button>
                                        <button
                                          className="button button-sm button-danger"
                                          onClick={() => {
                                            setDeletionError(null);
                                            setDeletionTarget({
                                              scope: "session",
                                              operation: "history",
                                              name: gameName,
                                              sessionIds: [session.id],
                                            });
                                          }}
                                          type="button"
                                        >
                                          Delete session
                                        </button>
                                      </div>
                                    </td>
                                  </tr>
                                ))}
                          </tbody>
                        </table>
                      </div>
                    </section>
                  );
                })}
              </div>
            )}
            {matchingSavedSessions.length > 0 ? (
              <div className="pagination">
                <p className="pagination-info">
                  Showing {firstSavedSession}–{lastSavedSession} of{" "}
                  {matchingSavedSessions.length} sessions
                </p>
                <div
                  aria-label="Saved capture session pages"
                  className="pagination-links"
                >
                  <button
                    aria-label="Previous page"
                    className="pagination-link"
                    disabled={currentSavedPage === 0}
                    onClick={() => setSavedPage(currentSavedPage - 1)}
                    type="button"
                  >
                    Previous
                  </button>
                  <span
                    aria-current="page"
                    className="pagination-link"
                  >
                    {currentSavedPage + 1} / {savedTotalPages}
                  </span>
                  <button
                    aria-label="Next page"
                    className="pagination-link"
                    disabled={currentSavedPage >= savedTotalPages - 1}
                    onClick={() => setSavedPage(currentSavedPage + 1)}
                    type="button"
                  >
                    Next
                  </button>
                </div>
              </div>
            ) : null}
          </>
        )}
      </section>
      {gameDeletionTarget ? (
        <Modal
          description="This removes the game from the saved catalog. Existing capture history and logs are not deleted."
          onClose={() => {
            if (!isDeletingGame) {
              setGameDeletionTarget(null);
              setGameDeletionError(null);
            }
          }}
          title="Delete catalog game?"
        >
          <div className="modal-form">
            {gameDeletionError ? (
              <p className="form-error" role="alert">
                {gameDeletionError}
              </p>
            ) : null}
            <p className="confirm-copy">
              Delete <strong>{gameDeletionTarget.name}</strong> from the game
              catalog? This cannot be undone.
            </p>
            <div className="form-actions">
              <button
                className="button button-ghost"
                disabled={isDeletingGame}
                onClick={() => setGameDeletionTarget(null)}
                type="button"
              >
                Cancel
              </button>
              <button
                className="button button-danger"
                disabled={isDeletingGame}
                onClick={() => void deleteCatalogGame()}
                type="button"
              >
                {isDeletingGame ? "Deleting…" : "Delete game"}
              </button>
            </div>
          </div>
        </Modal>
      ) : null}
      {deletionTarget ? (
        <Modal
          description={
            deletionTarget.operation === "history"
              ? "Active captures will be stopped first. This permanently deletes the selected session folders, including logs, summaries, history, and metadata."
              : "Active captures will be stopped first. Session history, metadata, and record counts will remain."
          }
          onClose={closeDeletion}
          title={
            deletionTarget.operation === "history"
              ? deletionTarget.scope === "game"
                ? "Delete all game history?"
                : deletionTarget.scope === "all"
                  ? "Delete all capture history?"
                  : "Delete capture session?"
              : deletionTarget.scope === "game"
                ? "Delete all game logs?"
                : "Delete session logs?"
          }
        >
          <div className="modal-form">
            {deletionError ? (
              <p className="form-error" role="alert">
                {deletionError}
              </p>
            ) : null}
            <p className="confirm-copy">
              {deletionTarget.operation === "history" ? (
                deletionTarget.scope === "all" ? (
                  <>
                    Permanently delete all capture history and metadata for{" "}
                    {deletionTarget.sessionIds.length} saved{" "}
                    {deletionTarget.sessionIds.length === 1
                      ? "session"
                      : "sessions"}{" "}
                    across all games? Imported games will remain in the games
                    list.
                  </>
                ) : deletionTarget.scope === "game" ? (
                  <>
                    Permanently delete all capture history and metadata for{" "}
                    {deletionTarget.sessionIds.length}{" "}
                    {deletionTarget.sessionIds.length === 1
                      ? "session"
                      : "sessions"}{" "}
                    of <strong>{deletionTarget.name}</strong>? The game will
                    remain in the imported games list.
                  </>
                ) : (
                  <>
                    Permanently delete capture session{" "}
                    <strong>{deletionTarget.sessionIds[0]}</strong> for{" "}
                    <strong>{deletionTarget.name}</strong>, including its logs,
                    summaries, history, and metadata?
                  </>
                )
              ) : deletionTarget.scope === "game" ? (
                <>
                  Delete logs and summaries for all{" "}
                  {deletionTarget.sessionIds.length}{" "}
                  {deletionTarget.sessionIds.length === 1
                    ? "session"
                    : "sessions"}{" "}
                  of <strong>{deletionTarget.name}</strong>? Session history
                  and record counts will be retained.
                </>
              ) : (
                <>
                  Delete logs and summaries for session{" "}
                  <strong>{deletionTarget.sessionIds[0]}</strong> of{" "}
                  <strong>{deletionTarget.name}</strong>? Session history and
                  record counts will be retained.
                </>
              )}
            </p>
            <div className="form-actions">
              <button
                className="button button-ghost"
                disabled={isDeleting}
                onClick={closeDeletion}
                type="button"
              >
                Cancel
              </button>
              <button
                className="button button-danger"
                disabled={isDeleting}
                onClick={confirmDeletion}
                type="button"
              >
                {isDeleting
                  ? deletionTarget.operation === "history"
                    ? "Deleting history…"
                    : "Deleting logs…"
                  : deletionTarget.operation === "history"
                    ? "Delete permanently"
                    : "Delete logs"}
              </button>
            </div>
          </div>
        </Modal>
      ) : null}
    </div>
  );
}
