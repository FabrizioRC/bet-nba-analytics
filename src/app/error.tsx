"use client";

export default function AppError({
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <div className="flex min-h-[60vh] items-center justify-center p-6">
      <section className="w-full max-w-xl rounded-2xl border border-red-500/30 bg-[#101521] p-6 text-center">
        <p className="text-sm font-semibold text-orange-400">BET / NBA / ANALYTICS</p>
        <h2 className="mt-3 text-2xl font-black">No se pudieron cargar los datos</h2>
        <p className="mt-3 text-sm leading-6 text-gray-400">
          La fuente de datos no respondió correctamente. No se muestran valores
          estimados ni datos anteriores como sustituto.
        </p>
        <button
          type="button"
          onClick={() => reset()}
          className="mt-5 rounded-xl bg-orange-500 px-4 py-3 text-sm font-bold text-white hover:bg-orange-400"
        >
          Reintentar
        </button>
      </section>
    </div>
  );
}
