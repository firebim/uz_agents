/**
 * Quote highlighting in the notice body (050 REQ-050-6).
 *
 * Each `passed` quote is found by a case-sensitive plain string search in `body_text`.
 * A quote that is not found is simply not highlighted. This is display only: it never
 * changes or re-does the stored verification result (REQ-050-2·3).
 */

export interface Segment {
  text: string;
  /** Targets (`window`, `conditions[0]`, …) whose quote covers this segment. */
  marks: string[];
}

export interface Mark {
  target: string;
  quote: string;
}

/** Split `body` into plain and highlighted segments. Overlapping quotes merge their marks. */
export function highlight(body: string, marks: readonly Mark[]): Segment[] {
  const ranges: { start: number; end: number; target: string }[] = [];
  for (const m of marks) {
    if (!m.quote) continue;
    const start = body.indexOf(m.quote); // case-sensitive, first occurrence
    if (start >= 0) ranges.push({ start, end: start + m.quote.length, target: m.target });
  }
  if (ranges.length === 0) return body ? [{ text: body, marks: [] }] : [];
  const cuts = new Set<number>([0, body.length]);
  for (const r of ranges) {
    cuts.add(r.start);
    cuts.add(r.end);
  }
  const points = [...cuts].sort((a, b) => a - b);
  const segments: Segment[] = [];
  for (let i = 0; i + 1 < points.length; i++) {
    const [from, to] = [points[i]!, points[i + 1]!];
    if (from === to) continue;
    const covering = ranges.filter((r) => r.start <= from && r.end >= to).map((r) => r.target);
    const last = segments[segments.length - 1];
    if (last && sameMarks(last.marks, covering)) last.text += body.slice(from, to);
    else segments.push({ text: body.slice(from, to), marks: covering });
  }
  return segments;
}

const sameMarks = (a: string[], b: string[]) => a.length === b.length && a.every((x, i) => x === b[i]);

/** Whether a quote can be highlighted in `body` (for the "not found" note). */
export const foundIn = (body: string, quote: string | null) => quote !== null && quote !== "" && body.includes(quote);
