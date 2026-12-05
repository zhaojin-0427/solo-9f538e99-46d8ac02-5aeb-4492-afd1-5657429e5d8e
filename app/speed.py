# -*- coding: utf-8 -*-
"""摇速卡计时求解器（纯函数，不依赖 Flask / SQLite）。

任务规格（需求原文逐条落地）
--------------------------
演出给八音盒留了固定时长。摇手在排孔台选一条已点记实孔的纸带，填写：
  * 从第 1 列到第 32 列的总用时 total_ms（毫秒）；
  * 走一列的用时下限 / 上限 min_step_ms / max_step_ms（毫秒）；
  * 每个“有孔音行”的最短回位时间 return_ms[pitch]（毫秒）。

计时模型
~~~~~~~~
1. 纸带共 32 列。相邻两列之间是一个“走列步”：第 i 步即第 i 列 -> 第 i+1 列，
   i = 1..31，共 ``SPEED_STEPS = 31`` 步。第 j 列的响拍时刻
   ``beat_times[j-1] = sum(steps[0..j-2])``，故第 1 列时刻为 0，
   第 32 列时刻恰为总用时 T —— 即“从第 1 列到第 32 列的总用时”。
2. 每步用时 d_i 必须是整数，且同时满足：
     用户下限 <= d_i <= 用户上限 与 100 <= d_i <= 3000。
   所有步用时之和恰好等于 T。
3. 两种速度方案：
   a. 始终匀速：d_1 = ... = d_31 = d，要求 31*d = T 且 d 在有效范围内。
   b. 单段换速：在用户勾选的“空列”候选中挑一列 c 作为换速列。
      换速“从该列到下一列这一步开始”，即第 c 步（c -> c+1）起用新速：
        - 第 1..c-1 步（换速前段）每步 a ms；
        - 第 c..31 步（换速后段）每步 b ms；
      合计 ``(c-1)*a + (32-c)*b = T``。
      c=1 时前段 0 步，退化为全程同速；c=32 没有“到下一列”的步，不合法。
4. 回位约束：同一音行（同一音齿）两次相邻过孔位于列 x < y，
   两次过孔的时间间隔为 ``sum(d_x .. d_{y-1})``，必须 >= 该音行最短回位时间。
   若区间跨过换速点 c（同时包含 a 步与 b 步），按两段分别求和 —— 跨换速点同样校验。
5. 求解器返回确定性首选卡：先试匀速；匀速不可行时，候选换速列按列号升序，
   每个 c 在全部整数速率对中选“两段速率差最小（最平顺）、再取较小 a”的可行对，
   第一个存在可行对的 c 即中选。无解时返回中文原因与结构化阻断明细。

输出（可行）见 ``solve_speed_card`` 返回 dict；``verify_card`` 是不依赖
求解搜索路径的独立复核器，供“点跟拍前按最新实孔复核”和单元测试使用。
"""
import hashlib
import json

from . import config


class SpeedInputError(ValueError):
    """计时输入本身非法（区别于“输入合法但试算无解”）。"""


# ---------------------------------------------------------------- 输入整理

def as_int(value, name):
    """把 JSON 里的整数 / 整值浮点 / 数字字符串规范化为 int；否则报错。"""
    if isinstance(value, bool):
        raise SpeedInputError(f"{name} 必须是整数毫秒")
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        s = value.strip()
        if s.lstrip("+-").isdigit():
            return int(s)
    raise SpeedInputError(f"{name} 必须是整数毫秒（收到 {value!r}）")


