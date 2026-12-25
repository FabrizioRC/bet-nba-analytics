import { PlayersDashboard } from "@/components/players-dashboard";
import { loadPlayersData } from "@/lib/platform-data";

export const instant = false;

export default async function JugadoresPage() {
  const data = await loadPlayersData();
  return <PlayersDashboard data={data} />;
}
