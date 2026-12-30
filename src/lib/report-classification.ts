const CONTRACT = /\\b(contract|two-way|waiver|sign(ed|ing)?|roster move|g league|assigned to)\\b/i;
const AVAILABILITY = /\b(available|active|will play|cleared to play|is available)\b/i;
const RECAP = /\b(scored|points|rebounds|assists|recap|performance|highlights)\b/i;
const MEDICAL = /\b(injur|hamstring|knee|ankle|out|questionable|doubtful|probable|day-to-day|sidelined|miss)\b/i;

export function classifyReportType(status?: string | null, reason?: string | null, fantasyStatus?: string | null, injuryType?: string | null): string {
  const text = (reason || "").toLowerCase();
  if (CONTRACT.test(text)) return "contract";
  if (AVAILABILITY.test(text) && !MEDICAL.test(text)) return "availability";
  if (RECAP.test(text) && !MEDICAL.test(text)) return "recap";
  if (injuryType || MEDICAL.test(text)) return "medical";
  const s = String(status || "").toLowerCase();
  if (s === "out" || s === "day-to-day" || s === "day to day") return "medical";
  const f = String(fantasyStatus || "").toUpperCase();
  if (f === "OUT" || f === "GTD" || f === "OFS") return "medical";
  if (!text) return "unknown";
  return "non_medical";
}
