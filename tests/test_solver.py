# -*- coding: utf-8 -*-
"""求解器约束单元测试（纯函数，不依赖 Flask/DB）。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.solver import solve, SolverInputError  # noqa: E402


def placement_map(result):
    return {p["note_index"]: p for p in result["placements"]}


class TestSolver(unittest.TestCase):

    def assertSolutionValid(self, notes, holes, result):
        """对任意可行解做全约束复核，不依赖求解器自身逻辑。"""
        self.assertTrue(result["feasible"], msg=result.get("reason"))
        placements = result["placements"]
        self.assertEqual(len(placements), len(notes))

        # 1. 落点 = 原拍 或 原拍+1，且不超 32 列
        for p, n in zip(placements, notes):
            self.assertIn(p["actual_beat"] - n["beat"], (0, 1))
            self.assertLessEqual(p["actual_beat"], 32)
            # 音高：原音高或（勾选后）降八度
            allowed = {n["pitch"]}
            if n["can_drop"]:
                allowed.add(n["pitch"][0] + str(int(n["pitch"][1:]) - 1))
            self.assertIn(p["actual_pitch"], allowed)

        # 2. 同拍同偏移；不同拍严格先后
        shift_by_beat = {}
        for p, n in zip(placements, notes):
            s = p["actual_beat"] - n["beat"]
            shift_by_beat.setdefault(n["beat"], s)
            self.assertEqual(shift_by_beat[n["beat"]], s)
        for a in range(len(notes)):
            for b in range(len(notes)):
                if notes[a]["beat"] < notes[b]["beat"]:
                    self.assertLess(placements[a]["actual_beat"],
                                    placements[b]["actual_beat"])

        # 3. 同行孔距 >= 2：按物理孔位去重（配对实孔与音符是同一个孔，只算一个位置）
        rows = {}
        for p in placements:
            rows.setdefault(p["actual_pitch"], set()).add(p["actual_beat"])
        for h in holes:
            rows.setdefault(h["pitch"], set()).add(h["col"])
        for pitch, col_set in rows.items():
            cols = sorted(col_set)
            for x, y in zip(cols, cols[1:]):
                self.assertGreaterEqual(y - x, 2, msg=f"{pitch} 行孔距不足: {x},{y}")

        # 4. 每个实孔都被某个音符配走
        covered = {(h["col"], h["pitch"]) for h in result["covered_holes"]}
        for h in holes:
            self.assertIn((h["col"], h["pitch"]), covered)
        placed_set = {(p["actual_beat"], p["actual_pitch"]) for p in placements}
        self.assertTrue(covered.issubset(placed_set))
        # 待打孔 = 音符落点中不是实孔的部分
        self.assertEqual(
            sorted((h["col"], h["pitch"]) for h in result["to_punch"]),
            sorted(placed_set - covered),
        )

    # ---------- 题目指定的收尾场景 ----------
    def test_mandatory_scenario_beat2_beat3_c5_with_real_hole(self):
        """第 2、3 拍各一个 C5；第二音可降八度；第 2 列已有 C5 实孔。"""
        notes = [
            {"beat": 2, "pitch": "C5", "can_drop": False},
            {"beat": 3, "pitch": "C5", "can_drop": True},
        ]
        holes = [{"col": 2, "pitch": "C5"}]
        r = solve(notes, holes)
        self.assertSolutionValid(notes, holes, r)
        m = placement_map(r)
        # 期望的确定性首选解：音1 原地配对第 2 列实孔，音2 降八度到 C4 第 3 列
        self.assertEqual((m[0]["actual_beat"], m[0]["actual_pitch"]), (2, "C5"))
        self.assertTrue(m[0]["is_real_hole"])
        self.assertEqual((m[1]["actual_beat"], m[1]["actual_pitch"]), (3, "C4"))
        self.assertTrue(m[1]["dropped_octave"])
        self.assertFalse(m[1]["is_real_hole"])
        self.assertEqual(r["to_punch"], [{"col": 3, "pitch": "C4"}])
        self.assertEqual(r["covered_holes"], [{"col": 2, "pitch": "C5"}])

    def test_mandatory_scenario_then_unmatchable_hole(self):
        """在上面的纸带上再补记一个无法配对的孔 -> 无解，实孔保留。"""
        notes = [
            {"beat": 2, "pitch": "C5", "can_drop": False},
            {"beat": 3, "pitch": "C5", "can_drop": True},
        ]
        holes = [
            {"col": 2, "pitch": "C5"},
            {"col": 10, "pitch": "G4"},   # 没有任何音符能落到这里
        ]
        r = solve(notes, holes)
        self.assertFalse(r["feasible"])
        self.assertIn("G4", r["reason"])
        self.assertEqual(r["placements"], [])

    # ---------- 移位与先后 ----------
    def test_shift_keeps_order_between_beats(self):
        # 两个相邻拍的同高度音：同行孔距需 >=2 -> 必须有一方后移；
        # 但“前拍后移、后拍不移”会让两列相等，违反先后，求解器应排除
        notes = [
            {"beat": 5, "pitch": "E5", "can_drop": False},
            {"beat": 6, "pitch": "E5", "can_drop": False},
        ]
        r = solve(notes, [])
        self.assertSolutionValid(notes, [], r)
        m = placement_map(r)
        self.assertEqual(m[0]["actual_beat"], 5)   # 前拍不动
        self.assertEqual(m[1]["actual_beat"], 7)   # 后拍后移到 7，间距 2

    def test_last_beat_cannot_shift(self):
        notes = [{"beat": 32, "pitch": "C6", "can_drop": False}]
        r = solve(notes, [])
        self.assertSolutionValid(notes, [], r)
        self.assertEqual(placement_map(r)[0]["actual_beat"], 32)

    def test_same_beat_shifts_together(self):
        # beat6 有同拍两个音 C5+D5；第 7 列 D5 行有实孔。
        # 该孔只能由 beat6 的 D5 后移到第 7 列配对 -> 同拍组必须整体后移，
        # C5 不能独自留在第 6 列（同拍共享偏移）。
        notes = [
            {"beat": 6, "pitch": "C5", "can_drop": False},
            {"beat": 6, "pitch": "D5", "can_drop": False},
        ]
        holes = [{"col": 7, "pitch": "D5"}]
        r = solve(notes, holes)
        self.assertSolutionValid(notes, holes, r)
        self.assertTrue(all(p["actual_beat"] == 7 for p in r["placements"]))
        d5 = next(p for p in r["placements"] if p["orig_pitch"] == "D5")
        self.assertTrue(d5["is_real_hole"])
        self.assertEqual(r["shifts"], {6: 1})

    def test_three_adjacent_same_pitch_is_mathematically_infeasible(self):
        # 相邻三拍同音：每音最多后移 1，列号跨度最多 2，无法做到两两孔距>=2
        notes = [
            {"beat": 10, "pitch": "G5", "can_drop": False},
            {"beat": 11, "pitch": "G5", "can_drop": False},
            {"beat": 12, "pitch": "G5", "can_drop": False},
        ]
        r = solve(notes, [])
        self.assertFalse(r["feasible"])

    def test_same_row_gap_enforced(self):
        # 拍位留开间隔（10/11/13），求解器应给出孔距>=2 的落点（如 10/12/14）
        notes = [
            {"beat": 10, "pitch": "G5", "can_drop": False},
            {"beat": 11, "pitch": "G5", "can_drop": False},
            {"beat": 13, "pitch": "G5", "can_drop": False},
        ]
        r = solve(notes, [])
        self.assertSolutionValid(notes, [], r)
        cols = sorted(p["actual_beat"] for p in r["placements"])
        for a, b in zip(cols, cols[1:]):
            self.assertGreaterEqual(b - a, 2)

    def test_real_holes_too_close_is_infeasible(self):
        holes = [{"col": 4, "pitch": "A5"}, {"col": 5, "pitch": "A5"}]
        notes = [{"beat": 4, "pitch": "A5", "can_drop": False}]
        r = solve(notes, holes)
        self.assertFalse(r["feasible"])
        self.assertIn("实孔本身", r["reason"])

    # ---------- 降八度边界 ----------
    def test_c4_cannot_drop(self):
        notes = [{"beat": 1, "pitch": "C4", "can_drop": True}]
        r = solve(notes, [])
        self.assertSolutionValid(notes, [], r)
        self.assertEqual(placement_map(r)[0]["actual_pitch"], "C4")

    def test_drop_octave_resolves_conflict(self):
        notes = [
            {"beat": 14, "pitch": "C6", "can_drop": True},
            {"beat": 15, "pitch": "C6", "can_drop": False},
        ]
        r = solve(notes, [])
        self.assertSolutionValid(notes, [], r)
        m = placement_map(r)
        # 首选：前音不降、后音后移即可满足孔距；若后移被规则限制再降八度
        self.assertTrue(
            (m[0]["actual_beat"], m[0]["actual_pitch"]) == (14, "C6")
            or m[0]["dropped_octave"]
        )

    # ---------- 输入与规模 ----------
    def test_too_many_notes_rejected(self):
        notes = [{"beat": 1, "pitch": "C5", "can_drop": False}] * 17
        with self.assertRaises(SolverInputError):
            solve(notes, [])

    def test_sixteen_notes_full_strip_runs(self):
        notes = [
            {"beat": 2 * i + 1, "pitch": ["C5", "E5", "G5"][i % 3], "can_drop": True}
            for i in range(16)
        ]
        r = solve(notes, [])
        self.assertSolutionValid(notes, [], r)
        self.assertEqual(len(r["placements"]), 16)


if __name__ == "__main__":
    unittest.main(verbosity=2)
