import { EmptySection } from "@/components/empty-section";

export default function TendenciasPage() {
  return (
    <EmptySection
      title="Tendencias"
      description="Analiza cambios de rendimiento y patrones recientes."
      emptyTitle="No hay tendencias disponibles"
      emptyDescription="Los patrones aparecerán aquí cuando haya datos suficientes."
    />
  );
}
