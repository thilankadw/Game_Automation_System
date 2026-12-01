import Link from "next/link";
import { notFound } from "next/navigation";

import {
  ArrowLeftIcon,
  CrosshairIcon,
} from "@/components/icons";
import { PageHeader } from "@/components/page-header";
import { RoiCaptureButton } from "@/components/roi-capture-button";
import { RoiEditor } from "@/components/roi-editor";
import {
  ApiError,
  type CaptureConfig,
  type Game,
  type RoiSet,
  getCaptureConfig,
  getGame,
  getRoiSets,
} from "@/lib/api";
import { formatUrlHost } from "@/lib/format";

export const dynamic = "force-dynamic";

interface DrawRoisPageProps {
  params: Promise<{ id: string }>;
}

/**
 * Renders a live server-browser preview of the game so ROI regions can be drawn.
 *
 * The API opens the provider page with Playwright as a top-level page and streams
 * JPEG frames to the editor. Using a real browser page instead of an iframe keeps
 * providers that reject cross-origin ancestors working, and the preview uses the
 * same fixed viewport as screenshot capture so saved pixel offsets line up.
 */
export default async function DrawRoisPage({ params }: DrawRoisPageProps) {
  const { id } = await params;
  const gameId = Number.parseInt(id, 10);

  if (!Number.isFinite(gameId) || gameId <= 0) {
    notFound();
  }

  let game: Game;
  let config: CaptureConfig;

  try {
    [game, config] = await Promise.all([getGame(gameId), getCaptureConfig()]);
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
          description="The ROI editor could not load its capture settings."
          eyebrow="Capture layout"
          title="ROI editor unavailable"
        />
        <div className="error-panel">
          <div>
            <p className="error-panel-title">API request failed</p>
            <p className="error-panel-text">
              Start the API server and reload this page to draw ROIs.
            </p>
          </div>
        </div>
      </>
    );
  }

  let roiSets: RoiSet[] = [];
  try {
    roiSets = await getRoiSets(game.game_provider_id);
  } catch {
    roiSets = [];
  }

  return (
    <>
      <Link className="page-back" href={`/games/${game.id}`}>
        <ArrowLeftIcon /> Back to {game.name}
      </Link>

      <PageHeader
        actions={
          <>
            <RoiCaptureButton
              gameId={game.id}
              gameName={game.name}
              triggerClassName="button button-primary"
              triggerLabel="Open server Chrome"
            />
          </>
        }
        description="Play the game in the server-side browser preview, then drag regions directly over the live frames."
        eyebrow="Capture layout"
        title="Draw ROIs"
      />

      <div className="roi-editor-meta">
        <span className="badge badge-accent">
          <CrosshairIcon /> {game.name}
        </span>
        <span className="roi-editor-meta-item">
          {formatUrlHost(game.url)} · {config.width}×{config.height}
        </span>
      </div>

      {config.headless ? (
        <p className="roi-editor-warning" role="status">
          The API is running Chrome headless. Many providers block headless
          browsers or render a blank game. Install Xvfb on the API server
          (<code>sudo apt install xvfb</code>), make sure{" "}
          <code>BROWSER_HEADLESS</code> is not set to <code>true</code>, then
          restart the API so it can start a virtual display.
        </p>
      ) : null}

      <RoiEditor
        config={config}
        game={{
          id: game.id,
          name: game.name,
          game_provider_id: game.game_provider_id,
          roi_set_id: game.roi_set_id,
        }}
        roiSets={roiSets}
      />

      <p className="roi-editor-note">
        The preview runs in a real Chrome browser on the API host, so providers
        that reject embedding still render. Switch to <em>Play spins</em>, click
        the provider&apos;s <em>Play for Free</em> or demo option, then switch to{" "}
        <em>Draw ROI</em> and drag each region over the live frame. The browser
        runs on the API host; no game page is opened on your device. Do not
        select real-money play.
      </p>
    </>
  );
}