def holes_fingerprint(holes):
    """实孔集合的稳定指纹（去重、排序后 SHA-256 前 16 位）。

    接受 [{"col","pitch"}, ...] 或规范化后的 [(col, pitch), ...]。
    """
    pairs = set()
    for h in holes:
        if isinstance(h, dict):
            pairs.add((int(h["col"]), h["pitch"]))
        else:
            pairs.add((int(h[0]), h[1]))
    uniq = sorted(pairs)
    raw = json.dumps(uniq, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def normalize_holes(holes):
    """去重并校验实孔，返回排序后的 [(col, pitch), ...]。"""
    if not isinstance(holes, (list, tuple)):
        raise SpeedInputError("holes 必须是数组")
    uniq = set()
    for h in holes:
        if not isinstance(h, dict):
            raise SpeedInputError(f"实孔格式错误：{h!r}")
        col = as_int(h.get("col"), "实孔列号")
        pitch = h.get("pitch")
        if not (1 <= col <= config.COLS):
            raise SpeedInputError(f"实孔列号 {col} 超出 1..{config.COLS}")
        if pitch not in config.PITCH_SET:
            raise SpeedInputError(f"实孔音高 {pitch!r} 不在 C4..C6 自然音行内")
        uniq.add((col, pitch))
    return sorted(uniq)


def build_row_map(hole_pairs):
    """{pitch: [col, ... 升序]}，只保留有孔音行（按 config.PITCHES 顺序输出）。"""
    rows = {p: [] for p in config.PITCHES}
    for col, pitch in hole_pairs:
        rows[pitch].append(col)
    for p in rows:
        rows[p].sort()
    return {p: cols for p, cols in rows.items() if cols}


def adjacent_pairs(row_map):
    """每个有孔音行的相邻过孔对：[{pitch, a, b, span}]（a<b 为列号）。"""
    pairs = []
    for pitch, cols in row_map.items():
        for a, b in zip(cols, cols[1:]):
            pairs.append({"pitch": pitch, "a": a, "b": b, "span": b - a})
    return pairs


def normalize_return_ms(return_ms, row_map):
    """校验并补全各行回位时间；未显式给出的有孔行按 0（不额外约束）处理。"""
    if return_ms is None:
        return {p: 0 for p in row_map}
    if not isinstance(return_ms, dict):
        raise SpeedInputError("return_ms 必须是 {音高: 毫秒} 对象")
    out = {}
    for pitch, value in return_ms.items():
        if pitch not in config.PITCH_SET:
            raise SpeedInputError(f"回位时间对应音行 {pitch!r} 不在自然音行内")
        r = as_int(value, f"{pitch} 行最短回位时间")
        if r < 0:
            raise SpeedInputError(f"{pitch} 行最短回位时间不能为负数")
        out[pitch] = r
    for pitch in row_map:
        out.setdefault(pitch, 0)
    return out


def normalize_candidates(change_columns, hole_pairs):
    """规范化候选换速列。

    返回 (candidates, audit)：
    - candidates: 去重升序、物理上可作换速点的列（1..31；且该列当前为空列）；
    - audit: 每个原始候选的核对结论（含被排除原因），供卡片/提示展示。
    """
    if change_columns is None:
        change_columns = []
    if not isinstance(change_columns, (list, tuple)):
        raise SpeedInputError("change_columns 必须是列号数组")
    occupied_cols = {col for col, _ in hole_pairs}
    audit = []
    seen = set()
    candidates = []
    for raw in change_columns:
        c = as_int(raw, "换速候选列号")
        if c in seen:
            continue
        seen.add(c)
        item = {"change_col": c, "usable": False, "reason": None}
        if not (1 <= c <= config.COLS):
            item["reason"] = f"第 {c} 列超出 1..{config.COLS}"
        elif c == config.COLS:
            item["reason"] = f"第 {config.COLS} 列是末列，没有“到下一列”的步，不能换速"
        elif c in occupied_cols:
            item["reason"] = f"第 {c} 列已有实孔，换速列只能选勾选的空列"
        else:
            item["usable"] = True
            candidates.append(c)
        audit.append(item)
    candidates.sort()
    return candidates, audit


def effective_bounds(min_step_ms, max_step_ms):
    """用户上下限与硬范围 [100,3000] 取交集；返回 (lo, hi, raw_min, raw_max)。"""
    raw_min = as_int(min_step_ms, "走一列用时下限")
    raw_max = as_int(max_step_ms, "走一列用时上限")
    if raw_min > raw_max:
        raise SpeedInputError(
            f"走一列用时下限 {raw_min}ms 大于上限 {raw_max}ms"
        )
    lo = max(config.STEP_TIME_MIN_MS, raw_min)
    hi = min(config.STEP_TIME_MAX_MS, raw_max)
    return lo, hi, raw_min, raw_max


# ---------------------------------------------------------------- 时间轴

def steps_for_mode(mode, change_col, rate_a, rate_b):
    """按方案生成 31 个步用时（0-based 列表，steps[i-1] 为第 i 步）。"""
    n = config.SPEED_STEPS
    if mode == "constant":
        return [rate_a] * n
    c = change_col
    # 第 i 步（1-based）：i < c 属换速前段用 a；i >= c 属换速后段用 b
    return [rate_a if i < c else rate_b for i in range(1, n + 1)]


def beat_times(steps):
    """32 个列响拍时刻：第 j 列 = 前 j-1 步之和。"""
    out = [0]
    acc = 0
    for d in steps:
        acc += d
        out.append(acc)
    return out


def pair_gap_ms(pair, steps):
    """相邻过孔对 (a,b) 的实际时间间隔 = 第 a..b-1 步之和。"""
    return sum(steps[pair["a"] - 1:pair["b"] - 1])


def pair_segment_split(pair, c):
    """跨换速点时把孔距步数拆成 (前段 a 步数, 后段 b 步数)。

    孔对覆盖第 a..b-1 步；换速后段从第 c 步开始。
    """
    if c is None:
        return pair["span"], 0
    old_steps = max(0, min(pair["b"] - 1, c - 1) - pair["a"] + 1)
    old_steps = max(0, min(old_steps, pair["span"]))
    return old_steps, pair["span"] - old_steps


def check_row_constraints(pairs, steps, return_ms, change_col=None, rate_a=None, rate_b=None):
    """逐对复核回位约束，返回 (row_checks, violations)。"""
    row_checks = {}
    violations = []
    for p in pairs:
        pitch = p["pitch"]
        required = int(return_ms.get(pitch, 0))
        gap = pair_gap_ms(p, steps)
        crosses = False
        na = nb = 0
        if change_col is not None and rate_a is not None and rate_b is not None:
            na, nb = pair_segment_split(p, change_col)
            crosses = na > 0 and nb > 0
        ok = gap >= required
        item = {
            "col_a": p["a"],
            "col_b": p["b"],
            "gap_ms": gap,
            "required_ms": required,
            "ok": ok,
            "crosses_change": crosses,
            "old_segment_steps": na,
            "new_segment_steps": nb,
        }
        row_checks.setdefault(pitch, []).append(item)
        if not ok:
            violations.append({
                "pitch": pitch, "col_a": p["a"], "col_b": p["b"],
                "gap_ms": gap, "required_ms": required,
                "deficit_ms": required - gap,
                "crosses_change": crosses,
            })
    return row_checks, violations


# ---------------------------------------------------------------- 速率搜索

def _find_change_rates(c, total_ms, lo, hi, pairs, return_ms):
    """为换速列 c 找一组满足等式与回位约束的整数 (a,b)。

    枚举前段速率 a（范围至多 2901），由等式派生 b；在所有可行对中选
    |a-b| 最小（换速最平顺）、其次 a 较小的确定性首选。
    返回 {"rate_a","rate_b"} 或 None。
    """
    n1 = c - 1                 # 前段步数（c=1 时为 0）
    n2 = config.SPEED_STEPS - n1   # = 32-c
    if n2 <= 0:
        return None

    def constraints_ok(a, b):
        steps = steps_for_mode("change", c, a, b)
        _, violations = check_row_constraints(pairs, steps, return_ms, c, a, b)
        return not violations

    best = None  # (平滑度, a, b)
    for a in range(lo, hi + 1):
        if n1 == 0:
            # c=1：前段没有步，等式只约束 b；a 取与 b 相同（卡片上前段为 0 步）
            if total_ms % n2 != 0:
                continue
            b = total_ms // n2
            if not (lo <= b <= hi):
                continue
            a = b
            if not constraints_ok(a, b):
                continue
            key = (0, a, b)
            if best is None or key < best[0]:
                best = (key, a, b)
            break  # a 无实际意义，一组即可
        rem = total_ms - n1 * a
        if rem % n2 != 0:
            continue
        b = rem // n2
        if not (lo <= b <= hi):
            continue
        if not constraints_ok(a, b):
            continue
        key = (abs(a - b), a, b)
        if best is None or key < best[0]:
            best = (key, a, b)
    return {"rate_a": best[1], "rate_b": best[2]} if best else None


def _constant_rates(total_ms, lo, hi):
    """匀速速率；T 不能被 31 整除或速率越界则返回 (None, reason)。"""
    n = config.SPEED_STEPS
    if total_ms % n != 0:
        return None, f"匀速要求 31 个步用时完全相同，总用时 {total_ms}ms 不能被 31 整除"
    d = total_ms // n
    if not (lo <= d <= hi):
        return None, f"匀速每列 {d}ms 不在有效范围 [{lo}, {hi}]ms 内"
    return d, None


def _build_card(*, feasible, mode, change_col, rate_a, rate_b, total_ms,
                lo, hi, raw_min, raw_max, row_map, pairs, return_ms,
                hole_pairs, candidates_audit, constant_trial, candidate_trials,
                reason=None, blockers=None):
    """组装对外卡片结构（可行/不可行共用）。"""
    if mode == "constant":
        steps = steps_for_mode("constant", None, rate_a, rate_a)
        seg_specs = [{
            "segment": 1,
            "name": "全程匀速",
            "col_from": 1,
            "col_to": config.COLS,
            "change_col": None,
            "step_index_from": 1,
            "step_index_to": config.SPEED_STEPS,
            "step_count": config.SPEED_STEPS,
            "step_ms": rate_a,
            "duration_ms": config.SPEED_STEPS * rate_a,
        }]
    elif mode == "change":
        c = change_col
        steps = steps_for_mode("change", c, rate_a, rate_b)
        seg_specs = []
        if c - 1 > 0:
            seg_specs.append({
                "segment": 1,
                "name": "换速前段（原速）",
                "col_from": 1,
                "col_to": c,                 # 第 c 列响拍仍在原速段末尾
                "change_col": c,
                "step_index_from": 1,
                "step_index_to": c - 1,
                "step_count": c - 1,
                "step_ms": rate_a,
                "duration_ms": (c - 1) * rate_a,
            })
        seg_specs.append({
            "segment": len(seg_specs) + 1,
            "name": "换速后段（新速，自第 %d 列→第 %d 列这一步起）" % (c, c + 1),
            "col_from": c,
            "col_to": config.COLS,
            "change_col": c,
            "step_index_from": c,
            "step_index_to": config.SPEED_STEPS,
            "step_count": config.SPEED_STEPS - c + 1,
            "step_ms": rate_b,
            "duration_ms": (config.SPEED_STEPS - c + 1) * rate_b,
        })
    else:
        steps = []
        seg_specs = []

    beats = beat_times(steps) if steps else []
    col_holes = {c: [] for c in range(1, config.COLS + 1)}
    for col, pitch in hole_pairs:
        col_holes[col].append(pitch)

    columns = []
    for j in range(1, config.COLS + 1):
        d_after = steps[j - 1] if j - 1 < len(steps) else None
        if mode == "constant":
            seg_no = 1
        elif mode == "change":
            if change_col == 1:
                seg_no = 1   # c=1 时只有“新速段”，段号在 segments 中重编为 1
            elif j <= config.SPEED_STEPS:
                # 第 j 列之后的第 j 步：j<c 属前段(a)，j>=c 属后段(b)
                seg_no = 1 if j < change_col else 2
            else:
                seg_no = 2   # 第 32 列是末列，时刻由全部步累计，落在后段
        else:
            seg_no = None
        columns.append({
            "col": j,
            "beat_ms": beats[j - 1] if beats else None,
            "step_ms_after": d_after,
            "segment": seg_no,
            "holes": sorted(col_holes[j], key=lambda p: config.PITCHES.index(p)),
        })

    row_checks, violations = check_row_constraints(
        pairs, steps, return_ms,
        change_col if mode == "change" else None,
        rate_a if mode == "change" else None,
        rate_b if mode == "change" else None,
    ) if steps else ({}, [])

    return {
        "feasible": feasible,
        "reason": reason,
        "blockers": blockers or [],
        "mode": mode,                      # "constant" | "change" | None
        "change_col": change_col,
        "total_ms": total_ms,
        "steps_count": config.SPEED_STEPS,
        "bounds": {
            "min_step_ms": raw_min,
            "max_step_ms": raw_max,
            "effective_min_ms": lo,
            "effective_max_ms": hi,
            "hard_min_ms": config.STEP_TIME_MIN_MS,
            "hard_max_ms": config.STEP_TIME_MAX_MS,
        },
        "return_ms": {p: int(return_ms.get(p, 0)) for p in row_map},
        "segments": seg_specs,
        "steps_ms": steps,
        "beat_times_ms": beats,
        "columns": columns,
        "rows": [
            {"pitch": p, "cols": row_map[p], "required_return_ms": int(return_ms.get(p, 0))}
            for p in config.PITCHES if p in row_map
        ],
        "row_checks": [
            {"pitch": pitch, "pairs": row_checks[pitch]}
            for pitch in config.PITCHES if pitch in row_checks
        ],
        "violations": violations,
        "constant_trial": constant_trial,
        "candidate_trials": candidate_trials,
        "candidate_audit": candidates_audit,
        "holes_fingerprint": holes_fingerprint(hole_pairs),
        "hole_count": len(hole_pairs),
    }


# ---------------------------------------------------------------- 主入口

def solve_speed_card(holes, total_ms, min_step_ms, max_step_ms,
                     return_ms=None, change_columns=None):
    """按最新实孔试算一张摇速卡。

    参数
    ----
    holes: [{"col": int 1..32, "pitch": str}, ...]  服务端最新实孔（误打也照算）
    total_ms: 第 1 列 -> 第 32 列总用时（整数毫秒）
    min_step_ms / max_step_ms: 走一列用时上下限（整数毫秒）
    return_ms: {pitch: 最短回位毫秒}；缺省的有孔行按 0 约束
    change_columns: 用户勾选的空列候选；[]/None 表示只试全程匀速

    返回卡片 dict（feasible=True/False）。输入非法抛 SpeedInputError，由路由转 400。
    """
    total = as_int(total_ms, "总用时")
    if total <= 0:
        raise SpeedInputError("总用时必须是正整数毫秒")
    lo, hi, raw_min, raw_max = effective_bounds(min_step_ms, max_step_ms)
    hole_pairs = normalize_holes(holes)
    row_map = build_row_map(hole_pairs)
    pairs = adjacent_pairs(row_map)
    return_ms = normalize_return_ms(return_ms, row_map)
    candidates, audit = normalize_candidates(change_columns, hole_pairs)

    n = config.SPEED_STEPS
    envelope_lo = n * lo
    envelope_hi = n * hi

    # ---------- 先试全程匀速（确定性首选） ----------
    constant_trial = {"mode": "constant", "feasible": False, "step_ms": None, "reason": None}
    d, c_reason = _constant_rates(total, lo, hi)
    if d is not None:
        c_steps = steps_for_mode("constant", None, d, d)
        _, c_violations = check_row_constraints(pairs, c_steps, return_ms)
        if not c_violations:
            constant_trial.update({"feasible": True, "step_ms": d, "reason": None})
            return _build_card(
                feasible=True, mode="constant", change_col=None,
                rate_a=d, rate_b=d, total_ms=total, lo=lo, hi=hi,
                raw_min=raw_min, raw_max=raw_max, row_map=row_map, pairs=pairs,
                return_ms=return_ms, hole_pairs=hole_pairs, candidates_audit=audit,
                constant_trial=constant_trial, candidate_trials=[],
            )
        first = c_violations[0]
        constant_trial["reason"] = (
            f"匀速每步 {d}ms；{first['pitch']} 行第 {first['col_a']}→{first['col_b']} 列"
            f"相邻过孔间隔 {first['gap_ms']}ms，短于最短回位 {first['required_ms']}ms"
        )
        constant_trial["violations"] = c_violations
    else:
        constant_trial["reason"] = c_reason

    # ---------- 总用时连“所有步都取有效边界”都凑不出 ----------
    if not (envelope_lo <= total <= envelope_hi):
        reason = (
            f"总用时 {total}ms 无法由 {n} 个走列步在有效每列范围 [{lo}, {hi}]ms 内"
            f"整数凑出：可达总和区间为 [{envelope_lo}, {envelope_hi}]ms"
            f"（用户填写 [{raw_min}, {raw_max}]ms 与硬限 [{config.STEP_TIME_MIN_MS},"
            f"{config.STEP_TIME_MAX_MS}]ms 的交集）"
        )
        return _build_card(
            feasible=False, mode=None, change_col=None, rate_a=None, rate_b=None,
            total_ms=total, lo=lo, hi=hi, raw_min=raw_min, raw_max=raw_max,
            row_map=row_map, pairs=pairs, return_ms=return_ms, hole_pairs=hole_pairs,
            candidates_audit=audit, constant_trial=constant_trial, candidate_trials=[],
            reason=reason,
            blockers=[{"type": "total_envelope", "message": reason}],
        )

    # ---------- 再逐候选换速列搜索 ----------
    candidate_trials = []
    best_infeasible = None   # 用于无解提示：(严重度, trial)
    for c in candidates:
        trial = {"mode": "change", "change_col": c, "feasible": False,
                 "rate_a": None, "rate_b": None, "reason": None}
        rates = _find_change_rates(c, total, lo, hi, pairs, return_ms)
        if rates is None:
            # 区分“等式/范围无解”与“回位无解”：找一组最接近的算术速率看回位缺口
            diag = _diagnose_change(c, total, lo, hi, pairs, return_ms)
            trial["reason"] = diag["reason"]
            trial["blockers"] = diag.get("blockers", [])
            candidate_trials.append(trial)
            if best_infeasible is None or diag["severity"] > best_infeasible[0]:
                best_infeasible = (diag["severity"], trial, diag)
            continue

        a, b = rates["rate_a"], rates["rate_b"]
        trial.update({"feasible": True, "rate_a": a, "rate_b": b, "reason": None})
        candidate_trials.append(trial)
        return _build_card(
            feasible=True, mode="change", change_col=c, rate_a=a, rate_b=b,
            total_ms=total, lo=lo, hi=hi, raw_min=raw_min, raw_max=raw_max,
            row_map=row_map, pairs=pairs, return_ms=return_ms, hole_pairs=hole_pairs,
            candidates_audit=audit, constant_trial=constant_trial,
            candidate_trials=candidate_trials,
        )

    # ---------- 全部方案无解：组织中文提示 ----------
    blockers = [{"type": "constant_return", "message": constant_trial["reason"]}]
    if candidates:
        for t in candidate_trials:
            for bl in t.get("blockers", []):
                blockers.append(bl)
        if best_infeasible is not None:
            _, trial, diag = best_infeasible
            reason = (
                f"试算无解：匀速不可行（{constant_trial['reason']}）；"
                f"勾选的空列候选中，第 {trial['change_col']} 列换速也不可行——{trial['reason']}"
            )
        else:
            reason = (
                f"试算无解：匀速不可行（{constant_trial['reason']}）；"
                f"勾选的候选换速列 {candidates} 均未找到满足回位约束的整数速率"
            )
    else:
        reason = f"试算无解：{constant_trial['reason']}。可勾选空列允许换速，或调整总用时/每列范围/回位时间后重算。"

    return _build_card(
        feasible=False, mode=None, change_col=None, rate_a=None, rate_b=None,
        total_ms=total, lo=lo, hi=hi, raw_min=raw_min, raw_max=raw_max,
        row_map=row_map, pairs=pairs, return_ms=return_ms, hole_pairs=hole_pairs,
        candidates_audit=audit, constant_trial=constant_trial,
        candidate_trials=candidate_trials, reason=reason, blockers=blockers,
    )


def _diagnose_change(c, total, lo, hi, pairs, return_ms):
    """换速列 c 找不到可行速率时的诊断：枚举所有算术可行对，
    取回位缺口最小的一对给出中文原因与结构化阻断。"""
    n1 = c - 1
    n2 = config.SPEED_STEPS - n1
    arithmetic_pairs = []
    if n2 > 0:
        for a in range(lo, hi + 1):
            if n1 == 0:
                if total % n2 == 0:
                    b = total // n2
                    if lo <= b <= hi:
                        arithmetic_pairs.append((b, b))
                break
            rem = total - n1 * a
            if rem % n2 != 0:
                continue
            b = rem // n2
            if lo <= b <= hi:
                arithmetic_pairs.append((a, b))

    if not arithmetic_pairs:
        reason = (
            f"第 {c} 列换速：等式 ({c - 1})*a + ({config.COLS - c})*b = {total} "
            f"在每列 [{lo}, {hi}]ms 的整数范围内没有解"
        )
        return {"severity": 1, "reason": reason,
                "blockers": [{"type": "arithmetic", "change_col": c, "message": reason}]}

    # 选回位总缺口最小的算术对
    best = None
    for a, b in arithmetic_pairs:
        steps = steps_for_mode("change", c, a, b)
        _, violations = check_row_constraints(pairs, steps, return_ms, c, a, b)
        deficit = sum(v["deficit_ms"] for v in violations)
        score = (deficit, abs(a - b), a)
        if best is None or score < best[0]:
            best = (score, a, b, violations)
    _, a, b, violations = best
    blockers = [
        {"type": "return", "change_col": c, "pitch": v["pitch"],
         "col_a": v["col_a"], "col_b": v["col_b"], "gap_ms": v["gap_ms"],
         "required_ms": v["required_ms"], "message":
             f"第 {c} 列换速取 a={a}ms/b={b}ms 时，{v['pitch']} 行第 "
             f"{v['col_a']}→{v['col_b']} 列间隔 {v['gap_ms']}ms < 回位 {v['required_ms']}ms"}
        for v in violations
    ]
    if violations:
        v = violations[0]
        reason = (
            f"第 {c} 列换速：最接近的速率 a={a}ms、b={b}ms 仍不满足回位——"
            f"{v['pitch']} 行第 {v['col_a']}→{v['col_b']} 列相邻过孔间隔 "
            f"{v['gap_ms']}ms，短于最短回位 {v['required_ms']}ms"
            + ("（该间隔跨换速点，按两段之和计算）" if v["crosses_change"] else "")
        )
        severity = 3 + min(v["deficit_ms"], 10 ** 6)
    else:
        # 理论上不会到这里（_find_change_rates 会命中），兜底
        reason = f"第 {c} 列换速未找到可行速率"
        severity = 2
    return {"severity": severity, "reason": reason, "blockers": blockers}


# ---------------------------------------------------------------- 独立复核

def verify_card(card, holes, inputs=None):
    """点跟拍前的独立复核：用“最新实孔”重新校验一张已生成的卡。

    不调用 solve_speed_card 的搜索路径，只按规格重新演算。
    返回 (usable: bool, reasons: list[str])；reasons 为空即合用。
    """
    reasons = []
    if not isinstance(card, dict) or not card.get("feasible"):
        return False, ["摇速卡不存在或试算时即为无解"]

    try:
        hole_pairs = normalize_holes(holes)
    except SpeedInputError as e:
        return False, [f"最新实孔数据非法：{e}"]
    row_map = build_row_map(hole_pairs)
    pairs = adjacent_pairs(row_map)

    total = as_int(card.get("total_ms"), "卡片总用时")
    steps = card.get("steps_ms")
    if not isinstance(steps, list) or len(steps) != config.SPEED_STEPS:
        reasons.append("卡片步用时序列缺失或长度不是 31")
        return False, reasons

    bounds = card.get("bounds") or {}
    lo = bounds.get("effective_min_ms", config.STEP_TIME_MIN_MS)
    hi = bounds.get("effective_max_ms", config.STEP_TIME_MAX_MS)
    for i, d in enumerate(steps, start=1):
        if not isinstance(d, int) or isinstance(d, bool):
            reasons.append(f"第 {i} 步用时不是整数")
        elif not (config.STEP_TIME_MIN_MS <= d <= config.STEP_TIME_MAX_MS):
            reasons.append(f"第 {i} 步用时 {d}ms 超出硬限 100..3000")
        elif not (lo <= d <= hi):
            reasons.append(f"第 {i} 步用时 {d}ms 超出所填范围 [{lo},{hi}]")
    if sum(steps) != total:
        reasons.append(f"步用时之和 {sum(steps)}ms 不等于总用时 {total}ms")

    mode = card.get("mode")
    c = card.get("change_col")
    if mode == "constant":
        if len(set(steps)) != 1:
            reasons.append("标记为匀速卡，但 31 个步用时不全部相等")
        if total % config.SPEED_STEPS != 0 or steps and steps[0] * config.SPEED_STEPS != total:
            reasons.append("匀速卡不满足 31*d=总用时")
    elif mode == "change":
        if not (isinstance(c, int) and 1 <= c <= config.COLS - 1):
            reasons.append(f"换速列 {c!r} 非法")
        else:
            a_set = set(steps[:c - 1])
            b_set = set(steps[c - 1:])
            if len(a_set) > 1 or len(b_set) > 1:
                reasons.append("换速卡各段内步用时不一致")
            a = steps[0] if c >= 2 else steps[c - 1]
            b = steps[c - 1]
            if (c - 1) * a + (config.COLS - c) * b != total:
                reasons.append("换速卡分段用时之和不等于总用时")
            occupied = {col for col, _ in hole_pairs}
            if c in occupied:
                reasons.append(f"换速列第 {c} 列在最新实孔中已有孔，不再是空列")
    else:
        reasons.append(f"卡片速度方案模式 {mode!r} 无法识别")

    # 回位时间以卡片留档输入为准（服务端持久化的 inputs），缺省回退卡片字段
    return_ms = {}
    if isinstance(inputs, dict) and isinstance(inputs.get("return_ms"), dict):
        return_ms = inputs["return_ms"]
    else:
        for r in card.get("rows", []):
            return_ms[r["pitch"]] = r.get("required_return_ms", 0)

    for p in pairs:
        required = int(return_ms.get(p["pitch"], 0) or 0)
        gap = pair_gap_ms(p, steps)
        if gap < required:
            reasons.append(
                f"最新实孔 {p['pitch']} 行第 {p['a']}→{p['b']} 列相邻过孔间隔 "
                f"{gap}ms 不足最短回位 {required}ms"
            )

    # 若调用方给了输入，核对关键参数与卡片一致（防止用旧参数卡跟拍）
    if isinstance(inputs, dict):
        for key, card_key in (("total_ms", "total_ms"),):
            if key in inputs and as_int(inputs[key], key) != card.get(card_key):
                reasons.append(f"输入 {key} 与卡片记录不一致")
        if "min_step_ms" in inputs and "max_step_ms" in inputs:
            ilo = max(config.STEP_TIME_MIN_MS, as_int(inputs["min_step_ms"], "下限"))
            ihi = min(config.STEP_TIME_MAX_MS, as_int(inputs["max_step_ms"], "上限"))
            if (ilo, ihi) != (lo, hi):
                reasons.append("每列用时上下限输入与卡片记录不一致")

    return (len(reasons) == 0), reasons
