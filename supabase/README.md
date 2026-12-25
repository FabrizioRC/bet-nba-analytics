# Esquema Supabase de BET NBA Analytics

La migración `migrations/20261223154617_nba_core_schema.sql` añade el
esquema de datos NBA sin recrear la tabla `teams` existente.

La migración también reconcilia una tabla `players` creada anteriormente
con `team_id`, `active`, `height` y `weight`. Conserva esos datos, añade
`full_name`, `height_inches`, `weight_lbs`, `is_active`, `source_updated_at`
y `updated_at`, y convierte `external_id` a `bigint`. No elimina `players`.

## Ejecutar la migración

1. Abre el panel de Supabase del proyecto.
2. Ve a **SQL Editor**.
3. Copia el contenido completo de `migrations/20261223154617_nba_core_schema.sql`.
4. Ejecuta el SQL.
5. Confirma que no aparecen errores.

Si ya ejecutaste una versión anterior del SQL, vuelve a ejecutar el archivo
completo actualizado. Las instrucciones `IF EXISTS` y `IF NOT EXISTS`
permiten reconciliar la tabla existente sin borrarla.

No necesitas copiar ni pegar ninguna clave privada en el editor SQL.

## Verificación recomendada

Ejecuta estas consultas en el SQL Editor:

```sql
select table_name
from information_schema.tables
where table_schema = 'public'
  and table_name in (
    'teams', 'players', 'games', 'player_game_stats',
    'team_game_stats', 'player_season_stats', 'standings',
    'injury_snapshots', 'ingestion_logs'
  )
order by table_name;

select tablename, policyname, roles, cmd
from pg_policies
where schemaname = 'public'
order by tablename, policyname;

select column_name, data_type, is_nullable
from information_schema.columns
where table_schema = 'public'
  and table_name = 'players'
order by ordinal_position;
```

`teams` debe conservar sus 30 filas. Las tablas nuevas deben quedar con RLS
habilitado. Las tablas de datos permiten lectura a `anon` y `authenticated`,
pero no conceden escritura a esas funciones. `ingestion_logs` no tiene política
de lectura pública.

En `players`, `external_id` debe aparecer como `bigint` y debe existir
`team_id`, `full_name`, `height_inches`, `weight_lbs`, `is_active`,
`source_updated_at` y `updated_at`.

## Seguridad

- `.env.local` sigue ignorado por Git.
- `.env.example` contiene únicamente nombres y valores de ejemplo publicables.
- La clave `service_role` debe existir solo en el entorno del proceso servidor
  de ingestión, nunca en `NEXT_PUBLIC_*` ni en el frontend.
