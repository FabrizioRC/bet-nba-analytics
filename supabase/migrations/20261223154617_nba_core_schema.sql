-- BET NBA Analytics core schema
-- Preserves the existing public.teams table and adds the ingestion schema.

CREATE OR REPLACE FUNCTION public.set_updated_at()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
  NEW.updated_at = now();
  RETURN NEW;
END;
$$;

-- The existing teams table is intentionally reused.
ALTER TABLE public.teams
  ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now();

CREATE UNIQUE INDEX IF NOT EXISTS teams_external_id_key
  ON public.teams (external_id);

CREATE UNIQUE INDEX IF NOT EXISTS teams_abbreviation_key
  ON public.teams (abbreviation);

DROP TRIGGER IF EXISTS set_teams_updated_at ON public.teams;
CREATE TRIGGER set_teams_updated_at
BEFORE UPDATE ON public.teams
FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

CREATE TABLE IF NOT EXISTS public.players (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  external_id bigint NOT NULL UNIQUE,
  full_name text NOT NULL,
  first_name text,
  last_name text,
  team_id uuid REFERENCES public.teams(id) ON DELETE SET NULL,
  position text,
  height_inches smallint CHECK (height_inches IS NULL OR height_inches > 0),
  weight_lbs smallint CHECK (weight_lbs IS NULL OR weight_lbs > 0),
  is_active boolean NOT NULL DEFAULT true,
  source_updated_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

-- Reconcile an existing players table created by a previous SQL version.
ALTER TABLE public.players
  ADD COLUMN IF NOT EXISTS team_id uuid;

ALTER TABLE public.players
  ADD COLUMN IF NOT EXISTS full_name text,
  ADD COLUMN IF NOT EXISTS height_inches smallint,
  ADD COLUMN IF NOT EXISTS weight_lbs smallint,
  ADD COLUMN IF NOT EXISTS source_updated_at timestamptz,
  ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now();

ALTER TABLE public.players
  ALTER COLUMN external_id TYPE bigint
  USING external_id::bigint;

DO $$
BEGIN
  IF EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = 'public'
      AND table_name = 'players'
      AND column_name = 'active'
  ) AND NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = 'public'
      AND table_name = 'players'
      AND column_name = 'is_active'
  ) THEN
    ALTER TABLE public.players RENAME COLUMN active TO is_active;
  ELSIF EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = 'public'
      AND table_name = 'players'
      AND column_name = 'active'
  ) THEN
    ALTER TABLE public.players ADD COLUMN IF NOT EXISTS is_active boolean;
    UPDATE public.players
      SET is_active = COALESCE(is_active, active, true);
  ELSE
    ALTER TABLE public.players ADD COLUMN IF NOT EXISTS is_active boolean;
  END IF;
END;
$$;

UPDATE public.players
SET full_name = trim(concat_ws(' ', first_name, last_name))
WHERE full_name IS NULL OR btrim(full_name) = '';

DO $$
BEGIN
  IF EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = 'public'
      AND table_name = 'players'
      AND column_name = 'weight'
  ) THEN
    UPDATE public.players
    SET weight_lbs = weight
    WHERE weight_lbs IS NULL
      AND weight IS NOT NULL;
  END IF;
END;
$$;

UPDATE public.players
SET updated_at = COALESCE(updated_at, created_at, now())
WHERE updated_at IS NULL;

ALTER TABLE public.players
  ALTER COLUMN full_name SET NOT NULL,
  ALTER COLUMN is_active SET DEFAULT true,
  ALTER COLUMN is_active SET NOT NULL;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_constraint
    WHERE conrelid = 'public.players'::regclass
      AND contype = 'f'
      AND conname = 'players_team_id_fkey'
  ) THEN
    ALTER TABLE public.players
      ADD CONSTRAINT players_team_id_fkey
      FOREIGN KEY (team_id)
      REFERENCES public.teams(id)
      ON DELETE SET NULL;
  END IF;
END;
$$;

CREATE UNIQUE INDEX IF NOT EXISTS players_external_id_key
  ON public.players (external_id);

CREATE INDEX IF NOT EXISTS players_team_id_idx
  ON public.players (team_id);

CREATE INDEX IF NOT EXISTS players_is_active_idx
  ON public.players (is_active);

