import { useState } from "react";
import { commonOffsets, offsetClock, utcLabel, type Dashboard, type Policy, type Run } from "../lib/autonomy";
import { projectStates } from "../lib/projects";

export function ProjectSelect({ data, projectId, onChange }: {
  data: Dashboard; projectId?: string; onChange?: (id: string) => void;
}) {
  return <label className="field-group">
    <span className="field-label">关联课题</span>
    <select className="select" name="project_id" required value={projectId} onChange={e => onChange?.(e.target.value)}>
      {data.projects.map(p => <option key={p.project_id} value={p.project_id}>
        {p.name}{p.status !== "active" && "（" + projectStates[p.status] + "）"}
      </option>)}
    </select>
  </label>;
}

function TimeZone({ saved }: { saved: number }) {
  const local = -new Date().getTimezoneOffset();
  const [choice, setChoice] = useState(String(saved));
  const common = commonOffsets.filter(([offset]) => offset !== local);
  const other = saved !== local && !common.some(([offset]) => offset === saved);
  return <>
    <label className="field-group">
      <span className="field-label">日程时区</span>
      <select className="select" name="offset" value={choice} onChange={e => setChoice(e.target.value)}
        aria-describedby="zone-note">
        <option value={local}>本地时间（{utcLabel(local)}）</option>
        {other && <option value={saved}>已保存（{utcLabel(saved)}）</option>}
        {common.map(([offset, name]) => <option key={offset} value={offset}>{name}（{utcLabel(offset)}）</option>)}
        <option value="custom">自定义时差</option>
      </select>
    </label>
    {choice === "custom" && <label className="field-group">
      <span className="field-label">与 UTC 的时差（如 +05:45 或 -03:30）</span>
      <input className="input" name="customOffset" required defaultValue={(saved < 0 ? "-" : "+") + offsetClock(saved)}
        pattern="(?:[+](?:(?:0[0-9]|1[0-3]):[0-5][0-9]|14:00)|-(?:(?:0[0-9]|1[01]):[0-5][0-9]|12:00))"
        title="请输入 -12:00 到 +14:00 之间的时差，包含正负号和两位小时、分钟" />
    </label>}
  </>;
}

function scheduleOffset(form: FormData) {
  if (form.get("offset") !== "custom") return Number(form.get("offset"));
  const value = String(form.get("customOffset"));
  const [hours, minutes] = value.slice(1).split(":").map(Number);
  return (value.startsWith("-") ? -1 : 1) * (hours * 60 + minutes);
}

function Check({ name, label, checked }: { name: string; label: string; checked: boolean }) {
  return <label className="auto-check">
    <input type="checkbox" name={name} defaultChecked={checked} />
    <span className="auto-switch" aria-hidden="true" />
    <span>{label}</span>
  </label>;
}

