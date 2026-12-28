# software 家庭菜单 H5 与推荐服务试用计划

沿用现有家庭工具页面和视觉体系，主操作为生成一桌三人餐。仅调整菜单、偏好、购物提示与尝鲜反馈。规格确认前不修改实现。

## 实施顺序及影响

1. P0 数据。按已核对名单整理版本化菜谱数据及校验器，逐项核对原编号、主辅、用量、步骤、分类和可选分支。扩展 seed_recipes 与加载流程，保证新旧库一致。新增 migrations/0009 起递增的纯 SQL 增量，持久化菜谱元数据、家庭偏好及必要版本信息；不改历史 SQL，不写事务控制，复用 migrate 的备份、事务和校验。先用临时空库和旧库副本，不直接升级使用中的库。
2. P0 推荐。调整 recommender、menu_service、recipe_ai 相关入口及 scheduler，统一库存、角色与同桌约束，先过滤再评分，复用历史与黑名单。替换与新规格冲突的旧测试预期并列明，保留无关回归覆盖。
3. P1 在同一选菜流程中计算实际缺口，接入 API、inventory_service、偏好和反馈事务，保留请求幂等和版本冲突处理。检查启动、迁移与旧请求兼容。
4. P1 修改 src/ai_menu/h5 现有组件。按 taste-skill:design-taste-frontend 开始前读对应参考并启动 gate，检查表单标签、键盘、触控、错误提示与加载状态。保留既有菜单和确认路径。
5. 整体回归和独立验收，交付试用说明。不发布生产，不自动执行真实库升级。

## 验收记录

|案例|验证层级与证据要求|状态|
|---|---|---|
|A、J|名单逐行比对，空库和旧库副本迁移、故障注入、备份恢复、重复启动及数据库重读|通过，名单 76 项一致，升级与回滚通过|
|B、C、D、E|推荐单测逐项手算分差，离线服务及定时集成，覆盖主辅、少量、时间窗口及稳定排序|通过，分差 15，历史窗口及离线定时通过|
|F、G|接口和持久化测试覆盖0至3个缺口、两种模式、归档、补买合并、确认和重放|首轮 F 失败，修复后 F/G 通过|
|H、I|接口与事务测试覆盖反馈各分支、旧菜单、换菜、双请求竞争和失败回滚|首轮 I 失败，修复后 H/I 通过|
|K|H5 交互测试及技能脚本 copy-lint、consistency、layout/check、shoot、perf、gate，核对1440/1024/820/768/390及320溢出，留截图和检查结论|交互与性能通过，视觉检查未通过，见下文|
|全部|运行项目全量测试（先核对项目测试入口），记录命令、环境、结果及变更清单|53 项通过，K 的视觉检查未通过|

涉及复杂规则、迁移和并发，完成后将确认版文档、用例及提交 SHA 或含新增文件的固定快照交给不继承开发对话的全新验收 Agent。独立验收 A–K，不修改实现、预期或检查配置。逐项登记版本、命令、环境、结果和证据，缺环境记待验证。安全的临时失败最多重试两次，可能写入先重读。缺陷最多三轮修复，每次新快照由另一全新 Agent 复验失败项及关联项。改变范围或标准重新确认。

## 2026-12-24 试用验收

环境为 macOS arm64、Python 3.13.7、SQLite、Node 25.9、Chrome for Testing 146。使用临时库与旧库副本，未升级原库、未发布。真实库副本中的 14 条库存、14 天菜单、42 份菜品快照、2 条做菜事件、9 个屏蔽和 26 条库存事件升级前后逐行一致，外键检查无异常。副本按现有库存尚缺油麦菜，开启补买后为肉末蒸蛋、清炒油麦菜和手撕杏鲍菇，清单为油麦菜 350 克。

