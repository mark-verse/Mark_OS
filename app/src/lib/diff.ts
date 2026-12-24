// Colouring for the unified diffs that edit and create cards show (Python's difflib format).

export type DiffLineKind = "add" | "remove" | "context" | "header";

export function classifyDiffLine(line: string): DiffLineKind {
  if (line.startsWith("+++") || line.startsWith("---") || line.startsWith("@@")) return "header";
  if (line.startsWith("+")) return "add";
  if (line.startsWith("-")) return "remove";
  return "context";
}

/** True when the preview is a unified diff (and not, say, the list of files a delete removes). */
export function looksLikeDiff(text: string): boolean {
  const lines = text.split("\n");
  return lines.some((l) => l.startsWith("@@")) && lines.some((l) => l.startsWith("+++") || l.startsWith("---"));
}

export const DIFF_LINE_CLASS: Record<DiffLineKind, string> = {
  add: "bg-emerald-500/10 text-emerald-300",
  remove: "bg-red-500/10 text-red-300",
  context: "text-neutral-400",
  header: "text-cyan-400/80",
};
