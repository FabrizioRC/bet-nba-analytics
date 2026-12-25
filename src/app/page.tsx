import { Dashboard } from "@/components/dashboard";
import { loadDashboardData } from "@/lib/platform-data";

export const instant = false;

export default async function Home() {
  const data = await loadDashboardData();
  return <Dashboard data={data} />;
}