- 项目根目录执行 `PYTHONPATH=src .venv/bin/python -m unittest discover -s tests`，53 项通过。保留 41 项旧版本兼容测试，新增 12 项家庭菜谱测试。旧版本用例仍有 SQLite 连接及 Starlette 弃用警告。`node --check src/ai_menu/h5/app.js` 和 `git diff --check` 通过。
- 独立验收快照位于 /private/tmp/menu-review-v1，清单 SHA256 为 879db54adf706d09e3baae2ef69ecea88bc4abbcfd372b377378254c496b1710。A–E、G、H、J 通过。F 两份半根葱合并少算一次，I 连续换菜保留槽被原编号排序。修正为按半份单位累加、按原槽位排列，增加回归用例并覆盖无解时尝鲜。
- 新验收 Agent 复验 /private/tmp/menu-review-v2，清单 SHA256 为 c4a3940685ab44ea7e417b6ae065fb97a66f2883f30bb90b6c8932a99e4ad231。A、F、I、J 和 53 项测试通过。快照内执行 `shasum -a 256 -c manifest`，并以项目 .venv/bin/python 和 PYTHONPATH=src:tests 运行 /private/tmp/verify_half.py、verify_slots.py、verify_race.py 和 verify_AJ.py。大葱合计 1 根、姜 7 片，连续单换后为 [2,72,71]，两次并发写入一次成功一次修订冲突，过期库存被拒绝，模拟中断后原菜单不变。旧菜单仍可确认。
- K 交互通过。技能 shoot 脚本在本机临时服务跑 390×844 和 320×844 两条流程。390 修改模式、常备调料、菜品档位后重载校验，试粉蒸肉并确认后评价为常做，页面返回已保存评价。320 库存不足、尝鲜失败提示、开启补买再生成、单换后展示油麦菜 350 克，未横向溢出。失败保留由服务测试核对。临时用例在截图中以标题显示步骤结果。首次测试脚本因刷新断开及同一事件循环触发两次点击超时，改为保留外层文档并分开点击后通过。
- K 视觉未通过。沿用现有奶油底、黄色标题、红色操作按钮和中文工具文案。copy-lint 零失败零警告，perf 零失败零警告。consistency 初测 79 FAIL、29 WARN（跨宽度重复统计），已把手机品牌入口触控高度调至 44px。五档截图检查并重试独立布局脚本后，仍报 edge-left、hero-fold、screen-short。gate 首轮内置布局子进程未拉起 Chrome，单独复测已启动。最终记录 GATE: FAIL 14，未豁免。未通过项为 text-only、copy-actions、moment-none、hero-screen、section-height、one-section 两项、one-heading、container-edges 六项。具体涉及菜单工具缺少营销首屏视觉和动效、一桌多菜标题与控件、首屏长度、容器和卡片内间距。改成营销站会扩大已确认的 H5 局部范围，故保留现有界面并报告，不标为全部通过。证据保存在 outputs/menu-review-1224/验收/ 下。

## 2026-12-25 手动生成反馈修复计划（已确认）

- 影响 H5 app.js、index.html、styles.css 和回归测试。复用已有 generate、trial、replace 及 active-tasks，不调整数据库、配菜约束和默认模式。按 taste-skill:design-taste-frontend 在原页面实现和验收。
- L1 用临时库验证连续无解、保存补买偏好再生成成功、换整套不重复及无替代保留。L2 用浏览器快慢响应、连点和交错轮询验证状态显示，320、390 和桌面截图复核。L3 模拟服务不可用、恢复、乱序及重复请求，重读菜单与修订。执行全量单测、JS 语法和技能检查并记录证据。
- 涉及并发交错，完成后按原计划对固定快照独立验收 L1–L3 和受影响的回归项。用户已确认。

### 2026-12-25 生成反馈验收记录

