# -*- coding: utf-8 -*-
"""排孔约束求解器。

输入
----
notes: list[dict]，每个元素 {"beat": int(1..32), "pitch": str, "can_drop": bool}
       按输入顺序编号 i = 0..n-1，n <= 16
holes: list[dict]，已在纸带上点记的实孔 [{"col": int, "pitch": str}]
       （误打孔同样照录；求解器不区分“打对/打错”）

规则（需求原文逐条落地）
----------------------
1. 每音占一孔；列位置只能是 原拍列 或 原拍列+1（后移一列）。
2. 同拍的音符一起移（同拍共享同一个偏移量），不同拍保持先后：
   对任意音符 a、b，若 beat_a < beat_b，则 col_a < col_b；同拍不要求列内次序。
3. 同一行（同一音高）两孔的列号至少相差 2 —— 对“音符孔之间”和“实孔之间”
   一视同仁，实孔本身先不满足时直接无解。
4. 勾选 can_drop 的音可降八度（如 C5 -> C4），只能落在 C4..C6 自然音行内；
   未勾选则用原音高。
5. 续排时每个实孔都必须配给一个音符（实孔集合是音符落点集合的子集）；
   配不上即无解。
6. 无解时实孔数据原样保留（由路由层负责不生成新纸样），求解器只返回结论。

输出
----
可行: {"feasible": True, "placements": [...], "covered_holes": [...],
       "to_punch": [...], "shifts": {beat: shift}, "reason": None}
不可行: {"feasible": False, "placements": [], "reason": "中文原因"}

解的偏好（确定性）：按拍组从左到右回溯，每个拍组先试偏移 0 再试 1，
每个音先试原音高再试降八度——因此返回的是“移位最少、降八度最少”的首个可行解。
"""
from . import config


class SolverInputError(ValueError):
    """输入数据本身非法（区别于“合法但无解”）。"""


def _drop_octave(pitch: str):
    """C5 -> C4；C4 无法再降，返回 None。"""
    note = pitch[0]
    octave = int(pitch[1:])
    if octave <= int(config.LOWEST_PITCH[1:]):
        return None
    return f"{note}{octave - 1}"


