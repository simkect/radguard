import { t } from "../lib/i18n";

export function Skeleton({ className = "" }: { className?: string }) {
  return <span className={`skeleton ${className}`.trim()} aria-hidden />;
}

export function SkeletonRows({ rows = 6, columns = 7 }: { rows?: number; columns?: number }) {
  return (
    <div className="skeleton-rows" role="status" aria-label={t("Loading data")}>
      {Array.from({ length: rows }).map((_, rowIndex) => (
        <div className="skeleton-row" key={rowIndex}>
          {Array.from({ length: columns }).map((__, columnIndex) => (
            <Skeleton
              key={columnIndex}
              className={`skeleton-cell skeleton-cell-${columnIndex}`}
            />
          ))}
        </div>
      ))}
      <span className="sr-only">{t("Loading")}</span>
    </div>
  );
}

export function KpiSkeleton() {
  return (
    <div className="kpi-strip" aria-hidden>
      {Array.from({ length: 6 }).map((_, index) => (
        <div className="kpi-card skeleton-card" key={index}>
          <Skeleton className="skeleton-label" />
          <Skeleton className="skeleton-value" />
          <Skeleton className="skeleton-meta" />
        </div>
      ))}
    </div>
  );
}

export function BlockSkeleton({ lines = 4 }: { lines?: number }) {
  return (
    <div className="block-skeleton" role="status" aria-label={t("Loading")}>
      {Array.from({ length: lines }).map((_, index) => (
        <Skeleton key={index} className="skeleton-line" />
      ))}
      <span className="sr-only">{t("Loading")}</span>
    </div>
  );
}
