/**
 * Typed client for the Game Automation System API.
 *
 * All requests run on the server by default. The base URL is read from
 * `NEXT_PUBLIC_API_URL` so the same build can point at a local or hosted API.
 */

export const API_URL =
  process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000";

/**
 * Base URL for screenshot images rendered by the browser.
 *
 * Image requests are proxied through this Next.js server (see
 * `next.config.mjs`), so the page only loads them from its own origin. A public
 * API URL is not required: on a single-host deployment the API sits behind
 * localhost, which a remote browser could never reach directly.
 */
export const SCREENSHOT_BASE_URL = "";


export interface GameProvider {
  id: number;
  name: string;
}

/** UI elements that can be marked with a ROI. */
export type RoiName =
  | "canvas"
  | "spin_button"
  | "balance"
  | "bet"
  | "win";

export interface Roi {
  id: number;
  name: string;
  x: number;
  y: number;
  width: number;
  height: number;
}

/** Fields accepted when creating or replacing ROIs. */
export interface RoiInput {
  name: RoiName;
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface RoiSet {
  id: number;
  name: string;
  game_provider_id: number;
  rois: Roi[];
}

/** Fields accepted when creating or updating a ROI set. */
export interface RoiSetInput {
  name?: string;
  rois?: RoiInput[];
}

export interface Game {
  id: number;
  name: string;
  number_of_spins: number;
  spin_wait_seconds: number;
  url: string;
  game_provider_id: number;
  roi_set_id: number | null;
  roi_set: RoiSet | null;
  balance_check_formula: string;
}

/** A persisted game returned by the CSV import endpoint. */
export interface ImportedCatalogGame extends Game {
  provider_name: string;
}

/** Result of persisting an uploaded games CSV. */
export interface GameCsvImportResult {
  created: number;
  updated: number;
  unchanged: number;
  games: ImportedCatalogGame[];
}

/** One game row parsed from the capture workspace CSV. */
export interface GameCsvImportInput {
  name: string;
  provider_name: string;
  url: string;
}

/** A game stored only for network capture, separate from the OCR catalog. */
export interface NetworkCaptureCatalogGame {
  id: number;
  name: string;
  provider_name: string;
  url: string;
}

/** One row to import into the network capture catalog. */
export interface NetworkCaptureCatalogCsvInput {
  name: string;
  provider_name: string;
  url: string;
}

/** Summary returned when network capture CSV rows are imported. */
export interface NetworkCaptureCatalogImportResult {
  created: number;
  updated: number;
  unchanged: number;
  games: NetworkCaptureCatalogGame[];
}

/** Fields accepted when creating or updating a game. */
export interface GameInput {
  name: string;
  number_of_spins: number;
  spin_wait_seconds: number;
  url: string;
  game_provider_id: number;
  roi_set_id: number | null;
  balance_check_formula: string;
}

/** Fields accepted when creating or updating a game provider. */
export interface GameProviderInput {
  name: string;
}

export interface Page<T> {
  items: T[];
  total: number;
  skip: number;
  limit: number;
}

/** A live Chrome window used to draw ROIs for a game. */
export interface RoiCaptureSession {
  id: string;
  game_id: number;
  game_name: string;
  provider_id: number;
  url: string;
  existing_roi_set_id: number | null;
  created_at: string;
  reused: boolean;
}

/** Status of a live or finalized network capture session. */
export type NetworkCaptureStatus = "starting" | "running" | "stopped" | "failed";

/** Network capture session metadata returned by the API. */
export interface NetworkCaptureSession {
  id: string;
  game_id: number | null;
  game_name: string;
  provider_name: string;
  url: string;
  status: NetworkCaptureStatus;
  record_count: number;
  error: string | null;
  warning: string | null;
  log_filename: string;
  log_files: string[];
  logs_deleted: boolean;
  preview_available: boolean;
  desktop_available: boolean;
  created_at: string;
  finished_at: string | null;
  reused: boolean;
}

/** Catalog game or uploaded CSV job used to start a network capture. */
export type NetworkCaptureInput =
  | { game_id: number }
  | { game_name: string; provider_name: string; url: string };

/** Viewport and browser mode shared by ROI drawing and screenshot capture. */
export interface CaptureConfig {
  width: number;
  height: number;
  headless: boolean;
}

/** Lifecycle of an automated screenshot run. */
export type ScreenshotCaptureStatus =
  | "starting"
  | "running"
  | "completed"
  | "failed"
  | "cancelled";

/** Progress and output details for an automated screenshot run. */
export interface ScreenshotCaptureSession {
  id: string;
  game_id: number;
  game_name: string;
  url: string;
  roi_set_id: number;
  roi_set_name: string;
  preview_only: boolean;
  total_spins: number;
  spin_wait_seconds: number;
  completed_spins: number;
  status: ScreenshotCaptureStatus;
  error: string | null;
  output_path: string;
  latest_screenshot: string | null;
  preview_available: boolean;
  created_at: string;
  finished_at: string | null;
  reused: boolean;
}

/** Lifecycle of a catalog scrape running on the API server. */
export type GameCatalogScrapeStatus =
  | "starting"
  | "running"
  | "completed"
  | "failed"
  | "cancelled";

/** URL, selectors, and progress for one extraction, without its values. */
export interface GameCatalogScrapeSummary {
  id: string;
  url: string;
  games_container: string;
  game_item: string;
  title_selector: string;
  status: GameCatalogScrapeStatus;
  loaded_games: number;
  /** Number of values extracted so far. */
  value_count: number;
  error: string | null;
  /** Why an active run is waiting, e.g. the site redirected elsewhere. */
  warning: string | null;
  /** Informational note, e.g. the run followed a renamed list container. */
  notice: string | null;
  /** Whether the run scrolls the page itself; can change while it runs. */
  auto_scroll: boolean;
  /** Whether the run clicks a "Load more" button; can change while it runs. */
  load_more: boolean;
  /** CSS selector of that button, or null to detect common labels. */
  load_more_selector: string | null;
  /** True while the run's full Chrome window can be mirrored over noVNC. */
  desktop_available: boolean;
  /** True while a local (Windows) Chrome window is being mirrored. */
  window_available: boolean;
  created_at: string;
  finished_at: string | null;
}

/** URL, selectors, progress, and extracted values for one extraction. */
export interface GameCatalogScrape extends GameCatalogScrapeSummary {
  titles: string[];
}

/** URL and CSS selectors for one extraction run. */
export interface GameCatalogScrapeInput {
  url: string;
  games_container: string;
  game_item: string;
  title_selector: string;
  /** Scroll the page automatically; off means the operator scrolls. */
  auto_scroll: boolean;
  /** Click a "Load more" button when the list stops growing. */
  load_more: boolean;
  /** CSS selector of that button; empty detects common labels. */
  load_more_selector: string;
}

/** Input event forwarded to the server-side capture browser. */
export type ScreenshotCaptureInput =
  | { action: "click"; x: number; y: number }
  | {
      action: "scroll";
      x: number;
      y: number;
      delta_x: number;
      delta_y: number;
    }
  | { action: "press"; key: string }
  | { action: "type"; text: string };

/** A capture folder persisted on disk with its screenshot URLs. */
export interface StoredScreenshotSession {
  id: string;
  created_at: string;
  screenshot_count: number;
  width: number;
  height: number;
  screenshots: string[];
  ocr_reading_count: number;
}

/** Lifecycle of an OCR extraction run. */
export type OcrRunStatus =
  | "starting"
  | "running"
  | "completed"
  | "failed"
  | "cancelled";

/** Progress details for reading balance, bet, and win from screenshots. */
export interface OcrRun {
  id: string;
  game_id: number;
  game_name: string;
  session_id: string;
  roi_set_id: number;
  roi_set_name: string;
  total_spins: number;
  processed_spins: number;
  recognized_spins: number;
  status: OcrRunStatus;
  error: string | null;
  created_at: string;
  finished_at: string | null;
}

/** Values extracted from one stored screenshot frame. */
export interface OcrSpinReading {
  id: number;
  game_id: number;
  session_id: string;
  spin_number: number;
  balance: number | null;
  bet: number | null;
  win: number | null;
  balance_text: string | null;
  bet_text: string | null;
  win_text: string | null;
  is_freespin: boolean;
  screenshot_path: string;
  created_at: string;
}

/** Amounts and free-spin flag an operator can correct on one reading. */
export interface OcrSpinReadingUpdate {
  balance: number | null;
  bet: number | null;
  win: number | null;
  is_freespin: boolean;
}

/** How many readings a session-wide bet correction updated. */
export interface OcrSessionBetUpdateResult {
  updated_count: number;
}

/** Reading totals for one stored screenshot session. */
export interface OcrSessionSummary {
  session_id: string;
  reading_count: number;
  freespin_count: number;
  latest_reading_at: string;
}

/** Outcome of comparing one reading with its expected balance. */
export type OcrBalanceCheckStatus = "match" | "mismatch" | "unavailable";

/** Expected balance and result for one stored reading. */
export interface OcrBalanceCheckItem {
  reading_id: number;
  spin_number: number;
  status: OcrBalanceCheckStatus;
  balance: number | null;
  prev_balance: number | null;
  expected_balance: number | null;
  difference: number | null;
  message: string | null;
}

/** Balance mismatch results for every active reading in a session. */
export interface OcrBalanceCheck {
  session_id: string;
  formula: string;
  total_count: number;
  matched_count: number;
  mismatched_count: number;
  unavailable_count: number;
  items: OcrBalanceCheckItem[];
}

/** A page of stored OCR readings. */
export interface OcrSpinReadingPage {
  items: OcrSpinReading[];
  total: number;
  skip: number;
  limit: number;
}

/**
 * Spin-number order for stored readings.
 *
 * `asc` shows the first spin first, `desc` shows the last spin first.
 */
export type OcrSpinSort = "asc" | "desc";

/** A soft-deleted reading that can still be restored. */
export interface OcrDeletedSpinReading extends OcrSpinReading {
  deleted_at: string;
}

export interface HealthStatus {
  status: string;
  database: string;
}

/**
 * Error thrown when the API returns a non-success status.
 */
export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

/**
 * Extract a human-readable message from a FastAPI error payload.
 *
 * FastAPI returns a plain string for handled errors and an array of validation
 * objects for request errors, so both shapes need to be understood.
 */
function readErrorDetail(detail: unknown): string | null {
  if (typeof detail === "string") {
    return detail;
  }

  if (Array.isArray(detail)) {
    const messages = detail.flatMap((entry) => {
      if (
        typeof entry === "object" &&
        entry !== null &&
        "msg" in entry &&
        typeof entry.msg === "string"
      ) {
        return [entry.msg];
      }
      return [];
    });

    return messages.length > 0 ? messages.join(" ") : null;
  }

  return null;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const { headers: initHeaders, ...initOptions } = init ?? {};
  const headers = new Headers(initHeaders);
  headers.set("Accept", "application/json");
  if (initOptions.body !== undefined) {
    headers.set("Content-Type", "application/json");
  }

  const response = await fetch(`${API_URL}${path}`, {
    cache: "no-store",
    ...initOptions,
    headers,
    signal: initOptions.signal ?? AbortSignal.timeout(8000),
  });

  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = (await response.json()) as { detail?: unknown };
      detail = readErrorDetail(body.detail) ?? detail;
    } catch {
      // Keep the HTTP status text when the body is not JSON.
    }
    throw new ApiError(response.status, detail);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

function buildQuery(params: Record<string, string | number | undefined>): string {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") {
      query.set(key, String(value));
    }
  }
  const serialized = query.toString();
  return serialized ? `?${serialized}` : "";
}

