
import { TeamsDashboard } from "@/components/teams-dashboard";
import { loadTeamsData } from "@/lib/platform-data";

export const instant = false;

export default async function EquiposPage() {
  const data = await loadTeamsData();
  return <TeamsDashboard data={data} />;
}