CREATE TABLE IF NOT EXISTS public.games (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  external_id text NOT NULL UNIQUE,
  season text NOT NULL,
  game_date date NOT NULL,
  start_time_utc timestamptz,
  status text NOT NULL DEFAULT 'scheduled'
    CHECK (status IN ('scheduled', 'in_progress', 'finished', 'postponed', 'cancelled')),
  away_team_id uuid NOT NULL REFERENCES public.teams(id) ON DELETE RESTRICT,
  home_team_id uuid NOT NULL REFERENCES public.teams(id) ON DELETE RESTRICT,
  away_score smallint CHECK (away_score IS NULL OR away_score >= 0),
  home_score smallint CHECK (home_score IS NULL OR home_score >= 0),
  period smallint CHECK (period IS NULL OR period BETWEEN 1 AND 10),
  game_clock text,
  source_updated_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT games_different_teams CHECK (away_team_id <> home_team_id)
);

-- Reconcile an existing games table before creating its indexes.
ALTER TABLE public.games
  ADD COLUMN IF NOT EXISTS status text NOT NULL DEFAULT 'scheduled',
  ADD COLUMN IF NOT EXISTS start_time_utc timestamptz,
  ADD COLUMN IF NOT EXISTS period smallint,
  ADD COLUMN IF NOT EXISTS game_clock text,
  ADD COLUMN IF NOT EXISTS source_updated_at timestamptz,
  ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now();

CREATE INDEX IF NOT EXISTS games_season_date_idx
  ON public.games (season, game_date);

CREATE INDEX IF NOT EXISTS games_status_date_idx
  ON public.games (status, game_date);

CREATE INDEX IF NOT EXISTS games_away_team_idx
  ON public.games (away_team_id);

CREATE INDEX IF NOT EXISTS games_home_team_idx
  ON public.games (home_team_id);

CREATE TABLE IF NOT EXISTS public.player_game_stats (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  game_id uuid NOT NULL REFERENCES public.games(id) ON DELETE CASCADE,
  player_id uuid NOT NULL REFERENCES public.players(id) ON DELETE CASCADE,
  team_id uuid NOT NULL REFERENCES public.teams(id) ON DELETE RESTRICT,
  season text NOT NULL,
  started boolean NOT NULL DEFAULT false,
  did_not_play boolean NOT NULL DEFAULT false,
  minutes numeric(6,2) CHECK (minutes IS NULL OR minutes >= 0),
  points smallint CHECK (points IS NULL OR points >= 0),
  rebounds smallint CHECK (rebounds IS NULL OR rebounds >= 0),
  assists smallint CHECK (assists IS NULL OR assists >= 0),
  steals smallint CHECK (steals IS NULL OR steals >= 0),
  blocks smallint CHECK (blocks IS NULL OR blocks >= 0),
  turnovers smallint CHECK (turnovers IS NULL OR turnovers >= 0),
  field_goals_made smallint CHECK (field_goals_made IS NULL OR field_goals_made >= 0),
  field_goals_attempted smallint CHECK (field_goals_attempted IS NULL OR field_goals_attempted >= 0),
  three_pointers_made smallint CHECK (three_pointers_made IS NULL OR three_pointers_made >= 0),
  three_pointers_attempted smallint CHECK (three_pointers_attempted IS NULL OR three_pointers_attempted >= 0),
  free_throws_made smallint CHECK (free_throws_made IS NULL OR free_throws_made >= 0),
  free_throws_attempted smallint CHECK (free_throws_attempted IS NULL OR free_throws_attempted >= 0),
  offensive_rebounds smallint CHECK (offensive_rebounds IS NULL OR offensive_rebounds >= 0),
  defensive_rebounds smallint CHECK (defensive_rebounds IS NULL OR defensive_rebounds >= 0),
  personal_fouls smallint CHECK (personal_fouls IS NULL OR personal_fouls >= 0),
  plus_minus smallint,
  raw_payload jsonb,
  source_updated_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT player_game_stats_unique UNIQUE (game_id, player_id)
);

