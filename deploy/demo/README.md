# Atlas 师生线上版部署

日常操作与数据边界见[线上研究助手](../../docs/ATLAS-ONLINE.md)。代码和部署目录继续沿用 demo 名称。

独立网关使用 SQLite，按账号并发处理，最多同时运行 8 个账号。同一学生在同课题、同模式普通任务进行中发来的补充要求通过 turn/steer 引导本轮。执行器通过 Codex CLI 0.179.0 调用 Magpie，主代理和领域子代理默认使用 medium。部署前核对磁盘挂载、CPU 亲和性、systemd slice 和现有作业。固定服务的内存上限合计 2 GiB，每个临时执行容器最多 896 MiB，8 个执行容器合计最多 7 GiB。

## 发布目录

在 client 下设置 VITE_ATLAS_DEMO=1 并运行 pnpm build。仅上传指定模块和构建产物。主机上的部署根目录由管理员保管，权限 0700。

- releases/<版本>/ 中放置 compose.yaml、config.toml、site.caddy.in、install-site.py 和构建产物 dist/。app/ 模块清单以 package_demo.py 为准，包含网关、队列、运行器、周报、组会、计划、笔记及数据库结构。运行库、配置和用户数据分别存放。
- runtime/ 保存经过校验的 Linux codex、magpie 和 site-packages/。使用 python:3.12-slim 安装 fastapi==0.168.3、uvicorn==0.58.0、httpx==0.29.0 和 pydantic==2.14.4 到该目录。启动时使用同一镜像。
- db/ 和 magpie-home/ 由容器 UID 10001 读写。初始化时在独立 HOME 下运行 magpie lan on 和 magpie gateway-key add atlas-runner。只将输出写入私密配置。Magpie 原生控制台设置模型路由组 atlas，可通过 ATLAS_MODEL 指定其他路由。
- conf/ 权限 0700，文件权限 0600。login.env 保存 ATLAS_ACCESS_HASH、ATLAS_TEACHER_HASH 两个独立高熵随机串的 SHA-256 十六进制摘要。runner.env 保存单独的 ATLAS_RUNNER_TOKEN。provider.env 保存 MAGPIE_API_KEY。web.env 保存随机的 MAGPIE_WEB_KEY。admin.hash 保存独立管理密码的 Caddy bcrypt 摘要。避免打印 Compose 展开配置或完整容器环境。

## 学生空间与任务执行

注册时由执行器创建 students/ 下的账号目录。每个账号按课题与任务域保留独立的原生线程、工作目录和 Codex 记忆。学生默认自动模式固定为同一线程。资料撤回后停用依赖该资料的线程及其后续结果。备份必须涵盖 db/ 与 students/，两者按同一时间点恢复。

发布脚本管理 atlas-demo-workers.service，固定启动器只接受两个十六进制目录标识。每轮启动一个无外网、非特权、只挂载本人对应任务目录的容器。Codex 在容器内使用完全访问和免命令审批，按原生阈值自动压缩。宿主机 Docker 控制接口、网关数据库、模型密钥留在容器外。模型只通过 relay/ 下的 Unix 套接字访问指定路由。launch/ 和 relay/ 为运行时目录。挂载生产 db/ 时保留 SELinux 私有标签，临时验收请用现有网关容器的 exec 和独立临时库。

如需启用公开文献检索，在网关私有环境文件配置 ATLAS_LITERATURE_URL，对应公开文献服务的 works 端点。仅主动输入的公开检索词会用于检索和订阅。

## 上线和验收

在发布目录执行 docker compose config -q 和 docker compose up -d --no-build。确认网关健康、执行器能读取模型路由，控制台匿名请求返回 401。只在首次添加站点时运行 python3 install-site.py <站点主机名>。脚本核对现行配置，备份、校验并热加载独立站点。检查 TLS、匿名访问、原生控制台资源和 API。模型端口仅在容器网络内提供。

教师在首页输入当前密钥即可进入，多设备使用相同身份和独立会话。ATLAS_ACCESS_HASH 对应教师专用密钥，ATLAS_TEACHER_HASH 仅保留首个教师的旧版激活兼容。学生使用教师创建的 24 小时单次邀请，自设个人密码。如果旧版曾将访问密钥分发给学生，升级前先分离凭据，并核对历史成员和未使用邀请。

