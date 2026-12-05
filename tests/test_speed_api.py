# -*- coding: utf-8 -*-
"""摇速卡 API 全链路：演示种子 -> 试算 -> 跟拍前复核 -> 实孔更正 -> 复核失效 -> 恢复。"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app  # noqa: E402


class SpeedCardApiTest(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db_path = os.path.join(self.tmp.name, "test_speed.db")
        self.app = create_app({"TESTING": True, "DATABASE": db_path})
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def test_demo_seed_solve_verify_flow(self):
        # 1. 一键演示场景
        r = self.client.post("/api/demo/seed", json={})
        self.assertEqual(r.status_code, 201)
        demo = r.get_json()
        tape_id = demo["tape_id"]
        self.assertEqual(len(demo["holes"]), 7)
        inputs = demo["inputs"]
        self.assertEqual(inputs["change_columns"], [12])

        # 2. 试算摇速卡（服务端按最新实孔）
        r = self.client.post(f"/api/tapes/{tape_id}/speed-card", json=inputs)
        self.assertEqual(r.status_code, 200)
        card = r.get_json()
        self.assertTrue(card["feasible"], msg=card.get("reason"))
        self.assertEqual(card["mode"], "change")
        self.assertEqual(card["change_col"], 12)
        self.assertEqual(card["steps_count"], 31)
        self.assertEqual(len(card["steps_ms"]), 31)
        self.assertEqual(len(card["beat_times_ms"]), 32)
        self.assertEqual(sum(card["steps_ms"]), inputs["total_ms"])
        self.assertEqual(card["beat_times_ms"][-1], inputs["total_ms"])
        card_id = card["card_id"]
        self.assertGreater(card_id, 0)

        # 跨段回位对确实存在且满足
        cross = [p for rc in card["row_checks"] for p in rc["pairs"]
                 if p["crosses_change"]]
        self.assertEqual(len(cross), 1)
        self.assertEqual((cross[0]["col_a"], cross[0]["col_b"]), (11, 13))
        self.assertGreaterEqual(cross[0]["gap_ms"], inputs["return_ms"]["G5"])

        # 3. GET 纸带聚合回传最新摇速卡留档
        r = self.client.get(f"/api/tapes/{tape_id}")
        payload = r.get_json()
        self.assertIsNotNone(payload["speed_card"])
        self.assertEqual(payload["speed_card"]["id"], card_id)
        self.assertTrue(payload["speed_card"]["result"]["feasible"])

        # 4. 点跟拍前复核：最新实孔未变 -> 合用
        r = self.client.post(
            f"/api/tapes/{tape_id}/speed-cards/{card_id}/verify", json={})
        self.assertEqual(r.status_code, 200)
        v = r.get_json()
        self.assertTrue(v["usable"], msg=v.get("reason"))
        self.assertFalse(v["holes_changed"])

    def test_verify_fails_after_hole_correction_then_restores(self):
        r = self.client.post("/api/demo/seed", json={})
        tape_id = r.get_json()["tape_id"]
        inputs = r.get_json()["inputs"]
        card = self.client.post(
            f"/api/tapes/{tape_id}/speed-card", json=inputs).get_json()
        card_id = card["card_id"]

        # 实孔更正：在换速空列第 12 列补记 G5（原 G5 在 11、13 列）
        r = self.client.post(f"/api/tapes/{tape_id}/holes",
                             json={"col": 12, "pitch": "G5"})
        self.assertEqual(r.status_code, 201)

        # 跟拍前复核必须拦截：原卡收起、给出中文原因
        v = self.client.post(
            f"/api/tapes/{tape_id}/speed-cards/{card_id}/verify", json={}).get_json()
        self.assertFalse(v["usable"])
        self.assertTrue(v["holes_changed"])
        self.assertIn("12", v["reason"])
        self.assertIn("G5", v["reason"])

        # 用更正后的实孔、原参数重新试算：候选 12 已非空且匀速不整除 -> 无解留档
        r = self.client.post(f"/api/tapes/{tape_id}/speed-card", json=inputs)
        new_card = r.get_json()
        self.assertFalse(new_card["feasible"])
        self.assertTrue(new_card["reason"])
        self.assertEqual(r.status_code, 200)   # 业务无解仍是 200，前端按 feasible 处理

        # 撤销误补孔，实孔回到原状 -> 原卡复核重新合用
        r = self.client.delete(f"/api/tapes/{tape_id}/holes",
                               json={"col": 12, "pitch": "G5"})
        self.assertEqual(r.get_json()["removed"], 1)
        v = self.client.post(
            f"/api/tapes/{tape_id}/speed-cards/{card_id}/verify", json={}).get_json()
        self.assertTrue(v["usable"], msg=v.get("reason"))
        self.assertFalse(v["holes_changed"])

    def test_verify_rechecks_against_any_latest_holes(self):
        """删除一个非关键孔后，卡的计时仍满足剩余实孔 -> 复核通过。"""
        r = self.client.post("/api/demo/seed", json={})
        tape_id = r.get_json()["tape_id"]
        inputs = r.get_json()["inputs"]
        card = self.client.post(
            f"/api/tapes/{tape_id}/speed-card", json=inputs).get_json()
        card_id = card["card_id"]
        # 删除 C6 第 20 列单孔（不参与任何相邻对）
        self.client.delete(f"/api/tapes/{tape_id}/holes",
                           json={"col": 20, "pitch": "C6"})
        v = self.client.post(
            f"/api/tapes/{tape_id}/speed-cards/{card_id}/verify", json={}).get_json()
        self.assertTrue(v["usable"], msg=v.get("reason"))

    def test_speed_card_validation_errors(self):
        tape_id = self.client.post("/api/tapes", json={"name": "计时校验"}).get_json()["tape_id"]
        self.client.post(f"/api/tapes/{tape_id}/holes",
                         json={"col": 1, "pitch": "C5"})

        # 非整数总用时
        r = self.client.post(f"/api/tapes/{tape_id}/speed-card",
                             json={"total_ms": "很多", "min_step_ms": 100,
                                   "max_step_ms": 3000, "return_ms": {"C5": 100},
                                   "change_columns": []})
        self.assertEqual(r.status_code, 400)
        self.assertIn("整数", r.get_json()["error"])

        # 下限大于上限
        r = self.client.post(f"/api/tapes/{tape_id}/speed-card",
                             json={"total_ms": 12400, "min_step_ms": 900,
                                   "max_step_ms": 200, "return_ms": {"C5": 100},
                                   "change_columns": []})
        self.assertEqual(r.status_code, 400)

        # 未知音行回位参数
        r = self.client.post(f"/api/tapes/{tape_id}/speed-card",
                             json={"total_ms": 12400, "min_step_ms": 100,
                                   "max_step_ms": 3000, "return_ms": {"C#5": 100},
                                   "change_columns": []})
        self.assertEqual(r.status_code, 400)

        # 纸带不存在
        r = self.client.post("/api/tapes/9999/speed-card",
                             json={"total_ms": 12400, "min_step_ms": 100,
                                   "max_step_ms": 3000, "return_ms": {},
                                   "change_columns": []})
        self.assertEqual(r.status_code, 404)

        # 复核不存在的卡
        r = self.client.post(f"/api/tapes/{tape_id}/speed-cards/9999/verify", json={})
        self.assertEqual(r.status_code, 404)

    def test_speed_card_no_solution_has_chinese_prompt(self):
        tape_id = self.client.post("/api/tapes", json={"name": "无解计时"}).get_json()["tape_id"]
        self.client.post(f"/api/tapes/{tape_id}/holes",
                         json={"col": 10, "pitch": "A4"})
        self.client.post(f"/api/tapes/{tape_id}/holes",
                         json={"col": 11, "pitch": "A4"})
        payload = {"total_ms": 93000, "min_step_ms": 100, "max_step_ms": 3000,
                   "return_ms": {"A4": 5000}, "change_columns": [9, 12]}
        r = self.client.post(f"/api/tapes/{tape_id}/speed-card", json=payload)
        self.assertEqual(r.status_code, 200)
        card = r.get_json()
        self.assertFalse(card["feasible"])
        self.assertIn("A4", card["reason"])
        # 无解卡也留档，可被最新卡接口读到
        latest = self.client.get(f"/api/tapes/{tape_id}").get_json()["speed_card"]
        self.assertEqual(latest["feasible"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
