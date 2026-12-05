# -*- coding: utf-8 -*-
"""摇速卡求解器单元测试：独立复核器 + 跨段回位 + 实孔更正 + 无解/输入边界。

不依赖 Flask/DB；复核逻辑在测试内独立重算，不调用 speed.verify_card 的实现路径。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import config  # noqa: E402
from app.speed import solve_speed_card, SpeedInputError  # noqa: E402

COLS = config.COLS
STEPS = config.SPEED_STEPS  # 31


def independent_check(card, holes, inputs):
    """按规格原文独立复核一张卡，返回错误列表（空 = 全部满足）。"""
    errs = []
    if not card.get("feasible"):
        return ["卡片标记无解，不能作为可行卡复核"]
    total = inputs["total_ms"]
    lo = max(100, int(inputs["min_step_ms"]))
    hi = min(3000, int(inputs["max_step_ms"]))
    if lo > hi:
        errs.append("有效范围为空")
    steps = card.get("steps_ms", [])
    if len(steps) != STEPS:
        errs.append(f"步长数量 {len(steps)} != {STEPS}")
    for i, d in enumerate(steps, 1):
        if not isinstance(d, int) or isinstance(d, bool):
            errs.append(f"第 {i} 步不是整数")
        elif not (100 <= d <= 3000):
            errs.append(f"第 {i} 步 {d} 超出硬限 100..3000")
        elif not (lo <= d <= hi):
            errs.append(f"第 {i} 步 {d} 超出所填 [{lo},{hi}]")
    if sum(steps) != total:
        errs.append(f"步长和 {sum(steps)} != 总用时 {total}")
    beats = card.get("beat_times_ms", [])
    expect_beats = [0]
    acc = 0
    for d in steps:
        acc += d
        expect_beats.append(acc)
    if beats != expect_beats:
        errs.append("逐列响拍时刻与步长序列不一致")
    if beats and beats[-1] != total:
        errs.append("第 32 列时刻不等于总用时")

    mode = card.get("mode")
    c = card.get("change_col")
    if mode == "constant":
        if len(set(steps)) != 1:
            errs.append("匀速卡步长不相等")
        if STEPS * steps[0] != total:
            errs.append("匀速等式 31*d=T 不成立")
    elif mode == "change":
        if not (isinstance(c, int) and 1 <= c <= COLS - 1):
            errs.append(f"换速列非法 {c!r}")
        else:
            a_vals = set(steps[:c - 1])
            b_vals = set(steps[c - 1:])
            if len(a_vals) > 1 or len(b_vals) > 1:
                errs.append("换速两段内步长不恒定")
            a = steps[0] if c >= 2 else steps[c - 1]
            b = steps[c - 1]
            if (c - 1) * a + (COLS - c) * b != total:
                errs.append("换速等式 (c-1)*a+(32-c)*b=T 不成立")
            occupied = {h["col"] for h in holes}
            if c in occupied:
                errs.append(f"换速列第 {c} 列在实孔中不是空列")
            if c not in inputs.get("change_columns", []):
                errs.append(f"换速列 {c} 不在勾选候选 {inputs.get('change_columns')} 中")
    else:
        errs.append(f"未知模式 {mode!r}")

    # 回位约束：按最新实孔逐行相邻对独立累计
    rows = {}
    for h in holes:
        rows.setdefault(h["pitch"], []).append(h["col"])
    ret = inputs.get("return_ms", {})
    for pitch, cols in rows.items():
        cols = sorted(set(cols))
        r = int(ret.get(pitch, 0))
        for x, y in zip(cols, cols[1:]):
            gap = sum(steps[x - 1:y - 1])
            if gap < r:
                errs.append(f"{pitch} 第 {x}->{y} 列间隔 {gap} < 回位 {r}")
    return errs


class TestSpeedSolver(unittest.TestCase):

    def assertCardValid(self, card, holes, inputs):
        errs = independent_check(card, holes, inputs)
        self.assertEqual(errs, [], msg="\n".join(errs))

    # ---------- 匀速 ----------
    def test_constant_card(self):
        holes = [{"col": 4, "pitch": "C5"}, {"col": 9, "pitch": "E5"}]
        inputs = dict(total_ms=12400, min_step_ms=100, max_step_ms=3000,
                      return_ms={"C5": 100, "E5": 100}, change_columns=[])
        r = solve_speed_card(holes, **inputs)
        self.assertTrue(r["feasible"], r.get("reason"))
        self.assertEqual(r["mode"], "constant")
        self.assertIsNone(r["change_col"])
        self.assertEqual(r["steps_ms"][0], 400)
        self.assertCardValid(r, holes, inputs)

    def test_constant_preferred_even_with_candidates_checked(self):
        # 匀速本身可行：即使勾选了候选列，确定性首选仍是匀速
        holes = [{"col": 20, "pitch": "G4"}]
        inputs = dict(total_ms=6200, min_step_ms=200, max_step_ms=800,
                      return_ms={"G4": 100}, change_columns=[7, 12])
        r = solve_speed_card(holes, **inputs)
        self.assertTrue(r["feasible"], r.get("reason"))
        self.assertEqual(r["mode"], "constant")
        self.assertCardValid(r, holes, inputs)

    def test_constant_requires_integer_division(self):
        holes = [{"col": 1, "pitch": "C6"}]
        inputs = dict(total_ms=12345, min_step_ms=100, max_step_ms=3000,
                      return_ms={"C6": 0}, change_columns=[])
        r = solve_speed_card(holes, **inputs)
        self.assertFalse(r["feasible"])
        self.assertIn("不能被 31 整除", r["reason"])

    # ---------- 换速与跨段回位（题目要求自测项） ----------
    def test_change_resolves_adjacent_same_row_return(self):
        # E5 在第 15、16 列相邻过孔，回位 440ms；匀速 d=300 不够。
        # 候选空列 c=14（第 14 列无孔）：第 15 步（15->16）属于换速后段 b。
        # 算术校验：13a+18b=9300，且 13*100+18*440=9220<=9300，存在整数解。
        holes = [{"col": 15, "pitch": "E5"}, {"col": 16, "pitch": "E5"}]
        inputs = dict(total_ms=9300, min_step_ms=100, max_step_ms=3000,
                      return_ms={"E5": 440}, change_columns=[14])
        r = solve_speed_card(holes, **inputs)
        self.assertTrue(r["feasible"], r.get("reason"))
        self.assertEqual(r["mode"], "change")
        self.assertEqual(r["change_col"], 14)
        self.assertCardValid(r, holes, inputs)
        pair = r["row_checks"][0]["pairs"][0]
        self.assertEqual((pair["col_a"], pair["col_b"]), (15, 16))
        self.assertGreaterEqual(pair["gap_ms"], 440)
        # 该孔对只跨后段一步
        self.assertFalse(pair["crosses_change"])
        self.assertEqual(pair["new_segment_steps"], 1)

    def test_cross_segment_return_is_sum_of_two_rates(self):
        """跨换速点的相邻过孔对：第 11、13 列 G5，换速列 c=12（空列）。

        间隔 = 第 11 步（前段 a）+ 第 12 步（后段 b）= a + b。
        用苛刻回位 900ms 逼出两段速率都不能太小的卡，再用独立复核器核对。
        """
        holes = [{"col": 11, "pitch": "G5"}, {"col": 13, "pitch": "G5"}]
        inputs = dict(total_ms=12750, min_step_ms=150, max_step_ms=1200,
                      return_ms={"G5": 900}, change_columns=[12])
        r = solve_speed_card(holes, **inputs)
        self.assertTrue(r["feasible"], r.get("reason"))
        self.assertEqual(r["change_col"], 12)
        self.assertCardValid(r, holes, inputs)
        pair = r["row_checks"][0]["pairs"][0]
        self.assertTrue(pair["crosses_change"])
        self.assertEqual((pair["old_segment_steps"], pair["new_segment_steps"]), (1, 1))
        a = r["segments"][0]["step_ms"]
        b = r["segments"][-1]["step_ms"]
        self.assertEqual(pair["gap_ms"], a + b)
        self.assertGreaterEqual(pair["gap_ms"], 900)
        # 独立复核器（实现内 verify_card）也必须认可
        from app.speed import verify_card
        usable, reasons = verify_card(r, holes, inputs)
        self.assertTrue(usable, reasons)

    def test_demo_scenario_cross_segment_card(self):
        """交付演示夹具：C5 旧段、G5 跨段、E5 新段三条约束同时成立。"""
        from app.routes import DEMO_HOLES, DEMO_SPEED_INPUTS
        r = solve_speed_card(DEMO_HOLES, **DEMO_SPEED_INPUTS)
        self.assertTrue(r["feasible"], r.get("reason"))
        self.assertEqual(r["mode"], "change")
        self.assertEqual(r["change_col"], 12)
        self.assertCardValid(r, DEMO_HOLES, DEMO_SPEED_INPUTS)
        cross = [p for rc in r["row_checks"] for p in rc["pairs"] if p["crosses_change"]]
        self.assertEqual(len(cross), 1)
        self.assertEqual((cross[0]["col_a"], cross[0]["col_b"]), (11, 13))
        # 每一对回位都满足
        for rc in r["row_checks"]:
            for p in rc["pairs"]:
                self.assertTrue(p["ok"], f"{rc['pitch']} {p}")

    def test_multiple_candidates_picks_deterministic_and_valid(self):
        # 三个候选空列都有可行速率分配；结果必须确定且通过独立复核。
        # 匀速 d=300 不满足 E5 回位 350；c=10/14 时紧孔吃 b，c=20 时紧孔吃 a。
        holes = [{"col": 15, "pitch": "E5"}, {"col": 16, "pitch": "E5"}]
        inputs = dict(total_ms=9300, min_step_ms=100, max_step_ms=3000,
                      return_ms={"E5": 350}, change_columns=[10, 14, 20])
        r1 = solve_speed_card(holes, **inputs)
        r2 = solve_speed_card(holes, **inputs)
        self.assertTrue(r1["feasible"], r1.get("reason"))
        self.assertEqual(r1["change_col"], r2["change_col"])
        self.assertEqual(r1["steps_ms"], r2["steps_ms"])
        self.assertCardValid(r1, holes, inputs)
        # 候选 10/14/20 都是空列（孔在 15/16），均通过审计
        self.assertTrue(all(a["usable"] for a in r1["candidate_audit"]))
        # 按列号升序，第一个可行候选为第 10 列
        self.assertEqual(r1["change_col"], 10)

    def test_occupied_column_cannot_be_change_candidate(self):
        holes = [{"col": 12, "pitch": "C5"}, {"col": 13, "pitch": "C5"}]
        inputs = dict(total_ms=12400, min_step_ms=100, max_step_ms=3000,
                      return_ms={"C5": 100}, change_columns=[12])
        r = solve_speed_card(holes, **inputs)
        # 第 12 列有孔 -> 候选被剔除；匀速 d=400 满足回位 100 -> 匀速卡
        self.assertTrue(r["feasible"])
        self.assertEqual(r["mode"], "constant")
        audit = r["candidate_audit"][0]
        self.assertFalse(audit["usable"])
        self.assertIn("已有实孔", audit["reason"])

    # ---------- 无解 ----------
    def test_no_solution_total_envelope(self):
        holes = [{"col": 1, "pitch": "C5"}]
        inputs = dict(total_ms=1000, min_step_ms=200, max_step_ms=800,
                      return_ms={"C5": 0}, change_columns=[5])
        r = solve_speed_card(holes, **inputs)
        self.assertFalse(r["feasible"])
        self.assertIn("无法", r["reason"])
        self.assertTrue(r["blockers"])

    def test_no_solution_return_beyond_any_step(self):
        # 相邻两孔间隔只有一步，而该行回位要求 5000ms，超过每步硬上限 3000
        holes = [{"col": 10, "pitch": "A4"}, {"col": 11, "pitch": "A4"}]
        inputs = dict(total_ms=93000, min_step_ms=100, max_step_ms=3000,
                      return_ms={"A4": 5000}, change_columns=[9, 12])
        r = solve_speed_card(holes, **inputs)
        self.assertFalse(r["feasible"])
        joined = r["reason"] + json_dumps_blockers(r)
        self.assertIn("A4", joined)
        self.assertIn("回位", joined)

    def test_no_solution_when_candidate_arithmetic_impossible(self):
        # T=3100，范围 [200, 300]：31 步全取 200 已是 6200 > 3100 -> 包络失败
        holes = [{"col": 3, "pitch": "C5"}]
        inputs = dict(total_ms=3100, min_step_ms=200, max_step_ms=300,
                      return_ms={"C5": 0}, change_columns=[5])
        r = solve_speed_card(holes, **inputs)
        self.assertFalse(r["feasible"])

    # ---------- 实孔更正（题目要求自测项） ----------
    def test_verify_detects_new_tight_hole_after_correction(self):
        from app.speed import verify_card
        holes = [{"col": 11, "pitch": "G5"}, {"col": 13, "pitch": "G5"}]
        inputs = dict(total_ms=12750, min_step_ms=150, max_step_ms=1200,
                      return_ms={"G5": 700}, change_columns=[12])
        card = solve_speed_card(holes, **inputs)
        self.assertTrue(card["feasible"])
        self.assertTrue(verify_card(card, holes, inputs)[0])

        # 更正（补记）第 12 列 G5 实孔：换速列变有孔，且两个新相邻对都不够回位
        corrected = holes + [{"col": 12, "pitch": "G5"}]
        usable, reasons = verify_card(card, corrected, inputs)
        self.assertFalse(usable)
        self.assertTrue(any("第 12 列" in x and "空列" in x for x in reasons))
        self.assertTrue(any("G5" in x and "不足最短回位" in x for x in reasons))

        # 按更正后的实孔重新试算：原候选 12 已不是空列，需换候选/调参
        r2 = solve_speed_card(corrected, **inputs)
        self.assertFalse(r2["feasible"])

        # 撤销误补孔、恢复原实孔后，原卡复核重新合用
        usable2, reasons2 = verify_card(card, holes, inputs)
        self.assertTrue(usable2, reasons2)

    def test_removing_holes_keeps_card_usable(self):
        from app.speed import verify_card
        holes = [
            {"col": 5, "pitch": "C5"}, {"col": 6, "pitch": "C5"},
            {"col": 11, "pitch": "G5"}, {"col": 13, "pitch": "G5"},
        ]
        inputs = dict(total_ms=12750, min_step_ms=150, max_step_ms=1200,
                      return_ms={"C5": 200, "G5": 700}, change_columns=[12])
        card = solve_speed_card(holes, **inputs)
        self.assertTrue(card["feasible"], card.get("reason"))
        # 删掉 C5 两个孔中的一个（实孔更正），约束只减不增，卡仍合用
        fewer = [h for h in holes if not (h["col"] == 6 and h["pitch"] == "C5")]
        usable, reasons = verify_card(card, fewer, inputs)
        self.assertTrue(usable, reasons)

    # ---------- 输入合法性 ----------
    def test_bad_inputs_raise(self):
        holes = [{"col": 1, "pitch": "C5"}]
        with self.assertRaises(SpeedInputError):
            solve_speed_card(holes, total_ms="abc", min_step_ms=100,
                             max_step_ms=3000, return_ms={}, change_columns=[])
        with self.assertRaises(SpeedInputError):
            solve_speed_card(holes, total_ms=1000, min_step_ms=800,
                             max_step_ms=200, return_ms={}, change_columns=[])
        with self.assertRaises(SpeedInputError):
            solve_speed_card(holes, total_ms=0, min_step_ms=100,
                             max_step_ms=3000, return_ms={}, change_columns=[])
        with self.assertRaises(SpeedInputError):
            solve_speed_card(holes, total_ms=1000, min_step_ms=100,
                             max_step_ms=3000, return_ms={"C#5": 100}, change_columns=[])
        with self.assertRaises(SpeedInputError):
            solve_speed_card([{"col": 99, "pitch": "C5"}], total_ms=1000,
                             min_step_ms=100, max_step_ms=3000,
                             return_ms={}, change_columns=[])

    def test_user_bounds_intersect_hard_limits(self):
        # 用户填 50..5000，与硬限 100..3000 取交集；T=31*400=12400 匀速可行
        holes = [{"col": 7, "pitch": "D5"}]
        inputs = dict(total_ms=12400, min_step_ms=50, max_step_ms=5000,
                      return_ms={"D5": 100}, change_columns=[])
        r = solve_speed_card(holes, **inputs)
        self.assertTrue(r["feasible"], r.get("reason"))
        self.assertEqual(r["bounds"]["effective_min_ms"], 100)
        self.assertEqual(r["bounds"]["effective_max_ms"], 3000)
        self.assertCardValid(r, holes, inputs)

    def test_singleton_rows_listed(self):
        holes = [{"col": 1, "pitch": "C4"}, {"col": 32, "pitch": "C6"}]
        inputs = dict(total_ms=9300, min_step_ms=100, max_step_ms=3000,
                      return_ms={"C4": 120, "C6": 240}, change_columns=[])
        r = solve_speed_card(holes, **inputs)
        self.assertTrue(r["feasible"], r.get("reason"))
        self.assertEqual({row["pitch"] for row in r["rows"]}, {"C4", "C6"})
        self.assertEqual(r["row_checks"], [])  # 各行均单孔


def json_dumps_blockers(r):
    import json
    return json.dumps(r.get("blockers", []), ensure_ascii=False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
