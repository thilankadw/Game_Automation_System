import Link from "next/link";
import { notFound, redirect } from "next/navigation";

import { EmptyState } from "@/components/empty-state";
import {
  ArrowLeftIcon,
  ArrowRightIcon,
  DatabaseIcon,
} from "@/components/icons";
import { OcrReadingsEditor } from "@/components/ocr-readings-editor";
import { PageHeader } from "@/components/page-header";
import {
  SCREENSHOT_BASE_URL,
  ApiError,
  type Game,
  type OcrBalanceCheck,
  type OcrDeletedSpinReading,
  type OcrSessionSummary,
  type OcrSpinReadingPage,
  type OcrSpinSort,
  getDeletedOcrReadings,
  getGame,
  getOcrBalanceCheck,
  getOcrReadings,
  getOcrSessions,
} from "@/lib/api";
import { formatDateTime, formatNumber } from "@/lib/format";

export const dynamic = "force-dynamic";

const PAGE_SIZE = 50;

interface SessionSpinDataPageProps {
  params: Promise<{ id: string; sessionId: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}

/**
 * Read the first value of a Next.js search parameter.
 */
function readParam(value: string | string[] | undefined): string {
  if (Array.isArray(value)) {
    return value[0] ?? "";
  }
  return value ?? "";
}

/**
 * Build a pagination or sort URL for one extracted session.
 *
 * Only non-default values are written to the URL so the common last-to-first
 * view keeps a clean address.
 */
function sessionHref(
  gameId: number,
  sessionId: string,
  options: { page?: number; sort?: OcrSpinSort } = {},
): string {
  const base = `/games/${gameId}/spin-data/${encodeURIComponent(sessionId)}`;
  const search = new URLSearchParams();

  if (options.page && options.page > 0) {
    search.set("page", String(options.page));
  }
  if (options.sort === "asc") {
    search.set("sort", "asc");
  }

  const query = search.toString();
  return query ? `${base}?${query}` : base;
}

/**
 * Edits the balance, bet, win, and free-spin values of one extraction run.
 *
 * Readings can be shown first-to-last or last-to-first by spin number, and
 * each row can be saved or deleted on its own.
 */
export default async function SessionSpinDataPage({
  params,
  searchParams,
}: SessionSpinDataPageProps) {
  const { id, sessionId } = await params;
  const gameId = Number.parseInt(id, 10);

  if (!Number.isFinite(gameId) || gameId <= 0) {
    notFound();
  }

  const query = await searchParams;
  const requestedPage = Number.parseInt(readParam(query.page), 10);
  const page =
    Number.isFinite(requestedPage) && requestedPage > 0 ? requestedPage : 0;
  const sort: OcrSpinSort = readParam(query.sort) === "asc" ? "asc" : "desc";
  const skip = page * PAGE_SIZE;

  let game: Game;

  try {
    game = await getGame(gameId);
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) {
      notFound();
    }

    return (
      <>
        <Link className="page-back" href="/games">
          <ArrowLeftIcon /> All games
        </Link>
        <PageHeader
          description="The extracted data workspace could not be loaded."
          eyebrow="Extracted data"
          title="Spin data unavailable"
        />
        <div className="error-panel">
          <div>
            <p className="error-panel-title">API request failed</p>
            <p className="error-panel-text">
              Start the API server and reload this page to inspect the game.
            </p>
          </div>
        </div>
      </>
    );
  }

  const [sessionsResult, readingsResult, deletedResult, checkResult] =
    await Promise.allSettled([
      getOcrSessions(game.id),
      getOcrReadings(game.id, {
        sessionId,
        sort,
        skip,
        limit: PAGE_SIZE,
      }),
      getDeletedOcrReadings(game.id, sessionId, 10),
      getOcrBalanceCheck(game.id, sessionId),
    ]);

  const sessions: OcrSessionSummary[] | null =
    sessionsResult.status === "fulfilled" ? sessionsResult.value : null;

  if (sessions !== null) {
    const summary = sessions.find(
      (session) => session.session_id === sessionId,
    );

    if (!summary) {
      notFound();
    }
  }

  const readingsPage: OcrSpinReadingPage | null =
    readingsResult.status === "fulfilled" ? readingsResult.value : null;
  const summary =
    sessions?.find((session) => session.session_id === sessionId) ?? null;
  const readings = readingsPage?.items ?? [];
  const total = readingsPage?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  // Deleting the last row on a page can leave it past the end. Send the
  // operator to the final page instead of showing an empty table.
  if (page > 0 && readings.length === 0) {
    redirect(
      sessionHref(game.id, sessionId, {
        page: Math.max(totalPages - 1, 0),
        sort,
      }),
    );
  }

