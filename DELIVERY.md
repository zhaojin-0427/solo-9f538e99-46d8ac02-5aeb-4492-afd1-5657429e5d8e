# 交付报告：手摇八音盒排孔台 —— 摇速卡与逐列跟拍

- 日期：2026-12-05
- 分支：`main`（基线提交 `593bd02 GSB solo-baseline-… initial: platform archive` 之上的工作区改动）
- 交付形态：Docker Compose 单服务 Flask 应用，入口仍是排孔台首页 `http://localhost:8000/`
- 本次任务：在既有“32 列 × 15 音行排孔台”上新增**摇速卡计时试算 + 跟拍**闭环，并完成跨段回位、实孔更正的自测

---

## 一、需求逐条对照（完成内容）

| # | 需求原文要点 | 落地位置 | 状态 |
| --- | --- | --- | --- |
| 1 | 在排孔台选一条**已点记实孔**的纸带 | 顶部纸带下拉（含实孔数/方案标志）；②网格点记实孔原样入库；④面板直接消费 `actual_holes`；另加“载入演示场景”一键造数 | 完成 |
| 2 | 填第 1 列→第 32 列总用时、走一列用时上下限、各有孔音行最短回位时间，单位 ms | ④面板三个数字输入 + 按当前实孔**自动列出每个有孔音行**的回位输入（默认 200ms） | 完成 |
| 3 | 每步用时在所填范围内、为 100～3000 整数、加起来正好等于总用时 | `app/speed.py`：有效域取用户区间与 `[100,3000]` 交集；31 个列间步；匀速 `31d=T`，换速 `(c-1)a+(32-c)b=T`；枚举整数速率并校验求和 | 完成（有单测+独立复核器） |
| 4 | 可始终匀速，或在**勾选的空列**中挑一列换速，换速从该列→下一列那一步开始 | 32 个候选格：有孔列/第 32 列禁用，空列可勾选；求解器先试匀速，再按候选升序选 c；第 c 步（c→c+1）起用新速率 b | 完成 |
| 5 | 按实孔算一张摇速卡；同一音齿两次相邻过孔留足回位；跨换速点也要算 | 对每个有孔行的相邻孔对计算间隔 `Σ steps[x-1:y-1]`，跨 c 拆 `na·a+nb·b` 与 `return_ms[p]` 比较；卡片回位表逐对展示间隔/要求/跨段标记 | 完成 |
| 6 | 卡上标明每段每列用时和换速列 | 卡片“分段每列用时表”（段名、覆盖列、步数、**每列 ms**、段用时）+ 徽章/尺上 `⇄` 换速列标记 + 逐列响拍时刻尺 | 完成 |
| 7 | 跟拍逐列响节拍并高亮当前列，空列也照走 | `app.js` 播放器：32 个列事件按步长毫秒链式调度；WebAudio 每列节拍音（换速列/首列重音），有孔列另奏音高（可关）；跟拍尺与②网格列头/15 个单元格同步高亮并横向跟随；空列照常 | 完成（jsdom 验证推进） |
| 8 | 点跟拍前按最新实孔复核；不合用收起原卡并提示重算 | `POST /api/tapes/<id>/speed-cards/<card_id>/verify` 用库内最新实孔 + 留档参数走独立 `verify_card`；前端 `onFollowClick` 先复核，`usable=false` 即 `collapseSpeedCard(..., "err")` 并显示中文原因 | 完成（HTTP+DOM 双实测） |
| 9 | 改了输入或试算无解，都要停下旧节拍并收起旧卡 | 三个计时输入/回位输入/候选勾选的 `input/click` 即触发 `collapseSpeedCard`（清定时器、去高亮、隐卡、禁跟拍、琥珀提示）；试算无解时 `stopPlayback()` + 隐藏旧卡 + 红色无解横幅 | 完成 |
| 10 | 无解时给出提示 | 求解器返回 `reason`（中文，含具体音行/列/间隔/要求）与 `blockers` 结构化明细；前端渲染原因、阻断清单与调整建议；API 业务无解返回 200+`feasible:false`，非法输入 400 | 完成 |
| 11 | 用 Docker Compose 启动，从排孔台演示 | `docker-compose.yml`/`Dockerfile` 沿用并核对；新增 `.dockerignore`；页面即排孔台，④面板内置演示按钮与自动试算，形成“启动→选带/载入演示→试算→跟拍→更正→复核”演示脚本 | 配置完成；本机无 Docker daemon，未实跑（见待补） |
| 12 | 交付前核对改动，自测跨段回位和实孔更正，写清完成内容/实测结果/待补项 | 见第二节改动清单、第三节实测记录、第四节待补项；本文件即交付说明 | 完成 |