-- Reconcile an existing player_game_stats table before creating its indexes.
ALTER TABLE public.player_game_stats
  ADD COLUMN IF NOT EXISTS team_id uuid,
  ADD COLUMN IF NOT EXISTS season text,
  ADD COLUMN IF NOT EXISTS started boolean NOT NULL DEFAULT false,
  ADD COLUMN IF NOT EXISTS did_not_play boolean NOT NULL DEFAULT false,
  ADD COLUMN IF NOT EXISTS raw_payload jsonb,
  ADD COLUMN IF NOT EXISTS source_updated_at timestamptz,
  ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now();

UPDATE public.player_game_stats AS stats
SET season = games.season
FROM public.games AS games
WHERE stats.game_id = games.id
  AND stats.season IS NULL;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_constraint
    WHERE conrelid = 'public.player_game_stats'::regclass
      AND contype = 'f'
      AND conname = 'player_game_stats_team_id_fkey'
  ) THEN
    ALTER TABLE public.player_game_stats
      ADD CONSTRAINT player_game_stats_team_id_fkey
      FOREIGN KEY (team_id)
      REFERENCES public.teams(id)
      ON DELETE RESTRICT;
  END IF;
END;
$$;

CREATE INDEX IF NOT EXISTS player_game_stats_player_idx
  ON public.player_game_stats (player_id);

CREATE INDEX IF NOT EXISTS player_game_stats_team_idx
  ON public.player_game_stats (team_id);

CREATE INDEX IF NOT EXISTS player_game_stats_season_idx
  ON public.player_game_stats (season);

CREATE TABLE IF NOT EXISTS public.team_game_stats (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  game_id uuid NOT NULL REFERENCES public.games(id) ON DELETE CASCADE,
  team_id uuid NOT NULL REFERENCES public.teams(id) ON DELETE RESTRICT,
  season text NOT NULL,
  is_home boolean NOT NULL,
  points smallint CHECK (points IS NULL OR points >= 0),
  field_goals_made smallint CHECK (field_goals_made IS NULL OR field_goals_made >= 0),
  field_goals_attempted smallint CHECK (field_goals_attempted IS NULL OR field_goals_attempted >= 0),
  three_pointers_made smallint CHECK (three_pointers_made IS NULL OR three_pointers_made >= 0),
  three_pointers_attempted smallint CHECK (three_pointers_attempted IS NULL OR three_pointers_attempted >= 0),
  free_throws_made smallint CHECK (free_throws_made IS NULL OR free_throws_made >= 0),
  free_throws_attempted smallint CHECK (free_throws_attempted IS NULL OR free_throws_attempted >= 0),
  rebounds smallint CHECK (rebounds IS NULL OR rebounds >= 0),
  assists smallint CHECK (assists IS NULL OR assists >= 0),
  steals smallint CHECK (steals IS NULL OR steals >= 0),
  blocks smallint CHECK (blocks IS NULL OR blocks >= 0),
  turnovers smallint CHECK (turnovers IS NULL OR turnovers >= 0),
  personal_fouls smallint CHECK (personal_fouls IS NULL OR personal_fouls >= 0),
  plus_minus smallint,
  raw_payload jsonb,
  source_updated_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT team_game_stats_unique UNIQUE (game_id, team_id)
);

ALTER TABLE public.team_game_stats
  ADD COLUMN IF NOT EXISTS team_id uuid,
  ADD COLUMN IF NOT EXISTS season text,
  ADD COLUMN IF NOT EXISTS source_updated_at timestamptz,
  ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now();

CREATE INDEX IF NOT EXISTS team_game_stats_team_idx
  ON public.team_game_stats (team_id);

CREATE INDEX IF NOT EXISTS team_game_stats_season_idx
  ON public.team_game_stats (season);

