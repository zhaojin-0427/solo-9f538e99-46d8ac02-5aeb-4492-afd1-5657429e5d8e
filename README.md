# 手摇八音盒排孔网页

给 20 音手摇八音盒纸样用的 Flask 排孔台：录入曲谱、在 32 列网格上点记实孔（误打也照录）、
按机械约束自动排孔，并生成按样例格距原尺寸打印的“补打纸样”。数据全部存 SQLite。

## 一、纸带规格（固定）

| 项目 | 规格 |
| --- | --- |
| 列数 | 32 列，列号 1–32，每列一拍 |
| 音行 | C4–C6 自然音共 15 行（C4 D4 E4 F4 G4 A4 B4 / C5…B5 / C6），无升降半音 |
| 音符数 | 一条纸带最多录入 16 个音符 |
| 每音孔位 | 一音一孔，只能在原拍列 或 原拍列+1（后移一列） |
| 同拍规则 | 同拍音符共享同一个移位量（一起移）；不同拍严格保持先后（列号严格递增） |
| 同行孔距 | 同一音行任意两孔列号差 ≥ 2 |
| 降八度 | 录入时勾选的音允许降一个八度（如 C5→C4），不低于 C4 |
| 续排 | 每个实孔都必须配给一个音符；配不上即判定无解 |
| 打印 | 按样例格距 `PITCH_MM=6mm` 原尺寸输出，带进纸端对齐线，只标待打孔 |

## 二、目录结构

```
app/
  config.py          # 纸带几何、打印毫米尺寸、上限等常量
  solver.py          # 排孔约束求解器（按拍组回溯，确定性首选解）
  models.py          # SQLite 存储层（4 张表）
  routes.py          # 页面 + JSON API
  __init__.py        # 应用工厂 create_app()
  templates/         # index.html 排孔台、print.html 补打纸样
  static/            # app.css / app.js（原生 JS，无前端构建）
tests/               # unittest：求解器 12 例 + 全链路 API 3 例
Dockerfile           # python:3.11-slim + gunicorn
docker-compose.yml   # 一条服务，命名卷 musicbox-data 持久化 /data
wsgi.py              # 本地直跑入口（容器内用 gunicorn 工厂）
```

## 三、启动

### Docker Compose（交付方式）

```bash
docker compose up --build -d
# 浏览器打开 http://localhost:8000
docker compose logs -f
docker compose down          # 保留数据卷；加 -v 连数据一起删
```

SQLite 文件固定在容器内 `/data/musicbox.db`，由命名卷 `musicbox-data` 持久化。

### 本机无 Docker 时

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python wsgi.py               # http://localhost:8000，库文件默认 /data/musicbox.db
MUSICBOX_DB=./musicbox.db python wsgi.py   # 可自定义库路径
```

## 四、使用流程

1. **新建纸带**（顶部），在“① 录入曲谱”逐行填原拍位（1–32）、音高，勾选可降八度的音，保存。
2. 在“② 32×15 网格”上**单击格点记实孔**，再点一次可撤销；误打的孔同样入库，后端不做对错判断。
3. 点“开始排孔”。可行时“③ 预览”逐音符列出**实际拍位、实际音高、是否降八度、配对实孔还是待打孔**；
   不可行时给出中文原因。
4. 点“补打纸样 / 打印”：浏览器打印对话框选 **A4 横向、缩放 100%（实际大小）**。
   页面只标待打孔（红色虚线圆），已有实孔不重画；红色粗线为**进纸端对齐线**，与纸带前缘重合后补打。
5. 无解时打印页自动撤下所有待打孔标记并提示“纸样已撤下”，实孔数据原样保留，可撤销问题孔后重排。

## 五、求解器要点（`app/solver.py`）

- 按拍分组：同拍音符组成一个拍组，组内共享移位 0/1，天然满足“同拍一起移”。
- 回溯顺序：拍组从左到右，移位先试 0 再试 1，音高先试原音高再试降八度，
  因此返回的是**移位最少、降八度最少**的确定性首选解。
- 孔距检查同时覆盖“已放音符孔”和“尚未配对的实孔”；音符配对实孔允许同格落点。
- 实孔先做两道预检：① 实孔彼此同行孔距 <2 直接无解；② 实孔没有任何音符理论可达时提前无解。
- 终点条件：所有实孔均被配走（`remaining_holes` 为空），保证续排时一个实孔都不漏。

## 六、数据模型（SQLite）

`tapes`（纸带主表，记录最近一次求解结论）、`score_notes`（曲谱）、
`actual_holes`（实孔，同格重复点记幂等）、`plans`（每次求解结果留档，含无解记录）。

## 七、测试

```bash
python -m unittest discover -s tests -v
```

求解器测试内置独立复核器，对每个可行解重新校验全部机械约束（不依赖求解器自身代码路径）。

## 八、待补项 / 已知边界

- 本机环境没有 Docker daemon，容器构建未在本机实跑；Dockerfile/compose 已用 gunicorn 同命令冒烟验证，
  待有 Docker 的环境执行 `docker compose up --build` 做最终确认。
- `PITCH_MM=6mm`、`HOLE_DIAMETER_MM=3.2mm` 是常见 20 音盒的经验值，上真机前需用实物纸带测量后
  在 `app/config.py` 校准；打印效果依赖浏览器严格按 100% 输出，未做打印机校准补偿。
- 未加账号/鉴权，定位为车间内网单用户工具；如需多人使用要补登录与操作审计。
- 前端无构建步骤、未做移动端适配，建议在桌面浏览器使用。
- 半音（升降号）纸样不在本规格内；若后续换 30 音音梳需扩展 `PITCHES` 与网格。
