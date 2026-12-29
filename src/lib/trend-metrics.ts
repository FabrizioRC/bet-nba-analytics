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

export type ConsistencyState = "suficiente" | "insuficiente" | "sin_datos";

export type WindowStats = {
  /** Partidos válidos incluidos en la ventana (hasta el límite pedido). */
  sample: number;
  /** Límite de la ventana pretendida (5, 10 o 15). */
  limit: number;
  /** La muestra alcanza el límite completo. */
  complete: boolean;
  average: number | null;
  median: number | null;
  max: number | null;
  min: number | null;
  standardDeviation: number | null;
};

export type MarketSummary = {
  average5: number | null;
  average10: number | null;
  average15: number | null;
  /** Muestra real de cada ventana (cuántos partidos válidos se usaron). */
  samples: { w5: number; w10: number; w15: number };
  maxRecent: number | null;
  minRecent: number | null;
  medianRecent: number | null;
  standardDeviation: number | null;
  consistency: number | null;
  consistencyState: ConsistencyState;
  trend: TrendDirection;
  /** Ventana reciente típica (hasta 15 partidos válidos) con sus estadísticas. */
  recent: WindowStats;
  windows: { w5: WindowStats; w10: WindowStats; w15: WindowStats };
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
  // Muestra mínima: 3 partidos válidos. Con menos, no se inventa consistencia.
  if (values.length < 3) {
    return null;
  }
  const mean = average(values);
  const deviation = standardDeviation(values);
  if (mean === null || deviation === null) {
    return null;
  }
  if (mean === 0) {
    // Todos ceros: no hay variación, pero tampoco es una "muestra consistente"
    // real de rendimiento; no se da 100% con valores artificiales.
    return values.every((value) => value === 0) ? null : 0;
  }
  const coefficientOfVariation = deviation / Math.abs(mean);
  return Math.max(0, Math.min(100, 100 - coefficientOfVariation * 100));
}

export function consistencyState(
  values: number[],
  value: number | null = consistency(values),
): ConsistencyState {
  if (values.length === 0) return "sin_datos";
  // Todos los partidos con 0 en la métrica: no hay rendimiento medible.
  if (values.every((entry) => entry === 0)) return "sin_datos";
  if (values.length < 3 || value === null) return "insuficiente";
  return "suficiente";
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

function windowStats(values: number[], limit: number): WindowStats {
  // Usa hasta `limit` valores válidos existentes (no rellena con ceros ni
  // descarta la ventana si hay menos).
  const sample = values.slice(0, limit);
  return {
    sample: sample.length,
    limit,
    complete: sample.length >= limit,
    average: average(sample),
    median: median(sample),
    max: sample.length > 0 ? Math.max(...sample) : null,
    min: sample.length > 0 ? Math.min(...sample) : null,
    standardDeviation: standardDeviation(sample),
  };
}

export function summarizeMarket(values: number[]): MarketSummary {
  const recent = values.slice(0, 15);
  const w5 = windowStats(values, 5);
  const w10 = windowStats(values, 10);
  const w15 = windowStats(values, 15);
  const cons = consistency(recent);
  return {
    average5: w5.average,
    average10: w10.average,
    average15: w15.average,
    samples: { w5: w5.sample, w10: w10.sample, w15: w15.sample },
    maxRecent: recent.length > 0 ? Math.max(...recent) : null,
    minRecent: recent.length > 0 ? Math.min(...recent) : null,
    medianRecent: median(recent),
    standardDeviation: standardDeviation(recent),
    consistency: cons,
    consistencyState: consistencyState(recent, cons),
    trend: trendDirection(values),
    recent: windowStats(values, 15),
    windows: { w5, w10, w15 },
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
