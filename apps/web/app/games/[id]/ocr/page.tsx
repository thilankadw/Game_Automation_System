import Link from "next/link";
import { notFound, redirect } from "next/navigation";

import { ArrowLeftIcon } from "@/components/icons";
import { OcrRunScreen } from "@/components/ocr-run-screen";
import { PageHeader } from "@/components/page-header";
import {
  ApiError,
  getGame,
  getOcrRun,
  getStoredScreenshots,
} from "@/lib/api";

export const dynamic = "force-dynamic";

interface OcrPageProps {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ run?: string | string[] }>;
}

/** Shows OCR session selection or the progress of one extraction. */
export default async function OcrPage({
  params,
  searchParams,
}: OcrPageProps) {
  const [{ id }, query] = await Promise.all([params, searchParams]);
  const gameId = Number.parseInt(id, 10);
  const runId = typeof query.run === "string" ? query.run : undefined;

  if (!Number.isFinite(gameId) || gameId <= 0) {
    notFound();
  }
  if (runId && !/^[0-9a-f]{32}$/i.test(runId)) {
    redirect(`/games/${gameId}/ocr`);
  }

  try {
    const game = await getGame(gameId);
    if (runId) {
      const run = await getOcrRun(gameId, runId);

      return (
        <>
          <Link className="page-back" href={`/games/${game.id}`}>
            <ArrowLeftIcon /> Back to {game.name}
          </Link>
          <PageHeader
            description="Monitor OCR extraction progress for the selected screenshot session."
            eyebrow="OCR extraction"
            title={game.name}
          />
          <OcrRunScreen gameId={game.id} initialRun={run} sessions={[]} />
        </>
      );
    }

    const sessions = await getStoredScreenshots(gameId);

    return (
      <>
        <Link className="page-back" href={`/games/${game.id}`}>
          <ArrowLeftIcon /> Back to {game.name}
        </Link>
        <PageHeader
          description="Choose a stored screenshot session to extract balance, bet, and win readings."
          eyebrow="OCR extraction"
          title={game.name}
        />
        <OcrRunScreen
          gameId={game.id}
          initialRun={null}
          sessions={sessions}
        />
      </>
    );
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) {
      notFound();
    }

    return (
      <>
        <Link className="page-back" href={`/games/${gameId}`}>
          <ArrowLeftIcon /> Back to game
        </Link>
        <PageHeader
          description="OCR could not be loaded."
          eyebrow="OCR extraction"
          title="OCR unavailable"
        />
        <div className="error-panel">
          <div>
            <p className="error-panel-title">API request failed</p>
            <p className="error-panel-text">
              Reload this page after checking the API server.
            </p>
          </div>
        </div>
      </>
    );
  }
}