CREATE TABLE IF NOT EXISTS public.player_season_stats (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  player_id uuid NOT NULL REFERENCES public.players(id) ON DELETE CASCADE,
  team_id uuid REFERENCES public.teams(id) ON DELETE RESTRICT,
  season text NOT NULL,
  season_type text NOT NULL
    CHECK (season_type IN ('Preseason', 'Regular Season', 'Playoffs', 'All Star')),
  games_played smallint CHECK (games_played IS NULL OR games_played >= 0),
  games_started smallint CHECK (games_started IS NULL OR games_started >= 0),
  minutes_total numeric(8,2) CHECK (minutes_total IS NULL OR minutes_total >= 0),
  minutes_per_game numeric(6,2) CHECK (minutes_per_game IS NULL OR minutes_per_game >= 0),
  points_total integer CHECK (points_total IS NULL OR points_total >= 0),
  points_per_game numeric(6,2) CHECK (points_per_game IS NULL OR points_per_game >= 0),
  rebounds_total integer CHECK (rebounds_total IS NULL OR rebounds_total >= 0),
  rebounds_per_game numeric(6,2) CHECK (rebounds_per_game IS NULL OR rebounds_per_game >= 0),
  assists_total integer CHECK (assists_total IS NULL OR assists_total >= 0),
  assists_per_game numeric(6,2) CHECK (assists_per_game IS NULL OR assists_per_game >= 0),
  steals_total integer CHECK (steals_total IS NULL OR steals_total >= 0),
  steals_per_game numeric(6,2) CHECK (steals_per_game IS NULL OR steals_per_game >= 0),
  blocks_total integer CHECK (blocks_total IS NULL OR blocks_total >= 0),
  blocks_per_game numeric(6,2) CHECK (blocks_per_game IS NULL OR blocks_per_game >= 0),
  turnovers_total integer CHECK (turnovers_total IS NULL OR turnovers_total >= 0),
  turnovers_per_game numeric(6,2) CHECK (turnovers_per_game IS NULL OR turnovers_per_game >= 0),
  field_goals_made integer CHECK (field_goals_made IS NULL OR field_goals_made >= 0),
  field_goals_attempted integer CHECK (field_goals_attempted IS NULL OR field_goals_attempted >= 0),
  field_goal_pct numeric(5,4) CHECK (field_goal_pct IS NULL OR field_goal_pct BETWEEN 0 AND 1),
  three_pointers_made integer CHECK (three_pointers_made IS NULL OR three_pointers_made >= 0),
  three_pointers_attempted integer CHECK (three_pointers_attempted IS NULL OR three_pointers_attempted >= 0),
  three_point_pct numeric(5,4) CHECK (three_point_pct IS NULL OR three_point_pct BETWEEN 0 AND 1),
  free_throws_made integer CHECK (free_throws_made IS NULL OR free_throws_made >= 0),
  free_throws_attempted integer CHECK (free_throws_attempted IS NULL OR free_throws_attempted >= 0),
  free_throw_pct numeric(5,4) CHECK (free_throw_pct IS NULL OR free_throw_pct BETWEEN 0 AND 1),
  source_updated_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE public.player_season_stats
  ADD COLUMN IF NOT EXISTS team_id uuid,
  ADD COLUMN IF NOT EXISTS season text,
  ADD COLUMN IF NOT EXISTS season_type text,
  ADD COLUMN IF NOT EXISTS source_updated_at timestamptz,
  ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now();

CREATE UNIQUE INDEX IF NOT EXISTS player_season_stats_unique_idx
  ON public.player_season_stats (
    player_id,
    season,
    season_type,
    COALESCE(team_id, '00000000-0000-0000-0000-000000000000'::uuid)
  );

CREATE INDEX IF NOT EXISTS player_season_stats_player_season_idx
  ON public.player_season_stats (player_id, season);

CREATE INDEX IF NOT EXISTS player_season_stats_team_idx
  ON public.player_season_stats (team_id);

CREATE TABLE IF NOT EXISTS public.standings (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  season text NOT NULL,
  snapshot_date date NOT NULL,
  team_id uuid NOT NULL REFERENCES public.teams(id) ON DELETE RESTRICT,
  conference text NOT NULL,
  division text,
  conference_rank smallint CHECK (conference_rank IS NULL OR conference_rank > 0),
  division_rank smallint CHECK (division_rank IS NULL OR division_rank > 0),
  wins smallint NOT NULL DEFAULT 0 CHECK (wins >= 0),
  losses smallint NOT NULL DEFAULT 0 CHECK (losses >= 0),
  win_pct numeric(5,4) CHECK (win_pct IS NULL OR win_pct BETWEEN 0 AND 1),
  games_back numeric(5,1) CHECK (games_back IS NULL OR games_back >= 0),
  current_streak text,
  home_record text,
  away_record text,
  last_ten_record text,
  source_updated_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT standings_unique UNIQUE (season, snapshot_date, team_id)
);

ALTER TABLE public.standings
  ADD COLUMN IF NOT EXISTS team_id uuid,
  ADD COLUMN IF NOT EXISTS season text,
  ADD COLUMN IF NOT EXISTS snapshot_date date,
  ADD COLUMN IF NOT EXISTS source_updated_at timestamptz,
  ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now();

CREATE INDEX IF NOT EXISTS standings_season_date_idx
  ON public.standings (season, snapshot_date);

CREATE INDEX IF NOT EXISTS standings_team_idx
  ON public.standings (team_id);

CREATE TABLE IF NOT EXISTS public.injury_snapshots (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  player_id uuid NOT NULL REFERENCES public.players(id) ON DELETE CASCADE,
  team_id uuid REFERENCES public.teams(id) ON DELETE SET NULL,
  snapshot_at timestamptz NOT NULL,
  status text NOT NULL,
  designation text,
  reason text,
  source text NOT NULL,
  source_url text,
  raw_payload jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT injury_snapshots_unique UNIQUE (player_id, snapshot_at, source)
);

ALTER TABLE public.injury_snapshots
  ADD COLUMN IF NOT EXISTS team_id uuid,
  ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now();

CREATE INDEX IF NOT EXISTS injury_snapshots_player_date_idx
  ON public.injury_snapshots (player_id, snapshot_at DESC);

CREATE INDEX IF NOT EXISTS injury_snapshots_team_idx
  ON public.injury_snapshots (team_id);

CREATE TABLE IF NOT EXISTS public.ingestion_logs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  run_id uuid NOT NULL,
  source text NOT NULL,
  job text NOT NULL,
  status text NOT NULL
    CHECK (status IN ('running', 'success', 'partial', 'failed')),
  started_at timestamptz NOT NULL DEFAULT now(),
  completed_at timestamptz,
  records_processed integer NOT NULL DEFAULT 0 CHECK (records_processed >= 0),
  records_upserted integer NOT NULL DEFAULT 0 CHECK (records_upserted >= 0),
  records_failed integer NOT NULL DEFAULT 0 CHECK (records_failed >= 0),
  error_message text,
  metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT ingestion_logs_time_check
    CHECK (completed_at IS NULL OR completed_at >= started_at)
);

