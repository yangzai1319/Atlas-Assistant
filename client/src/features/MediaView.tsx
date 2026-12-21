import { useRef, useState } from "react";
import { Download, Eye, Upload } from "lucide-react";
import type { AtlasApi } from "../lib/api";
import { isTauriRuntime } from "../lib/api";
import type { MediaAsset } from "../lib/types";
import { RichContent } from "../components/RichContent";

interface MediaViewProps {
  api: AtlasApi;
  assets: MediaAsset[];
  onRefreshAll: () => Promise<void>;
  onOpenLightbox: (asset: MediaAsset) => void;
}

export function MediaView({ api, assets, onRefreshAll, onOpenLightbox }: MediaViewProps) {
  const [filter, setFilter] = useState<string>("all");
  const [selectedParsed, setSelectedParsed] = useState<{ title: string; markdown: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement | null>(null);

  const visible = filter === "all" ? assets : assets.filter((a) => a.media_kind === filter);

  async function handleUpload() {
    if (isTauriRuntime()) {
      setBusy(true);
      try {
        await api.pickAndUploadNativeFile();
        await onRefreshAll();
      } finally {
        setBusy(false);
      }
      return;
    }
    fileRef.current?.click();
  }

  async function handleBrowserUpload(files: FileList | null) {
    if (!files || files.length === 0) return;
    setBusy(true);
    try {
      for (const file of Array.from(files)) {
        await api.uploadBrowserFile(file);
      }
      await onRefreshAll();
    } finally {
      setBusy(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  }

  async function inspectParsed(asset: MediaAsset) {
    const res = await api.getMediaParsed(asset.asset_id);
    setSelectedParsed({ title: asset.filename, markdown: res.markdown || res.l1_summary });
  }

  return (
    <div className="seam-grid">
      <section className="pane">
        <div className="pane-head media-head">
          <div className="action-row">
            <h2>双向媒体与解析库</h2>
            {["all", "image", "video", "document", "data"].map((kind) => (
              <button
                key={kind}
                type="button"
                className={filter === kind ? "chip chip--human" : "chip"}
                onClick={() => setFilter(kind)}
              >
                {kind}
              </button>
            ))}
          </div>
          <div className="action-row">
            <input
              ref={fileRef}
              type="file"
              multiple
              hidden
              onChange={(e) => void handleBrowserUpload(e.target.files)}
            />
            <button type="button" className="btn btn--primary" disabled={busy} onClick={() => void handleUpload()}>
              <Upload size={15} />
              {busy ? "上传解析中..." : "上传媒体/文件"}
            </button>
          </div>
        </div>

        <div className="pane-body">
          {selectedParsed && (
            <div className="pane pane--deep" style={{ padding: "var(--space-md)", borderRadius: "var(--radius-pill)", border: "1px solid var(--color-rule)" }}>
              <div className="action-row" style={{ justifyContent: "space-between", marginBottom: "var(--space-sm)" }}>
                <strong>解析结果：{selectedParsed.title}</strong>
                <button type="button" className="btn" onClick={() => setSelectedParsed(null)}>
                  收起
                </button>
              </div>
              <RichContent markdown={selectedParsed.markdown} />
            </div>
          )}

          {visible.length === 0 ? (
            <div className="state-panel">
              媒体库为空。支持上传图片、视频（HTTP 206 流式播放 + 关键帧/字幕解析）、PDF 论文与 CSV/JSON 科研数据。
            </div>
          ) : (
            <div className="seam-grid seam-grid--media">
              {visible.map((asset, idx) => (
                <article key={asset.asset_id} className="media-item">
                  {asset.media_kind === "image" && (
                    <img
                      className="media-thumb"
                      src={api.mediaStreamUrl(asset.asset_id, false)}
                      alt={asset.filename}
                      fetchPriority={idx === 0 ? "high" : undefined}
                      loading={idx === 0 ? undefined : "lazy"}
                    />
                  )}
                  {asset.media_kind === "video" && (
                    <video
                      className="media-video"
                      controls
                      playsInline
                      poster={api.mediaPosterUrl(asset.asset_id)}
                      src={api.mediaStreamUrl(asset.asset_id, true)}
                    />
                  )}
                  <div className="list-row-title">{asset.filename}</div>
                  <div className="action-row">
                    <span className="chip chip--instrument">{asset.media_kind}</span>
                    <span className={asset.parse_status === "ready" ? "chip chip--ok" : "chip"}>
                      {asset.parse_status}
                    </span>
                    <span className="measured">{Math.max(1, Math.round(asset.size_bytes / 1024))} KB</span>
                  </div>
                  <div className="list-row-sub">{asset.l1_summary || "等待解析"}</div>
                  <div className="action-row">
                    {asset.media_kind === "image" && (
                      <button type="button" className="btn" onClick={() => onOpenLightbox(asset)}>
                        <Eye size={14} />
                        灯箱
                      </button>
                    )}
                    <button type="button" className="btn" onClick={() => void inspectParsed(asset)}>
                      查看解析
                    </button>
                    <button type="button" className="btn" onClick={() => void api.downloadAssetToDisk(asset)}>
                      <Download size={14} />
                      下载
                    </button>
                  </div>
                </article>
              ))}
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
