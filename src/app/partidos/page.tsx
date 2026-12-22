import { EmptySection } from "@/components/empty-section";

export default function PartidosPage() {
  return (
    <EmptySection
      title="Partidos NBA"
      description="Consulta los partidos disponibles y sus resultados cuando haya datos cargados."
      emptyTitle="No hay partidos disponibles"
      emptyDescription="La agenda de partidos aparecerá aquí cuando se carguen datos reales."
    />
  );
}
