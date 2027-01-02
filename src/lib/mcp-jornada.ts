export type PlayerWindowRow = {
  game_id: string | null;
  date: string | null;
  start_time_utc: string | null;
  opponent: string | null;
  home: boolean | null;
  started: boolean;
  did_not_play: boolean;
  minutes: number | null;
  points: number | null;
  rebounds: number | null;
  assists: number | null;
  PTS: number | null;
  REB: number | null;
  AST: number | null;
  PR: number | null;
  RA: number | null;
  PRA: number | null;
};

export function roundMetric(value: number | null, digits = 2): number | null {
  if (value === null || !Number.isFinite(value)) return null;
  return Math.round(value * 10 ** digits) / 10 ** digits;
}

export function median(values: number[]): number | null {
  if (!values.length) return null;
  const sorted = [...values].sort((left, right) => left - right);
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 0
    ? (sorted[middle - 1] + sorted[middle]) / 2
    : sorted[middle];
}

export function populationStandardDeviation(values: number[]): number | null {
  if (!values.length) return null;
  if (values.length === 1) return 0;
  const average = values.reduce((sum, value) => sum + value, 0) / values.length;
  const variance =
    values.reduce((sum, value) => sum + (value - average) ** 2, 0) /
    values.length;
  return Math.sqrt(variance);
}

export function average(values: number[]): number | null {
  if (!values.length) return null;
  return values.reduce((sum, value) => sum + value, 0) / values.length;
}

export function buildWindowSummary(rows: PlayerWindowRow[]) {
  const played = rows.filter(
    (row) => !row.did_not_play && row.minutes !== null,
  );
  const window = (count: number) => played.slice(0, count);
  const metric = (rowsInWindow: PlayerWindowRow[], field: keyof PlayerWindowRow) =>
    rowsInWindow
      .map((row) => row[field])
      .filter((value): value is number => typeof value === "number");

  const build = (count: number) => {
    const current = window(count);
    return {
      games: current.length,
      dnp: rows.slice(0, count).filter((row) => row.did_not_play).length,
      minutes: roundMetric(average(metric(current, "minutes"))),
      points: roundMetric(average(metric(current, "PTS"))),
      rebounds: roundMetric(average(metric(current, "REB"))),
      assists: roundMetric(average(metric(current, "AST"))),
      PR: roundMetric(average(metric(current, "PR"))),
      RA: roundMetric(average(metric(current, "RA"))),
      PRA: roundMetric(average(metric(current, "PRA"))),
      median: {
        PTS: roundMetric(median(metric(current, "PTS"))),
        REB: roundMetric(median(metric(current, "REB"))),
        AST: roundMetric(median(metric(current, "AST"))),
        PR: roundMetric(median(metric(current, "PR"))),
        RA: roundMetric(median(metric(current, "RA"))),
        PRA: roundMetric(median(metric(current, "PRA"))),
      },
      deviation: {
        PTS: roundMetric(populationStandardDeviation(metric(current, "PTS"))),
        REB: roundMetric(populationStandardDeviation(metric(current, "REB"))),
        AST: roundMetric(populationStandardDeviation(metric(current, "AST"))),
        PR: roundMetric(populationStandardDeviation(metric(current, "PR"))),
        RA: roundMetric(populationStandardDeviation(metric(current, "RA"))),
        PRA: roundMetric(populationStandardDeviation(metric(current, "PRA"))),
      },
      starts: current.filter((row) => row.started).length,
      descriptive_hit_rates: {},
    };
  };

  return {
    played_games: played.length,
    dnp_last_15: rows.filter((row) => row.did_not_play).length,
    L5: build(5),
    L10: build(10),
    L15: build(15),
  };
}

export function buildLineMetadata() {
  return {
    real_market_line: null,
    real_market_source: null,
    real_market_updated_at: null,
    analysis_line: null,
    statistical_projection: null,
    line_status:
      "real_line_not_available: no se usa una línea de mercado ni se presenta un pick ejecutable",
  };
}

export function buildPaginationOmitted(
  expectedGames: number,
  offset: number,
  returnedGames: number,
): string[] {
  const retrievedToDate = offset + returnedGames;
  const pending = Math.max(0, expectedGames - retrievedToDate);
  return pending > 0
    ? [`partidos: faltan ${pending} registros por recuperar`]
    : [];
}