## 二、改动清单（相对基线 HEAD `593bd02`）

`git archive HEAD` 导出基线后 `diff -rq` 核对，工作区改动恰好为：

**新增**
- `app/speed.py` —— 摇速卡纯函数求解器：输入规范化/指纹、空列候选审计、匀速与单换速搜索、
  回位约束（含跨段拆分）、确定性首选（匀速优先；候选升序；同 c 取 |a−b| 最小）、
  卡片组装、无解诊断、独立复核器 `verify_card`。
- `tests/test_speed.py` —— 16 个求解器用例，内含**测试侧独立复核器**（不调用求解器校验路径）。
- `tests/test_speed_api.py` —— 5 个 HTTP 全链路用例（演示种子、试算、复核、更正拦截/恢复、400、无解留档）。
- `.dockerignore` —— 排除 `.venv/`、`.git/`、`__pycache__`、`*.db`、`tests/` 等构建上下文噪音。
- `DELIVERY.md` —— 本报告。

**修改**
- `app/config.py` —— 新增 `SPEED_STEPS=31`、`STEP_TIME_MIN_MS=100`、`STEP_TIME_MAX_MS=3000`、
  `DEFAULT_RETURN_MS=200` 等计时常量。
- `app/models.py` —— 新增第 5 张表 `speed_cards`（输入 JSON、实孔指纹、完整卡片 JSON、模式/换速列、留档时间）
  及 `save_speed_card/get_speed_card/get_latest_speed_card`；`CREATE TABLE IF NOT EXISTS` 支持旧卷升级。
- `app/routes.py` —— 新增 `POST /api/tapes/<id>/speed-card`、
  `POST /api/tapes/<id>/speed-cards/<card_id>/verify`、`POST /api/demo/seed`；
  `GET /api/tapes/<id>` 聚合 `speed_card`；演示夹具常量 `DEMO_HOLES/DEMO_SPEED_INPUTS`。
- `app/templates/index.html` —— 新增“④ 摇速卡”整张面板（总用时/上下限/实孔行回位表/32 候选空列格/
  试算·跟拍·停止·演示按钮/反馈与卡区），图例增加“跟拍当前列”，规则速查增加摇速卡条目。
- `app/static/app.js` —— 新增摇速卡状态与渲染、候选/回位面板、试算与收卡失效逻辑、
  服务端复核、WebAudio 节拍/音高、32 列链式调度与双区高亮滚动；原有纸带/曲谱/网格/排孔逻辑保持不变。
- `app/static/app.css` —— 新增摇速卡表单、回位胶囊、候选格、卡片表格、32 列跟拍尺、
  当前列高亮、横幅 warn 态与窄屏响应式样式。
- `README.md` —— 补充摇速卡规格/模型/API/流程/测试/待补项。

未改动：`app/solver.py`（原排孔求解器原样保留）、`app/templates/print.html`、
`tests/test_solver.py`、`tests/test_api.py`、`Dockerfile`、`docker-compose.yml`、
`requirements.txt`、`wsgi.py`。

> 备注：该工作区的 git 索引在交付环境中处于“基线文件全部 staged-deleted + 工作区未跟踪”的归档状态
> （`git ls-files` 为空，HEAD 提交完好）。本次未执行 git add/commit，所有交付物均在工作区；
> 改动核对以上述 `git archive HEAD` 基线树逐文件 diff 为准。

## 三、实测结果（全部为本机真实执行）

### 1. 自动化测试：36/36 通过

命令（venv：Python 3.11.2 + Flask 3.1.3）：

```bash
.venv/bin/python -m unittest discover -s tests -v
# Ran 36 tests in 0.27s — OK
```

构成：原 `test_solver.py` 12 例 + 原 `test_api.py` 3 例（**零回归**）；
新增 `test_speed.py` 16 例 + `test_speed_api.py` 5 例。

