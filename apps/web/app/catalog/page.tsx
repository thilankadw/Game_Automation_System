import { GameCatalogScraper } from "@/components/game-catalog-scraper";
import { PageHeader } from "@/components/page-header";

export const dynamic = "force-dynamic";

/**
 * Show the configurable web text extractor.
 */
export default function GameCatalogPage() {
  return (
    <>
      <PageHeader
        description="Extract matching text from any page using its URL and CSS selectors."
        eyebrow="Web extraction"
        title="Extract page text"
      />
      <GameCatalogScraper />
    </>
  );
}