/**
 * Fetch a page of games, optionally filtered by name.
 */
export function getGamesPage(params: {
  name?: string;
  skip?: number;
  limit?: number;
}): Promise<Page<Game>> {
  return request<Page<Game>>(`/games${buildQuery(params)}`);
}

/**
 * Fetch a single game with its assigned ROI set and regions.
 */
export function getGame(gameId: number): Promise<Game> {
  return request<Game>(`/games/${gameId}`);
}

/**
 * Fetch screenshots persisted on disk for a game, newest session first.
 */
export function getStoredScreenshots(
  gameId: number,
): Promise<StoredScreenshotSession[]> {
  return request<StoredScreenshotSession[]>(`/games/${gameId}/screenshots`);
}

/**
 * Delete one stored screenshot session for a game.
 */
export function deleteStoredScreenshotSession(
  gameId: number,
  sessionId: string,
): Promise<void> {
  return request<void>(
    `/games/${gameId}/screenshots/${encodeURIComponent(sessionId)}`,
    { method: "DELETE" },
  );
}

/**
 * Delete every stored screenshot session for a game.
 */
export function deleteAllStoredScreenshots(gameId: number): Promise<void> {
  return request<void>(`/games/${gameId}/screenshots`, {
    method: "DELETE",
  });
}

/**
 * Fetch a page of game providers, optionally filtered by name.
 */