- 环境为 macOS arm64、Python 3.13.7、Chrome for Testing 146。仅调整 H5 和回归测试，沿用现有生成及换菜接口。试用地址 127.0.0.1:18765 已读取 progress-20261225 资源和重试按钮，未修改正式数据库。
- L1 通过。临时库连续两次无解都提示生菜，开启补买后生成三菜。无其他组合时保留原菜单、修订及购物清单。已确认的菜单沿用原有禁止换菜规则。
- L2、L3 自测通过。执行 `PYTHONPATH=src .venv/bin/python tests/menu_progress_browser.py`，在全新临时库用设计技能 shoot.mjs 访问 http://127.0.0.1:18767/menu/check（320×844，等待 2200ms），服务端收到 11 个检查点。覆盖初次无解、连点与空轮询、收起、再次无解、断线、原键重放仅写一次、旧轮询未覆盖、无尝鲜保留菜单、整换进度、新补买项及窄屏无横向溢出。故障由测试页在服务器提交后丢弃响应模拟。
- `PYTHONPATH=src .venv/bin/python -m unittest discover -s tests` 共 54 项通过。新增重复生成和偏好重放用例，未改既有预期。JS 语法及 git diff --check 通过。
- 拍摄 320、390、1440 宽度的页面。copy-lint、perf 零失败零警告。本次以有补买清单的页面运行，GATE: FAIL 26，未豁免。包括 container-edges 5、edge-left 10、one-section 2、copy-actions、heading-scale、hero-fold、hero-screen、moment-none、one-heading、row-lines、section-height、text-only 各 1。涵盖现有菜单卡片内部缩进、营销首屏布局和动作数量，未扩展到整站重设计。证据保存在 outputs/menu-review-1224/生成反馈验收/。
- 独立 Agent 核验 /private/tmp/menu-review-L1，manifest SHA256 bbd4ed2947a5fa86ff303085b2746529051f8626f10539ac2b87154e73cbfb55，文件一致。快照全量测试 54/54，通过 JS 语法检查。L1 通过，L2、L3 已覆盖交互通过，单换执行中与同一后台任务去重仅静态检查，独立动态验收待验证。视觉检查未通过。

## 2026-12-28 少量库存与补买顺序（已确认）

1. 在 family_menu.py 解析候选时按家庭菜谱编号和对应食材识别可调用量，兼容现有库及别名。仅为少量调整新快照。调整 best_table 可行组合排序，保留无解诊断。不改前端、接口结构、迁移、库存数据或既有快照。
2. tests/test_family_menu.py 增加 M1、M3 临时库服务测试并重读验证，M2 候选及互斥单测、M3 排序单测。对本地库内存副本复跑 M1。运行 PYTHONPATH=src .venv/bin/python -m unittest discover -s tests 与 git diff --check。保护现有未提交工作。
3. 按复杂推荐规则验收，交给不继承编码对话的新 Agent 固定快照、规格及计划，独立复验 M1–M3 与完整回归。逐项记录结果、环境、命令及版本。

### 2026-12-28 验收记录

- macOS arm64，Python 3.13.7。未提交快照 /private/tmp/scapes.tsHkS8，清单 SHA256 ad52da31f7cb250281cc72d581326f3b8213f6648634c493e3f1b25b2902083a。family_menu.py SHA256 da81d6e175f653088f0b6cd6796f587e8420398eff778502e4f24545af4c9426。
- M1 自测通过。执行 PYTHONPATH=src .venv/bin/python /private/tmp/scapes.tsHkS8.check.py，在本地库的两个隔离临时副本通过服务换第 1 道。两模式均为蒜薹炒肉（蒜薹按现有量）、手撕杏鲍菇、红烧茄子，补买为空。重放后修订只增加一次，重读菜单相同，库存未变。
- M2 自测通过。test_flexible_portions 覆盖四种配菜、标准量、无货与不放宽的主材。test_offline_shared_salt_optional_and_low 复验少量互斥。
- M3 自测通过。test_no_purchase_before_higher_score 使需补买候选额外加 20 分，零补买仍优先。test_only_onion_replacement 验证失败后重读不变，开启补买后只有洋葱 1 个。test_main_overlap_and_three_gaps 覆盖上限。
- PYTHONPATH=src .venv/bin/python -m unittest discover -s tests 通过 59/59，日志有依赖弃用和 SQLite 连接未关闭警告。git diff --check 通过，另检查本次未跟踪的两个 Python 文件无行尾空格。
- 独立验收通过。新 Agent 核对上述清单 44 个文件一致，环境同上。M1 两模式均得到预期三菜，库存不变，重放后修订从 3 到 4。M2 标准量、缺货、四种配菜和限制项符合预期，额外构造共享少量被拒。M3 零补买 14 分胜过补买桌 107 分，洋葱缺口、失败回读及三种缺货上限均通过。
- 独立全量首跑因快照缺 outputs/001_init.sql 出现 26 个错误。在 /private/tmp/scapes-verify.1xWMHl 等值副本只读引用项目未变 SQL，设置 PYTHONPATH=src PYTHONDONTWRITEBYTECODE=1，使用原项目 .venv/bin/python 执行 -m unittest discover -s tests（59/59）、-m unittest discover -s tests -p test_family_menu.py -v（18/18）及 ../scapes-extra.py 均通过。警告同上。git diff --check 和 git diff --cached --check 通过。