题目点名的两项自测均有专门用例且通过：

- **跨段回位**：`test_cross_segment_return_is_sum_of_two_rates`
  构造 G5 第 11、13 列孔对、换速列 c=12（空列），断言该对 `crosses_change=true`、
  分段步数 `(1,1)`、间隔 `= a+b` 且 ≥ 回位 900ms，并经测试内独立复核器与 `verify_card` 双重认可；
  `test_demo_scenario_cross_segment_card` 校验演示夹具中 C5 旧段、G5 跨段、E5 新段三类约束同时成立。
- **实孔更正**：`test_verify_detects_new_tight_hole_after_correction` 先算卡 →
  在换速空列第 12 列补记 G5（形成 11→12、12→13 两个更紧相邻对且换速列变有孔）→
  `verify_card` 返回 `usable=false` 且原因同时包含“换速列…已有孔”和“G5…不足最短回位” →
  用更正后实孔原参试算无解 → 撤销补孔后原卡复核恢复 `usable=true`。
  API 层 `test_verify_fails_after_hole_correction_then_restores` 在 Flask test client 上复现同一闭环。

其余覆盖：匀速首选与整除要求、用户区间与 100–3000 硬限交集、候选列必须为空/末列拒绝、
总用时包络无解、回位要求超过单步上限无解、非整数/下限>上限/非法音高/非法孔位 400、
多候选确定性、删孔后卡仍合用、单孔行列出。

### 2. 真实 gunicorn HTTP 端到端：23/23 通过

用与 Dockerfile 完全相同的启动命令（仅绑定地址改本机回环、库用临时文件）：

```bash
MUSICBOX_DB=/tmp/musicbox_final.db \
  .venv/bin/gunicorn --bind 127.0.0.1:8012 --workers 2 --timeout 60 "app:create_app()"
# GET /healthz -> {"status":"ok"}
BASE=http://127.0.0.1:8012 .venv/bin/python /tmp/speed_scratch/live_e2e.py
# ==== ALL PASS ====（23 项）
```

实测关键数值（演示场景，确定性求解器结果，单元测试与多次 HTTP/DOM 运行一致）：

- 输入：`T=12750ms`，每列 `[150,1200]ms`，回位 `C5=200 / G5=700 / E5=480 / C6=300`，候选 `[12]`。
- 匀速试算失败原因：`12750 不能被 31 整除`（且即便整除，C5/E5/G5 回位也会约束速率）。
- 卡片：**换速列第 12 列**；前段（第 1–11 步）`a=270ms` × 11 = 2970ms；
  后段（第 12–31 步）`b=489ms` × 20 = 9780ms；`2970+9780=12750`，32 个响拍时刻末值 = 12750。
  （速率对在所有可行整数对中按“两段差最小”确定性选出。）
- 回位核对：C5 第 5→6 列间隔 270 ≥ 200；**G5 第 11→13 列跨换速，间隔 270+489=759 ≥ 700**；
  E5 第 13→14 列间隔 489 ≥ 480；C6 第 20 列单孔无相邻对。
- HTTP 闭环另验证：演示种子 201、试算 200、复核 `usable=true/holes_changed=false`；
  服务端补第 12 列 G5 后复核 `usable=false/holes_changed=true` 且原因含 `12` 与 `G5`；
  更正后原参试算 `feasible=false` 且有中文原因；删除更正孔后原卡复核恢复；非法总用时 400；
  `GET /api/tapes/<id>` 聚合含最新 `speed_card`（无解留档也可读回）。

### 3. jsdom 真实页面交互冒烟：36/36 通过

在仓库外 `/tmp/fe-jsdom` 安装 jsdom 26，以 `JSDOM.fromURL("http://127.0.0.1:8012/",
{runScripts:"dangerously", resources:"usable"})` 加载真实模板与 `app.js`
（注入 Node fetch 与服务端通信；WebAudio 在 jsdom 中不存在，代码有守卫），
脚本 `/tmp/fe-jsdom/frontend_smoke.js` 模拟完整用户路径，结果 `FRONTEND SMOKE ALL PASS`：