export function getProvidersPage(params: {
  name?: string;
  skip?: number;
  limit?: number;
}): Promise<Page<GameProvider>> {
  return request<Page<GameProvider>>(
    `/game-providers${buildQuery(params)}`,
  );
}

/**
 * Fetch a single game provider.
 */
export function getProvider(providerId: number): Promise<GameProvider> {
  return request<GameProvider>(`/game-providers/${providerId}`);
}

/**
 * Fetch every ROI set owned by a game provider.
 */
export function getRoiSets(providerId: number): Promise<RoiSet[]> {
  return request<RoiSet[]>(`/game-providers/${providerId}/roi-sets`);
}

/**
 * Create a ROI set for a game provider.
 *
 * Omitting `name` lets the API generate the next "Option N" label.
 */
export function createRoiSet(
  providerId: number,
  input: RoiSetInput,
): Promise<RoiSet> {
  return request<RoiSet>(`/game-providers/${providerId}/roi-sets`, {
    method: "POST",
    body: JSON.stringify(input),
  });
}

/**
 * Replace a ROI set's name and full list of regions.
 */
export function updateRoiSet(
  roiSetId: number,
  input: RoiSetInput,
): Promise<RoiSet> {
  return request<RoiSet>(`/roi-sets/${roiSetId}`, {
    method: "PATCH",
    body: JSON.stringify(input),
  });
}

