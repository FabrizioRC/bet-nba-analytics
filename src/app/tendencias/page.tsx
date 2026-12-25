import { TrendsDashboard } from "@/components/trends-dashboard";
import { loadTrendData } from "@/lib/trends";

export const instant = false;

export default async function TendenciasPage() {
  let data;
  try {
    data = await loadTrendData();
  } catch (error) {
    const message =
      error instanceof Error
        ? error.message
        : "No se pudo cargar la información de tendencias.";
    return (
      <div className="p-6 md:p-10">
        <div className="rounded-2xl border border-red-500/30 bg-red-500/10 p-6">
          <p className="font-bold text-red-300">
            No se pudieron cargar las tendencias
          </p>
          <p className="mt-2 text-sm text-gray-300">{message}</p>
        </div>
      </div>
    );
  }

  return <TrendsDashboard data={data} />;
}
