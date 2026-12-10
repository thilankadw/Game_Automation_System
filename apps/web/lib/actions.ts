"use server";

import { revalidatePath } from "next/cache";

import type { ActionResult } from "@/lib/action-result";
import {
  type GameCatalogScrape,
  type GameCatalogScrapeSummary,
  type GameCatalogScrapeInput,
  type GameCsvImportInput,
  type GameCsvImportResult,
  type GameInput,
  type GameProvider,
  type GameProviderInput,
  type OcrRun,
  type OcrSpinReadingUpdate,
  type NetworkCaptureSession,
  type NetworkCaptureInput,
  type NetworkCaptureCatalogCsvInput,
  type NetworkCaptureCatalogImportResult,
  type RoiCaptureSession,
  type RoiInput,
  type RoiName,
  type RoiSet,
  type RoiSetInput,
  type ScreenshotCaptureSession,
  type ScreenshotCaptureInput,
  ApiError,
  createGame,
  createProvider,
  createRoiSet,
  deleteAllOcrReadings,
  deleteAllStoredScreenshots,
  deleteGame,
  deleteOcrReading,
  deleteOcrSessionReadings,
  deleteProvider,
  deleteRoiSet,
  deleteStoredScreenshotSession,
  getGameCatalogScrape,
  getGameCatalogScrapes,
  setGameCatalogScrapeOptions,
  type GameCatalogScrapeOptions,
  getOcrRun,
  getOcrRuns,
  getNetworkCaptureSession,
  getNetworkCaptureSessions,
  deleteNetworkCaptureLogs,
  deleteNetworkCaptureHistory,
  deleteNetworkCaptureCatalogGame,
  getProvidersPage,
  getRoiCaptureSessions,
  getRoiSets,
  getScreenshotCaptureSession,
  getScreenshotCaptureSessions,
  importGamesCsv,
  importNetworkCaptureCatalogGamesCsv,
  refreshScreenshotCaptureRois,
  restoreOcrReading,
  startOcrRun,
  startNetworkCapture,
  startRoiCapture,
  startGameCatalogScrape,
  startScreenshotCapture,
  sendScreenshotCaptureInput,
  stopOcrRun,
  stopNetworkCapture,
  stopRoiCapture,
  stopGameCatalogScrape,
  stopScreenshotCapture,
  updateGame,
  updateGameUrl,
  updateNetworkCaptureCatalogGameUrl,
  updateGameRoiSet,
  updateOcrReading,
  updateOcrSessionBet,
  updateProvider,
  updateRoiSet,
} from "@/lib/api";

/** Result of a screenshot capture action that returns session state. */
export type ScreenshotSessionResult =
  | { ok: true; session: ScreenshotCaptureSession }
  | { ok: false; error: string };

/** Result of starting or refreshing a network capture session. */
export type NetworkCaptureSessionResult =
  | { ok: true; session: NetworkCaptureSession }
  | { ok: false; error: string };

export type NetworkCaptureCatalogImportActionResult =
  | ({ ok: true } & NetworkCaptureCatalogImportResult)
  | { ok: false; error: string };

export type NetworkCaptureCatalogUrlActionResult =
  | { ok: true; url: string }
  | { ok: false; error: string };

/** Result of deleting network capture logs while retaining session history. */
export type NetworkCaptureLogDeleteResult =
  | { ok: true; sessions: NetworkCaptureSession[] }
  | { ok: false; error: string };

/** Result of permanently deleting network capture history. */
export type NetworkCaptureHistoryDeleteResult = ActionResult;

/** Result of an OCR action that returns run state. */
export type OcrRunResult =
  | { ok: true; run: OcrRun }
  | { ok: false; error: string };

/** Result of a catalog scrape action that returns session state. */
export type GameCatalogScrapeResult =
  | { ok: true; session: GameCatalogScrape }
  | { ok: false; error: string };

/** Result of listing the active and recent web extractions. */
export type GameCatalogScrapeListResult =
  | { ok: true; sessions: GameCatalogScrapeSummary[] }
  | { ok: false; error: string };

