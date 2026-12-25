-- Adds source fields required by the player season statistics ingestion.
-- The existing player_season_stats table is reused.

ALTER TABLE public.player_season_stats
  ADD COLUMN IF NOT EXISTS offensive_rebounds_total integer,
  ADD COLUMN IF NOT EXISTS offensive_rebounds_per_game numeric(6,2),
  ADD COLUMN IF NOT EXISTS defensive_rebounds_total integer,
  ADD COLUMN IF NOT EXISTS defensive_rebounds_per_game numeric(6,2),
  ADD COLUMN IF NOT EXISTS personal_fouls_total integer,
  ADD COLUMN IF NOT EXISTS personal_fouls_per_game numeric(6,2),
  ADD COLUMN IF NOT EXISTS plus_minus_total integer,
  ADD COLUMN IF NOT EXISTS plus_minus_per_game numeric(6,2),
  ADD COLUMN IF NOT EXISTS raw_payload jsonb;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'public.player_season_stats'::regclass
      AND conname = 'player_season_stats_offensive_rebounds_total_check'
  ) THEN
    ALTER TABLE public.player_season_stats
      ADD CONSTRAINT player_season_stats_offensive_rebounds_total_check
      CHECK (
        offensive_rebounds_total IS NULL
        OR offensive_rebounds_total >= 0
      );
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'public.player_season_stats'::regclass
      AND conname = 'player_season_stats_defensive_rebounds_total_check'
  ) THEN
    ALTER TABLE public.player_season_stats
      ADD CONSTRAINT player_season_stats_defensive_rebounds_total_check
      CHECK (
        defensive_rebounds_total IS NULL
        OR defensive_rebounds_total >= 0
      );
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'public.player_season_stats'::regclass
      AND conname = 'player_season_stats_personal_fouls_total_check'
  ) THEN
    ALTER TABLE public.player_season_stats
      ADD CONSTRAINT player_season_stats_personal_fouls_total_check
      CHECK (
        personal_fouls_total IS NULL
        OR personal_fouls_total >= 0
      );
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'public.player_season_stats'::regclass
      AND conname = 'player_season_stats_offensive_rebounds_per_game_check'
  ) THEN
    ALTER TABLE public.player_season_stats
      ADD CONSTRAINT player_season_stats_offensive_rebounds_per_game_check
      CHECK (
        offensive_rebounds_per_game IS NULL
        OR offensive_rebounds_per_game >= 0
      );
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'public.player_season_stats'::regclass
      AND conname = 'player_season_stats_defensive_rebounds_per_game_check'
  ) THEN
    ALTER TABLE public.player_season_stats
      ADD CONSTRAINT player_season_stats_defensive_rebounds_per_game_check
      CHECK (
        defensive_rebounds_per_game IS NULL
        OR defensive_rebounds_per_game >= 0
      );
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'public.player_season_stats'::regclass
      AND conname = 'player_season_stats_personal_fouls_per_game_check'
  ) THEN
    ALTER TABLE public.player_season_stats
      ADD CONSTRAINT player_season_stats_personal_fouls_per_game_check
      CHECK (
        personal_fouls_per_game IS NULL
        OR personal_fouls_per_game >= 0
      );
  END IF;
END;
$$;

CREATE UNIQUE INDEX IF NOT EXISTS player_season_stats_upsert_key
  ON public.player_season_stats (
    player_id,
    season,
    season_type,
    team_id
  );