export function AutonomySettings({ data, projectId, run }: { data: Dashboard; projectId?: string; run: Run }) {
  const s = data.schedule;
  const selected = projectId ? data.projects.find(p => p.project_id === projectId) : data.projects[0];
  const pid = selected?.project_id;
  const policy = selected?.policy;
  const tasks = data.actions.filter(a => a.project_id === pid);
  const aliases = Object.entries(data.sources);
  const missing = policy?.sources.filter(name => !Object.hasOwn(data.sources, name)) ?? [];

  return <>
    <form key={JSON.stringify(s)} className="project-row auto-settings" onSubmit={e => {
      e.preventDefault();
      const f = new FormData(e.currentTarget);
      void run({ path: "schedule", body: {
        morning: String(f.get("morning")), quiet_start: String(f.get("quiet_start")), quiet_end: String(f.get("quiet_end")),
        silence_days:Number(f.get("silence_days")),desk_limit:Number(f.get("desk_limit")),
        auto_reports:f.has("auto_reports"),auto_followup:f.has("auto_followup"),auto_compare:f.has("auto_compare"),
        minutes: Number(f.get("minutes")), offset: scheduleOffset(f), compute_available: f.has("compute"),
      } }, "已保存日程，今日计划已更新");
    }}>
      <h2>自动整理与跟进</h2>
      <div className="auto-fields">
        <label className="field-group"><span className="field-label">学生未更新多少天后提醒</span>
          <input className="input" required type="number" min={0} max={90} name="silence_days" defaultValue={s.silence_days}/>
          <small>假期填 0，暂停静默提醒。</small>
        </label>
        <label className="field-group"><span className="field-label">案头每天显示的建议数</span>
          <select className="select" name="desk_limit" defaultValue={s.desk_limit}>
            {[0,1,2,3].map(n=><option key={n} value={n}>{n?n+" 条":"不显示"}</option>)}
          </select>
          <small>来信、紧急事项和授权请求照常显示。</small>
        </label>
      </div>
      <div className="checks">
      <Check name="auto_reports" label="收到周报 PDF 时，提取进展、承诺和卡点供我核对" checked={s.auto_reports}/>
      <Check name="auto_followup" label="遇到逾期、卡点或长时间没更新，提前备好跟进稿" checked={s.auto_followup}/>
      <Check name="auto_compare" label="把新收录的论文或实验数据与课题决定、基线对照" checked={s.auto_compare}/>
      </div>
      <p className="project-note">{!data.model_available && "对照将在启用模型后生效。"}跟进稿只供核对，决定和原始资料保持原样。</p>
      <h2>提醒时间</h2>
      <div className="auto-fields auto-zone">
        <TimeZone saved={s.offset} />
      </div>
      <p className="project-note" id="zone-note">日程按固定时差计算。更换时区或夏令时开始、结束后，可重新选择本地时间。</p>
      <div className="auto-fields">
        {([["morning", "晨报时间"], ["quiet_start", "免打扰开始"], ["quiet_end", "免打扰结束"]] as const)
          .map(([key, label]) => <label key={key} className="field-group">
            <span className="field-label">{label}</span>
            <input className="input" required name={key} type="time" defaultValue={s[key]} />
          </label>)}
      </div>
      <p className="project-note">周一同时生成周报。免打扰期间新提醒会延后送达。起止时间相同即可关闭免打扰。</p>
      <h2>今日计划</h2>
      <div className="auto-fields">
        <label className="field-group">
          <span className="field-label">每天可用时间（分钟）</span>
          <input className="input" name="minutes" required type="number" min={0} max={1440} defaultValue={s.minutes} />
        </label>
        <Check name="compute" label="可安排需要算力的待办" checked={s.compute_available} />
      </div>
      <div><button className="btn btn--primary">保存设置</button></div>
    </form>
    {!selected || !policy ? <div className="state-panel">{projectId ?
      <p>找不到这个课题。<a href="#autonomy/settings">查看其他课题设置</a></p> :
      <p>先<a href="#projects">创建课题</a>，再选择观察来源。</p>}</div> :
      <form key={pid} id="auto-project" className="project-row auto-settings" onSubmit={e => {
        e.preventDefault();
        const f = new FormData(e.currentTarget);
        const estimates: Policy["estimates"] = { ...policy.estimates };
        tasks.forEach(t => {
          estimates[t.id] = { minutes: Number(f.get(t.id)), compute: f.has("compute:" + t.id) };
        });
        const keywords = String(f.get("keywords")).split(/[,，、]/).map(v => v.trim()).filter(Boolean);
        void run({ path: `projects/${pid}`, body: { priority: Number(f.get("priority")), keywords,
          estimates, sources: aliases.map(([key]) => key).filter(key => f.has("watch:" + key)) } }, "已保存课题设置");
      }}>
        <h2>课题设置</h2>
        <div className="auto-fields">
          <ProjectSelect data={data} projectId={pid} onChange={id => { window.location.hash = "autonomy/settings/" + id; }} />
          <label className="field-group">
            <span className="field-label">课题优先级</span>
            <select name="priority" className="select" defaultValue={policy.priority}>
              <option value="3">高</option><option value="2">中</option><option value="1">低</option>
            </select>
          </label>
        </div>
        {selected.status !== "active" && <p className="project-note">课题{projectStates[selected.status]}，仅进行中的课题参与观察和计划。</p>}
        <label className="field-group">
          <span className="field-label">订阅关键词（用逗号分隔，最多 20 个）</span>
          <input className="input" name="keywords" defaultValue={policy.keywords.join("，")} placeholder="留空时从课题名和目标中提取" />
        </label>
        <h3>观察来源（只读）</h3>
        {missing.length > 0 && <p role="alert">来源「{missing.join("、")}」已移除，保存后将取消对这些来源的观察。</p>}
        {aliases.length ? aliases.map(([key, type]) => {
          const status = data.last?.sources[key];
          return <div className="action-row" key={key}>
            <Check name={"watch:" + key} label={key + (type === "log" ? " · 仿真日志" : type === "feed" ? " · 订阅" : " · 配置异常")}
              checked={policy.sources.includes(key)} />
            <span className={typeof status === "string" ? "attention" : "project-note"}>{typeof status === "number" ?
              (type === "log" ? status + " 类异常" : status + " 条订阅记录") : status ?? "暂无检查记录"}</span>
          </div>;
        }) : <p className="project-note">还没有可用的日志或订阅。</p>}
        {tasks.length > 0 && <h3>待办用时</h3>}
        {tasks.map(t => <div key={t.id} className="auto-estimate">
          <label className="field-group">
            <span className="field-label">{t.title}（分钟）</span>
            <input className="input" name={t.id} required type="number" min={1} max={1440}
              defaultValue={policy.estimates[t.id]?.minutes ?? 30} />
          </label>
          <Check name={"compute:" + t.id} label="需要算力" checked={policy.estimates[t.id]?.compute ?? false} />
        </div>)}
        <div><button className="btn btn--primary">保存课题设置</button></div>
      </form>}
  </>;
}
