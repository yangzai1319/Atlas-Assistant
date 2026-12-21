"""PDF text and page images come from the same immutable file, never Markdown headings."""
from pathlib import Path
from threading import Lock
import unicodedata

import pymupdf

_pdf_lock = Lock()


def compact(text: str) -> str:
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def quote_in_page(page_text: str, quote: str) -> bool:
    needle = compact(quote)
    return len(needle) >= 3 and needle in compact(page_text)


def extract_pdf(path: Path, filename: str):
    with _pdf_lock, pymupdf.open(path) as doc:
        if not doc.is_pdf or doc.needs_pass:
            raise ValueError("无法读取 PDF，请检查文件或先解除密码保护。")
        parts = [f"# {filename}\n"]
        spans = []
        pos = len(parts[0])
        for number, page in enumerate(doc, 1):
            head = f"\n## 第 {number} 页\n\n"
            text = page.get_text("text", sort=True).strip()
            parts.extend([head, text, "\n"])
            pos += len(head)
            spans.append((pos, pos + len(text)))
            pos += len(text) + 1
        count = sum(a != b for a, b in spans)
        status = "可查看全文" if count == len(doc) else f"有 {len(doc) - count} 页未读到文字，请核对原件"
        return f"共 {len(doc)} 页，{status}。", "".join(parts), {
            "page_count": len(doc), "page_spans": spans, "parser": "pymupdf",
        }


def preview(path: Path, page: int, quote: str):
    with _pdf_lock, pymupdf.open(path) as doc:
        if not doc.is_pdf or doc.needs_pass or not 1 <= page <= len(doc):
            raise ValueError("找不到这一页")
        source = doc[page - 1]
        needle = compact(quote)
        if not needle:
            return source.get_pixmap().tobytes("png"), "none"
        chars, rects = [], []
        raw = source.get_text("rawdict", sort=True)
        for block in raw.get("blocks", []):
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    for char in span.get("chars", []):
                        normalized = compact(char.get("c", ""))
                        for value in normalized:
                            chars.append(value)
                            rects.append(pymupdf.Rect(char["bbox"]))
        haystack = "".join(chars)
        start = haystack.find(needle)
        selected = set(range(start, start + len(needle))) if start >= 0 else set()
        match = "full" if start >= 0 else "none"
        if start < 0 and len(needle) >= 12:
            width = min(28, max(12, len(needle) // 3))
            step = max(6, width // 2)
            for offset in range(0, max(1, len(needle) - width + 1), step):
                fragment = needle[offset:offset + width]
                if len(fragment) < 12:
                    continue
                found = haystack.find(fragment)
                if found >= 0:
                    selected.update(range(found, found + len(fragment)))
            if selected:
                match = "partial"
        rows = {}
        for index in selected:
            if index >= len(rects):
                continue
            rect = rects[index]
            key = round((rect.y0 + rect.y1) / 2)
            rows[key] = rect if key not in rows else rows[key] | rect
        for rect in list(rows.values())[:80]:
            source.draw_rect(rect, color=None, fill=(1, 0.81, 0.14), fill_opacity=0.32)
        zoom = min(2, 1800 / max(1, source.rect.width, source.rect.height))
        return source.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).tobytes("png"), match
