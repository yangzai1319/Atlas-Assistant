// Local-only browser acceptance. The fixture serves a built web client and a disposable database.
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const port = Number(process.argv[2]);
assert(Number.isInteger(port) && port > 1024 && port < 65536);
const base = "http://127.0.0.1:" + port;
const dir = process.env.ATLAS_SCREEN_DIR;
const button = (page, name) => page.getByRole("button", { name, exact: true });
const click = async (page, name) => {
  if (!await button(page, name).first().isVisible()) {
    if (["存为笔记","加入计划","选择性共享","提议规则"].includes(name))
      await button(page,"更多操作").first().click();
    else if (["个人资料库","个人计划","课题共享","成员与邀请","持续学习","课题规则","公开文献"].includes(name) &&
        await button(page, "更多").isVisible()) await button(page, "更多").click();
  }
  await button(page, name).first().click();
};
const see = async (page, name) => page.getByText(name, { exact: true }).first().waitFor({ state: "visible" });
const dialog = (page) => page.getByRole("dialog");
const errors = [];
async function snap(page, name) {
  await page.waitForTimeout(150);
  const width = await page.evaluate(() => [
    document.documentElement.clientWidth,
    document.documentElement.scrollWidth,
    document.body.scrollWidth,
  ]);
  assert.equal(width[0], Math.max(...width), name + " overflow");
  if (dir)
    await page.screenshot({
      path: path.join(dir, name + ".png"),
      animations: "disabled",
      mask: [page.getByLabel("学生邀请链接")],
    });
}
async function main() {
  if (dir) fs.mkdirSync(dir, { recursive: true });
  const browser = await chromium.launch();
  async function open(width = 1440, height = 900) {
    const page = await browser.newPage({ viewport: { width, height }, locale: "zh-CN" });
    page.setDefaultTimeout(6500);
    page.on("pageerror", (e) => errors.push(e.name + ": " + e.message.slice(0, 160)));
    page.on("console", (e) => {
      if (/worker|mime type|pdfjs/i.test(e.text())) console.log("PDF",e.text().slice(0,180));
    });
    await page.route("**/*", (r) => (new URL(r.request().url()).origin === base ? r.continue() : r.abort()));
    return page;
  }
  async function bind(page, name, invite) {
    await page.goto(invite || base);
    if (invite) {
      await page.getByPlaceholder("用于师生识别").fill(name);
      await page.getByPlaceholder("至少 8 位").fill("offline-student");
      await click(page, "使用邀请进入");
    } else {
      await page.getByPlaceholder("输入教师密钥").waitFor();
      assert.equal(await page.locator('form input:visible').count(), 1);
      await page.getByPlaceholder("输入教师密钥").fill("offline-access");
      await click(page, "进入工作台");
    }
    await page.getByLabel("任务内容").waitFor();
    assert(!page.url().includes("invite"));
  }
  try {
    const t = await open();
    const s = await open(390, 844);
    await t.goto(base);
    await see(t, "进入教师空间");
    await snap(t, "login");
    await bind(t, "陈老师", "");
    const secondTeacher = await open();
    await bind(secondTeacher, "陈老师", "");
    await secondTeacher.reload();
    await secondTeacher.getByLabel("任务内容").waitFor();
    await click(secondTeacher, "退出");
    await see(secondTeacher, "已退出当前设备。");
    await secondTeacher.reload();
    await see(secondTeacher, "进入教师空间");
    await secondTeacher.close();
    await t.reload();
    await t.getByLabel("任务内容").waitFor();
    await click(t, "助手偏好");
    await dialog(t).getByRole("combobox").selectOption("brief");
    await dialog(t).getByRole("checkbox").check();
    await click(dialog(t), "保存偏好");
    await see(t, "已保存");
    await t.reload();
    await click(t, "助手偏好");
    assert.equal(await dialog(t).getByRole("combobox").inputValue(), "brief");
    assert.equal(await dialog(t).getByRole("checkbox").isChecked(), true);
    await click(dialog(t), "关闭");
    console.log("PASS one-key teacher login, two browsers, refresh, independent logout");
    await snap(t, "desk");
    const doc = await browser.newPage();
    await doc.setContent("<p>Local PDF trial data</p>");
    const pdf = await doc.pdf();
    await doc.close();
    await click(t, "导入资料");
    await dialog(t).locator('input[type=file]').setInputFiles({name:"sample.pdf", mimeType:"application/pdf", buffer:pdf});
    await click(dialog(t), "提取选页");
    await click(dialog(t), "插入选段");
    assert.match(await t.getByLabel("任务内容").inputValue(), /Local PDF trial data/);
    await t.getByLabel("任务内容").fill("");
    await click(t, "导入资料");
    await dialog(t).locator('input[type=file]').setInputFiles({
      name:"实验记录.csv", mimeType:"text/csv", buffer:Buffer.from("日期,数量\n周一,8"),
    });
    await click(dialog(t), "插入选段");
    assert.match(await t.getByLabel("任务内容").inputValue(), /周一,8/);
    await t.getByLabel("任务内容").fill("");
    console.log("PASS local PDF page and CSV selection");
    await click(t, "成员与邀请");
    await snap(t, "members");
    await click(t, "新建课题");
    await dialog(t).getByRole("textbox").fill("材料可靠性研究");
    await click(t, "添加课题");
    await see(t, "材料可靠性研究");
    await click(t, "生成邀请链接");
    const url = await t.getByLabel("学生邀请链接").inputValue();
    await bind(s, "小林", url);
    await snap(s, "mobile");
    await click(s, "退出");
    await s.getByPlaceholder("输入个人密码").fill("offline-student");
    await click(s, "解锁");
    await s.getByLabel("任务内容").waitFor();
    await t.locator(".demo-member").getByText("小林").waitFor();
    await snap(t, "joined");
    await click(t, "生成邀请链接");
    await t.getByLabel("学生邀请链接").waitFor();
    await click(t, "撤销邀请");
    await click(dialog(t), "确认撤销");
    await see(t, "暂无待使用的链接");
    console.log("PASS teacher bind, create project, invite, join, revoke unused");
    await click(s, "周报与反馈");
    await click(s, "提交周报");
    const areas = dialog(s).locator("textarea");
    await areas.nth(0).fill("整理了三组对照实验记录，样本量仍需核对。");
    await areas.nth(1).fill("缺少第三组的环境记录。");
    await areas.nth(2).fill("核对记录并补充对照表。");
    await dialog(s).locator("form button").last().click();
    await see(s, "待教师审阅");
    await click(s, "AI 预审");
    await s.locator(".report-precheck").getByText("已完成", { exact: true }).waitFor();
    await snap(s, "precheck");
    await click(t, "周报与反馈");
    await click(t, "审阅");
    await dialog(t).locator("textarea").fill("请说明样本数和测量条件。");
    await click(dialog(t), "退回修订");
    await click(s, "按反馈修订");
    await areas.nth(0).fill("核对了三组记录，各有十个样本。");
    await dialog(s).locator("form button").last().click();
    await see(s, "待教师审阅");
    await click(t, "审阅");
    await dialog(t).locator("textarea").fill("记录已核对，请继续。");
    await click(dialog(t), "确认周报");
    await s.locator(".demo-report .demo-status").filter({ hasText: "已确认" }).first().waitFor();
    await snap(t, "report");
    console.log("PASS report, model precheck, review, revision, acceptance");
    assert.equal(await button(s, "备组会").count(),0);
    await click(t, "备组会");
    await dialog(t).getByRole("combobox").first().selectOption({label:"材料可靠性研究"});
    await dialog(t).getByRole("checkbox", {name:"小林"}).waitFor();
    await snap(t, "meeting");
    const fileReady = t.waitForEvent("download");
    await click(dialog(t), "下载 Markdown");
    assert.match((await fileReady).suggestedFilename(), /\.md$/);
    const prep = t.waitForResponse(r => r.url().endsWith("/demo/meetings"));
    await click(dialog(t), "生成组会提纲");
    assert.equal((await prep).status(),200);
    await click(dialog(t), "关闭");
    await click(t, "工作台");
    await see(t, "组会周报来源（1）");
    console.log("PASS meeting roster, local Markdown, teacher-only AI agenda and report reference");
    await click(s, "工作台");
    const input = s.getByLabel("任务内容");
    await input.fill("请解释实验中的对照组");
    await click(s, "开始任务");
    const answer = s.locator(".demo-task").filter({hasText: "请解释实验中的对照组"}).first();
    await answer.locator(".rich-md table .katex").first().waitFor();
    assert.equal(await answer.locator(".rich-md .katex").count(),3);
    assert.equal(await answer.locator(".rich-md .katex-display").count(),1);
    await see(answer,"$HOME$");
    await answer.locator(".rich-md pre code").first().waitFor();
    await click(answer, "查看纯文本");
    assert.match(await answer.locator(".demo-plain").innerText(), /print\(3\)/);
    await click(answer, "格式化阅读");
    await snap(s,"answer");
    await click(s.locator(".demo-task").filter({hasText: "请解释实验中的对照组"}), "继续追问");
    await click(s, "复核证据");
    assert.match(await input.inputValue(), /核对数字和引用/);
    await input.fill("如何整理观察记录？");
    await click(s, "追问");
    await see(s, "如何整理观察记录？");
    const target = s.locator(".demo-task").filter({hasText:"如何整理观察记录？"}).first();
    await click(target, "加入计划");
    await dialog(s).locator('input:not([type="date"])').first().fill("整理样本清单");
    await click(dialog(s), "加入计划");
    await click(s, "个人计划");
    await see(s, "整理样本清单");
    await snap(s, "plans");
    const download = s.waitForEvent("download");
    await click(s, "导出日历 (.ics)");
    assert.match((await download).suggestedFilename(), /\.ics$/);
    await click(s, "完成");
    await click(s, "已完成 1");
    await click(s, "恢复");
    await click(s, "全部待办 1");
    await click(s, "归档");
    await click(dialog(s), "确认归档");
    await s.getByRole("button",{name:/^已归档 1|^归档 1/}).click();
    await click(s, "恢复计划");
    await click(s, "全部待办 1");
    await see(s, "整理样本清单");
    await click(s, "工作台");
    await click(target, "存为笔记");
    await dialog(s).locator("input").first().fill("实验复核方法");
    await click(dialog(s), "保存笔记");
    await click(s, "个人资料库");
    await see(s, "实验复核方法");
    await snap(s, "notes");
    await click(s, "带入任务");
    assert.match(await input.inputValue(), /实验复核方法/);
    await input.fill("");
    console.log("PASS plan, calendar export, archive, restore, save note, reuse");
    await click(t, "工作台");
    await click(t, "学生咨询");
    await see(t, "如何整理观察记录？");
    await click(t.locator(".demo-task").filter({hasText:"如何整理观察记录？"}).first(), "选择性共享");
    await dialog(t).locator("textarea").fill("对照组记录应包含测量条件与样本量。");
    await click(t, "确认共享");
    await click(s, "课题共享");
    await see(s, "对照组记录应包含测量条件与样本量。");
    await click(s, "工作台");
    await s.getByLabel("切换课题").selectOption({label:"材料可靠性研究"});
    await input.fill("根据共享资料整理要点");
    await click(s, "开始任务");
    await s.locator(".demo-ref").first().waitFor();
    await click(t, "课题共享");
    await click(t, "撤回");
    await see(s, "资料已撤回");
    await input.fill("申请使用设备");
    await click(s, "开始任务");
    await click(s,"确认提交教师");
    await see(s, "已提交教师确认。");
    await click(t, "工作台");
    await click(t.locator(".demo-task").filter({hasText: "申请使用设备"}), "复核回复");
    await dialog(t).locator("textarea").fill("请先提供时间安排。");
    await click(t, "提交回复");
    await see(s, "请先提供时间安排。");
    await input.fill("保持运行");
    await click(s, "开始任务");
    await input.fill("请先解释样本量");
    await click(s, "补充要求");
    await see(s, "已引导 · 请先解释样本量");
    assert.equal(await s.locator('.demo-task[data-status="running"]').count(),1);
    await click(s, "停止任务");
    await see(s, "已停止任务。");
    await snap(t, "tasks");
    console.log("PASS follow-up, selected sharing, withdrawal, escalation, reply, cancellation");
    await click(t, "成员与邀请");
    await click(t, "切换深色");
    await snap(t, "dark");
    await t.setViewportSize({ width: 360, height: 780 });
    await snap(t, "narrow");
    await click(t, "撤销授权");
    await click(dialog(t), "确认撤销");
    await see(s, "设备授权已撤销。");
    assert.deepEqual(errors, []);
    console.log("PASS small screen, dark theme, live revocation, no JS errors");
  } catch (e) {
    console.error("Page errors", errors);
    for (const [i, c] of browser.contexts().entries()) {
      const p = c.pages()[0];
      if (p && !p.isClosed()) await snap(p, "issue-" + i).catch(() => {});
    }
    throw e;
  } finally {
    await browser.close();
  }
}
main().catch((e) => {
  console.error(e.message.slice(0, 900));
  process.exitCode = 1;
});