ALTER TABLE public.ingestion_logs
  ADD COLUMN IF NOT EXISTS run_id uuid,
  ADD COLUMN IF NOT EXISTS source text,
  ADD COLUMN IF NOT EXISTS dataset text NOT NULL DEFAULT 'players',
  ADD COLUMN IF NOT EXISTS job text NOT NULL DEFAULT 'legacy',
  ADD COLUMN IF NOT EXISTS status text,
  ADD COLUMN IF NOT EXISTS started_at timestamptz,
  ADD COLUMN IF NOT EXISTS completed_at timestamptz,
  ADD COLUMN IF NOT EXISTS records_processed integer NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS records_upserted integer NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS records_failed integer NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS error_message text,
  ADD COLUMN IF NOT EXISTS metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
  ADD COLUMN IF NOT EXISTS created_at timestamptz NOT NULL DEFAULT now(),
  ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now();

UPDATE public.ingestion_logs
SET started_at = COALESCE(started_at, created_at, now())
WHERE started_at IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS ingestion_logs_run_id_key
  ON public.ingestion_logs (run_id)
  WHERE run_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS ingestion_logs_started_at_idx
  ON public.ingestion_logs (started_at DESC);

CREATE INDEX IF NOT EXISTS ingestion_logs_status_idx
  ON public.ingestion_logs (status);

CREATE INDEX IF NOT EXISTS ingestion_logs_source_job_idx
  ON public.ingestion_logs (source, job);

DROP TRIGGER IF EXISTS set_players_updated_at ON public.players;
CREATE TRIGGER set_players_updated_at
BEFORE UPDATE ON public.players
FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

DROP TRIGGER IF EXISTS set_games_updated_at ON public.games;
CREATE TRIGGER set_games_updated_at
BEFORE UPDATE ON public.games
FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

DROP TRIGGER IF EXISTS set_player_game_stats_updated_at ON public.player_game_stats;
CREATE TRIGGER set_player_game_stats_updated_at
BEFORE UPDATE ON public.player_game_stats
FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

