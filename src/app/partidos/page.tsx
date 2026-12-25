import { GamesDashboard } from "@/components/games-dashboard";
import { loadGamesData } from "@/lib/platform-data";

export const instant = false;

export default async function PartidosPage() {
  const data = await loadGamesData();
  return <GamesDashboard data={data} />;
}
