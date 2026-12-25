import { StatisticsDashboard } from "@/components/statistics-dashboard";
import { loadStatisticsData } from "@/lib/platform-data";

export const instant = false;

export default async function EstadisticasPage() {
  const data = await loadStatisticsData();
  return <StatisticsDashboard data={data} />;
}
