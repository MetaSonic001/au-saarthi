/** XSS-safe inline markdown renderer and plain-text markdown stripper (zero dependencies, Preact VNodes only). */
import type { ComponentChildren } from "preact";
import { stripSourceIds } from "./logic";

function cleanPlainRun(s: string): string {
  return s
    .replace(/`+/g, "")
    .replace(/\*\*/g, "")
    .replace(/~~/g, "")
    .replace(/(?<!\w)__|__(?!\w)/g, "")
    .replace(/(?:^|\s)#{1,6}\s+/g, (m) => (m.startsWith(" ") ? " " : ""));
}

/**
 * Strip markdown syntax for plain-text surfaces (Copy, TTS, ARIA announcements, button labels, chips).
 * Preserves legitimate footnote markers ("7.00%*", "* ₹100 Cr...") and snake_case identifiers.
 */
export function stripMarkdown(input: unknown): string {
  let s = stripSourceIds(input);
  if (!s) return "";
  // Drop fenced code delimiters, keep code body.
  s = s.replace(/```[^\n]*\n?/g, "");
  // Drop line-leading headings, blockquotes, and horizontal rules.
  s = s
    .split("\n")
    .map((line) => {
      const t = line.trim();
      if (/^(?:---+|\*\*\*+|___+)$/.test(t)) return "";
      return line.replace(/^\s*#{1,6}\s+/, "").replace(/^\s*>\s?/, "");
    })
    .join("\n");
  // Unwrap markdown links [label](url) -> label.
  s = s.replace(/\[([^\]]+)\]\((?:https?:\/\/|javascript:|data:|mailto:|\/)[^\s)]*\)/gi, "$1");
  // Unwrap bold+italic, bold, strike, inline code, and italic while keeping footnote stars & snake_case intact.
  s = s
    .replace(/`([^`\n]+)`/g, "$1")
    .replace(/\*\*\*([^\n*]+?)\*\*\*/g, "$1")
    .replace(/\*\*([^\n]+?)\*\*/g, "$1")
    .replace(/(?<!\w)__([^_\n]+?)__(?!\w)/g, "$1")
    .replace(/~~([^~\n]+?)~~/g, "$1")
    .replace(/(?<!\*)\*(?!\s)([^*\n]+?)(?<!\s)\*(?!\*)/g, "$1")
    .replace(/(?<!\w)_(?!\s)([^_\n]+?)(?<!\s)_(?!\w)/g, "$1");
  // Strip any leftover orphaned tokens.
  s = cleanPlainRun(s);
  return s.replace(/[ \t]{2,}/g, " ").replace(/\n{3,}/g, "\n\n").trim();
}

const INLINE_TOKEN_RE =
  /`([^`\n]+)`|\[([^\]]+)\]\(([^)\s]+)\)|\*\*\*([^*\n]+?)\*\*\*|\*\*([^\n]+?)\*\*|(?<!\w)__([^_\n]+?)__(?!\w)|~~([^~\n]+?)~~|(?<!\*)\*(?!\s)([^*\n]+?)(?<!\s)\*(?!\*)|(?<!\w)_(?!\s)([^_\n]+?)(?<!\s)_(?!\w)/g;

/**
 * Single-pass inline markdown renderer returning Preact VNodes (never HTML strings).
 * Only http(s) markdown links are clickable; unsafe schemes render as plain text label.
 */
export function renderInline(input: string, keyPrefix = "md"): ComponentChildren {
  const s = String(input ?? "");
  if (!s) return "";
  const out: ComponentChildren[] = [];
  let last = 0;
  let k = 0;
  const re = new RegExp(INLINE_TOKEN_RE.source, "g");
  let m: RegExpExecArray | null;
  while ((m = re.exec(s)) !== null) {
    if (m.index > last) {
      const plain = cleanPlainRun(s.slice(last, m.index));
      if (plain) out.push(plain);
    }
    const key = `${keyPrefix}-${k++}`;
    if (m[1] !== undefined) {
      out.push(
        <code key={key} class="md-code">
          {m[1]}
        </code>,
      );
    } else if (m[2] !== undefined && m[3] !== undefined) {
      const label = m[2];
      const url = m[3];
      if (/^https?:\/\//i.test(url)) {
        out.push(
          <a key={key} class="md-link" href={url} target="_blank" rel="noopener noreferrer">
            {renderInline(label, `${key}a`)}
          </a>,
        );
      } else {
        out.push(renderInline(label, `${key}t`));
      }
    } else if (m[4] !== undefined) {
      out.push(
        <b key={key}>
          <em>{renderInline(m[4], `${key}bi`)}</em>
        </b>,
      );
    } else if (m[5] !== undefined) {
      out.push(<b key={key}>{renderInline(m[5], `${key}b`)}</b>);
    } else if (m[6] !== undefined) {
      out.push(<b key={key}>{renderInline(m[6], `${key}bb`)}</b>);
    } else if (m[7] !== undefined) {
      out.push(<s key={key}>{renderInline(m[7], `${key}s`)}</s>);
    } else if (m[8] !== undefined) {
      out.push(<em key={key}>{renderInline(m[8], `${key}i`)}</em>);
    } else if (m[9] !== undefined) {
      out.push(<em key={key}>{renderInline(m[9], `${key}ii`)}</em>);
    }
    last = m.index + m[0].length;
  }
  if (last < s.length) {
    const plain = cleanPlainRun(s.slice(last));
    if (plain) out.push(plain);
  }
  if (out.length === 0) return "";
  if (out.length === 1) return out[0];
  return out;
}
