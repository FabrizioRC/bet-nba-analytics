#!/usr/bin/env python3
"""Verifica que la fuente pública generada cumple el contrato 2.1 antes de hacer merge.

Uso (después de ejecutar la Action en la rama de pruebas y hacer `git pull`):
    python scripts/verificar_fuente.py                 # lee public/
    python scripts/verificar_fuente.py --dir ruta/a/public
    python scripts/verificar_fuente.py --min-fechas 0.2   # exige 20 % de notas con fecha real

Sale con código 1 si algún control obligatorio falla. No modifica ningún archivo.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from feed_quality import find_invalid_values, parse_timestamp  # noqa: E402

REQUIRED_SCHEMA = "2.1"
RELIABILITY_VALUES = {"confirmado", "incierto", "desactualizado"}


def check_feed(
    data: dict[str, Any],
    profiles: dict[str, Any],
    *,
    min_team_coverage: float = 0.95,
    min_dated_notes: float = 0.01,
    now: datetime | None = None,
) -> tuple[list[tuple[str, str, str]], dict[str, Any]]:
    """Devuelve ``([(nivel, control, detalle)], resumen)``; nivel ∈ {OK, FALLO, AVISO}."""
    results: list[tuple[str, str, str]] = []
    summary: dict[str, Any] = {}

    def record(ok: bool, name: str, detail: str, *, warn_only: bool = False) -> None:
        level = "OK" if ok else ("AVISO" if warn_only else "FALLO")
        results.append((level, name, detail))

    now = now or datetime.now(timezone.utc)
    players = data.get("players") or []
    injuries = data.get("injuries") or []

    record(data.get("schema_version") == REQUIRED_SCHEMA, "schema_version", f"{data.get('schema_version')!r} (se exige {REQUIRED_SCHEMA})")
    record(data.get("status") == "ok", "status", repr(data.get("status")))
    generated = parse_timestamp(data.get("generated_at_utc"))
    age = (now - generated).total_seconds() / 3600 if generated else None
    record(generated is not None, "generated_at_utc", f"{data.get('generated_at_utc')} (hace {age:.1f} h)" if age is not None else "ausente o inválido")
    record(bool(players) and bool(data.get("games")), "contenido", f"{len(data.get('games') or [])} partidos, {len(players)} jugadores")

    # --- profile fuera de datos.json
    with_profile = [p.get("name") for p in players if "profile" in p]
    record(not with_profile, "profile eliminado de datos.json", f"{len(with_profile)} jugadores aún lo traen")
    record({str(p.get("player_id")) for p in players} <= set(profiles), "perfiles completos", f"{len(profiles)} perfiles para {len(players)} jugadores")
    bad_profiles = find_invalid_values(profiles, limit=5)
    record(not bad_profiles, "perfiles sin valores inválidos", "; ".join(bad_profiles) or "sin 'nan'/'None'/vacíos")
    bad_data = find_invalid_values(data, limit=5, include_empty=False)
    record(not bad_data, "datos.json sin 'nan'/NaN", "; ".join(bad_data) or "limpio")

    # --- team por partido
    entries = [(p, g) for p in players for g in (p.get("last_15_games") or [])]
    missing_key = [p.get("name") for p, g in entries if "team" not in g]
    record(not missing_key, "campo team presente en todo el historial", f"{len(missing_key)} partidos sin la clave")
    with_team = [(p, g) for p, g in entries if g.get("team")]
    coverage = len(with_team) / len(entries) if entries else 0.0
    record(coverage >= min_team_coverage, "cobertura de team", f"{coverage:.1%} de {len(entries)} partidos (mínimo {min_team_coverage:.0%})")
    same_team_opponent = [(p.get("name"), g.get("date")) for p, g in with_team if g.get("opponent") and g["team"] == g["opponent"]]
    record(not same_team_opponent, "team distinto del rival", f"{len(same_team_opponent)} partidos incoherentes")
    unknown_home = [(p.get("name"), g.get("date")) for p, g in with_team if g.get("home") is None and g.get("opponent")]
    record(not unknown_home, "localía definida cuando hay team y rival", f"{len(unknown_home)} casos")
    traded: dict[str, set[str]] = {}
    for p, g in with_team:
        current = (p.get("team") or {}).get("abbreviation")
        if current and g["team"] != current:
            traded.setdefault(p.get("name") or "?", set()).add(g["team"])
    summary["jugadores_con_partidos_de_otro_equipo"] = {name: sorted(teams) for name, teams in sorted(traded.items())[:15]}
    record(True, "traspasos detectados", f"{len(traded)} jugadores con partidos de equipos anteriores (informativo)")

    # --- lesiones y fechas de notas
    without_assessment = [i.get("name") for i in injuries if "assessment" not in i]
    record(not without_assessment, "toda lesión trae assessment", f"{len(without_assessment)} sin evaluación")
    reliability = Counter((i.get("assessment") or {}).get("reliability") for i in injuries)
    record(set(reliability) <= RELIABILITY_VALUES, "valores de fiabilidad válidos", str(dict(reliability)))
    dated = [i for i in injuries if (i.get("assessment") or {}).get("note_published_at")]
    share = len(dated) / len(injuries) if injuries else 0.0
    record(share >= min_dated_notes, "fecha real de la nota (ESPN raw_payload.date)", f"{len(dated)}/{len(injuries)} notas con fecha ({share:.0%}); mínimo {min_dated_notes:.0%}")
    future, very_old = [], []
    for item in dated:
        published = parse_timestamp(item["assessment"]["note_published_at"])
        if published and generated and published > generated:
            future.append(item.get("name"))
        if published and (now - published).days > 120:
            very_old.append(item.get("name"))
    record(not future, "fechas de nota no posteriores a la generación", f"{len(future)} notas del futuro")
    record(not very_old, "fechas de nota plausibles (≤ 120 días)", f"{len(very_old)} notas más antiguas", warn_only=True)
    confirmed_out = [i for i in injuries if (i.get("assessment") or {}).get("reliability") == "confirmado" and i.get("status", "").lower() == "out"]
    summary["lesiones"] = dict(reliability)
    summary["ejemplos_de_notas_con_fecha"] = [
        {"jugador": i.get("name"), "equipo": i.get("team"), "estado": i.get("status"), "publicada": i["assessment"]["note_published_at"], "fiabilidad": i["assessment"]["reliability"]}
        for i in dated[:5]
    ]
    summary["bajas_confirmadas"] = len(confirmed_out)
    return results, summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dir", default=str(Path(__file__).resolve().parents[1] / "public"))
    parser.add_argument("--min-team-coverage", type=float, default=0.95)
    parser.add_argument("--min-fechas", type=float, default=0.01, help="proporción mínima de notas con fecha real")
    args = parser.parse_args()
    folder = Path(args.dir)
    data = json.loads((folder / "datos.json").read_text(encoding="utf-8"))
    profiles = json.loads((folder / "jugadores_perfil.json").read_text(encoding="utf-8"))
    results, summary = check_feed(data, profiles, min_team_coverage=args.min_team_coverage, min_dated_notes=args.min_fechas)
    for level, name, detail in results:
        print(f"[{level:5}] {name}: {detail}")
    print("\nResumen:", json.dumps(summary, ensure_ascii=False, indent=2))
    failures = [r for r in results if r[0] == "FALLO"]
    print(f"\n{'APTO para merge' if not failures else 'NO APTO: ' + str(len(failures)) + ' control(es) fallaron'}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