/**
 * Delete a ROI set and its regions.
 */
export function deleteRoiSet(roiSetId: number): Promise<void> {
  return request<void>(`/roi-sets/${roiSetId}`, { method: "DELETE" });
}

/**
 * Fetch the API health status.
 */
export function getHealth(): Promise<HealthStatus> {
  return request<HealthStatus>("/health");
}

/**
 * Fetch the viewport Playwright uses for ROI drawing and screenshot capture.
 *
 * The ROI editor renders the game in an iframe at this exact size so the
 * saved pixel offsets line up with captured frames.
 */
export function getCaptureConfig(): Promise<CaptureConfig> {
  return request<CaptureConfig>("/capture-config");
}

/**
 * Open a live Chrome window to play the game and draw its ROIs.
 *
 * Browser launch and page load can exceed the default request timeout, so
 * this call allows up to sixty seconds.
 */
export function startRoiCapture(gameId: number): Promise<RoiCaptureSession> {
  return request<RoiCaptureSession>("/roi-capture/sessions", {
    method: "POST",
    body: JSON.stringify({ game_id: gameId }),
    signal: AbortSignal.timeout(60000),
  });
}

/**
 * Fetch every live ROI capture session.
 */
export function getRoiCaptureSessions(): Promise<RoiCaptureSession[]> {
  return request<RoiCaptureSession[]>("/roi-capture/sessions");
}

/**
 * Fetch a single live ROI capture session.
 */
export function getRoiCaptureSession(
  sessionId: string,
): Promise<RoiCaptureSession> {
  return request<RoiCaptureSession>(
    `/roi-capture/sessions/${encodeURIComponent(sessionId)}`,
  );
}

