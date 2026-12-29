import { MatchupsDashboard } from "@/components/matchups-dashboard";
import { loadGamesData } from "@/lib/platform-data";
import { loadTrendData } from "@/lib/trends";

export const instant = false;

function initialSelection(
  players: Awaited<ReturnType<typeof loadTrendData>>["players"],
  games: Awaited<ReturnType<typeof loadGamesData>>["games"],
): { playerId: string; gameId: string } {
  for (const player of players) {
    if (!player.teamId) continue;
    const scheduled = games
      .filter(
        (game) =>
          game.status === "scheduled" &&
          (game.home_team_id === player.teamId ||
            game.away_team_id === player.teamId),
      )
      .sort((left, right) =>
        (left.start_time_utc ?? left.game_date).localeCompare(
          right.start_time_utc ?? right.game_date,
        ),
      );
    for (const game of scheduled) {
      const opponentId =
        game.home_team_id === player.teamId
          ? game.away_team_id
          : game.home_team_id;
      const hasHistory = games.some(
        (item) =>
          item.status === "finished" &&
          ((item.home_team_id === player.teamId &&
            item.away_team_id === opponentId) ||
            (item.away_team_id === player.teamId &&
              item.home_team_id === opponentId)),
      );
      if (hasHistory) {
        return { playerId: player.id, gameId: game.id };
      }
    }
  }
  const fallback = players.find((player) => player.name === "Kobe Brown");
  const fallbackGame = fallback?.teamId
    ? games
        .filter(
          (game) =>
            game.status === "scheduled" &&
            (game.home_team_id === fallback.teamId ||
              game.away_team_id === fallback.teamId),
        )
        .sort((left, right) =>
          (left.start_time_utc ?? left.game_date).localeCompare(
            right.start_time_utc ?? right.game_date,
          ),
        )[0]
    : undefined;
  return {
    playerId: fallback?.id ?? players[0]?.id ?? "",
    gameId: fallbackGame?.id ?? "",
  };
}

export default async function MatchupsPage() {
  const [trends, games] = await Promise.all([
    loadTrendData(),
    loadGamesData(),
  ]);
  const initial = initialSelection(trends.players, games.games);
  return (
    <MatchupsDashboard
      data={{
        players: trends.players,
        games: games.games,
        gameStats: games.playerStats,
      }}
      initialPlayerId={initial.playerId}
      initialGameId={initial.gameId}
    />
  );
}
