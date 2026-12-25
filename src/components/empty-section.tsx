type EmptySectionProps = {
  title: string;
  description: string;
  emptyTitle: string;
  emptyDescription: string;
};

export function EmptySection({
  title,
  description,
  emptyTitle,
  emptyDescription,
}: EmptySectionProps) {
  return (
    <div className="space-y-8 p-6 md:p-10">
      <div className="rounded-2xl border border-orange-500/20 bg-gradient-to-r from-orange-500/10 to-transparent p-6 md:p-8">
        <p className="text-sm font-semibold text-orange-400">
          BET / NBA / ANALYTICS
        </p>
        <h2 className="mt-3 text-3xl font-black">{title}</h2>
        <p className="mt-3 max-w-2xl text-sm leading-6 text-gray-400">
          {description}
        </p>
      </div>

      <div className="rounded-2xl border border-white/10 bg-[#101521] p-8 text-center">
        <p className="text-lg font-bold">{emptyTitle}</p>
        <p className="mt-2 text-sm text-gray-400">{emptyDescription}</p>
      </div>
    </div>
  );
}