/**
 * Close a live ROI capture session and its Chrome window.
 */
export function stopRoiCapture(sessionId: string): Promise<void> {
  return request<void>(
    `/roi-capture/sessions/${encodeURIComponent(sessionId)}`,
    { method: "DELETE" },
  );
}

/**
 * Start a network capture for a game already registered in the workspace.
 */
export function startNetworkCapture(
  input: NetworkCaptureInput,
): Promise<NetworkCaptureSession> {
  return request<NetworkCaptureSession>("/network-capture/sessions", {
    method: "POST",
    body: JSON.stringify(input),
    signal: AbortSignal.timeout(60000),
  });
}

/** List the MITM-only game catalog. */
export function getNetworkCaptureCatalogGames(): Promise<
  NetworkCaptureCatalogGame[]
> {
  return request<NetworkCaptureCatalogGame[]>("/network-capture/games");
}

/** Import CSV rows into the MITM-only game catalog. */
export function importNetworkCaptureCatalogGamesCsv(
  games: NetworkCaptureCatalogCsvInput[],
): Promise<NetworkCaptureCatalogImportResult> {
  return request<NetworkCaptureCatalogImportResult>(
    "/network-capture/games/import-csv",
    {
      method: "POST",
      body: JSON.stringify({ games }),
    },
  );
}

/** Update a game URL in the MITM-only game catalog. */
export function updateNetworkCaptureCatalogGameUrl(
  gameId: number,
  url: string,
): Promise<NetworkCaptureCatalogGame> {
  return request<NetworkCaptureCatalogGame>(
    `/network-capture/games/${gameId}`,
    {
      method: "PATCH",
      body: JSON.stringify({ url }),
    },
  );
}

/** Delete a game from the MITM-only game catalog. */
export function deleteNetworkCaptureCatalogGame(
  gameId: number,
): Promise<void> {
  return request<void>(`/network-capture/games/${gameId}`, {
    method: "DELETE",
  });
}

/**
 * Fetch saved and active network capture sessions.
 */
export function getNetworkCaptureSessions(): Promise<NetworkCaptureSession[]> {
  return request<NetworkCaptureSession[]>("/network-capture/sessions");
}

/**
 * Fetch current progress for a network capture session.
 */
export function getNetworkCaptureSession(
  sessionId: string,
): Promise<NetworkCaptureSession> {
  return request<NetworkCaptureSession>(
    `/network-capture/sessions/${encodeURIComponent(sessionId)}`,
  );
}

/**
 * Stop a live network capture and finalize its server-side log file.
 */
export function stopNetworkCapture(sessionId: string): Promise<void> {
  return request<void>(
    `/network-capture/sessions/${encodeURIComponent(sessionId)}`,
    { method: "DELETE", signal: AbortSignal.timeout(60000) },
  );
}

/**
 * Delete traffic logs for the selected sessions while retaining their history.
 */
export function deleteNetworkCaptureLogs(
  sessionIds: string[],
): Promise<NetworkCaptureSession[]> {
  return request<NetworkCaptureSession[]>("/network-capture/sessions/logs", {
    method: "DELETE",
    body: JSON.stringify({ session_ids: sessionIds }),
    signal: AbortSignal.timeout(60000),
  });
}

/**
 * Permanently delete selected network capture sessions and their metadata.
 */
export function deleteNetworkCaptureHistory(
  sessionIds: string[],
): Promise<void> {
  return request<void>("/network-capture/sessions/history", {
    method: "DELETE",
    body: JSON.stringify({ session_ids: sessionIds }),
    signal: AbortSignal.timeout(60000),
  });
}

/**
 * Start an automated spin-and-screenshot run for a game.
 *
 * Pass `previewOnly` to open the game and stream live frames without clicking
 * spins. The ROI editor uses this instead of embedding the provider page in an
 * iframe, which many providers block.
 */
export function startScreenshotCapture(
  gameId: number,
  options: { previewOnly?: boolean } = {},
): Promise<ScreenshotCaptureSession> {
  return request<ScreenshotCaptureSession>("/screenshot-capture/sessions", {
    method: "POST",
    body: JSON.stringify({
      game_id: gameId,
      preview_only: options.previewOnly ?? false,
    }),
  });
}

