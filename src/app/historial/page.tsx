import { PicksDashboard } from "@/components/picks-dashboard";
import { loadTrendData } from "@/lib/trends";

export const instant = false;

export default async function HistorialPage() {
  const data = await loadTrendData();
  return <PicksDashboard data={data} historyOnly />;
}
