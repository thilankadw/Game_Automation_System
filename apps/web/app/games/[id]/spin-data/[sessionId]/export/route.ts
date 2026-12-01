import { ApiError, getGame, getOcrReadings } from "@/lib/api";

export const dynamic = "force-dynamic";

const BATCH_SIZE = 200;
const CSV_COLUMNS = ["balance", "bet", "win", "isFreeSpin"] as const;

interface ExportRouteContext {
  params: Promise<{ id: string; sessionId: string }>;
}

/**
 * Pick the first defined value among several possible field names.
 *
 * The free-spin flag is looked up under a few common spellings so the export
 * keeps working whichever one the API type uses. Tighten this to a single
 * field once you confirm the name in `@/lib/api`.
 */
function pick(record: Record<string, unknown>, keys: string[]): unknown {
  for (const key of keys) {
    if (record[key] !== undefined && record[key] !== null) {
      return record[key];
    }
  }
  return null;
}

/**
 * Quote a value for CSV output (RFC 4180).
 */
function toCsvCell(value: unknown): string {
  if (value === null || value === undefined) {
    return "";
  }

  const text = String(value);

  if (/[",\r\n]/.test(text)) {
    return `"${text.replace(/"/g, '""')}"`;
  }
  return text;
}

/**
 * Turn a game name into a safe file name (without extension).
 *
 * Strips characters that are illegal in file names and turns whitespace into
 * dashes, e.g. "Gates of Olympus" becomes "Gates-of-Olympus".
 */
function toFileBaseName(name: string, fallback: string): string {
  const cleaned = name
    // eslint-disable-next-line no-control-regex
    .replace(/[\\/:*?"<>|\u0000-\u001f]/g, "")
    .trim()
    .replace(/\s+/g, "-")
    .replace(/^\.+/, "");

  return cleaned.length > 0 ? cleaned : fallback;
}

/**
 * Streams every reading of one extraction session as a CSV download.
 *
 * Rows are ordered first-to-last by spin and contain only balance, bet, win,
 * and the free-spin flag.
 */
export async function GET(_request: Request, { params }: ExportRouteContext) {
  const { id, sessionId } = await params;
  const gameId = Number.parseInt(id, 10);

  if (!Number.isFinite(gameId) || gameId <= 0) {
    return new Response("Invalid game id", { status: 400 });
  }

  const rows: string[] = [CSV_COLUMNS.join(",")];
  let gameName = "";

  try {
    const game = await getGame(gameId);
    gameName = game.name;

    let skip = 0;
    let total = Number.POSITIVE_INFINITY;

    while (skip < total) {
      const page = await getOcrReadings(gameId, {
        sessionId,
        sort: "asc",
        skip,
        limit: BATCH_SIZE,
      });

      total = page.total;

      if (page.items.length === 0) {
        break;
      }

      for (const item of page.items) {
        const reading = item as unknown as Record<string, unknown>;
        const isFreeSpin = pick(reading, [
          "is_freespin",
          "is_free_spin",
          "isFreeSpin",
          "isFreespin",
        ]);

        rows.push(
          [
            toCsvCell(reading.balance),
            toCsvCell(reading.bet),
            toCsvCell(reading.win),
            toCsvCell(Boolean(isFreeSpin)),
          ].join(","),
        );
      }

      skip += page.items.length;
    }
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) {
      return new Response("Game not found", { status: 404 });
    }

    return new Response("Could not load spin data from the API", {
      status: 502,
    });
  }

  const filename = `${toFileBaseName(gameName, `game-${gameId}`)}.csv`;
  // ASCII fallback for old clients plus the UTF-8 form for names like "Fortuna Ñandú".
  const asciiFilename = filename.replace(/[^\x20-\x7e]/g, "_");

  return new Response(`\uFEFF${rows.join("\r\n")}\r\n`, {
    headers: {
      "Cache-Control": "no-store",
      "Content-Disposition": `attachment; filename="${asciiFilename}"; filename*=UTF-8''${encodeURIComponent(
        filename,
      )}`,
      "Content-Type": "text/csv; charset=utf-8",
    },
  });
}
