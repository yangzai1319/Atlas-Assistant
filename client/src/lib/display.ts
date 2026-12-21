export function dateKey(date = new Date()) {
  return [date.getFullYear(), String(date.getMonth() + 1).padStart(2, "0"), String(date.getDate()).padStart(2, "0")].join("-");
}

export function stamp(value: string, now = new Date()) {
  const dayOnly = /^\d{4}-\d\d-\d\d$/.test(value);
  const date = new Date(value + (dayOnly ? "T00:00:00" : ""));
  if (Number.isNaN(date.getTime())) return "日期待核对";
  const days = (Date.parse(dateKey(now)) - Date.parse(dateKey(date))) / 86400000;
  const elapsed = Math.floor((now.getTime() - date.getTime()) / 60000);
  const time = date.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false });
  if (!days && !dayOnly && elapsed >= 0 && elapsed < 60) return elapsed ? elapsed + " 分钟前" : "刚刚";
  const day = days === 0 ? "今天" : days === 1 ? "昨天" : days === -1 ? "明天" :
    (date.getFullYear() !== now.getFullYear() ? date.getFullYear() + "年" : "") + (date.getMonth() + 1) + "月" + date.getDate() + "日";
  return dayOnly ? day : day + " " + time;
}

export const draftStates: Record<string, string> = {
  PENDING_REVIEW: "待确认", SENT: "已发送", DISMISSED: "已忽略", SENDING: "发送中",
  REVISING: "修改中", SNOOZED: "已暂缓", SEND_FAILED: "发送未完成", DRAFTING: "起草中",
};
export const needsReply = (state: string) => ["PENDING_REVIEW", "SEND_FAILED"].includes(state);
export const parseStates = { ready: "已整理", failed: "整理失败", processing: "整理中", pending: "等待整理" };
export const fileKinds = { image: "图片", video: "视频", audio: "音频", document: "文档", data: "数据", other: "其他" };

export function problem(e: unknown, fallback: string) {
  const error = String(e);
  if (/HTTP 40[13]/.test(error)) return "连接凭据已失效，请在设置中更新。";
  if (error.includes("HTTP 409")) return "记录已变化，请刷新后再试。";
  if (error.includes("HTTP 422")) return "请检查必填内容和字数。";
  return fallback;
}

export function sourceLabel(label: string) {
  const roles: Record<string,string> = { assistant:"Atlas", user:"我", healthy:"正常", warning:"需要留意", critical:"异常", unknown:"待核对" };
  return label.replace(/ \/ (assistant|user|healthy|warning|critical|unknown)$/, (_,key) => " / " + roles[key])
    .replace(/ \/ v(\d+)$/, " / 第 $1 版");
}

export function changeText(label = "") {
  const due = label.match(/^「(.+)」计划在 (\d{4}) 年 (\d{1,2}) 月 (\d{1,2}) 日完成$/);
  if (due) return "「" + due[1] + "」" + stamp([due[2],due[3].padStart(2, "0"),due[4].padStart(2, "0")].join("-")) + "到期";
  const match = label.replace(/\s+/g, " ").match(/^(新增|更新)(项目|里程碑|证据|决策|行动)「(.+)」\s*(.*)$/);
  if (!match) return label;
  const [,verb,kind,title,state] = match;
  if (kind === "项目") return verb === "新增" ? "建立课题" : "课题信息已更新，" + state;
  if (kind === "证据") return "收录了「" + title + "」";
  if (state === "待决定") return title;
  if (kind === "里程碑" && state === "待完成") return "记录了节点「" + title + "」";
  return "「" + title + "」" + state;
}
