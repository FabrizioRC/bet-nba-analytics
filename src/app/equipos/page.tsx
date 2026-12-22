
"use client";

import { useEffect, useState } from "react";
import { supabase } from "@/lib/supabase/client";

type Team = {
  id: string;
  external_id: number;
  name: string;
  abbreviation: string;
  city: string;
  conference: string;
  division: string;
};

export default function EquiposPage() {
  const [teams, setTeams] = useState<Team[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  const [conference, setConference] = useState("Todas");

  useEffect(() => {
    async function cargarEquipos() {
      const { data, error } = await supabase
        .from("teams")
        .select("*")
        .order("name");

      if (error) {
        setError(error.message);
      } else {
        setTeams(data || []);
      }

      setLoading(false);
    }

    cargarEquipos();
  }, []);

  const equiposFiltrados = teams.filter((team) => {
    const coincideBusqueda =
      team.name.toLowerCase().includes(search.toLowerCase()) ||
      team.abbreviation.toLowerCase().includes(search.toLowerCase()) ||
      team.city.toLowerCase().includes(search.toLowerCase());

    const coincideConferencia =
      conference === "Todas" || team.conference === conference;

    return coincideBusqueda && coincideConferencia;
  });

  return (
    <main className="min-h-screen bg-[#080b12] text-white p-6 md:p-10">
      <div className="max-w-7xl mx-auto">
        <div className="mb-8">
          <p className="text-orange-500 text-sm font-bold tracking-widest">
            BET / NBA / DATABASE
          </p>

          <h1 className="text-4xl font-bold mt-2">
            Equipos <span className="text-orange-500">NBA</span>
          </h1>

          <p className="text-gray-400 mt-3">
            Base de datos de las 30 franquicias de la NBA.
          </p>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-4 mb-8">
          <div className="bg-[#111622] border border-gray-800 rounded-xl p-5">
            <p className="text-gray-400 text-sm">Equipos registrados</p>
            <h2 className="text-3xl font-bold text-orange-500 mt-2">
              {teams.length}
            </h2>
          </div>

          <div className="bg-[#111622] border border-gray-800 rounded-xl p-5">
            <p className="text-gray-400 text-sm">Conferencia Este</p>
            <h2 className="text-3xl font-bold mt-2">
              {teams.filter((t) => t.conference === "Eastern").length}
            </h2>
          </div>

          <div className="bg-[#111622] border border-gray-800 rounded-xl p-5">
            <p className="text-gray-400 text-sm">Conferencia Oeste</p>
            <h2 className="text-3xl font-bold mt-2">
              {teams.filter((t) => t.conference === "Western").length}
            </h2>
          </div>
        </div>

        <div className="flex flex-col md:flex-row gap-4 mb-8">
          <input
            type="text"
            placeholder="Buscar equipo, ciudad o abreviatura..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="flex-1 bg-[#111622] border border-gray-800 rounded-xl px-4 py-3 outline-none focus:border-orange-500"
          />

          <select
            value={conference}
            onChange={(e) => setConference(e.target.value)}
            className="bg-[#111622] border border-gray-800 rounded-xl px-4 py-3 outline-none focus:border-orange-500"
          >
            <option value="Todas">Todas las conferencias</option>
            <option value="Eastern">Conferencia Este</option>
            <option value="Western">Conferencia Oeste</option>
          </select>
        </div>

        {loading && (
          <p className="text-gray-400">Cargando equipos NBA...</p>
        )}

        {error && (
          <p className="text-red-400">Error: {error}</p>
        )}

        {!loading && !error && (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
            {equiposFiltrados.map((team) => (
              <div
                key={team.id}
                className="bg-[#111622] border border-gray-800 rounded-xl p-5 hover:border-orange-500 transition"
              >
                <div className="flex justify-between items-start">
                  <div>
                    <p className="text-orange-500 font-bold text-sm">
                      {team.abbreviation}
                    </p>

                    <h2 className="text-xl font-bold mt-2">
                      {team.name}
                    </h2>

                    <p className="text-gray-400 text-sm mt-1">
                      {team.city}
                    </p>
                  </div>

                  <span className="text-xs bg-orange-500/10 text-orange-400 px-2 py-1 rounded">
                    NBA
                  </span>
                </div>

                <div className="border-t border-gray-800 mt-5 pt-4">
                  <p className="text-gray-400 text-sm">
                    Conferencia:{" "}
                    <span className="text-white">
                      {team.conference === "Eastern" ? "Este" : "Oeste"}
                    </span>
                  </p>

                  <p className="text-gray-400 text-sm mt-2">
                    División:{" "}
                    <span className="text-white">{team.division}</span>
                  </p>
                </div>
              </div>
            ))}
          </div>
        )}

        {!loading && !error && equiposFiltrados.length === 0 && (
          <p className="text-gray-400 text-center py-10">
            No se encontraron equipos.
          </p>
        )}
      </div>
    </main>
  );
}
