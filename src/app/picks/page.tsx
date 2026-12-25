import { PicksDashboard } from "@/components/picks-dashboard";
import { loadTrendData } from "@/lib/trends";

export const instant = false;

export default async function PicksPage() {
  const data = await loadTrendData();
  return <PicksDashboard data={data} />;
}
