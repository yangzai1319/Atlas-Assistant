import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { PDFDocumentProxy } from "pdfjs-dist";
import { Dialog } from "../components/Dialog";
import {
  extractPages, formatSelection, MAX_MIB, MAX_PAGES, openLocalFile, rangeError, sourceLabel, type Preview,
} from "../lib/demoExtract";

type Props = { onInsert: (text: string) => void; maxChars: number; disabled?: boolean };

function ImportDialog({ onInsert, maxChars, disabled, close }: Props & { close: () => void }) {
  const current = useRef<AbortController | null>(null);
  const [name, setName] = useState("");
  const [pdf, setPdf] = useState<PDFDocumentProxy>();
  const [first, setFirst] = useState("1");
  const [last, setLast] = useState("1");
  const [preview, setPreview] = useState<Preview>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => () => current.current?.abort(), []);

  async function choose(file: File) {
    current.current?.abort();
    const controller = new AbortController();
    current.current = controller;
    const { signal } = controller;
    setName(file.name);
    setPreview(undefined);
    setPdf(undefined);
    setError("");
    setBusy(true);
    try {
      const source = await openLocalFile(file, signal);
      if (signal.aborted) return;
      if ("numPages" in source) {
        setPdf(source);
        setFirst("1");
        setLast(String(Math.min(source.numPages, MAX_PAGES)));
      } else {
        setPreview(source);
      }
    } catch (e) {
      if (!signal.aborted) setError(e instanceof Error ? e.message : "无法读取文件，请重新选择。");
    } finally {
      if (!signal.aborted) setBusy(false);
    }
  }

  const invalid = pdf ? rangeError(Number(first), Number(last), pdf.numPages) : "";
  async function readPages() {
    const signal = current.current?.signal;
    if (!signal || !pdf || invalid || busy) return;
    setBusy(true);
    setError("");
    try {
      const result = await extractPages(pdf, Number(first), Number(last), signal);
      if (!signal.aborted) setPreview(result);
    } catch (e) {
      if (!signal.aborted) setError(e instanceof Error ? e.message : "提取出错，请更换页码或重新导出 PDF。");
    } finally {
      if (!signal.aborted) setBusy(false);
    }
  }

  const selection = formatSelection(name, preview?.excerpts ?? [], maxChars);
  const canInsert = !!selection.text && !busy && !disabled && !invalid;
  function insert() {
    if (!canInsert) return;
    onInsert(selection.text);
    close();
  }

  return (
    <Dialog title="导入资料" close={close}>
      <div className="project-fields demo-import">
        <label className="field-group">选择本地文件
          <input className="input" type="file" accept=".pdf,.txt,.md,.csv" disabled={disabled}
            onChange={(event) => {
              const file = event.target.files?.[0];
              if (file) void choose(file);
            }} />
        </label>
        <p className="quiet">支持 PDF 和 UTF-8 编码的 TXT、MD、CSV，限 {MAX_MIB} MiB。文件仅在本机读取，确认后将选段插入输入框。</p>
        {pdf && (
          <>
            <p>共 {pdf.numPages} 页，每次最多提取 {MAX_PAGES} 页。{preview && "更改页码会清空当前预览。"}</p>
            <div className="action-row import-range">
              <label className="field-group">起始页
                <input className="input" type="number" min={1} max={pdf.numPages} value={first} disabled={busy || disabled}
                  onChange={(e) => { setFirst(e.target.value); setPreview(undefined); setError(""); }} />
              </label>
              <label className="field-group">结束页
                <input className="input" type="number" min={1} max={pdf.numPages} value={last} disabled={busy || disabled}
                  onChange={(e) => { setLast(e.target.value); setPreview(undefined); setError(""); }} />
              </label>
              {!preview && <button type="button" className="btn" disabled={busy || !!invalid || disabled} onClick={readPages}>提取选页</button>}
            </div>
          </>
        )}
        {busy && <p role="status">{pdf ? "正在提取选页…" : "正在读取文件…"}</p>}
        {(invalid || error) && <p role="alert">{invalid || error}</p>}
        {preview && (
          <>
            <p className="field-label">选段预览 · 可直接编辑，清空正文可跳过该页</p>
            {preview.emptyPages.length > 0 && <p className="quiet">第 {preview.emptyPages.join("、")} 页没有提取到文字，已跳过。</p>}
            {preview.truncated && <p role="alert">资料较长，预览已截断。请缩小页码范围或拆分文件以查看后续文字。</p>}
            {preview.excerpts.map((entry, index) => (
              <label key={entry.page ?? 0} className="field-group">{sourceLabel(name, entry.page)}
                <textarea className="textarea" rows={preview.excerpts.length === 1 ? 8 : 4} value={entry.text}
                  spellCheck={false} disabled={disabled} onChange={(e) => {
                    const excerpts = preview.excerpts.slice();
                    excerpts[index] = { ...entry, text: e.target.value };
                    setPreview({ ...preview, excerpts });
                  }} />
              </label>
            ))}
            <p className="quiet" role="status">含来源共 {selection.text.length} / {Math.max(0, maxChars)} 字符</p>
            {selection.truncated && (selection.text ? (
              <details className="import-cut" open>
                <summary>超出输入框剩余容量，选段将截断。查看实际插入内容</summary>
                <textarea className="textarea" readOnly rows={4} value={selection.text} aria-label="实际插入内容" />
              </details>
            ) : <p role="alert">剩余空间不足以容纳来源和正文，请先缩短输入框中的内容。</p>)}
          </>
        )}
        <div className="action-row">
          <button type="button" className="btn" onClick={close}>取消</button>
          <button type="button" className="btn btn--primary" disabled={!canInsert} onClick={insert}>插入选段</button>
        </div>
      </div>
    </Dialog>
  );
}

export default function DemoImport({ onInsert, maxChars, disabled }: Props) {
  const [host, setHost] = useState<Element | null>(null);
  return (
    <>
      <button type="button" className="btn" disabled={disabled}
        onClick={(e) => setHost(e.currentTarget.closest(".demo-app") ?? document.body)}>导入资料</button>
      {host && createPortal(
        <ImportDialog onInsert={onInsert} maxChars={maxChars} disabled={disabled} close={() => setHost(null)} />,
        host,
      )}
    </>
  );
}
