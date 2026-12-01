import Link from "next/link";
import { notFound, redirect } from "next/navigation";

import { ArrowLeftIcon } from "@/components/icons";
import { PageHeader } from "@/components/page-header";
import { ScreenshotCaptureScreen } from "@/components/screenshot-capture-screen";
import { ApiError, getCaptureConfig, getGame } from "@/lib/api";

export const dynamic = "force-dynamic";

interface CapturePageProps {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ session?: string | string[] }>;
}

/**
 * Shows the active capture browser on a dedicated page.
 */
export default async function CapturePage({
  params,
  searchParams,
}: CapturePageProps) {
  const [{ id }, query] = await Promise.all([params, searchParams]);
  const gameId = Number.parseInt(id, 10);
  const sessionId =
    typeof query.session === "string" ? query.session : undefined;

  if (!Number.isFinite(gameId) || gameId <= 0) {
    notFound();
  }
  if (!sessionId || !/^[0-9a-f]{32}$/i.test(sessionId)) {
    redirect(`/games/${gameId}`);
  }

  try {
    const [game, config] = await Promise.all([
      getGame(gameId),
      getCaptureConfig(),
    ]);

    return (
      <>
        <Link className="page-back" href={`/games/${game.id}`}>
          <ArrowLeftIcon /> Back to {game.name}
        </Link>
        <PageHeader
          description="Watch and interact with the server browser while it captures screenshots using this game's saved spin-button ROI."
          eyebrow="Screenshot capture"
          title={game.name}
        />
        <ScreenshotCaptureScreen
          gameId={game.id}
          gameName={game.name}
          captureConfig={config}
          roiSet={game.roi_set}
          sessionId={sessionId}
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
          description="The game could not be loaded for screenshot capture."
          eyebrow="Screenshot capture"
          title="Capture unavailable"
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
