"use client";

import { useEffect, useState } from "react";
import { supabase } from "@/lib/supabase/client";

export default function ConexionPage() {
  const [estado, setEstado] = useState("Comprobando conexión...");

  useEffect(() => {
    async function comprobarConexion() {
      const { error } = await supabase
        .from("teams")
        .select("id")
        .limit(1);

      if (error) {
        setEstado("Error de conexión: " + error.message);
      } else {
        setEstado(
          "Conexión exitosa. La tabla teams está disponible."
        );
      }
    }

    comprobarConexion();
  }, []);

  return (
    <main className="min-h-screen bg-[#080b12] text-white flex items-center justify-center p-6">
      <div className="bg-[#111622] border border-[#ff7900]/30 rounded-2xl p-8 max-w-lg w-full text-center">
        <h1 className="text-3xl font-bold mb-4">
          BET <span className="text-orange-500">NBA</span>
        </h1>

        <h2 className="text-xl mb-6">
          Prueba de conexión con Supabase
        </h2>

        <p className="text-gray-300">{estado}</p>
      </div>
    </main>
  );
}
