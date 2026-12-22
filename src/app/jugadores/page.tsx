import { EmptySection } from "@/components/empty-section";

export default function JugadoresPage() {
  return (
    <EmptySection
      title="Jugadores"
      description="Revisa el rendimiento individual de los jugadores cuando exista una base de datos disponible."
      emptyTitle="No hay jugadores registrados"
      emptyDescription="Los perfiles y estadísticas aparecerán aquí cuando se carguen datos reales."
    />
  );
}