- 启动渲染 32 候选格 + 480 网格单元格，卡区收起、回位区占位文案正确；
- 点“载入演示场景”后自动试算：换速徽章、第 12 列标注、32 尺芯片、
  分段+回位表共 5 行、跨换速标记、4 个回位输入行（C5,E5,G5,C6）、候选 12 勾选、有孔列禁用；
- 点“跟拍”约 1.6s 后尺上 `playing` 列推进到第 4 列以后（首段 270ms/步的链式定时器生效），
  ②网格当前列恰有 15 个单元格加 `col-active`、列头 1 个高亮，进度文案为
  `跟拍中：第 N / 32 列 · 本列响拍时刻 … ms`，按钮态正确；
- 点“停止”后高亮与定时器清除、按钮态恢复；
- 修改总用时触发 input → 旧卡立即收起、琥珀“请重新试算”提示、跟拍禁用；改回后重新试算恢复卡；
- 用 Node fetch **绕过页面**在服务端给第 12 列补 G5，再点页面“跟拍”→
  复核请求返回不合用 → 页面红色“复核未通过…原摇速卡已收起”、卡区隐藏、跟拍禁用；
- 随后点“试算”（候选 12 已被前端按最新实孔剔除）→ 红色“无解提示”横幅出现且卡区保持收起。

`node --check app/static/app.js` 通过；`python -m compileall app tests` 通过；
`docker-compose.yml` 经 PyYAML 解析结构正确（服务、端口 8000、卷、healthcheck 命令齐全）。

### 4. 未执行的验证（环境限制，如实说明）

- 本沙箱**没有 docker / docker compose 可执行文件，也没有 Docker daemon 与 `/var/run/docker.sock`**，
  当前用户为非 root（uid 1000）且无 sudo，因此未能实跑 `docker compose up --build`。
  已用容器内同一 gunicorn 命令在 venv 中实跑并完成上述全部 HTTP/DOM 验证；
  Dockerfile（python:3.11-slim + pip 安装 requirements + `COPY app ./app` + gunicorn 工厂 CMD）
  与 compose（端口、`MUSICBOX_DB=/data/musicbox.db`、命名卷、healthz）已逐项核对，
  新增模块纯标准库、无新依赖，新表由启动时 `CREATE TABLE IF NOT EXISTS` 建立。

## 四、待补项 / 后续建议

1. **在有 Docker 的环境执行最终交付确认**：`docker compose up --build -d`，
   打开 `http://localhost:8000`，点“载入演示场景”走一遍试算→跟拍→（在网格上补/撤一个孔）
   看复核拦截与重算；并 `docker compose logs` 确认无异常。这是本环境唯一未能执行的交付动作。
2. **真机浏览器音频/布局人工验收**：jsdom 验证了调度、高亮与网络闭环，但听不到 WebAudio 节拍；
   建议在 Chrome/Edge 桌面端确认节拍音量、实孔音高听感与 AudioContext 自动播放策略
   （已在“跟拍”点击手势内创建/恢复上下文），并目检 32 列尺与网格横向滚动跟随。
3. **物理参数校准**：演示默认值（总时长 12750ms、回位 200/480/700ms、格距 6mm、孔直径 3.2mm）
   是为展示跨段约束构造的算例/经验值；上真机前应实测音齿回位时间与纸样格距，
   在页面填入真实回位值或改 `app/config.py` 默认值。
4. 若评测/使用需要固定 API 契约或前端构建，可再把 `speed.py` 的请求/响应 schema 固化为
   OpenAPI 或加前端构建；当前为与既有应用一致的原生 JS + JSON API 风格。
5. 沿用基线已知边界：无账号鉴权（车间内网单用户定位）、未做移动端适配、不支持半音音行。

## 五、快速复现实验命令

```bash
cd /workspace
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python -m unittest discover -s tests -v          # 36 tests OK

MUSICBOX_DB=/tmp/m.db gunicorn --bind 127.0.0.1:8012 --workers 2 --timeout 60 \
  "app:create_app()" &
# 浏览器打开 http://127.0.0.1:8012/ ，在④面板点“载入演示场景（跨段回位 + 实孔更正）”
# 或：
BASE=http://127.0.0.1:8012 python /tmp/speed_scratch/live_e2e.py
```

Docker 方式（待 Docker 环境）：

```bash
docker compose up --build -d && open http://localhost:8000
```
