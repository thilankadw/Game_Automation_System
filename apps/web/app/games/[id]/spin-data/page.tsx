import Link from "next/link";
import { notFound } from "next/navigation";

import { EmptyState } from "@/components/empty-state";
import {
  ArrowLeftIcon,
  ArrowRightIcon,
  DatabaseIcon,
} from "@/components/icons";
import { PageHeader } from "@/components/page-header";
import {
  ApiError,
  type Game,
  type OcrSessionSummary,
  getGame,
  getOcrSessions,
} from "@/lib/api";
import { formatDateTime, formatNumber } from "@/lib/format";

export const dynamic = "force-dynamic";

interface SpinDataPageProps {
  params: Promise<{ id: string }>;
}

/**
 * Lists the screenshot sessions that have extracted spin readings for a game.
 *
 * Each session opens a dedicated editor so corrections stay scoped to one
 * extraction run instead of mixing thousands of spins on a single screen.
 */
export default async function SpinDataPage({ params }: SpinDataPageProps) {
  const { id } = await params;
  const gameId = Number.parseInt(id, 10);

  if (!Number.isFinite(gameId) || gameId <= 0) {
    notFound();
  }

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

  let sessions: OcrSessionSummary[] | null = null;

  try {
    sessions = await getOcrSessions(game.id);
  } catch {
    sessions = null;
  }

  const totalReadings =
    sessions?.reduce((total, session) => total + session.reading_count, 0) ??
    0;
  const totalFreespins =
    sessions?.reduce((total, session) => total + session.freespin_count, 0) ??
    0;

  return (
    <>
      <Link className="page-back" href={`/games/${game.id}`}>
        <ArrowLeftIcon /> {game.name}
      </Link>

      <PageHeader
        actions={
          <span
            className={
              totalReadings > 0 ? "badge badge-accent" : "badge badge-muted"
            }
          >
            {sessions === null
              ? "Unavailable"
              : `${formatNumber(totalReadings)} readings`}
          </span>
        }
        description="Review and correct the balance, bet, win, and free-spin values stored for each extraction session."
        eyebrow="Extracted data"
        title={`${game.name} spin data`}
      />

      <section className="card">
        <div className="card-header">
          <div className="card-title-group">
            <h2 className="card-title">Sessions</h2>
            <p className="card-subtitle">
              {sessions === null
                ? "Session totals could not be loaded."
                : `${formatNumber(totalFreespins)} readings marked as free spins.`}
            </p>
          </div>
          <span
            className={
              sessions && sessions.length > 0
                ? "badge badge-accent"
                : "badge badge-muted"
            }
          >
            {sessions === null
              ? "Unavailable"
              : `${formatNumber(sessions.length)} ${
                  sessions.length === 1 ? "session" : "sessions"
                }`}
          </span>
        </div>

        {sessions === null ? (
          <div className="card-body">
            <div className="error-panel">
              <div>
                <p className="error-panel-title">Spin data unavailable</p>
                <p className="error-panel-text">
                  Start the API server and reload this page to load extracted
                  readings.
                </p>
              </div>
            </div>
          </div>
        ) : sessions.length > 0 ? (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Session</th>
                  <th className="numeric" scope="col">
                    Readings
                  </th>
                  <th className="numeric" scope="col">
                    Free spins
                  </th>
                  <th scope="col">Last extracted</th>
                  <th className="table-actions" scope="col">
                    Actions
                  </th>
                </tr>
              </thead>
              <tbody>
                {sessions.map((session) => (
                  <tr key={session.session_id}>
                    <td>
                      <span className="table-primary">
                        {session.session_id.slice(0, 8)}
                      </span>
                      <span className="table-secondary">
                        {session.session_id}
                      </span>
                    </td>
                    <td className="numeric">
                      {formatNumber(session.reading_count)}
                    </td>
                    <td className="numeric">
                      {formatNumber(session.freespin_count)}
                    </td>
                    <td>{formatDateTime(session.latest_reading_at)}</td>
                    <td className="table-actions">
                      <Link
                        className="button button-sm"
                        href={`/games/${game.id}/spin-data/${encodeURIComponent(
                          session.session_id,
                        )}`}
                      >
                        Edit readings <ArrowRightIcon />
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="card-body">
            <EmptyState
              description="Run OCR on a stored screenshot session to create editable spin readings."
              icon={<DatabaseIcon />}
              title="No extracted readings yet"
            />
            <div className="empty-state-actions">
              <Link className="button" href={`/games/${game.id}`}>
                <ArrowLeftIcon /> Back to game
              </Link>
            </div>
          </div>
        )}
      </section>
    </>
  );
}