/** Result of persisting an uploaded games CSV. */
export type GameCsvImportActionResult =
  | ({ ok: true } & GameCsvImportResult)
  | { ok: false; error: string };

/** Result of changing a catalog game's URL. */
export type GameUrlUpdateResult =
  | { ok: true; gameId: number; url: string }
  | { ok: false; error: string };

/** Active work currently running for one game. */
export interface GameProcessSnapshot {
  captures: ScreenshotCaptureSession[];
  ocrRuns: OcrRun[];
  roiSessions: RoiCaptureSession[];
}

/** Result of polling the processes attached to a game. */
export type GameProcessesResult =
  | ({ ok: true } & GameProcessSnapshot)
  | { ok: false; error: string };

/** Result of loading a provider's ROI sets for the game form. */
export type RoiSetListResult =
  | { ok: true; roiSets: RoiSet[] }
  | { ok: false; error: string };

/** Result of creating and assigning an ROI set to a game. */
export type AssignedRoiSetResult =
  | { ok: true; roiSet: RoiSet }
  | { ok: false; error: string };

/** Convert an unknown failure into a message that is safe to show in the UI. */
function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    return error.message;
  }
  if (error instanceof Error && error.message) {
    return error.message;
  }
  return "Something went wrong. Try again.";
}

/** Refresh every page that renders provider or game catalog data. */
function revalidateCatalog(): void {
  revalidatePath("/");
  revalidatePath("/games", "layout");
  revalidatePath("/providers", "layout");
}

/** Normalize and validate game form input before sending it to the API. */
function normalizeGameInput(input: GameInput): GameInput | string {
  const name = input.name.trim();
  const url = input.url.trim();

  if (!name) {
    return "Game name is required.";
  }
  if (!url) {
    return "Game URL is required.";
  }
  if (
    !Number.isInteger(input.game_provider_id) ||
    input.game_provider_id <= 0
  ) {
    return "Select a game provider.";
  }

  const spins = Number(input.number_of_spins);
  if (!Number.isInteger(spins) || spins < 0) {
    return "Number of spins must be a non-negative whole number.";
  }

  const spinWait = Number(input.spin_wait_seconds);
  if (!Number.isInteger(spinWait) || spinWait < 0) {
    return "Spin wait must be a non-negative whole number of seconds.";
  }

  const balanceFormula = input.balance_check_formula.trim();
  if (!balanceFormula) {
    return "Balance check formula is required.";
  }

  return {
    name,
    url,
    number_of_spins: spins,
    spin_wait_seconds: spinWait,
    game_provider_id: input.game_provider_id,
    roi_set_id: input.roi_set_id ?? null,
    balance_check_formula: balanceFormula,
  };
}

/** Normalize and validate a provider name before sending it to the API. */
function normalizeProviderInput(
  input: GameProviderInput,
): GameProviderInput | string {
  const name = input.name.trim();
  if (!name) {
    return "Provider name is required.";
  }
  return { name };
}

const ROI_NAMES: readonly RoiName[] = [
  "canvas",
  "spin_button",
  "balance",
  "bet",
  "win",
];

/** Normalize and validate ROI set input before sending it to the API. */
function normalizeRoiSetInput(
  input: RoiSetInput,
  requireName: boolean,
): RoiSetInput | string {
  const name = input.name?.trim() ?? "";

  if (requireName && !name) {
    return "ROI set name is required.";
  }
  if (name.length > 255) {
    return "ROI set name must be 255 characters or fewer.";
  }

  const rois: RoiInput[] = [];
  const seen = new Set<RoiName>();

  for (const roi of input.rois ?? []) {
    if (!ROI_NAMES.includes(roi.name)) {
      return "Unknown ROI region.";
    }
    if (seen.has(roi.name)) {
      return "Each ROI region can appear only once per set.";
    }
    seen.add(roi.name);

    if (
      !Number.isInteger(roi.x) ||
      !Number.isInteger(roi.y) ||
      !Number.isInteger(roi.width) ||
      !Number.isInteger(roi.height) ||
      roi.x < 0 ||
      roi.y < 0 ||
      roi.width <= 0 ||
      roi.height <= 0
    ) {
      return "ROI regions need whole-number coordinates, with x/y at least 0 and width/height above 0.";
    }

    rois.push({
      name: roi.name,
      x: roi.x,
      y: roi.y,
      width: roi.width,
      height: roi.height,
    });
  }

  return name ? { name, rois } : { rois };
}

