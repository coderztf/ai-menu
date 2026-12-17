# 实施计划

实现事务迁移执行器和带校验和的迁移记录，纳入现有建表 SQL 为基线。实现自然日日志处理器和 Python 后台入口。启动脚本顺序执行拉取 master、依赖安装、旧进程停止、迁移备份与执行、后台启动及健康检查。用临时数据库验证首次执行、重复执行、失败回滚；静态检查 shell。远程服务器实机部署另行验收。

本地验证通过：shell 语法、新数据库迁移、重复迁移、旧数据库接管、失败迁移回滚、已执行脚本校验和拒绝、自然日日志文件输出。远程 Linux 上的 Git 更新、进程重启及真实跨午夜日志仍待服务器验收。

运行方式为在项目根目录执行 bash scripts/start.sh。首次需先将仓库克隆到 /opt/ai-menu，准备 ai-config.yaml 并确保运行账号有项目及日志目录写权限。服务器需安装 util-linux 的 flock。脚本启动后即退出，服务在后台运行。可通过 MENU_HOST、MENU_PORT、MENU_DATABASE 和 MENU_LOG_DIR 环境变量覆盖默认值。

重复启动增强：将进程停止逻辑提取为 scripts/process.sh，加入项目目录核对、TERM 超时后 KILL、失效 PID 清理和明确进程输出。启动脚本在迁移前调用。验证 shell 语法和模拟正常退出、强制退出、失效 PID 与其他进程等分支。

本次验收通过：start.sh 和 process.sh 的 bash 语法检查；模拟验证失效 PID 清理、其他进程拒绝停止、TERM 正常退出、TERM 超时后 KILL 以及 PID 文件清理。真实 Linux 进程与 /proc 项目目录核对待服务器执行验证。

默认分支调整为 master：同步脚本的 fetch、checkout 和 merge 目标，验收 shell 语法与分支引用。远程拉取在服务器验证。

日志目录调整：默认路径统一为 /opt/logs/ai-menu，更新启动脚本和 server.py；仍支持 MENU_LOG_DIR 覆盖。验收脚本语法和默认路径一致性，实际服务器目录权限在部署时核对。

## NGINX 反向代理实施计划

1. 确认后在仓库提供 NGINX 站点配置范例和 Linux 安装、启用及回滚说明。配置 80 端口监听、整站代理到 `127.0.0.1:8000` 及转发头。
2. 在目标服务器核对应用监听、现有 NGINX 站点及 80 端口占用。已有站点时按域名增加配置。确认客户端到 80 端口的网络可达性。
3. 在服务器安装站点配置，通过 `nginx -t` 后平滑重载，在客户端验证首页、静态资源和 API。回滚时移除本次启用的站点配置，通过语法检查后重载。

影响范围为仓库部署配置范例、部署说明和目标服务器的 NGINX 站点配置。应用启动脚本及数据库不涉及改动。服务器安装和验收需要服务器访问权限。

## 统一路径前缀实施计划

1. 在 `src/ai_menu/api.py` 使用同一个 FastAPI 应用，通过带 `/menu` 前缀的路由器注册首页和业务接口，调整静态挂载及文档路径，并添加保留查询参数的入口重定向。
2. 在前端改用相对于 `/menu/` 的静态资源和 API 地址，统一生成 API 请求与食材图片地址。
3. 更新 `scripts/start.sh` 的健康检查路径及现有使用旧入口的测试。覆盖重定向、静态资源、代表性 API、接口文档及旧路径返回 404，运行现有测试和脚本语法检查。
4. 提供保留路径的 NGINX 配置。域名和 NGINX 重载在目标服务器验收。

影响范围为后端路由、H5 页面和脚本、启动健康检查、相关测试及部署说明。无数据库迁移。

在 `devinzhou.online` 的 NGINX 站点内启用以下配置。替换此前专为菜单应用设置的根路径、`/h5/` 和 `/api/v1/` 代理。保持 `proxy_pass` 上游地址无路径部分，以保留 `/menu/` 前缀。

```nginx
location = /menu {
    return 308 /menu/$is_args$args;
}

location ^~ /menu/ {
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_read_timeout 180s;
}
```

在目标服务器更新并启动应用后，执行 `sudo nginx -t && sudo systemctl reload nginx`，再访问域名下的 `/menu/`。前端写操作优先使用 `crypto.randomUUID()` 生成幂等键，普通 HTTP 下使用 `crypto.getRandomValues()` 生成 UUID v4。部署验收包含通过域名执行一次库存保存。

本地验收覆盖入口跳转、静态资源、OpenAPI 路径和旧路径 404，shell 和 JavaScript 语法检查通过。全量测试 31 项中 30 项通过，补充食材入库存量确认测试在修改前后的版本均返回同样的 422。目标服务器待验收。

## VS Code 调试前迁移计划

- 为 `.vscode/launch.json` 增加 `preLaunchTask`，并在 `.vscode/tasks.json` 定义一次性任务，用项目虚拟环境调用现有迁移模块，确保任务工作目录及模块路径正确。
- 在迁移器增加调试任务专用的无待迁移快速检查。校验既有脚本摘要，无待迁移时返回，存在待迁移或需要登记旧库时走原迁移流程。正常部署调用继续遵循原有行为。
- 用临时库验证全新库、旧库存在待执行脚本、已迁移库重复启动、改动已应用脚本、SQL 错误及数据库路径传递。以已应用 0001–0004 的旧库为样本，预期首次增加一条 0005 记录和一个备份，第二次二者计数保持不变。
- 由于涉及迁移执行器，由独立 Agent 验收固定变更快照上的备份、重复执行、失败回滚和校验行为。检查 VS Code 配置的任务引用和启动顺序，条件允许时实测 F5。

### VS Code 调试前迁移验收记录

- 主验收通过。 `.venv/bin/python /tmp/debug-migrate-check.py` 检查了任务引用、同一虚拟环境和目录，并用自定义临时数据库验证首次建库、升级备份、重复启动不生成备份及校验失败退出。Python 编译与差异检查通过。
- 回归测试 34/35 通过。既有做菜确认用例仍因 `remaining.required_ids=[3]` 返回 422，与改动前一致。
- 当前仓库的 `.gitignore` 忽略 `.vscode/`，两份调试配置已在本地更新，沿用该目录的本地配置约定。
- 独立验收通过。快照 SHA-256 为 `47f5d85540f5431ab010d0c7e6e3e95eda31832e65859d77e11cd13a2eeb845f`。使用 Python 3.13.7、SQLite 3.50.4，在 `/tmp/accept.OJDSzq` 用原工作区虚拟环境执行 `python -u probe.py`，验证新库、旧库升级及备份、无待执行迁移、含空格的自定义数据库路径、篡改校验、失败回滚、原部署调用和任务配置。
- 待验证。未在 VS Code 客户端实际按 F5 或触发热重载。以上数据库操作均在临时目录执行。