def solve(notes, holes):
    # ---------- 输入整理与防御性校验 ----------
    if len(notes) > config.MAX_NOTES:
        raise SolverInputError(f"音符数超过上限 {config.MAX_NOTES}")

    # 按拍分组，保持输入顺序；同拍音符合并为一个“拍组”，共享偏移
    groups = []          # [{"beat": b, "items": [(note_idx, pitch, can_drop), ...]}]
    beat_to_group = {}
    seen_beats = set()
    for i, n in enumerate(notes):
        beat = int(n["beat"])
        pitch = n["pitch"]
        if not (1 <= beat <= config.MAX_BEAT):
            raise SolverInputError(f"第 {i + 1} 个音符拍位 {beat} 超出 1..{config.MAX_BEAT}")
        if pitch not in config.PITCH_SET:
            raise SolverInputError(f"第 {i + 1} 个音符音高 {pitch} 不在自然音行内")
        if beat not in seen_beats:
            seen_beats.add(beat)
            beat_to_group[beat] = len(groups)
            groups.append({"beat": beat, "items": []})
        groups[beat_to_group[beat]]["items"].append(
            (i, pitch, bool(n.get("can_drop", False)))
        )
    groups.sort(key=lambda g: g["beat"])

    # 实孔去重（同列同行重复点记只算一个孔），并做物理合法性预检
    hole_set = set()
    for h in holes:
        col, pitch = int(h["col"]), h["pitch"]
        if not (1 <= col <= config.COLS) or pitch not in config.PITCH_SET:
            raise SolverInputError(f"实孔位置非法：{pitch} 第 {col} 列")
        hole_set.add((col, pitch))

    holes_by_row = {}
    for col, pitch in hole_set:
        holes_by_row.setdefault(pitch, []).append(col)
    for pitch, cols in holes_by_row.items():
        cols.sort()
        for a, b in zip(cols, cols[1:]):
            if b - a < config.MIN_COL_GAP_SAME_ROW:
                return {
                    "feasible": False,
                    "placements": [],
                    "reason": (
                        f"实孔本身不满足同行孔距≥2：{pitch} 行第 {a}、{b} 列，"
                        f"纸带无法继续排孔（实孔已保留）"
                    ),
                }

    # 每个实孔至少存在一个“理论上能落到它”的音符，否则提前判无解
    for col, pitch in hole_set:
        reachable = False
        for g in groups:
            if g["beat"] not in (col, col - 1):
                continue
            for _, np, can_drop in g["items"]:
                options = {np}
                if can_drop:
                    d = _drop_octave(np)
                    if d:
                        options.add(d)
                if pitch in options:
                    reachable = True
                    break
            if reachable:
                break
        if not reachable:
            return {
                "feasible": False,
                "reason": (
                    f"实孔 {pitch} 第 {col} 列无法配给任何音符"
                    f"（音高不符或拍位够不到），该孔将作为误打孔保留"
                ),
                "placements": [],
            }

    # ---------- 回溯 ----------
    # 注意：实孔不预填进 row_occ。音符“配对实孔”意味着落点与实孔同格，必须放行；
    # 孔距检查只针对“尚未被配走的实孔 remaining_holes”和已放音符。
    row_occ = {p: set() for p in config.PITCHES}   # 每行已放音符占的列
    placements = [None] * len(notes)               # note_idx -> 落点
    group_shift = {}                               # beat -> 0/1
    remaining_holes = set(hole_set)
    node_count = [0]

    def row_ok(pitch, col, pairing_hole):
        """同一行所有已占列与 col 至少差 2。

        pairing_hole 为 True 时本格就是待配对实孔自身：它与自己的距离 0 属正常，
        其余未配对实孔和音符孔仍须满足间距。
        """
        for c in row_occ[pitch]:
            if abs(c - col) < config.MIN_COL_GAP_SAME_ROW:
                return False
        for (hc, hp) in remaining_holes:
            if hp != pitch:
                continue
            if pairing_hole and hc == col:
                continue
            if abs(hc - col) < config.MIN_COL_GAP_SAME_ROW:
                return False
        return True

    def place_group(gi, prev_col):
        node_count[0] += 1
        if node_count[0] > config.SEARCH_NODE_CAP:
            return False
        if gi == len(groups):
            return not remaining_holes            # 所有实孔必须已被音符配走

        g = groups[gi]
        beat = g["beat"]
        for shift in config.SHIFT_CHOICES:        # 先 0 后 1：偏好不移位
            col = beat + shift
            if col > config.COLS:
                continue                          # 第 32 拍不能后移
            if col <= prev_col:
                # 不同拍保持先后：本拍组首列必须严格大于上一拍组列
                continue

            chosen = []          # [(note_idx, row, col, was_hole)]
            used_rows = set()    # 同拍组内同自然音行的临时占用（每个移位分支重置）
            ok = True

            for note_idx, np, can_drop in g["items"]:
                cand_rows = [np]
                if can_drop:
                    d = _drop_octave(np)
                    if d and d != np:
                        cand_rows.append(d)      # 先原音高，后降八度

                placed = False
                for row in cand_rows:
                    if row in used_rows:
                        continue                 # 同拍同落一行必相邻，孔距=1，禁止
                    was_hole = (col, row) in hole_set
                    if not row_ok(row, col, was_hole):
                        continue
                    chosen.append((note_idx, row, col, was_hole))
                    used_rows.add(row)
                    placed = True
                    break
                if not placed:
                    ok = False
                    break

            if not ok:
                continue

            # 提交本拍组
            for note_idx, row, c, was_hole in chosen:
                row_occ[row].add(c)
                placements[note_idx] = {
                    "note_index": note_idx,
                    "orig_beat": beat,
                    "actual_beat": c,            # 实际拍位 = 实际列号
                    "orig_pitch": notes[note_idx]["pitch"],
                    "actual_pitch": row,
                    "dropped_octave": row != notes[note_idx]["pitch"],
                    "shift": shift,
                    "is_real_hole": was_hole,
                }
                if was_hole:
                    remaining_holes.discard((c, row))
            group_shift[beat] = shift

            if place_group(gi + 1, col):
                return True

            # 回滚
            for note_idx, row, c, was_hole in chosen:
                row_occ[row].discard(c)
                placements[note_idx] = None
                if was_hole:
                    remaining_holes.add((c, row))
            del group_shift[beat]

        return False

    if place_group(0, 0):
        covered = sorted(
            {(p["actual_beat"], p["actual_pitch"])
             for p in placements if p["is_real_hole"]}
        )
        to_punch = sorted(
            (p["actual_beat"], p["actual_pitch"])
            for p in placements if not p["is_real_hole"]
        )
        assert not remaining_holes
        return {
            "feasible": True,
            "reason": None,
            "placements": placements,
            "covered_holes": [{"col": c, "pitch": p} for c, p in covered],
            "to_punch": [{"col": c, "pitch": p} for c, p in to_punch],
            "shifts": dict(sorted(group_shift.items())),
            "nodes": node_count[0],
        }

    return {
        "feasible": False,
        "placements": [],
        "reason": "在“移位/降八度/实孔配对”全部组合下均无可行排法，实孔保留、旧纸样撤下",
        "nodes": node_count[0],
    }