浏览器使用 12 小时的会话 Cookie。站点代理仅向网关转发 atlas_demo_session，控制台仍有独立认证。旧站点若使用整条 Cookie 清除规则，在部署根目录单独执行 python3 conf/update-cookie-route.py。脚本核对运行配置与磁盘、备份、验证并热加载。仅当回到原先无需网页 Cookie 的版本时才使用 --undo。

在 server 下运行 python tests/cli_smoke.py 可用真实 CLI 和本地 Responses 模拟服务检查委派、等待、交付和主子代理推理强度。真实供应商验收另用无私有资料的测试任务，确认收到各领域完成事件和最终结果。

## 构建和回归

在仓库根目录使用 PowerShell，先激活服务端虚拟环境，准备好 pnpm、Rust、Node Playwright 和 Chromium。浏览器验收运行在本机随机端口，使用临时数据库、合成身份与模拟执行器。每一步成功后继续。

```powershell
Set-Location server
python -m compileall app mcp_servers
python -m pytest -v
Set-Location ../client
pnpm typecheck
$env:VITE_ATLAS_DEMO = '1'
pnpm build
Remove-Item Env:VITE_ATLAS_DEMO
cargo check --manifest-path src-tauri/Cargo.toml
Set-Location ../server
$env:NODE_PATH = (npm root -g)
python -X utf8 tests/demo_browser.py
Set-Location ..
python deploy/demo/package_demo.py "$env:TEMP/atlas-$Release.tar.gz"
```

事先将 $Release 设为本次唯一版本号。打包只读取允许的文件，已有同名包会保留。核对本地与上传后的 SHA-256，将归档放入 releases/$Release.tar.gz。将 publish.sh 和 check_workflow.py 放入该版本独立的 conf/ops-$Release/，脚本使用 LF 行尾。使用受保护的配置保存站点和主机信息。

## 更新和回退

在服务器部署根目录核实当前版本、运行容器、数据库挂载、资源和在途任务后执行。PREVIOUS 和 RELEASE 分别指原版本和目标版本。

```bash
ops="conf/ops-$RELEASE"
ATLAS_VERIFY_SCRIPT="$ops/check_workflow.py" bash "$ops/publish.sh" "$PREVIOUS" "$RELEASE"
```

脚本锁定发布，核对 current、Compose 一致性、队列和 SQLite 备份完整性。更新网关、执行器、模型中继和固定启动器，保留模型供应商服务。保留旧页面依赖的静态资源。就绪检查、模型路由或临时库业务验收出错时，脚本尝试恢复上一版容器。通过后切换 current。若中断，先核对指针和实际容器挂载，沿用已留存的目录进行诊断，重试使用新版本号。

check_workflow.py 使用临时身份和临时库检查原教师激活后双设备登录、会话撤销、偏好同步、学生邀请、私有计划与笔记、周报修订和确认。默认跳过真实推理。显式传入 --live 会提交两名合成学生的两轮问答和一条周报任务。发布完成后，在保留本次干净构建的本机运行以下只读检查。

```powershell
python deploy/demo/verify_public.py $Origin
```

$Origin 为 HTTPS 根地址。检查分别覆盖网关模式、匿名业务和控制台拒绝访问、首页引用版本、入口及工作台资源字节。边缘代理可向 HTML 追加动态脚本。另用全新浏览器检查师生入口，并核对正式库与备份中的原有记录。站点探针不使用真实身份。

先确认没有排队或正在执行的任务，使用 SQLite 在线备份并检查 quick_check。为每版建立独立发布目录，按发布脚本同步切换启动器、模型中继、执行器和网关。等待服务分别就绪，验收后切换 current 指针。保持 Magpie、数据库和凭据目录不变。回退时从上一发布目录重复同一操作并检查数据库兼容性。保留上线后的新记录。撤销首次站点配置时先核对其他站点的后续改动，仅移除本站点的导入，校验后热加载。
