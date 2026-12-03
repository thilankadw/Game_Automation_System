import { NetworkCaptureWorkspace } from "@/components/network-capture-workspace";
import { PageHeader } from "@/components/page-header";
import {
  getAllGames,
  getAllProviders,
  getCaptureConfig,
  getNetworkCaptureSessions,
} from "@/lib/api";

export const dynamic = "force-dynamic";

/**
 * Renders the separate workspace for interactive game network captures.
 */
export default async function NetworkCapturePage() {
  const [gamesResult, providersResult, configResult, sessionsResult] =
    await Promise.allSettled([
      getAllGames(),
      getAllProviders(),
      getCaptureConfig(),
      getNetworkCaptureSessions(),
    ]);

  if (
    gamesResult.status !== "fulfilled" ||
    providersResult.status !== "fulfilled" ||
    configResult.status !== "fulfilled"
  ) {
    return (
      <>
        <PageHeader
          description="Import a games CSV, choose a game, and record its network traffic on the server."
          eyebrow="Workspace"
          title="MITM - Games Spin Data Extractor"
        />
        <div className="error-panel">
          <div>
            <p className="error-panel-title">Network capture unavailable</p>
            <p className="error-panel-text">
              Start the API server and reload this page to load the game
              catalog and browser settings.
            </p>
          </div>
        </div>
      </>
    );
  }

  return (
    <>
      <PageHeader
        description="Import a games CSV, choose a game, and record its network traffic on the server."
        eyebrow="Workspace"
        title="MITM - Games Spin Data Extractor"
      />
      <NetworkCaptureWorkspace
        captureConfig={configResult.value}
        games={gamesResult.value}
        providers={providersResult.value}
        initialSessions={
          sessionsResult.status === "fulfilled" ? sessionsResult.value : []
        }
        sessionsError={
          sessionsResult.status === "rejected"
            ? "Previous network capture sessions could not be loaded."
            : gamesResult.value.length === 0
              ? "No games are registered in the catalog. Import the supplied games CSV to select a job."
              : null
        }
      />
    </>
  );
}
