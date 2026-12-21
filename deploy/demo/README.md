# Atlas 师生演示环境

独立网关使用 SQLite 和单进程队列。执行器通过 Codex CLI 0.179.0 调用 Magpie，主代理和领域子代理默认使用 medium。部署前核对磁盘挂载、CPU 亲和性、systemd slice 和现有作业。示例中三个服务的内存上限合计 3 GiB。

## 发布目录

在 client 下设置 VITE_ATLAS_DEMO=1 并运行 pnpm build。仅上传指定模块和构建产物。主机上的部署根目录由管理员保管，权限 0700。

- releases/<版本>/ 中放置 compose.yaml、config.toml、site.caddy.in、install-site.py 和构建产物 dist/。app/ 只需 __init__.py、demo.py、demo.sql、demo_dispatch.py 和 demo_runner.py。
- runtime/ 保存经过校验的 Linux codex、magpie 和 site-packages/。使用 python:3.12-slim 安装 fastapi==0.168.3、uvicorn==0.58.0、httpx==0.29.0 和 pydantic==2.14.4 到该目录。启动时使用同一镜像。
- db/ 和 magpie-home/ 由容器 UID 10001 读写。初始化时在独立 HOME 下运行 magpie lan on 和 magpie gateway-key add atlas-runner。只将输出写入私密配置。Magpie 原生控制台设置模型路由组 atlas，可通过 ATLAS_MODEL 指定其他路由。
- conf/ 权限 0700，文件权限 0600。login.env 保存 ATLAS_ACCESS_HASH、ATLAS_TEACHER_HASH 两个独立高熵随机串的 SHA-256 十六进制摘要。runner.env 保存单独的 ATLAS_RUNNER_TOKEN。provider.env 保存 MAGPIE_API_KEY。web.env 保存随机的 MAGPIE_WEB_KEY。admin.hash 保存独立管理密码的 Caddy bcrypt 摘要。避免打印 Compose 展开配置或完整容器环境。

## 上线和验收

在发布目录执行 docker compose config -q 和 docker compose up -d --no-build。确认网关健康、执行器能读取模型路由，控制台匿名请求返回 401。只在首次添加站点时运行 python3 install-site.py <站点主机名>。脚本核对现行配置，备份、校验并热加载独立站点。检查 TLS、匿名访问、原生控制台资源和 API。模型端口仅在容器网络内提供。

首次教师链接使用根地址加 #invite= 和教师一次性邀请。首次绑定后由原浏览器保存设备凭据，退出时注销会话。学生使用教师创建的 24 小时单次邀请。教师与学生建议使用独立浏览器配置文件，避免共享本机身份。访问密钥单独保管。

在 server 下运行 python tests/cli_smoke.py 可用真实 CLI 和本地 Responses 模拟服务检查委派、等待、交付和主子代理推理强度。真实供应商验收另用无私有资料的测试任务，确认收到各领域完成事件和最终结果。

## 更新和回退

先确认没有排队或正在执行的任务，使用 SQLite 在线备份并检查 quick_check。为每版建立独立发布目录，按需执行 docker compose up -d --no-build --no-deps runner gateway。等待两个服务分别就绪，验收后切换 current 指针。保持 Magpie、数据库和凭据目录不变。回退时从上一发布目录重复同一操作并检查数据库兼容性。保留上线后的新记录。撤销首次站点配置时先核对其他站点的后续改动，仅移除本站点的导入，校验后热加载。
