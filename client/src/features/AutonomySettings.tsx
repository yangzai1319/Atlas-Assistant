import type { Dashboard, Policy, Run } from "../lib/autonomy";

export function ProjectSelect({ data, projectId, onChange }: {
  data: Dashboard; projectId?: string; onChange?: (id: string) => void;
}) {
  return <label className="field-group">
    <span className="field-label">关联项目</span>
    <select className="select" name="project_id" required value={projectId} onChange={e => onChange?.(e.target.value)}>
      {data.projects.map(p => <option key={p.project_id} value={p.project_id}>
        {p.name}{p.status === "active" ? "" : p.status === "paused" ? "（已暂停）" : "（已完成）"}
      </option>)}
    </select>
  </label>;
}

function Check({ name, label, checked }: { name: string; label: string; checked: boolean }) {
  return <label className="auto-check">
    <input type="checkbox" name={name} defaultChecked={checked} />{label}
  </label>;
}

export function AutonomySettings({ data, projectId, run }: { data: Dashboard; projectId?: string; run: Run }) {
  const s = data.schedule;
  const selected = data.projects.find(p => p.project_id === projectId) ?? data.projects[0];
  const pid = selected?.project_id;
  const policy = selected?.policy;
  const tasks = data.actions.filter(a => a.project_id === pid);
  const aliases = Object.entries(data.sources);

  return <>
    <form className="project-row" onSubmit={e => {
      e.preventDefault();
      const f = new FormData(e.currentTarget);
      void run({ path: "schedule", body: {
        morning: String(f.get("morning")), quiet_start: String(f.get("quiet_start")), quiet_end: String(f.get("quiet_end")),
        minutes: Number(f.get("minutes")), offset: Number(f.get("offset")), compute_available: f.has("compute"),
      } }, "已更新日程并重排计划");
    }}>
      <h2>日程与资源</h2>
      <div className="auto-fields">
        {([["morning", "晨报时间"], ["quiet_start", "免打扰开始"], ["quiet_end", "免打扰结束"]] as const)
          .map(([key, label]) => <label key={key} className="field-group">
            <span className="field-label">{label}</span>
            <input className="input" required name={key} type="time" defaultValue={s[key]} />
          </label>)}
      </div>
      <p className="project-note">每周一同时生成周报。免打扰起止相同即关闭，期间新提醒会延后送达。</p>
      <div className="auto-fields">
        <label className="field-group">
          <span className="field-label">UTC 偏移（分钟）</span>
          <input className="input" name="offset" required type="number" min={-720} max={840} defaultValue={s.offset} />
        </label>
        <label className="field-group">
          <span className="field-label">每日可用分钟</span>
          <input className="input" name="minutes" required type="number" min={0} max={1440} defaultValue={s.minutes} />
        </label>
        <Check name="compute" label="算力可用" checked={s.compute_available} />
      </div>
      <div><button className="btn btn--primary">保存日程</button></div>
    </form>
    {!selected ? <div className="state-panel">先<a href="#projects">创建项目</a>，再选择观察来源。</div> :
      <form key={pid} className="project-row" onSubmit={e => {
        e.preventDefault();
        const f = new FormData(e.currentTarget);
        const estimates: Policy["estimates"] = {};
        tasks.forEach(t => {
          estimates[t.id] = { minutes: Number(f.get(t.id)), compute: f.has("compute:" + t.id) };
        });
        const keywords = String(f.get("keywords")).split(/[,，、]/).map(v => v.trim()).filter(Boolean);
        void run({ path: `projects/${pid}`, body: { priority: Number(f.get("priority")), keywords,
          estimates, sources: aliases.map(([key]) => key).filter(key => f.has("watch:" + key)) } }, "已更新项目观察和行动估时");
      }}>
        <h2>项目观察与估时</h2>
        <div className="auto-fields">
          <ProjectSelect data={data} projectId={pid} onChange={id => { window.location.hash = "autonomy/settings/" + id; }} />
          <label className="field-group">
            <span className="field-label">项目优先级</span>
            <select name="priority" className="select" defaultValue={policy.priority}>
              <option value="3">高</option><option value="2">中</option><option value="1">低</option>
            </select>
          </label>
        </div>
        <label className="field-group">
          <span className="field-label">发现关键词，用逗号分隔，最多 20 个</span>
          <input className="input" name="keywords" defaultValue={policy.keywords.join("，")} placeholder="留空时从项目名和目标中提取" />
        </label>
        <h3>只读来源</h3>
        {aliases.length ? aliases.map(([key, type]) => {
          const status = data.last?.sources[key];
          return <div className="action-row" key={key}>
            <Check name={"watch:" + key} label={key + (type === "log" ? " · 仿真日志" : type === "feed" ? " · 订阅" : " · 配置异常")}
              checked={policy.sources.includes(key)} />
            <span className="project-note">{typeof status === "number" ?
              (type === "log" ? status + " 类异常" : status + " 条来源记录") : status}</span>
          </div>;
        }) : <p className="project-note">请在网关和 Worker 设置 ATLAS_AUTONOMY_SOURCES，重启后即可选择日志与订阅。</p>}
        {tasks.length > 0 && <h3>待办估时</h3>}
        {tasks.map(t => <div key={t.id} className="auto-estimate">
          <label className="field-group">
            <span className="field-label">{t.title}（分钟）</span>
            <input className="input" name={t.id} required type="number" min={1} max={1440}
              defaultValue={policy.estimates[t.id]?.minutes ?? 30} />
          </label>
          <Check name={"compute:" + t.id} label="需要算力" checked={policy.estimates[t.id]?.compute ?? false} />
        </div>)}
        <div><button className="btn btn--primary">保存项目设置</button></div>
      </form>}
  </>;
}
