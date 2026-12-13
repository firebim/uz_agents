import { useTranslation } from "react-i18next";
import { sourceLabel } from "../lib/display";
import { isSafeLink } from "../telegram/port";
import type { SourceKind } from "../types/contracts";

export interface SourceLineProps {
  kind: SourceKind;
  snapshotAt: string | null;
  url: string;
  onOpen(url: string): void;
}

/** DT-000-12~15 source label + `common.source_link` (REQ-040-21, constitution 4·5). */
export function SourceLine({ kind, snapshotAt, url, onOpen }: SourceLineProps) {
  const { t } = useTranslation();
  const label = sourceLabel(kind, snapshotAt);
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs">
      {label && (
        <span data-testid="source-label" className="font-mono text-tg-hint">
          {label}
        </span>
      )}
      {isSafeLink(url) && (
        <button
          type="button"
          className="text-tg-link underline"
          onClick={(e) => {
            e.stopPropagation();
            onOpen(url);
          }}
        >
          {t("common.source_link")}
        </button>
      )}
    </div>
  );
}
