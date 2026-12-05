# -*- coding: utf-8 -*-
"""端到端 API 测试：建带 -> 录谱 -> 点记实孔 -> 求解 -> 打印页 -> 补误打孔 -> 无解撤样。"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app  # noqa: E402


class ApiFlowTest(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db_path = os.path.join(self.tmp.name, "test.db")
        self.app = create_app({"TESTING": True, "DATABASE": db_path})
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def test_full_mandatory_flow(self):
        # 1. 新建纸带
        r = self.client.post("/api/tapes", json={"name": "收尾核对纸带"})
        self.assertEqual(r.status_code, 201)
        tape_id = r.get_json()["tape_id"]

        # 2. 录入：第 2、3 拍各一个 C5，第二音可降八度
        notes = [
            {"beat": 2, "pitch": "C5", "can_drop": False},
            {"beat": 3, "pitch": "C5", "can_drop": True},
        ]
        r = self.client.put(f"/api/tapes/{tape_id}/score", json={"notes": notes})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["saved"], 2)

        # 3. 点记实孔：第 2 列 C5（再点一次验证幂等）
        r = self.client.post(f"/api/tapes/{tape_id}/holes",
                             json={"col": 2, "pitch": "C5"})
        self.assertEqual(r.status_code, 201)
        r = self.client.post(f"/api/tapes/{tape_id}/holes",
                             json={"col": 2, "pitch": "C5"})
        self.assertTrue(r.get_json()["existed"])
        self.assertEqual(len(r.get_json()["holes"]), 1)

        # 4. 求解 -> 可行：实孔配给音 1，音 2 降八度
        r = self.client.post(f"/api/tapes/{tape_id}/solve")
        self.assertEqual(r.status_code, 200)
        result = r.get_json()
        self.assertTrue(result["feasible"], msg=result.get("reason"))
        p0, p1 = result["placements"]
        self.assertEqual((p0["actual_beat"], p0["actual_pitch"], p0["is_real_hole"]),
                         (2, "C5", True))
        self.assertEqual((p1["actual_beat"], p1["actual_pitch"], p1["dropped_octave"]),
                         (3, "C4", True))
        self.assertEqual(result["to_punch"], [{"col": 3, "pitch": "C4"}])

        # 预览接口（GET 聚合）回显方案
        r = self.client.get(f"/api/tapes/{tape_id}")
        self.assertEqual(r.get_json()["plan"]["feasible"], 1)
        self.assertEqual(len(r.get_json()["holes"]), 1)

        # 5. 补打纸样：可行时只标待打孔，含对齐线与毫米尺寸
        page = self.client.get(f"/tapes/{tape_id}/print").get_data(as_text=True)
        self.assertIn("进纸端对齐线", page)
        self.assertIn("data-col=\"3\"", page)
        self.assertIn("data-pitch=\"C4\"", page)
        self.assertNotIn("data-col=\"2\"", page)          # 已存在的实孔不重画
        self.assertIn("--pitch: 6.0mm", page)            # 原尺寸格距

        # 6. 再补记一个无法配对的孔（第 10 列 G4）
        r = self.client.post(f"/api/tapes/{tape_id}/holes",
                             json={"col": 10, "pitch": "G4"})
        self.assertEqual(r.status_code, 201)

        # 7. 重新求解 -> 无解
        r = self.client.post(f"/api/tapes/{tape_id}/solve")
        result = r.get_json()
        self.assertFalse(result["feasible"])
        self.assertIn("G4", result["reason"])

        # 8. 实孔保留（两个都还在），旧纸样撤下：打印页无待打孔标记
        r = self.client.get(f"/api/tapes/{tape_id}")
        payload = r.get_json()
        self.assertEqual(len(payload["holes"]), 2)
        self.assertEqual(payload["tape"]["last_feasible"], 0)
        page = self.client.get(f"/api/tapes/{tape_id}/print".replace("/api", "")).get_data(as_text=True)
        self.assertIn("纸样已撤下", page)
        self.assertNotIn("class=\"mark\"", page)

        # 9. 删掉误打孔后再次求解，恢复可行（验证实孔可显式撤销）
        r = self.client.delete(f"/api/tapes/{tape_id}/holes",
                               json={"col": 10, "pitch": "G4"})
        self.assertEqual(r.get_json()["removed"], 1)
        r = self.client.post(f"/api/tapes/{tape_id}/solve")
        self.assertTrue(r.get_json()["feasible"])

    def test_validation_errors(self):
        r = self.client.post("/api/tapes", json={})
        tape_id = r.get_json()["tape_id"]

        # 空曲谱
        r = self.client.put(f"/api/tapes/{tape_id}/score", json={"notes": []})
        self.assertEqual(r.status_code, 400)
        # 非法音高
        r = self.client.put(f"/api/tapes/{tape_id}/score",
                            json={"notes": [{"beat": 1, "pitch": "C#5"}]})
        self.assertEqual(r.status_code, 400)
        # 超 16 个
        r = self.client.put(
            f"/api/tapes/{tape_id}/score",
            json={"notes": [{"beat": 1, "pitch": "C5"}] * 17},
        )
        self.assertEqual(r.status_code, 400)
        # 非法孔位
        r = self.client.post(f"/api/tapes/{tape_id}/holes",
                             json={"col": 33, "pitch": "C5"})
        self.assertEqual(r.status_code, 400)
        # 未录谱求解
        r = self.client.post(f"/api/tapes/{tape_id}/solve")
        self.assertEqual(r.status_code, 400)

    def test_index_and_health(self):
        self.assertEqual(self.client.get("/healthz").status_code, 200)
        page = self.client.get("/").get_data(as_text=True)
        self.assertIn("手摇八音盒排孔台", page)
        self.assertIn("C4", page)
        self.assertIn("C6", page)


if __name__ == "__main__":
    unittest.main(verbosity=2)
