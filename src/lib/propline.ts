export type PropLineSelection = {
  player: string | null;
  player_id: string | null;
  team: string | null;
  event: string;
  market: string;
  line: number | null;
  side: string;
  price_american: number | null;
  price_decimal: number | null;
  bookmaker: string;
  updated_at: string | null;
};

const BASE = "https://api.prop-line.com/v1";
const MARKETS = [
  "player_points",
  "player_rebounds",
  "player_assists",
  "player_points_rebounds",
  "player_rebounds_assists",
];

function apiKey(): string | null {
  return process.env.PROPLINE_API_KEY ?? null;
}

export async function fetchPropLineEvents(): Promise<unknown[]> {
  const key = apiKey();
  if (!key) throw new Error("PROPLINE_API_KEY not configured");
  const res = await fetch(`${BASE}/sports/basketball_nba/events`, { headers: { "X-API-Key": key } });
  if (!res.ok) throw new Error(`PropLine events failed: ${res.status}`);
  return res.json();
}

export async function fetchPropLineOdds(eventId: string, markets: string[] = MARKETS): Promise<unknown> {
  const key = apiKey();
  if (!key) throw new Error("PROPLINE_API_KEY not configured");
  const url = `${BASE}/sports/basketball_nba/events/${eventId}/odds?markets=${markets.join(",")}&line_type=main`;
  const res = await fetch(url, { headers: { "X-API-Key": key } });
  if (!res.ok) throw new Error(`PropLine odds failed: ${res.status}`);
  return res.json();
}

export function americanToDecimal(price: number | null): number | null {
  if (price === null || price === 0) return null;
  if (price > 0) return Math.round((price / 100 + 1) * 10000) / 10000;
  return Math.round((100 / Math.abs(price) + 1) * 10000) / 10000;
}

export function normalizePropLineOdds(payload: unknown): PropLineSelection[] {
  const out: PropLineSelection[] = [];
  const p = payload as Record<string, unknown>;
  const event = `${p.away_team ?? ""} @ ${p.home_team ?? ""}`.trim();
  for (const bookRaw of (p.bookmakers as unknown[]) ?? []) {
    const book = bookRaw as Record<string, unknown>;
    for (const marketRaw of (book.markets as unknown[]) ?? []) {
      const market = marketRaw as Record<string, unknown>;
      for (const outcomeRaw of (market.outcomes as unknown[]) ?? []) {
        const outcome = outcomeRaw as Record<string, unknown>;
        out.push({
          player: (outcome.description as string | null) ?? null,
          player_id: (outcome.player_id as string | null) ?? null,
          team: (outcome.player_team as string | null) ?? null,
          event,
          market: String(market.key ?? ""),
          line: (outcome.point as number | null) ?? null,
          side: String(outcome.name ?? ""),
          price_american: (outcome.price as number | null) ?? null,
          price_decimal: americanToDecimal((outcome.price as number | null) ?? null),
          bookmaker: String(book.key ?? ""),
          updated_at: (market.last_update as string | null) ?? null,
        });
      }
    }
  }
  return out;
}