/** Create a game from validated form input. */
export async function createGameAction(
  input: GameInput,
): Promise<ActionResult> {
  const normalized = normalizeGameInput(input);
  if (typeof normalized === "string") {
    return { ok: false, error: normalized };
  }

  try {
    await createGame(normalized);
    revalidateCatalog();
    return { ok: true };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Update a game from validated form input. */
export async function updateGameAction(
  gameId: number,
  input: GameInput,
): Promise<ActionResult> {
  const normalized = normalizeGameInput(input);
  if (typeof normalized === "string") {
    return { ok: false, error: normalized };
  }

  try {
    await updateGame(gameId, normalized);
    revalidateCatalog();
    return { ok: true };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Delete a game. */
export async function deleteGameAction(
  gameId: number,
): Promise<ActionResult> {
  try {
    await deleteGame(gameId);
    revalidateCatalog();
    return { ok: true };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Persist CSV rows and return the resulting database records. */
export async function importGamesCsvAction(
  games: GameCsvImportInput[],
): Promise<GameCsvImportActionResult> {
  try {
    const result = await importGamesCsv(games);
    revalidateCatalog();
    return { ok: true, ...result };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Update only a game's URL. */
export async function updateGameUrlAction(
  gameId: number,
  url: string,
): Promise<GameUrlUpdateResult> {
  const normalizedUrl = url.trim();
  if (!normalizedUrl) {
    return { ok: false, error: "Game URL is required." };
  }

  try {
    const game = await updateGameUrl(gameId, normalizedUrl);
    revalidateCatalog();
    return { ok: true, gameId: game.id, url: game.url };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Create a game provider. */
export async function createProviderAction(
  input: GameProviderInput,
): Promise<ActionResult> {
  const normalized = normalizeProviderInput(input);
  if (typeof normalized === "string") {
    return { ok: false, error: normalized };
  }

  try {
    await createProvider(normalized);
    revalidateCatalog();
    return { ok: true };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Update a game provider. */
export async function updateProviderAction(
  providerId: number,
  input: GameProviderInput,
): Promise<ActionResult> {
  const normalized = normalizeProviderInput(input);
  if (typeof normalized === "string") {
    return { ok: false, error: normalized };
  }

  try {
    await updateProvider(providerId, normalized);
    revalidateCatalog();
    return { ok: true };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Delete a game provider. */
export async function deleteProviderAction(
  providerId: number,
): Promise<ActionResult> {
  try {
    await deleteProvider(providerId);
    revalidateCatalog();
    return { ok: true };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Load a provider's ROI sets so a game can be assigned one. */
export async function getRoiSetsAction(
  providerId: number,
): Promise<RoiSetListResult> {
  try {
    return { ok: true, roiSets: await getRoiSets(providerId) };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Create a ROI set for a provider; a blank name lets the API auto-name it. */
export async function createRoiSetAction(
  providerId: number,
  input: RoiSetInput,
): Promise<ActionResult> {
  const normalized = normalizeRoiSetInput(input, false);
  if (typeof normalized === "string") {
    return { ok: false, error: normalized };
  }

  try {
    await createRoiSet(providerId, normalized);
    revalidateCatalog();
    return { ok: true };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Update a ROI set's name and regions. */
export async function updateRoiSetAction(
  roiSetId: number,
  input: RoiSetInput,
): Promise<ActionResult> {
  const normalized = normalizeRoiSetInput(input, true);
  if (typeof normalized === "string") {
    return { ok: false, error: normalized };
  }

  try {
    await updateRoiSet(roiSetId, normalized);
    revalidateCatalog();
    return { ok: true };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Create a new ROI set and assign it to the game atomically. */
export async function createAndAssignRoiSetAction(
  gameId: number,
  input: RoiSetInput,
): Promise<AssignedRoiSetResult> {
  if (!Number.isInteger(gameId) || gameId <= 0) {
    return { ok: false, error: "Select a valid game." };
  }

  const normalized = normalizeRoiSetInput(input, false);
  if (typeof normalized === "string") {
    return { ok: false, error: normalized };
  }

  try {
    const game = await updateGameRoiSet(gameId, normalized);
    if (!game.roi_set) {
      return {
        ok: false,
        error: "The ROI set was not returned after assigning it to the game.",
      };
    }
    revalidateCatalog();
    return { ok: true, roiSet: game.roi_set };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Delete a ROI set and its regions. */
export async function deleteRoiSetAction(
  roiSetId: number,
): Promise<ActionResult> {
  try {
    await deleteRoiSet(roiSetId);
    revalidateCatalog();
    return { ok: true };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Open a headed Chrome window so the user can play and draw ROIs. */
export async function startRoiCaptureAction(
  gameId: number,
): Promise<ActionResult & { reused?: boolean }> {
  try {
    const session = await startRoiCapture(gameId);
    return { ok: true, reused: session.reused };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Start collecting network traffic for a catalog game. */
export async function startNetworkCaptureAction(
  input: NetworkCaptureInput,
): Promise<NetworkCaptureSessionResult> {
  try {
    const session = await startNetworkCapture(input);
    return { ok: true, session };
  } catch (error) {
    if (
      error instanceof ApiError &&
      error.status === 404 &&
      error.message === "Not Found"
    ) {
      return {
        ok: false,
        error:
          "The running API does not include Network Capture routes. Restart the API from apps/api, then try again.",
      };
    }
    return { ok: false, error: errorMessage(error) };
  }
}

/** Import CSV rows into the separate network capture catalog. */
export async function importNetworkCaptureCatalogAction(
  games: NetworkCaptureCatalogCsvInput[],
): Promise<NetworkCaptureCatalogImportActionResult> {
  try {
    const result = await importNetworkCaptureCatalogGamesCsv(games);
    revalidatePath("/network-capture");
    return { ok: true, ...result };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Update a game URL in the separate network capture catalog. */
export async function updateNetworkCaptureCatalogGameUrlAction(
  gameId: number,
  url: string,
): Promise<NetworkCaptureCatalogUrlActionResult> {
  try {
    const game = await updateNetworkCaptureCatalogGameUrl(gameId, url);
    revalidatePath("/network-capture");
    return { ok: true, url: game.url };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Delete a game from the separate network capture catalog. */
export async function deleteNetworkCaptureCatalogGameAction(
  gameId: number,
): Promise<ActionResult> {
  try {
    await deleteNetworkCaptureCatalogGame(gameId);
    revalidatePath("/network-capture");
    return { ok: true };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Fetch the latest state of a network capture. */
export async function getNetworkCaptureSessionAction(
  sessionId: string,
): Promise<NetworkCaptureSessionResult> {
  try {
    const session = await getNetworkCaptureSession(sessionId);
    return { ok: true, session };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Stop an active network capture. */
export async function stopNetworkCaptureAction(
  sessionId: string,
): Promise<ActionResult> {
  try {
    await stopNetworkCapture(sessionId);
    return { ok: true };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Stop active captures and delete selected sessions' log files. */
export async function deleteNetworkCaptureLogsAction(
  sessionIds: string[],
): Promise<NetworkCaptureLogDeleteResult> {
  try {
    const sessions = await deleteNetworkCaptureLogs(sessionIds);
    return { ok: true, sessions };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Permanently delete selected network capture sessions and their metadata. */
export async function deleteNetworkCaptureHistoryAction(
  sessionIds: string[],
): Promise<NetworkCaptureHistoryDeleteResult> {
  try {
    await deleteNetworkCaptureHistory(sessionIds);
    return { ok: true };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Start a selector-based extraction in the API server's browser. */
export async function startGameCatalogScrapeAction(
  input: GameCatalogScrapeInput,
): Promise<GameCatalogScrapeResult> {
  try {
    const session = await startGameCatalogScrape(input);
    return { ok: true, session };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Fetch the latest progress or results for a catalog scrape. */
export async function getGameCatalogScrapeAction(
  sessionId: string,
): Promise<GameCatalogScrapeResult> {
  try {
    const session = await getGameCatalogScrape(sessionId);
    return { ok: true, session };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** List active and recent web extractions without their values. */
export async function getGameCatalogScrapesAction(): Promise<GameCatalogScrapeListResult> {
  try {
    const sessions = await getGameCatalogScrapes();
    return { ok: true, sessions };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Turn automatic scrolling or "Load more" clicks on or off while running. */
export async function setGameCatalogScrapeOptionsAction(
  sessionId: string,
  options: GameCatalogScrapeOptions,
): Promise<ActionResult> {
  try {
    await setGameCatalogScrapeOptions(sessionId, options);
    return { ok: true };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Stop an active catalog scrape. */
export async function stopGameCatalogScrapeAction(
  sessionId: string,
): Promise<ActionResult> {
  try {
    await stopGameCatalogScrape(sessionId);
    return { ok: true };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Close a live ROI capture window. */
export async function stopRoiCaptureAction(
  sessionId: string,
): Promise<ActionResult> {
  try {
    await stopRoiCapture(sessionId);
    return { ok: true };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Start an automated screenshot run for a game. */
export async function startScreenshotCaptureAction(
  gameId: number,
): Promise<ScreenshotSessionResult> {
  try {
    const session = await startScreenshotCapture(gameId);
    return { ok: true, session };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/**
 * Start a live server-browser preview for drawing ROIs.
 *
 * The browser opens the game as a top-level page, so providers that reject
 * cross-origin iframe ancestors still render. No spins are clicked and no
 * screenshots are saved.
 */
export async function startRoiPreviewAction(
  gameId: number,
): Promise<ScreenshotSessionResult> {
  try {
    const session = await startScreenshotCapture(gameId, {
      previewOnly: true,
    });
    return { ok: true, session };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Poll a screenshot run for its latest progress. */
export async function getScreenshotCaptureSessionAction(
  sessionId: string,
): Promise<ScreenshotSessionResult> {
  try {
    const session = await getScreenshotCaptureSession(sessionId);
    return { ok: true, session };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Stop a running screenshot capture. */
export async function stopScreenshotCaptureAction(
  sessionId: string,
): Promise<ActionResult> {
  try {
    await stopScreenshotCapture(sessionId);
    return { ok: true };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Forward user input to the live capture browser. */
export async function sendScreenshotCaptureInputAction(
  sessionId: string,
  input: ScreenshotCaptureInput,
): Promise<ActionResult> {
  try {
    await sendScreenshotCaptureInput(sessionId, input);
    return { ok: true };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Reload the saved ROI set into an active screenshot capture. */
export async function refreshScreenshotCaptureRoisAction(
  sessionId: string,
): Promise<ActionResult> {
  try {
    await refreshScreenshotCaptureRois(sessionId);
    return { ok: true };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Active statuses shared by capture and OCR runs. */
const ACTIVE_RUN_STATUSES: ReadonlySet<string> = new Set([
  "starting",
  "running",
]);

/**
 * Load every process that is currently running for a game.
 *
 * The screenshot and ROI endpoints return all live sessions, so they are
 * filtered to this game here rather than making the browser request and filter
 * on its own.
 */
export async function getGameProcessesAction(
  gameId: number,
): Promise<GameProcessesResult> {
  if (!Number.isInteger(gameId) || gameId <= 0) {
    return { ok: false, error: "Select a valid game." };
  }

  try {
    const [captures, ocrRuns, roiSessions] = await Promise.all([
      getScreenshotCaptureSessions(),
      getOcrRuns(gameId),
      getRoiCaptureSessions(),
    ]);

    return {
      ok: true,
      captures: captures.filter(
        (session) =>
          session.game_id === gameId &&
          ACTIVE_RUN_STATUSES.has(session.status),
      ),
      ocrRuns: ocrRuns.filter((run) => ACTIVE_RUN_STATUSES.has(run.status)),
      roiSessions: roiSessions.filter(
        (session) => session.game_id === gameId,
      ),
    };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Start reading balance, bet, and win from a stored screenshot session. */
export async function startOcrRunAction(
  gameId: number,
  sessionId: string,
): Promise<OcrRunResult> {
  const normalizedSessionId = sessionId.trim();
  if (!Number.isInteger(gameId) || gameId <= 0) {
    return { ok: false, error: "Select a valid game." };
  }
  if (!normalizedSessionId) {
    return { ok: false, error: "Select a screenshot session." };
  }

  try {
    const run = await startOcrRun(gameId, normalizedSessionId);
    return { ok: true, run };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Poll an OCR run for its latest progress. */
export async function getOcrRunAction(
  gameId: number,
  runId: string,
): Promise<OcrRunResult> {
  try {
    const run = await getOcrRun(gameId, runId);
    return { ok: true, run };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Stop a running OCR extraction. */
export async function stopOcrRunAction(
  gameId: number,
  runId: string,
): Promise<ActionResult> {
  try {
    await stopOcrRun(gameId, runId);
    return { ok: true };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Delete every OCR reading extracted from one stored session. */
export async function deleteOcrSessionReadingsAction(
  gameId: number,
  sessionId: string,
): Promise<ActionResult> {
  const normalizedSessionId = sessionId.trim();
  if (!Number.isInteger(gameId) || gameId <= 0) {
    return { ok: false, error: "Select a valid game." };
  }
  if (!normalizedSessionId) {
    return { ok: false, error: "Select a screenshot session." };
  }

  try {
    await deleteOcrSessionReadings(gameId, normalizedSessionId);
    revalidatePath(`/games/${gameId}`);
    return { ok: true };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Delete every OCR reading stored for a game. */
export async function deleteAllOcrReadingsAction(
  gameId: number,
): Promise<ActionResult> {
  if (!Number.isInteger(gameId) || gameId <= 0) {
    return { ok: false, error: "Select a valid game." };
  }

  try {
    await deleteAllOcrReadings(gameId);
    revalidatePath(`/games/${gameId}`);
    return { ok: true };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Round a corrected amount to the precision stored by the API. */
function roundAmount(value: number): number {
  return Math.round(value * 100) / 100;
}

/**
 * Validate and save corrected values for one extracted spin reading.
 *
 * Amounts are sent as null when the input is blank so a value that OCR read
 * incorrectly can be cleared instead of replaced.
 */
export async function updateOcrReadingAction(
  gameId: number,
  readingId: number,
  input: OcrSpinReadingUpdate,
): Promise<ActionResult> {
  if (!Number.isInteger(gameId) || gameId <= 0) {
    return { ok: false, error: "Select a valid game." };
  }
  if (!Number.isInteger(readingId) || readingId <= 0) {
    return { ok: false, error: "Select a valid reading." };
  }

  for (const amount of [input.balance, input.bet, input.win]) {
    if (
      amount !== null &&
      (!Number.isFinite(amount) || amount < 0)
    ) {
      return {
        ok: false,
        error: "Balance, bet, and win must be zero or more.",
      };
    }
  }

  try {
    await updateOcrReading(gameId, readingId, {
      balance: input.balance === null ? null : roundAmount(input.balance),
      bet: input.bet === null ? null : roundAmount(input.bet),
      win: input.win === null ? null : roundAmount(input.win),
      is_freespin: input.is_freespin,
    });
    revalidatePath(`/games/${gameId}`, "layout");
    return { ok: true };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/**
 * Validate and apply one fixed bet value to every reading in a session.
 *
 * The bet is a fixed stake for a session, so this corrects a misread stake
 * everywhere at once instead of requiring a save per row.
 */
export async function updateOcrSessionBetAction(
  gameId: number,
  sessionId: string,
  bet: number,
): Promise<ActionResult> {
  const normalizedSessionId = sessionId.trim();
  if (!Number.isInteger(gameId) || gameId <= 0) {
    return { ok: false, error: "Select a valid game." };
  }
  if (!normalizedSessionId) {
    return { ok: false, error: "Select a screenshot session." };
  }
  if (!Number.isFinite(bet) || bet < 0) {
    return { ok: false, error: "Bet must be zero or more." };
  }

  try {
    await updateOcrSessionBet(
      gameId,
      normalizedSessionId,
      roundAmount(bet),
    );
    revalidatePath(`/games/${gameId}`, "layout");
    return { ok: true };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/**
 * Validate and delete one extracted spin reading.
 *
 * Revalidates the whole game subtree so the session editor, the session
 * overview, and the game page all reflect the new reading count.
 */
export async function deleteOcrReadingAction(
  gameId: number,
  sessionId: string,
  readingId: number,
): Promise<ActionResult> {
  const normalizedSessionId = sessionId.trim();
  if (!Number.isInteger(gameId) || gameId <= 0) {
    return { ok: false, error: "Select a valid game." };
  }
  if (!normalizedSessionId) {
    return { ok: false, error: "Select a screenshot session." };
  }
  if (!Number.isInteger(readingId) || readingId <= 0) {
    return { ok: false, error: "Select a valid reading." };
  }

  try {
    await deleteOcrReading(gameId, normalizedSessionId, readingId);
    revalidatePath(`/games/${gameId}`, "layout");
    return { ok: true };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Delete one stored screenshot session for a game. */
export async function deleteScreenshotSessionAction(
  gameId: number,
  sessionId: string,
): Promise<ActionResult> {
  const normalizedSessionId = sessionId.trim();
  if (!Number.isInteger(gameId) || gameId <= 0) {
    return { ok: false, error: "Select a valid game." };
  }
  if (!normalizedSessionId) {
    return { ok: false, error: "Select a screenshot session." };
  }

  try {
    await deleteStoredScreenshotSession(gameId, normalizedSessionId);
    revalidatePath(`/games/${gameId}`);
    return { ok: true };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/**
 * Validate and restore one soft-deleted spin reading.
 *
 * Used by the undo list so an accidental delete can be reversed without
 * re-entering the corrected amounts.
 */
export async function restoreOcrReadingAction(
  gameId: number,
  sessionId: string,
  readingId: number,
): Promise<ActionResult> {
  const normalizedSessionId = sessionId.trim();
  if (!Number.isInteger(gameId) || gameId <= 0) {
    return { ok: false, error: "Select a valid game." };
  }
  if (!normalizedSessionId) {
    return { ok: false, error: "Select a screenshot session." };
  }
  if (!Number.isInteger(readingId) || readingId <= 0) {
    return { ok: false, error: "Select a valid reading." };
  }

  try {
    await restoreOcrReading(gameId, normalizedSessionId, readingId);
    revalidatePath(`/games/${gameId}`, "layout");
    return { ok: true };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Delete every stored screenshot session for a game. */
export async function deleteAllScreenshotsAction(
  gameId: number,
): Promise<ActionResult> {
  if (!Number.isInteger(gameId) || gameId <= 0) {
    return { ok: false, error: "Select a valid game." };
  }

  try {
    await deleteAllStoredScreenshots(gameId);
    revalidatePath(`/games/${gameId}`);
    return { ok: true };
  } catch (error) {
    return { ok: false, error: errorMessage(error) };
  }
}

/** Search providers by name for the game form's combobox. */
export async function searchProvidersAction(
  query: string,
): Promise<GameProvider[]> {
  try {
    const page = await getProvidersPage({
      name: query.trim() || undefined,
      limit: 50,
    });
    return page.items;
  } catch {
    return [];
  }
}
