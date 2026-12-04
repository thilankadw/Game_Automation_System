import { NetworkCaptureWorkspace } from "@/components/network-capture-workspace";
import { PageHeader } from "@/components/page-header";
import {
  ApiError,
  getCaptureConfig,
  getNetworkCaptureCatalogGames,
  getNetworkCaptureSessions,
} from "@/lib/api";

export const dynamic = "force-dynamic";

function describeLoadFailure(label: string, error: unknown): string {
  if (error instanceof ApiError) {
    return `${label}: HTTP ${error.status} ${error.message}`;
  }
  return `${label}: ${
    error instanceof Error ? error.message : "Unknown error"
  }`;
}

/**
 * Renders the separate workspace for interactive game network captures.
 */
export default async function NetworkCapturePage() {
  const [gamesResult, configResult, sessionsResult] =
    await Promise.allSettled([
      getNetworkCaptureCatalogGames(),
      getCaptureConfig(),
      getNetworkCaptureSessions(),
    ]);

  if (
    gamesResult.status !== "fulfilled" ||
    configResult.status !== "fulfilled"
  ) {
    const failures: string[] = [];
    if (gamesResult.status === "rejected") {
      failures.push(
        describeLoadFailure("Network capture catalog API", gamesResult.reason),
      );
    }
    if (configResult.status === "rejected") {
      failures.push(
        describeLoadFailure("Capture configuration API", configResult.reason),
      );
    }

    return (
      <>
        <PageHeader
          description="Import a CSV into the separate network capture catalog, then record game traffic on the server."
          eyebrow="Workspace"
          title="MITM - Games Spin Data Extractor"
        />
        <div className="error-panel">
          <div>
            <p className="error-panel-title">Network capture unavailable</p>
            <p className="error-panel-text">
              The API could not load the network capture catalog or browser
              settings. Confirm the latest API code and database migrations
              have been deployed.
            </p>
            <ul className="error-panel-text">
              {failures.map((failure) => (
                <li key={failure}>{failure}</li>
              ))}
            </ul>
          </div>
        </div>
      </>
    );
  }

  return (
    <>
      <PageHeader
        description="Import a CSV into the separate network capture catalog, then record game traffic on the server."
        eyebrow="Workspace"
        title="MITM - Games Spin Data Extractor"
      />
      <NetworkCaptureWorkspace
        captureConfig={configResult.value}
        initialCatalogGames={gamesResult.value}
        initialSessions={
          sessionsResult.status === "fulfilled" ? sessionsResult.value : []
        }
        sessionsError={
          sessionsResult.status === "rejected"
            ? "Previous network capture sessions could not be loaded."
            : gamesResult.value.length === 0
              ? "No network capture games are registered. Import a CSV to select a capture job."
              : null
        }
      />
    </>
  );
}
