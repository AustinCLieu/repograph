// Parse an Ask answer (plain text with `code` spans, "- " bullets, and [S1, S2] citation markers) into
// structured parts. Rendering these as React text nodes means model output is never injected as HTML.

export type Inline =
  | { type: "text"; text: string }
  | { type: "code"; text: string }
  | { type: "cite"; ids: string[] };

export type Block = { type: "paragraph"; content: Inline[] } | { type: "list"; items: Inline[][] };

const INLINE_RE = /`([^`\n]+)`|\[\s*(S\d+(?:\s*,\s*S\d+)*)\s*\]/g;
const BULLET_RE = /^\s*[-*•]\s+/;

export function parseInline(text: string, validIds?: ReadonlySet<string>): Inline[] {
  const out: Inline[] = [];
  let last = 0;
  const push = (t: string) => {
    if (!t) return;
    const prev = out[out.length - 1];
    if (prev?.type === "text") prev.text += t;
    else out.push({ type: "text", text: t });
  };
  for (const m of text.matchAll(INLINE_RE)) {
    push(text.slice(last, m.index));
    if (m[1] !== undefined) {
      out.push({ type: "code", text: m[1] });
    } else {
      const ids = m[2].split(",").map((s) => s.trim());
      const kept = validIds ? ids.filter((id) => validIds.has(id)) : ids;
      if (kept.length > 0) out.push({ type: "cite", ids: kept });
    }
    last = m.index + m[0].length;
  }
  push(text.slice(last));
  return out;
}

export function parseAnswer(answer: string, validIds?: ReadonlySet<string>): Block[] {
  const blocks: Block[] = [];
  for (const chunk of answer.replace(/\r\n/g, "\n").split(/\n\s*\n/)) {
    const lines = chunk.split("\n").filter((l) => l.trim() !== "");
    let paragraph: string[] = [];
    let list: string[] = [];
    const flushParagraph = () => {
      if (paragraph.length) blocks.push({ type: "paragraph", content: parseInline(paragraph.join(" "), validIds) });
      paragraph = [];
    };
    const flushList = () => {
      if (list.length) blocks.push({ type: "list", items: list.map((l) => parseInline(l, validIds)) });
      list = [];
    };
    for (const line of lines) {
      if (BULLET_RE.test(line)) {
        flushParagraph();
        list.push(line.replace(BULLET_RE, "").trim());
      } else if (list.length && /^\s{2,}\S/.test(line)) {
        list[list.length - 1] += ` ${line.trim()}`; // continuation of a bullet
      } else {
        flushList();
        paragraph.push(line.trim());
      }
    }
    flushParagraph();
    flushList();
  }
  return blocks;
}

/** Only render links to GitHub; anything else is shown as plain text. */
export function isSafeSourceUrl(url: string): boolean {
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" && parsed.hostname === "github.com";
  } catch {
    return false;
  }
}