/**
 * Fetch every screenshot capture session.
 */
export function getScreenshotCaptureSessions(): Promise<
  ScreenshotCaptureSession[]
> {
  return request<ScreenshotCaptureSession[]>("/screenshot-capture/sessions");
}

/**
 * List active and recent extractions (up to 50 run in parallel), newest
 * first, without their values.
 */
export function getGameCatalogScrapes(): Promise<GameCatalogScrapeSummary[]> {
  return request<GameCatalogScrapeSummary[]>("/game-catalog/scrapes");
}

/**
 * Start extracting values from a page using the supplied CSS selectors.
 */
export function startGameCatalogScrape(
  input: GameCatalogScrapeInput,
): Promise<GameCatalogScrape> {
  return request<GameCatalogScrape>("/game-catalog/scrapes", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

/**
 * Fetch progress or results for one server-side catalog scrape.
 */
export function getGameCatalogScrape(
  sessionId: string,
): Promise<GameCatalogScrape> {
  return request<GameCatalogScrape>(
    `/game-catalog/scrapes/${encodeURIComponent(sessionId)}`,
  );
}

/** Options that can change while an extraction runs. */
export interface GameCatalogScrapeOptions {
  auto_scroll?: boolean;
  load_more?: boolean;
}

/**
 * Turn automatic scrolling or "Load more" clicks on or off for a running
 * extraction.
 */
export function setGameCatalogScrapeOptions(
  sessionId: string,
  options: GameCatalogScrapeOptions,
): Promise<GameCatalogScrapeSummary> {
  return request<GameCatalogScrapeSummary>(
    `/game-catalog/scrapes/${encodeURIComponent(sessionId)}`,
    { method: "PATCH", body: JSON.stringify(options) },
  );
}

/**
 * Stop a catalog scrape, keep the values found so far, and close its browser.
 *
 * The API lets the run finish its current step (up to 30 s) so the result is
 * kept, so this waits longer than the default request timeout.
 */
export function stopGameCatalogScrape(sessionId: string): Promise<void> {
  return request<void>(
    `/game-catalog/scrapes/${encodeURIComponent(sessionId)}`,
    { method: "DELETE", signal: AbortSignal.timeout(45000) },
  );
}

/**
 * Fetch a screenshot capture session with its latest progress.
 */
export function getScreenshotCaptureSession(
  sessionId: string,
): Promise<ScreenshotCaptureSession> {
  return request<ScreenshotCaptureSession>(
    `/screenshot-capture/sessions/${encodeURIComponent(sessionId)}`,
  );
}

/**
 * Stop a running screenshot capture and close its Chrome context.
 */
export function stopScreenshotCapture(sessionId: string): Promise<void> {
  return request<void>(
    `/screenshot-capture/sessions/${encodeURIComponent(sessionId)}`,
    { method: "DELETE" },
  );
}

/**
 * Send a mouse or keyboard event to an active capture browser.
 */
export function sendScreenshotCaptureInput(
  sessionId: string,
  input: ScreenshotCaptureInput,
): Promise<void> {
  return request<void>(
    `/screenshot-capture/sessions/${encodeURIComponent(sessionId)}/input`,
    {
      method: "POST",
      body: JSON.stringify(input),
    },
  );
}

/**
 * Apply the current saved ROI set to an active capture session.
 */
export function refreshScreenshotCaptureRois(
  sessionId: string,
): Promise<void> {
  return request<void>(
    `/screenshot-capture/sessions/${encodeURIComponent(sessionId)}/refresh-rois`,
    { method: "POST" },
  );
}

/**
 * Start reading balance, bet, and win from a stored screenshot session.
 */
export function startOcrRun(
  gameId: number,
  sessionId: string,
): Promise<OcrRun> {
  return request<OcrRun>(`/games/${gameId}/ocr-runs`, {
    method: "POST",
    body: JSON.stringify({ session_id: sessionId }),
  });
}

/**
 * Fetch every OCR run for a game, oldest first.
 */
export function getOcrRuns(gameId: number): Promise<OcrRun[]> {
  return request<OcrRun[]>(`/games/${gameId}/ocr-runs`);
}

/**
 * Fetch one OCR run with its latest progress.
 */
export function getOcrRun(gameId: number, runId: string): Promise<OcrRun> {
  return request<OcrRun>(
    `/games/${gameId}/ocr-runs/${encodeURIComponent(runId)}`,
  );
}

/**
 * Stop an OCR run. Readings already stored are kept.
 */
export function stopOcrRun(gameId: number, runId: string): Promise<void> {
  return request<void>(
    `/games/${gameId}/ocr-runs/${encodeURIComponent(runId)}`,
    { method: "DELETE" },
  );
}

/**
 * Fetch stored OCR readings for a game in the requested spin order.
 *
 * Defaults to last spin first, matching the API default.
 */
export function getOcrReadings(
  gameId: number,
  params: {
    sessionId?: string;
    sort?: OcrSpinSort;
    skip?: number;
    limit?: number;
  } = {},
): Promise<OcrSpinReadingPage> {
  return request<OcrSpinReadingPage>(
    `/games/${gameId}/ocr-readings${buildQuery({
      session_id: params.sessionId,
      sort: params.sort,
      skip: params.skip,
      limit: params.limit,
    })}`,
  );
}

/**
 * Delete one stored reading from a session.
 */
export function deleteOcrReading(
  gameId: number,
  sessionId: string,
  readingId: number,
): Promise<void> {
  return request<void>(
    `/games/${gameId}/ocr-readings/${encodeURIComponent(
      sessionId,
    )}/${readingId}`,
    { method: "DELETE" },
  );
}

/**
 * Fetch reading totals for every session extracted from a game.
 */
export function getOcrSessions(
  gameId: number,
): Promise<OcrSessionSummary[]> {
  return request<OcrSessionSummary[]>(`/games/${gameId}/ocr-sessions`);
}

/**
 * Check every active reading in one session against the game's balance
 * formula.
 *
 * The API evaluates the whole session in spin order so the first row of any
 * page still has the preceding reading available for the comparison.
 */
export function getOcrBalanceCheck(
  gameId: number,
  sessionId: string,
): Promise<OcrBalanceCheck> {
  return request<OcrBalanceCheck>(
    `/games/${gameId}/ocr-sessions/${encodeURIComponent(
      sessionId,
    )}/balance-check`,
  );
}

/**
 * Fetch the most recently deleted readings for one session.
 *
 * The API keeps at most `limit` entries, newest deletion first, so the
 * editor can offer an undo action without storing state in the browser.
 */
export function getDeletedOcrReadings(
  gameId: number,
  sessionId: string,
  limit = 10,
): Promise<OcrDeletedSpinReading[]> {
  return request<OcrDeletedSpinReading[]>(
    `/games/${gameId}/ocr-readings/${encodeURIComponent(
      sessionId,
    )}/deleted${buildQuery({ limit })}`,
  );
}

/**
 * Restore one soft-deleted reading.
 */
export function restoreOcrReading(
  gameId: number,
  sessionId: string,
  readingId: number,
): Promise<OcrSpinReading> {
  return request<OcrSpinReading>(
    `/games/${gameId}/ocr-readings/${encodeURIComponent(
      sessionId,
    )}/${readingId}/restore`,
    { method: "POST" },
  );
}

/**
 * Save corrected balance, bet, win, or free-spin values for one reading.
 */
export function updateOcrReading(
  gameId: number,
  readingId: number,
  input: OcrSpinReadingUpdate,
): Promise<OcrSpinReading> {
  return request<OcrSpinReading>(
    `/games/${gameId}/ocr-readings/${readingId}`,
    {
      method: "PATCH",
      body: JSON.stringify(input),
    },
  );
}

/**
 * Apply one fixed bet value to every active reading in a stored session.
 */
export function updateOcrSessionBet(
  gameId: number,
  sessionId: string,
  bet: number,
): Promise<OcrSessionBetUpdateResult> {
  return request<OcrSessionBetUpdateResult>(
    `/games/${gameId}/ocr-readings/${encodeURIComponent(sessionId)}/bet`,
    {
      method: "PATCH",
      body: JSON.stringify({ bet }),
    },
  );
}

  /**
   * Delete every OCR reading for one stored screenshot session.
   */
  export function deleteOcrSessionReadings(
    gameId: number,
    sessionId: string,
  ): Promise<void> {
    return request<void>(
      `/games/${gameId}/ocr-readings/${encodeURIComponent(sessionId)}`,
      { method: "DELETE" },
    );
  }

  /**
   * Delete every OCR reading stored for a game.
   */
  export function deleteAllOcrReadings(gameId: number): Promise<void> {
    return request<void>(`/games/${gameId}/ocr-readings`, {
      method: "DELETE",
    });
  }

  /**
   * Create a game.
   */
  export function createGame(input: GameInput): Promise<Game> {
  return request<Game>("/games", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

/**
 * Update a game.
 */
export function updateGame(
  gameId: number,
  input: GameInput,
): Promise<Game> {
  return request<Game>(`/games/${gameId}`, {
    method: "PATCH",
    body: JSON.stringify(input),
  });
}

/** Update only the URL of an existing game. */
export function updateGameUrl(gameId: number, url: string): Promise<Game> {
  return request<Game>(`/games/${gameId}`, {
    method: "PATCH",
    body: JSON.stringify({ url }),
  });
}

/** Persist rows from an uploaded CSV as catalog games. */
export function importGamesCsv(
  games: GameCsvImportInput[],
): Promise<GameCsvImportResult> {
  return request<GameCsvImportResult>("/games/import-csv", {
    method: "POST",
    body: JSON.stringify({ games }),
  });
}

/**
 * Create a new ROI set and attach it to an existing game in one update.
 */
export function updateGameRoiSet(
  gameId: number,
  input: RoiSetInput,
): Promise<Game> {
  return request<Game>(`/games/${gameId}`, {
    method: "PATCH",
    body: JSON.stringify({ roi_set: input }),
  });
}

/**
 * Delete a game.
 */
export function deleteGame(gameId: number): Promise<void> {
  return request<void>(`/games/${gameId}`, { method: "DELETE" });
}

/**
 * Create a game provider.
 */
export function createProvider(
  input: GameProviderInput,
): Promise<GameProvider> {
  return request<GameProvider>("/game-providers", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

/**
 * Update a game provider.
 */
export function updateProvider(
  providerId: number,
  input: GameProviderInput,
): Promise<GameProvider> {
  return request<GameProvider>(`/game-providers/${providerId}`, {
    method: "PATCH",
    body: JSON.stringify(input),
  });
}

/**
 * Delete a game provider.
 */
export function deleteProvider(providerId: number): Promise<void> {
  return request<void>(`/game-providers/${providerId}`, {
    method: "DELETE",
  });
}

/**
 * Walk paginated API results until the reported total is reached or the
 * page cap is hit. The cap prevents runaway requests on unexpectedly large
 * catalogs during server rendering.
 */
async function getAllPages<T>(
  fetchPage: (skip: number) => Promise<Page<T>>,
  maxPages = 10,
): Promise<T[]> {
  const items: T[] = [];
  let skip = 0;

  for (let page = 0; page < maxPages; page += 1) {
    const result = await fetchPage(skip);
    items.push(...result.items);
    if (result.items.length === 0 || items.length >= result.total) {
      break;
    }
    skip += result.limit;
  }

  return items;
}

/**
 * Fetch up to 5,000 games (50 pages of 100 records).
 */
export function getAllGames(): Promise<Game[]> {
  return getAllPages((skip) => getGamesPage({ skip, limit: 100 }), 50);
}

/**
 * Fetch up to 5,000 game providers (50 pages of 100 records).
 */
export function getAllProviders(): Promise<GameProvider[]> {
  return getAllPages((skip) => getProvidersPage({ skip, limit: 100 }), 50);
}
