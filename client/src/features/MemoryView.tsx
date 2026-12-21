import { useEffect, useState } from "react";
import { Plus, Save, Search, Trash2 } from "lucide-react";
import type { AtlasApi } from "../lib/api";
import type { ContactProfile, MemoryFact } from "../lib/types";

interface MemoryViewProps {
  api: AtlasApi;
  coreDocs: Record<string, string>;
  facts: MemoryFact[];
  contacts: ContactProfile[];
  onRefreshAll: () => Promise<void>;
}

export function MemoryView({ api, coreDocs, facts, contacts, onRefreshAll }: MemoryViewProps) {
  const [activeDoc, setActiveDoc] = useState("PROFILE");
  const [docBody, setDocBody] = useState("");
  const [query, setQuery] = useState("");
  const [searchResults, setSearchResults] = useState<MemoryFact[] | null>(null);
  const [searchBudgetInfo, setSearchBudgetInfo] = useState("");
  const [newTitle, setNewTitle] = useState("");
  const [newContent, setNewContent] = useState("");
  const [newScope, setNewScope] = useState("research");
  const [contactName, setContactName] = useState("");
  const [contactAddr, setContactAddr] = useState("");
  const [contactStyle, setContactStyle] = useState("");
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  useEffect(() => {
    setDocBody(coreDocs[activeDoc] ?? "");
  }, [activeDoc, coreDocs]);

  async function handleSaveCore() {
    setStatusMsg(null);
    await api.updateCoreMemory(activeDoc, docBody);
    await onRefreshAll();
    setStatusMsg(`已保存 L0 核心文档 ${activeDoc}.md`);
  }

  async function handleSearch() {
    if (!query.trim()) {
      setSearchResults(null);
      setSearchBudgetInfo("");
      return;
    }
    const res = await api.searchMemory(query.trim());
    setSearchResults(res.items);
    setSearchBudgetInfo(`召回 ${res.items.length} 条 · 预算占用 ${res.used_tokens} / ${res.budget_tokens} tok`);
  }

  async function handleAddFact() {
    if (!newTitle.trim() || !newContent.trim()) return;
    await api.createFact({
      title: newTitle.trim(),
      content: newContent.trim(),
      scope: newScope,
      tags: [newScope],
    });
    setNewTitle("");
    setNewContent("");
    await onRefreshAll();
  }

  async function handleAddContact() {
    if (!contactName.trim() || !contactAddr.trim()) return;
    await api.upsertContact({
      display_name: contactName.trim(),
      relationship: "collaborator",
      addresses: [contactAddr.trim()],
      style_rules_md: contactStyle.trim(),
    });
    setContactName("");
    setContactAddr("");
    setContactStyle("");
    await onRefreshAll();
  }

  const displayedFacts = searchResults ?? facts;

  return (
    <div className="seam-grid seam-grid--wide">
      <section className="pane">
        <div className="pane-head">
          <h2>L0 常驻画像与偏好</h2>
          <button type="button" className="btn btn--primary" onClick={() => void handleSaveCore()}>
            <Save size={15} />
            保存
          </button>
        </div>
        <div className="pane-body">
          <div className="action-row">
            {["PROFILE", "PREFERENCES", "ACTIVE_STATE"].map((name) => (
              <button
                key={name}
                type="button"
                className={activeDoc === name ? "chip chip--human" : "chip"}
                onClick={() => setActiveDoc(name)}
              >
                {name}.md
              </button>
            ))}
          </div>
          <textarea
            className="textarea"
            style={{ minHeight: "220px", fontFamily: "var(--font-outlier)", fontSize: "var(--text-xs)" }}
            value={docBody}
            onChange={(e) => setDocBody(e.target.value)}
          />
          {statusMsg && <span className="chip chip--ok">{statusMsg}</span>}

          <div className="field-group" style={{ paddingTop: "var(--space-sm)", borderTop: "1px solid var(--color-rule)" }}>
            <span className="field-label">联系人风格档案（共 {contacts.length} 人）</span>
            <input
              className="input"
              value={contactName}
              onChange={(e) => setContactName(e.target.value)}
              placeholder="姓名（如 张教授）"
            />
            <input
              className="input"
              value={contactAddr}
              onChange={(e) => setContactAddr(e.target.value)}
              placeholder="地址标识（邮箱/账号）"
            />
            <input
              className="input"
              value={contactStyle}
              onChange={(e) => setContactStyle(e.target.value)}
              placeholder="语气规则（如 直接给数据结论，落款用全名）"
            />
            <button type="button" className="btn" onClick={() => void handleAddContact()}>
              <Plus size={15} />
              保存联系人偏好
            </button>
            {contacts.map((c) => (
              <div key={c.contact_id} className="list-row-sub">
                <strong>{c.display_name}</strong> ({c.addresses.join(", ")})：{c.style_rules_md || "默认风格"}
              </div>
            ))}
          </div>
        </div>
      </section>

      <section className="pane">
        <div className="pane-head">
          <h2>L1 时序事实与混合检索索引</h2>
          <span className="measured">{searchBudgetInfo || `${facts.length} active facts`}</span>
        </div>
        <div className="pane-body">
          <div className="action-row">
            <input
              className="input"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="混合检索（FTS5 关键词 + 向量语义 + 时序权重）..."
              onKeyDown={(e) => {
                if (e.key === "Enter") void handleSearch();
              }}
            />
            <button type="button" className="btn" onClick={() => void handleSearch()}>
              <Search size={15} />
              检索
            </button>
          </div>

          <div className="action-row">
            <input
              className="input"
              style={{ flex: "1 1 180px" }}
              value={newTitle}
              onChange={(e) => setNewTitle(e.target.value)}
              placeholder="新记忆标题"
            />
            <select
              className="select"
              style={{ width: "130px" }}
              value={newScope}
              onChange={(e) => setNewScope(e.target.value)}
            >
              <option value="research">research</option>
              <option value="global">global</option>
            </select>
            <input
              className="input"
              style={{ flex: "2 1 260px" }}
              value={newContent}
              onChange={(e) => setNewContent(e.target.value)}
              placeholder="持久事实或偏好内容..."
            />
            <button type="button" className="btn btn--primary" onClick={() => void handleAddFact()}>
              <Plus size={15} />
              写入记忆
            </button>
          </div>

          {displayedFacts.length === 0 ? (
            <div className="state-panel">暂无匹配的 L1 长期记忆。</div>
          ) : (
            <table className="data-table">
              <thead>
                <tr>
                  <th>标识 / 域</th>
                  <th>标题与内容</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {displayedFacts.map((f) => (
                  <tr key={f.fact_id}>
                    <td>
                      <div className="measured">{f.fact_id}</div>
                      <span className="chip chip--instrument">{f.scope}</span>
                    </td>
                    <td>
                      <div className="list-row-title">{f.title}</div>
                      <div className="list-row-sub">{f.content}</div>
                    </td>
                    <td>
                      <button
                        type="button"
                        className="btn btn--danger"
                        aria-label={`删除记忆 ${f.title}`}
                        onClick={async () => {
                          await api.deleteFact(f.fact_id);
                          await onRefreshAll();
                        }}
                      >
                        <Trash2 size={14} />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </section>
    </div>
  );
}
