import { BetLabDashboard } from "@/components/bet-lab-dashboard";
import { loadTrendData } from "@/lib/trends";

export const instant = false;

export default async function BetLabPage() {
  const data = await loadTrendData();
  return <BetLabDashboard data={data} />;
}
