"use client";

import { useState } from "react";

export function CopySummary({ summary }: { summary: string }) {
  const [status, setStatus] = useState("");

  async function copySummary() {
    try {
      await navigator.clipboard.writeText(summary);
      setStatus("Resumen copiado");
    } catch (error) {
      setStatus(
        error instanceof Error
          ? `No se pudo copiar: ${error.message}`
          : "No se pudo copiar el resumen",
      );
    }
  }

  return (
    <div className="flex flex-wrap items-center gap-3">
      <button
        type="button"
        onClick={copySummary}
        className="rounded-xl bg-orange-500 px-4 py-3 text-sm font-bold text-white transition hover:bg-orange-400"
      >
        Copiar resumen
      </button>
      {status && <p className="text-sm text-gray-400">{status}</p>}
    </div>
  );
}
