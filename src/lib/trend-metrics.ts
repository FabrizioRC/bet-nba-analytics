export const MARKET_OPTIONS = [
  { key: "PTS", label: "Puntos" },
  { key: "REB", label: "Rebotes" },
  { key: "AST", label: "Asistencias" },
  { key: "STL", label: "Robos" },
  { key: "BLK", label: "Bloqueos" },
  { key: "PRA", label: "Puntos + rebotes + asistencias" },
  { key: "PR", label: "Puntos + rebotes" },
  { key: "PA", label: "Puntos + asistencias" },
  { key: "RA", label: "Rebotes + asistencias" },
] as const;

export type MarketKey = (typeof MARKET_OPTIONS)[number]["key"];
export type TrendDirection = "up" | "down" | "stable" | null;

export type MarketSummary = {
  average5: number | null;
  average10: number | null;
  average15: number | null;
  maxRecent: number | null;
  minRecent: number | null;
  medianRecent: number | null;
  standardDeviation: number | null;
  consistency: number | null;
  trend: TrendDirection;
};

export type HitRate = {
  total: number;
  over: number;
  under: number;
  equal: number;
  overPercent: number;
  underPercent: number;
  equalPercent: number;
};

export function average(values: number[]): number | null {
  if (values.length === 0) {
    return null;
  }
  return values.reduce((sum, value) => sum + value, 0) / values.length;
}

export function standardDeviation(values: number[]): number | null {
  if (values.length < 2) {
    return null;
  }
  const mean = average(values);
  if (mean === null) {
    return null;
  }
  const variance =
    values.reduce((sum, value) => sum + (value - mean) ** 2, 0) /
    values.length;
  return Math.sqrt(variance);
}

export function median(values: number[]): number | null {
  if (values.length === 0) {
    return null;
  }
  const sorted = [...values].sort((left, right) => left - right);
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 0
    ? (sorted[middle - 1] + sorted[middle]) / 2
    : sorted[middle];
}

export function consistency(values: number[]): number | null {
  if (values.length < 3) {
    return null;
  }
  const mean = average(values);
  const deviation = standardDeviation(values);
  if (mean === null || deviation === null) {
    return null;
  }
  if (mean === 0) {
    return values.every((value) => value === 0) ? 100 : 0;
  }
  const coefficientOfVariation = deviation / Math.abs(mean);
  return Math.max(0, Math.min(100, 100 - coefficientOfVariation * 100));
}

export function trendDirection(values: number[]): TrendDirection {
  if (values.length < 10) {
    return null;
  }
  const recent = average(values.slice(0, 5));
  const previous = average(values.slice(5, 10));
  if (recent === null || previous === null) {
    return null;
  }
  if (previous === 0) {
    if (recent === 0) {
      return "stable";
    }
    return recent > 0 ? "up" : "down";
  }
  const change = (recent - previous) / Math.abs(previous);
  if (change > 0.05) {
    return "up";
  }
  if (change < -0.05) {
    return "down";
  }
  return "stable";
}

function averageForCount(
  values: number[],
  count: number,
): number | null {
  if (values.length < count) {
    return null;
  }
  return average(values.slice(0, count));
}

export function summarizeMarket(values: number[]): MarketSummary {
  const recent = values.slice(0, 15);
  return {
    average5: averageForCount(values, 5),
    average10: averageForCount(values, 10),
    average15: averageForCount(values, 15),
    maxRecent: recent.length > 0 ? Math.max(...recent) : null,
    minRecent: recent.length > 0 ? Math.min(...recent) : null,
    medianRecent: median(recent),
    standardDeviation: standardDeviation(recent),
    consistency: consistency(recent),
    trend: trendDirection(values),
  };
}

export function calculateHitRate(
  values: number[],
  line: number,
): HitRate | null {
  if (values.length === 0 || !Number.isFinite(line)) {
    return null;
  }
  const over = values.filter((value) => value > line).length;
  const under = values.filter((value) => value < line).length;
  const equal = values.filter((value) => value === line).length;
  const total = values.length;
  return {
    total,
    over,
    under,
    equal,
    overPercent: (over / total) * 100,
    underPercent: (under / total) * 100,
    equalPercent: (equal / total) * 100,
  };
}

export function formatMetric(value: number | null): string {
  return value === null ? "—" : value.toFixed(1);
}

export function trendLabel(trend: TrendDirection): string {
  if (trend === "up") {
    return "Ascendente";
  }
  if (trend === "down") {
    return "Descendente";
  }
  if (trend === "stable") {
    return "Estable";
  }
  return "Datos insuficientes";
}
