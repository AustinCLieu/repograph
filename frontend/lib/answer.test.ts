import { describe, expect, it } from "vitest";
import { isSafeSourceUrl, parseAnswer, parseInline } from "./answer";

describe("parseInline", () => {
  it("splits text, code spans, and citation markers", () => {
    expect(parseInline("Use `Signer.sign` to sign [S1] and verify [S2, S3].")).toEqual([
      { type: "text", text: "Use " },
      { type: "code", text: "Signer.sign" },
      { type: "text", text: " to sign " },
      { type: "cite", ids: ["S1"] },
      { type: "text", text: " and verify " },
      { type: "cite", ids: ["S2", "S3"] },
      { type: "text", text: "." },
    ]);
  });

  it("drops citations to unknown sources", () => {
    expect(parseInline("A [S1, S9] B [S9].", new Set(["S1"]))).toEqual([
      { type: "text", text: "A " },
      { type: "cite", ids: ["S1"] },
      { type: "text", text: " B ." },
    ]);
  });

  it("leaves HTML-looking text as plain text", () => {
    expect(parseInline('<img src=x onerror="alert(1)">')).toEqual([
      { type: "text", text: '<img src=x onerror="alert(1)">' },
    ]);
  });
});

describe("parseAnswer", () => {
  it("builds paragraphs and bullet lists", () => {
    const blocks = parseAnswer("First line\ncontinues.\n\n- one [S1]\n- two\n  wrapped\nAfter list.");
    expect(blocks).toEqual([
      { type: "paragraph", content: [{ type: "text", text: "First line continues." }] },
      {
        type: "list",
        items: [
          [{ type: "text", text: "one " }, { type: "cite", ids: ["S1"] }],
          [{ type: "text", text: "two wrapped" }],
        ],
      },
      { type: "paragraph", content: [{ type: "text", text: "After list." }] },
    ]);
  });
});

describe("isSafeSourceUrl", () => {
  it("only allows https GitHub links", () => {
    expect(isSafeSourceUrl("https://github.com/a/b/blob/abc/x.py#L1-L2")).toBe(true);
    expect(isSafeSourceUrl("javascript:alert(1)")).toBe(false);
    expect(isSafeSourceUrl("http://github.com/a/b")).toBe(false);
    expect(isSafeSourceUrl("https://github.com.evil.example/a")).toBe(false);
    expect(isSafeSourceUrl("not a url")).toBe(false);
  });
});
