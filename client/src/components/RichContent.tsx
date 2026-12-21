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
  // 1. Replace block math $$...$$ and inline math $...$ before Markdown parsing
  const mathTokens: string[] = [];
  const stash = (rendered: string): string => {
    const idx = mathTokens.push(rendered) - 1;
    return `ATLASMATHTOKEN${idx}END`;
  };

  let prepared = source.replace(/\$\$([\s\S]+?)\$\$/g, (_m, expr: string) => {
    try {
      return stash(katex.renderToString(expr.trim(), { displayMode: true, throwOnError: false }));
    } catch {
      return stash(`<code>${escapeHtml(expr)}</code>`);
    }
  });

  prepared = prepared.replace(/(?<!\$)\$([^$\n]+?)\$(?!\$)/g, (_m, expr: string) => {
    try {
      return stash(katex.renderToString(expr.trim(), { displayMode: false, throwOnError: false }));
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
  mathTokens.forEach((frag, idx) => {
    html = html.replaceAll(`ATLASMATHTOKEN${idx}END`, frag);
  });
  return html;
}

export function RichContent({ markdown, localOnly = false }: RichContentProps) {
  const html = useMemo(() => renderScientificMarkdown(markdown, localOnly), [markdown, localOnly]);
  return <div className="rich-md" dangerouslySetInnerHTML={{ __html: html }} />;
}