DROP TRIGGER IF EXISTS set_team_game_stats_updated_at ON public.team_game_stats;
CREATE TRIGGER set_team_game_stats_updated_at
BEFORE UPDATE ON public.team_game_stats
FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

DROP TRIGGER IF EXISTS set_player_season_stats_updated_at ON public.player_season_stats;
CREATE TRIGGER set_player_season_stats_updated_at
BEFORE UPDATE ON public.player_season_stats
FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

DROP TRIGGER IF EXISTS set_standings_updated_at ON public.standings;
CREATE TRIGGER set_standings_updated_at
BEFORE UPDATE ON public.standings
FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

DROP TRIGGER IF EXISTS set_injury_snapshots_updated_at ON public.injury_snapshots;
CREATE TRIGGER set_injury_snapshots_updated_at
BEFORE UPDATE ON public.injury_snapshots
FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

DROP TRIGGER IF EXISTS set_ingestion_logs_updated_at ON public.ingestion_logs;
CREATE TRIGGER set_ingestion_logs_updated_at
BEFORE UPDATE ON public.ingestion_logs
FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

ALTER TABLE public.teams ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.players ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.games ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.player_game_stats ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.team_game_stats ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.player_season_stats ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.standings ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.injury_snapshots ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ingestion_logs ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.teams FROM anon, authenticated, PUBLIC;
REVOKE ALL ON public.players FROM anon, authenticated, PUBLIC;
REVOKE ALL ON public.games FROM anon, authenticated, PUBLIC;
REVOKE ALL ON public.player_game_stats FROM anon, authenticated, PUBLIC;
REVOKE ALL ON public.team_game_stats FROM anon, authenticated, PUBLIC;
REVOKE ALL ON public.player_season_stats FROM anon, authenticated, PUBLIC;
REVOKE ALL ON public.standings FROM anon, authenticated, PUBLIC;
REVOKE ALL ON public.injury_snapshots FROM anon, authenticated, PUBLIC;
REVOKE ALL ON public.ingestion_logs FROM anon, authenticated, PUBLIC;

GRANT SELECT ON public.teams TO anon, authenticated;
GRANT SELECT ON public.players TO anon, authenticated;
GRANT SELECT ON public.games TO anon, authenticated;
GRANT SELECT ON public.player_game_stats TO anon, authenticated;
GRANT SELECT ON public.team_game_stats TO anon, authenticated;
GRANT SELECT ON public.player_season_stats TO anon, authenticated;
GRANT SELECT ON public.standings TO anon, authenticated;
GRANT SELECT ON public.injury_snapshots TO anon, authenticated;

GRANT ALL ON ALL TABLES IN SCHEMA public TO service_role;

DROP POLICY IF EXISTS teams_public_read ON public.teams;
CREATE POLICY teams_public_read ON public.teams
FOR SELECT TO anon, authenticated USING (true);

DROP POLICY IF EXISTS players_public_read ON public.players;
CREATE POLICY players_public_read ON public.players
FOR SELECT TO anon, authenticated USING (true);

DROP POLICY IF EXISTS games_public_read ON public.games;
CREATE POLICY games_public_read ON public.games
FOR SELECT TO anon, authenticated USING (true);

DROP POLICY IF EXISTS player_game_stats_public_read ON public.player_game_stats;
CREATE POLICY player_game_stats_public_read ON public.player_game_stats
FOR SELECT TO anon, authenticated USING (true);

DROP POLICY IF EXISTS team_game_stats_public_read ON public.team_game_stats;
CREATE POLICY team_game_stats_public_read ON public.team_game_stats
FOR SELECT TO anon, authenticated USING (true);

DROP POLICY IF EXISTS player_season_stats_public_read ON public.player_season_stats;
CREATE POLICY player_season_stats_public_read ON public.player_season_stats
FOR SELECT TO anon, authenticated USING (true);

DROP POLICY IF EXISTS standings_public_read ON public.standings;
CREATE POLICY standings_public_read ON public.standings
FOR SELECT TO anon, authenticated USING (true);

DROP POLICY IF EXISTS injury_snapshots_public_read ON public.injury_snapshots;
CREATE POLICY injury_snapshots_public_read ON public.injury_snapshots
FOR SELECT TO anon, authenticated USING (true);
