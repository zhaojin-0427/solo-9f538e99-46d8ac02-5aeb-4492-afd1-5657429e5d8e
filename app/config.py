# -*- coding: utf-8 -*-
"""手摇八音盒排孔网页 —— 固定规格与运行配置。

样例纸带（纸样）规格：
- 32 列，列号 1..32，每列对应一拍（原拍位 = 列号）
- 自然音行：C4 D4 E4 F4 G4 A4 B4 | C5 D5 E5 F5 G5 A5 B5 | C6（共 15 行）
- 同一行相邻两孔的列号至少相差 2（逐孔音梳的机械约束）

物理打印尺寸默认按常见 20 音手摇八音盒纸带取 PITCH_MM = 6mm；
若实物纸样格距不同，只需改这一处常量，打印页全部使用毫米绝对尺寸。
"""
import os

# ---- 纸带几何 ----
COLS = 32
# 自然音行：C4 到 C6（只含白键自然音，不含升降半音）
PITCHES = (
    "C4", "D4", "E4", "F4", "G4", "A4", "B4",
    "C5", "D5", "E5", "F5", "G5", "A5", "B5",
    "C6",
)
PITCH_SET = frozenset(PITCHES)
LOWEST_PITCH = PITCHES[0]          # C4
HIGHEST_PITCH = PITCHES[-1]        # C6

# 每个音符可占用的列偏移：留在原列(0) 或后移一列(1)
SHIFT_CHOICES = (0, 1)

# 同一行两孔最小列号差
MIN_COL_GAP_SAME_ROW = 2

# ---- 摇速卡（固定总时长计时）规格 ----
# 32 列之间共有 31 个“走列步”：第 i 步 = 第 i 列 -> 第 i+1 列（i=1..31）。
# 第 j 列响拍时刻 = 前 j-1 步用时之和，因此第 1 列时刻为 0、第 32 列时刻恰为总用时。
SPEED_STEPS = COLS - 1
# 每步用时的硬范围（毫秒，整数）
STEP_TIME_MIN_MS = 100
STEP_TIME_MAX_MS = 3000
# 前端为新出现的有孔音行预填的最短回位时间（毫秒，上机前按音齿实测修改）
DEFAULT_RETURN_MS = 200
# 计时试算的候选速率枚举上限保护（正常规模远触不到）
SPEED_RATE_SCAN_CAP = 100_000

# 录入上限
MAX_NOTES = 16
MAX_BEAT = COLS                    # 原拍位 1..32

# ---- 打印尺寸（毫米，原尺寸打印用）----
PITCH_MM = 6.0                     # 样例格距（列间距/行间距），按实物测量后可改
HOLE_DIAMETER_MM = 3.2             # 打孔直径，按冲子实物可改
ALIGN_LEADER_MM = PITCH_MM         # 进纸端对齐线到第 1 列的距离 = 一个格距
ROW_COUNT = len(PITCHES)

# ---- 求解安全上限（16 音符正常规模永远到不了，仅做兜底）----
SEARCH_NODE_CAP = 200_000

# ---- 运行配置 ----
DB_PATH = os.environ.get("MUSICBOX_DB", "/data/musicbox.db")


class Config:
    DATABASE = DB_PATH
    JSON_AS_ASCII = False
