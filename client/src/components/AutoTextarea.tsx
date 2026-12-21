import { useImperativeHandle, useLayoutEffect, useRef, type ComponentPropsWithRef } from "react";

function fit(field: HTMLTextAreaElement) {
  const scrollTop = field.scrollTop;
  const style = getComputedStyle(field);
  field.style.height = "auto";
  field.style.overflowY = "hidden";
  // scrollHeight includes padding, but excludes the border.
  const adjustment = style.boxSizing === "border-box"
    ? field.offsetHeight - field.clientHeight
    : -parseFloat(style.paddingTop) - parseFloat(style.paddingBottom);
  field.style.height = `${field.scrollHeight + adjustment}px`;
  field.style.overflowY = field.scrollHeight > field.clientHeight ? "auto" : "hidden";
  field.scrollTop = scrollTop;
}

export function AutoTextarea({ ref, rows = 1, ...props }: ComponentPropsWithRef<"textarea">) {
  const input = useRef<HTMLTextAreaElement>(null);
  useImperativeHandle(ref, () => input.current!, []);
  useLayoutEffect(() => {
    fit(input.current!);
  }, [props.value, props.placeholder, props.className, rows]);

  useLayoutEffect(() => {
    const field = input.current!;
    const resize = () => fit(field);
    let width = field.offsetWidth;
    const observer = new ResizeObserver(() => {
      if (width === field.offsetWidth) return;
      width = field.offsetWidth;
      resize();
    });
    observer.observe(field);
    window.addEventListener("resize", resize);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", resize);
    };
  }, []);
  return <textarea {...props} rows={rows} ref={input}/>;
}
