import { useEffect, useRef, type MouseEvent, type ReactNode } from "react";
import { X } from "lucide-react";

function onBackdrop(event: MouseEvent<HTMLDialogElement>) {
  if (event.target !== event.currentTarget) return false;
  const { left, right, top, bottom } = event.currentTarget.getBoundingClientRect();
  return event.clientX < left || event.clientX >= right || event.clientY < top || event.clientY >= bottom;
}

export function Dialog({ title, children, close, busy }: {
  title: string; children: ReactNode; close: () => void; busy?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const backdropPress = useRef(false);
  useEffect(() => {
    const el = ref.current!;
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    el.showModal();
    el.querySelector<HTMLElement>("input:not(:disabled), select:not(:disabled), textarea:not(:disabled)")?.focus();
    return () => { el.close(); previous?.focus(); };
  }, []);
  return <dialog className="project-editor" ref={ref} aria-label={title}
    onPointerDown={e => { backdropPress.current = !busy && e.button === 0 && onBackdrop(e); }}
    onPointerCancel={() => { backdropPress.current = false; }}
    onClick={e => {
      const dismiss = backdropPress.current && !busy && onBackdrop(e);
      backdropPress.current = false;
      if (dismiss) close();
    }}
    onCancel={e => { e.preventDefault(); if (!busy) close(); }}>
    <div className="pane-head"><h2>{title}</h2><button type="button" className="btn icon" aria-label="关闭" disabled={busy} onClick={close}><X size={18}/></button></div>
    {children}
  </dialog>;
}
