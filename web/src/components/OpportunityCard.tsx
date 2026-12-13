import { cardCondition } from "../lib/display";
import type { Opportunity } from "../types/contracts";
import { ConditionRow } from "./ConditionRow";
import { DateLine } from "./DateLine";
import { SourceLine } from "./SourceLine";
import { StatusBadge } from "./StatusBadge";

export interface OpportunityCardProps {
  opportunity: Opportunity;
  onOpen(noticeId: string): void;
  onOpenSource(url: string): void;
}

/** One `Opportunity` on the home screen (REQ-040-14·15·21, DT-040-10~18). */
export function OpportunityCard({ opportunity, onOpen, onOpenSource }: OpportunityCardProps) {
  const { notice } = opportunity;
  const row = cardCondition(opportunity);
  return (
    <article
      data-testid="opportunity-card"
      data-notice={notice.id}
      className="cursor-pointer rounded-lg bg-tg-secondary-bg p-3"
      onClick={() => onOpen(notice.id)}
    >
      <SourceLine kind={notice.source_kind} snapshotAt={notice.snapshot_at} url={notice.source_url} onOpen={onOpenSource} />
      <h2 className="my-1 font-semibold">{notice.title}</h2>
      <StatusBadge eligibility={opportunity.eligibility} />
      <DateLine notice={notice} />
      {row && (
        <ul>
          <ConditionRow condition={row} variant="card" />
        </ul>
      )}
    </article>
  );
}
