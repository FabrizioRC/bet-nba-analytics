export type NbaTeam = {
  team_id: number;
  name: string;
  abbreviation: string;
  home?: boolean;
};

export type NbaPerformance = {
  games: number | null;
  minutes: number | null;
  points: number | null;
  rebounds: number | null;
  assists: number | null;
};

export type NbaPlayer = {
  player_id: number;
  name: string;
  team: NbaTeam;
  opponent: NbaTeam;
  home: boolean;
  game_id: string;
  availability: {
    status: string;
    starter: boolean | null;
    source: string;
    note: string;
  };
  performance: {
    season: NbaPerformance | null;
    last_5: NbaPerformance | null;
    last_10: NbaPerformance | null;
  };
};

export type NbaGame = {
  game_id: string;
  date: string;
  status: string;
  start_time: string;
  away: NbaTeam;
  home: NbaTeam;
  context: {
    spread: number | null;
    total: number | null;
    back_to_back: {
      away: boolean;
      home: boolean;
    };
    odds_source: string;
  };
};

export type NbaData = {
  schema_version: string;
  generated_at_utc: string | null;
  date: string | null;
  status: string;
  source: string;
  games: NbaGame[];
  players: NbaPlayer[];
  warnings: string[];
};
