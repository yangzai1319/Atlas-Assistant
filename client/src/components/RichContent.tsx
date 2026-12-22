import { useMemo } from "react";
import katex from "katex";
import { marked } from "marked";
import "katex/dist/katex.min.css";

interface RichContentProps {
  markdown: string;
  localOnly?: boolean;
}

function escapeHtml(raw: string): string {
  return raw
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function renderScientificMarkdown(source: string, localOnly: boolean): string {
  // Match code before math so shell variables and TeX examples remain literal.
  const mathTokens: string[] = [];
  let prefix = "ATLASMATHTOKEN";
  while (source.includes(prefix)) prefix += "X";
  const stash = (rendered: string): string => {
    const idx = mathTokens.push(rendered) - 1;
    return prefix + idx + "END";
  };

  const delimiters = /(`{3,}|~{3,})[\s\S]*?\1|(`+)[^\n]*?\2|\\\[([\s\S]+?)\\\]|\\\(([^\n]+?)\\\)|\$\$([\s\S]+?)\$\$|(?<![\\$])\$([^$\n]+?)\$(?!\$)/g;
  const prepared = source.replace(delimiters, (raw, fence, code, bracket, paren, block, inline) => {
    if (fence || code) return raw;
    const expr: string = bracket ?? paren ?? block ?? inline;
    try {
      return stash(katex.renderToString(expr.trim(), { displayMode: !!(bracket || block), throwOnError: false, maxSize: 30 }));
    } catch {
      return stash(`<code>${escapeHtml(expr)}</code>`);
    }
  });

  // 2. Render Markdown safely (escape raw HTML tags inside user text)
  const renderer = new marked.Renderer();
  renderer.html = ({ text }) => escapeHtml(text);
  if (localOnly) {
    renderer.link = ({ text }) => escapeHtml(text);
    renderer.image = ({ text }) => escapeHtml(text);
  }
  let html = marked.parse(prepared, { renderer, gfm: true, breaks: true }) as string;

  // 3. Restore rendered KaTeX fragments
  html = html.replace(new RegExp(prefix + "([0-9]+)END", "g"), (raw, idx) => mathTokens[Number(idx)] ?? raw);
  if (localOnly && !html.replace(/<[^>]+>/g, "").trim()) return "<pre>" + escapeHtml(source) + "</pre>";
  return html;
}

export function RichContent({ markdown, localOnly = false }: RichContentProps) {
  const html = useMemo(() => renderScientificMarkdown(markdown, localOnly), [markdown, localOnly]);
  return <div className="rich-md" dangerouslySetInnerHTML={{ __html: html }} />;
}
