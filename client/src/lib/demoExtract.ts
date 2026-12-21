/// <reference types="vite/client" />
import type { PDFDocumentProxy } from "pdfjs-dist";
import type { TextContent } from "pdfjs-dist/types/src/display/api";

export const MAX_MIB = 10;
export const MAX_PAGES = 20;
const PREVIEW_LIMIT = 60_000;

export type Excerpt = { page?: number; text: string };
export type Preview = { excerpts: Excerpt[]; truncated: boolean; emptyPages: number[] };

function prefix(text: string, limit: number) {
  const part = text.slice(0, Math.max(0, limit));
  return part.replace(/[\uD800-\uDBFF]$/, "");
}

export function sourceLabel(name: string, page?: number) {
  const filename = name.replace(/[\r\n\t]/g, " ");
  return page ? `【${filename} · 第 ${page} 页】` : `【${filename}】`;
}

export function formatSelection(name: string, excerpts: Excerpt[], maxChars: number) {
  let text = "";
  for (const excerpt of excerpts) {
    const body = excerpt.text.trim();
    if (!body) continue;
    const label = (text ? "\n\n" : "") + sourceLabel(name, excerpt.page) + "\n";
    const available = maxChars - text.length - label.length;
    const selected = prefix(body, available);
    if (selected) text += label + selected;
    if (selected.length < body.length) return { text, truncated: true };
  }
  return { text, truncated: false };
}

export async function openLocalFile(file: File, signal: AbortSignal): Promise<PDFDocumentProxy | Preview> {
  if (!/\.(pdf|txt|md|csv)$/i.test(file.name)) throw new Error("请选择 PDF、TXT、MD 或 CSV 文件。");
  if (!file.size) throw new Error("文件为空，请重新选择。");
  if (file.size > MAX_MIB * 1024 * 1024) throw new Error(`文件过大，请选择不超过 ${MAX_MIB} MiB 的文件。`);
  const bytes = new Uint8Array(await file.arrayBuffer());
  signal.throwIfAborted();
  if (!/\.pdf$/i.test(file.name)) {
    let text: string;
    try {
      text = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
    } catch {
      throw new Error("文件编码有误，请另存为 UTF-8 后重试。");
    }
    if (text.includes("\0") || text.startsWith("%PDF-")) throw new Error("请选择 UTF-8 纯文本文件，或使用 PDF 原文件。");
    text = text.replace(/\r\n?/g, "\n").trim();
    if (!text) throw new Error("文件中没有可提取的文字。");
    return { excerpts: [{ text: prefix(text, PREVIEW_LIMIT) }], truncated: text.length > PREVIEW_LIMIT, emptyPages: [] };
  }

  const [pdfjs, worker] = await Promise.all([
    import("pdfjs-dist"),
    import("pdfjs-dist/build/pdf.worker.min.mjs?url"),
  ]);
  signal.throwIfAborted();
  pdfjs.GlobalWorkerOptions.workerSrc = worker.default;
  const task = pdfjs.getDocument({
    data: bytes,
    useWorkerFetch: false,
    useWasm: false,
    useSystemFonts: false,
    enableXfa: false,
    disableFontFace: true,
    stopAtErrors: true,
  });
  const dispose = () => { void task.destroy().catch(() => {}); };
  signal.addEventListener("abort", dispose, { once: true });
  try {
    return await task.promise;
  } catch (error) {
    signal.removeEventListener("abort", dispose);
    dispose();
    if (error instanceof pdfjs.PasswordException) throw new Error("PDF 已加密，请选择可直接打开的未加密副本。");
    if (error instanceof pdfjs.InvalidPDFException) throw new Error("PDF 格式无效或文件已损坏，请重新导出后再试。");
    throw new Error("无法打开 PDF，请检查文件是否完整，并确认本地 PDF 组件可用。");
  }
}

export function rangeError(first: number, last: number, total: number) {
  if (!Number.isInteger(first) || !Number.isInteger(last) || first < 1 || last > total || last < first)
    return `请输入 1 到 ${total} 之间的整数页码，结束页应大于或等于起始页。`;
  return last - first + 1 > MAX_PAGES ? `每次最多提取 ${MAX_PAGES} 页，请缩小范围。` : "";
}

export async function extractPages(pdf: PDFDocumentProxy, first: number, last: number, signal: AbortSignal) {
  const invalid = rangeError(first, last, pdf.numPages);
  if (invalid) throw new Error(invalid);
  const preview: Preview = { excerpts: [], emptyPages: [], truncated: false };
  let remaining = PREVIEW_LIMIT;
  for (let number = first; number <= last; number++) {
    signal.throwIfAborted();
    if (!remaining) {
      preview.truncated = true;
      break;
    }
    const page = await pdf.getPage(number);
    const stream: ReadableStream<TextContent> = page.streamTextContent();
    const reader = stream.getReader();
    let text = "";
    try {
      while (!preview.truncated) {
        const { done, value } = await reader.read();
        if (done) break;
        for (const item of value.items) {
          if (!("str" in item)) continue;
          const part = item.str + (item.hasEOL ? "\n" : "");
          if (part.length > remaining) {
            text += prefix(part, remaining);
            preview.truncated = true;
            break;
          }
          text += part;
          remaining -= part.length;
        }
      }
    } finally {
      if (preview.truncated) await reader.cancel();
      reader.releaseLock();
      page.cleanup();
    }
    if (text.trim()) preview.excerpts.push({ page: number, text: text.trim() });
    else preview.emptyPages.push(number);
    if (preview.truncated) break;
  }
  if (!preview.excerpts.length) throw new Error("所选页没有可提取的文字。扫描件请先进行文字识别（OCR），或改选其他页。");
  return preview;
}