  const currentPage = Math.min(page, totalPages - 1);
  const firstShown = currentPage * PAGE_SIZE + 1;
  const lastShown = currentPage * PAGE_SIZE + readings.length;
  const deletedReadings: OcrDeletedSpinReading[] =
    deletedResult.status === "fulfilled" ? deletedResult.value : [];
  const balanceCheck: OcrBalanceCheck | null =
    checkResult.status === "fulfilled" ? checkResult.value : null;
  const hasEditorContent =
    readingsPage !== null &&
    (readings.length > 0 || deletedReadings.length > 0);

  return (
    <>
      <Link className="page-back" href={`/games/${game.id}/spin-data`}>
        <ArrowLeftIcon /> All sessions
      </Link>

      <PageHeader
        actions={
          <Link className="button" href={`/games/${game.id}`}>
            Game workspace
          </Link>
        }
        description={
          summary
            ? `${game.name} · ${formatNumber(
                summary.reading_count,
              )} readings · ${formatNumber(
                summary.freespin_count,
              )} free spins · extracted ${formatDateTime(
                summary.latest_reading_at,
              )}`
            : `${game.name} · extracted spin data`
        }
        eyebrow="Extracted data"
        title={`Session ${sessionId.slice(0, 8)}`}
      />

      <section className="card">
        <div className="card-header">
          <div className="card-title-group">
            <h2 className="card-title">Editable readings</h2>
            <p className="card-subtitle">
              Correct an amount, set the bet for the whole session, mark a free
              spin, or delete a spin.
            </p>
          </div>
          <div className="card-header-actions">
            <span
              className={
                total > 0 ? "badge badge-accent" : "badge badge-muted"
              }
            >
              {formatNumber(total)} {total === 1 ? "reading" : "readings"}
            </span>
            {total > 0 ? (
              // Plain anchor: the response is a file download, not a page.
              <a
                className="button button-sm"
                download
                href={`/games/${game.id}/spin-data/${encodeURIComponent(
                  sessionId,
                )}/export`}
              >
                Export CSV
              </a>
            ) : null}
            <div aria-label="Spin order" className="ocr-sort" role="group">
              <Link
                aria-current={sort === "asc" ? "true" : undefined}
                className="ocr-sort-option"
                href={sessionHref(game.id, sessionId, { sort: "asc" })}
              >
                First → last
              </Link>
              <Link
                aria-current={sort === "desc" ? "true" : undefined}
                className="ocr-sort-option"
                href={sessionHref(game.id, sessionId, { sort: "desc" })}
              >
                Last → first
              </Link>
            </div>
          </div>
        </div>

        {readingsPage === null ? (
          <div className="card-body">
            <div className="error-panel">
              <div>
                <p className="error-panel-title">Readings unavailable</p>
                <p className="error-panel-text">
                  Start the API server and reload this page to load the session.
                </p>
              </div>
            </div>
          </div>
        ) : hasEditorContent ? (
          <>
            <OcrReadingsEditor
              apiBaseUrl={SCREENSHOT_BASE_URL}
              balanceCheck={balanceCheck}
              deletedReadings={deletedReadings}
              gameId={game.id}
              readings={readings}
              sessionId={sessionId}
              totalReadings={total}
            />
            {readings.length > 0 ? (
              <div className="pagination">
                <p className="pagination-info">
                  Showing {formatNumber(firstShown)}–
                  {formatNumber(lastShown)} of {formatNumber(total)}
                </p>
                <div className="pagination-links">
                  <Link
                    aria-disabled={currentPage === 0}
                    className="pagination-link"
                    href={sessionHref(game.id, sessionId, {
                      page: currentPage - 1,
                      sort,
                    })}
                  >
                    Previous
                  </Link>
                  <span className="pagination-link" aria-disabled="true">
                    {currentPage + 1} / {totalPages}
                  </span>
                  <Link
                    aria-disabled={currentPage >= totalPages - 1}
                    className="pagination-link"
                    href={sessionHref(game.id, sessionId, {
                      page: currentPage + 1,
                      sort,
                    })}
                  >
                    Next
                  </Link>
                </div>
              </div>
            ) : null}
          </>
        ) : (
          <div className="card-body">
            <EmptyState
              description="This session has no stored readings. Run OCR again or return to the session list."
              icon={<DatabaseIcon />}
              title="No readings to edit"
            />
            <div className="empty-state-actions">
              <Link className="button" href={`/games/${game.id}/spin-data`}>
                <ArrowRightIcon /> All sessions
              </Link>
            </div>
          </div>
        )}
      </section>
    </>
  );
}