## 2026-12-28 常备葱姜蒜（已确认）

家庭菜单工具（software）。复用 H5 现有动态选项和交互，不计划修改页面文件。
1. 更新 family_catalog、family_menu 的选项和识别规则，三项保留 tracked 属性及别名识别。新增 migrations/0010_family_aromatics.sql 一次性更新家庭偏好，不改旧脚本和表结构。沿用迁移器的备份、事务、校验与记录。
2. N1 用新库、0009 偏好自定义库及本地库副本检查升级、版本冲突、失败回滚、取消后重跑与重读。N2、N3 用候选、服务和接口测试覆盖缺货、少量复用、取消、补买及状态保持。旧测试中明确模拟非常备的前置条件，记录预期变更。运行全量 unittest 与 git diff --check。
3. 用 taste-skill:design-taste-frontend 在临时库浏览器验证偏好展示、独立勾选、保存刷新和手机宽度无溢出。固定快照交新 Agent 独立验收 N1–N3、迁移及回归。验收通过后用迁移器备份并升级本地测试库，核对实际偏好、库存与菜单，不涉及生产。

### 常备葱姜蒜验收记录

- macOS arm64，Python 3.13.7。独立 Agent 核验 /private/tmp/aromatics.OpBDWM，46 个文件清单 SHA256 768837fef3791ae6d0596ce854b13e32b9cf56b14a4ea10f6e2de7556979e2ff。主测与独立执行 PYTHONPATH=src .venv/bin/python -m unittest discover -s tests 均通过 62/62，存在 Starlette 弃用和 SQLite 连接警告。git diff --check 通过。原缺姜、合并蒜和合并葱姜用例显式取消相应常备。首次并发测试因初始版本加一失败，改为验证并发仅成功一次且版本只加一后通过。
- N1 通过。新库默认 11 项。迁移记录写入失败时回滚，重试通过。独立验收旧版本请求 409，补买模式、档位保留。PYTHONPATH=src .venv/bin/python /private/tmp/aroma_verify.py 先验证副本，加 local 参数后通过项目迁移器升级本地库，备份 db.sqlite3.20261228T050805540871.bak 与升级前逐表一致。偏好版本 1 到 2，原 8 项及允许补买保留。完整性、重复执行通过，仅偏好与迁移记录变动。
- N2、N3 独立验收通过。临时副本运行 /private/tmp/n1check.HwpQ5O/check.py，姜切丝保留，大蒜默认可共用，用完提示缺口，少量不能共享，归档与生姜别名通过。三项逐个取消后重读准确，取消大蒜后缺货补 7 瓣，有货零补买。
- N3 浏览器通过。Chrome for Testing 146，临时库 /private/tmp/aroma_ui.py，技能 shoot.mjs 访问 127.0.0.1:18769/check。320 首轮初始化未结束即点击，等待初始化后复验通过。320 和 390 均 11 项，三项状态全选、仅取消姜、仅选姜、全选，保存刷新均一致。内容宽等于视口，无横向溢出。截图 /private/tmp/aromatics-{320,390}.png。未改 H5 文件。
