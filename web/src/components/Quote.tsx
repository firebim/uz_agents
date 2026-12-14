/** Original text, shown as-is: no translation, summary or truncation (REQ-040-17). */
export function Quote({ text }: { text: string }) {
  return (
    <blockquote
      lang="en"
      className="mt-1 whitespace-pre-wrap border-l-2 border-tg-hint pl-2 text-sm italic text-tg-hint"
    >
      {text}
    </blockquote>
  );
}
