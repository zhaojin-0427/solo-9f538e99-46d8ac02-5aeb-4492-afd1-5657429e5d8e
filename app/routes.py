# -*- coding: utf-8 -*-
"""HTTP 路由：曲谱录入、实孔点记、排孔求解、补打纸样、摇速卡试算与跟拍复核。"""
from flask import Blueprint, jsonify, render_template, request, abort

from . import config, models
from .solver import solve, SolverInputError
from .speed import (
    solve_speed_card,
    verify_card,
    holes_fingerprint,
    as_int,
    SpeedInputError,
)

bp = Blueprint("main", __name__)

# 一键演示场景：32 列纸带上的跨段回位样例。
#   C5 第 5、6 列相邻过孔（只吃换速前段速率 a）；
#   G5 第 11、13 列相邻过孔对跨过换速列 12（间隔 = a + b，跨换速点）；
#   E5 第 13、14 列相邻过孔（只吃换速后段速率 b）；C6 第 20 列单孔。
# 换速候选只勾选全局空列第 12 列；试算首选匀速因 12750 不能被 31 整除而失败，
# 随后在第 12 列求出两段整数速率卡（具体速率以求解器确定性结果为准）。
DEMO_HOLES = [
    {"col": 5, "pitch": "C5"},
    {"col": 6, "pitch": "C5"},
    {"col": 11, "pitch": "G5"},
    {"col": 13, "pitch": "G5"},
    {"col": 13, "pitch": "E5"},
    {"col": 14, "pitch": "E5"},
    {"col": 20, "pitch": "C6"},
]
DEMO_SPEED_INPUTS = {
    "total_ms": 12750,
    "min_step_ms": 150,
    "max_step_ms": 1200,
    "return_ms": {"C5": 200, "G5": 700, "E5": 480, "C6": 300},
    "change_columns": [12],
}


# ---------------- 页面 ----------------

@bp.route("/")
def index():
    return render_template(
        "index.html",
        cols=config.COLS,
        pitches=config.PITCHES,
        max_notes=config.MAX_NOTES,
        pitch_mm=config.PITCH_MM,
    )


@bp.route("/tapes/<int:tape_id>/print")
def print_sheet(tape_id):
    tape = models.get_tape(tape_id)
    if tape is None:
        abort(404)
    plan = models.get_latest_plan(tape_id)
    result = plan["result"] if plan else None
    # 只有“最近一次求解可行”时才出待打孔纸样；无解 -> 撤下旧纸样，只留说明
    to_punch = result["to_punch"] if result and result.get("feasible") else []
    return render_template(
        "print.html",
        tape=tape,
        plan=plan,
        result=result,
        to_punch=to_punch,
        cols=config.COLS,
        pitches=config.PITCHES,
        pitch_mm=config.PITCH_MM,
        hole_d_mm=config.HOLE_DIAMETER_MM,
        leader_mm=config.ALIGN_LEADER_MM,
    )


# ---------------- 纸带 ----------------

@bp.route("/api/tapes", methods=["POST"])
def api_create_tape():
    data = request.get_json(silent=True) or {}
    tape_id = models.create_tape(data.get("name", ""))
    return jsonify({"tape_id": tape_id}), 201


@bp.route("/api/tapes")
def api_list_tapes():
    return jsonify({"tapes": models.list_tapes()})


@bp.route("/api/tapes/<int:tape_id>")
def api_get_tape(tape_id):
    tape = models.get_tape(tape_id)
    if tape is None:
        return jsonify({"error": "纸带不存在"}), 404
    return jsonify(
        {
            "tape": tape,
            "notes": models.get_score(tape_id),
            "holes": models.get_holes(tape_id),
            "plan": models.get_latest_plan(tape_id),
            "speed_card": models.get_latest_speed_card(tape_id),
        }
    )


# ---------------- 曲谱录入 ----------------

def _validate_notes(payload):
    notes = payload.get("notes")
    if not isinstance(notes, list) or not notes:
        raise SolverInputError("notes 必须是非空数组")
    if len(notes) > config.MAX_NOTES:
        raise SolverInputError(f"最多录入 {config.MAX_NOTES} 个音符")
    clean = []
    for i, n in enumerate(notes):
        if not isinstance(n, dict):
            raise SolverInputError(f"第 {i + 1} 个音符格式错误")
        try:
            beat = int(n["beat"])
        except (TypeError, ValueError):
            raise SolverInputError(f"第 {i + 1} 个音符拍位必须是整数")
        pitch = n.get("pitch")
        if not (1 <= beat <= config.MAX_BEAT):
            raise SolverInputError(f"第 {i + 1} 个音符拍位须在 1..{config.MAX_BEAT}")
        if pitch not in config.PITCH_SET:
            raise SolverInputError(f"第 {i + 1} 个音符音高 {pitch} 不在 C4..C6 自然音行")
        clean.append(
            {"beat": beat, "pitch": pitch, "can_drop": bool(n.get("can_drop", False))}
        )
    return clean


@bp.route("/api/tapes/<int:tape_id>/score", methods=["PUT"])
def api_save_score(tape_id):
    if models.get_tape(tape_id) is None:
        return jsonify({"error": "纸带不存在"}), 404
    try:
        notes = _validate_notes(request.get_json(silent=True) or {})
    except SolverInputError as e:
        return jsonify({"error": str(e)}), 400
    models.replace_score(tape_id, notes)
    return jsonify({"saved": len(notes), "notes": notes})


# ---------------- 实孔点记（误打也照录） ----------------

@bp.route("/api/tapes/<int:tape_id>/holes", methods=["POST", "DELETE"])
def api_hole(tape_id):
    if models.get_tape(tape_id) is None:
        return jsonify({"error": "纸带不存在"}), 404
    data = request.get_json(silent=True) or {}
    try:
        col = int(data.get("col"))
        pitch = data.get("pitch")
    except (TypeError, ValueError):
        return jsonify({"error": "col 必须是整数"}), 400
    if not (1 <= col <= config.COLS) or pitch not in config.PITCH_SET:
        return jsonify({"error": f"孔位须为 {config.LOWEST_PITCH}..{config.HIGHEST_PITCH} 行、1..{config.COLS} 列"}), 400

    if request.method == "POST":
        _, existed = models.add_hole(tape_id, col, pitch)
        return jsonify(
            {"col": col, "pitch": pitch, "existed": existed,
             "holes": models.get_holes(tape_id)}
        ), 200 if existed else 201

    removed = models.remove_hole(tape_id, col, pitch)
    return jsonify(
        {"col": col, "pitch": pitch, "removed": removed,
         "holes": models.get_holes(tape_id)}
    )


# ---------------- 排孔求解 ----------------

@bp.route("/api/tapes/<int:tape_id>/solve", methods=["POST"])
def api_solve(tape_id):
    if models.get_tape(tape_id) is None:
        return jsonify({"error": "纸带不存在"}), 404
    notes = models.get_score(tape_id)
    if not notes:
        return jsonify({"error": "请先录入曲谱"}), 400
    holes = models.get_holes(tape_id)
    try:
        result = solve(notes, holes)
    except SolverInputError as e:
        return jsonify({"error": str(e)}), 400
    models.save_plan(tape_id, result)   # 可行/无解都留档；无解即撤下旧纸样
    return jsonify(result)


# ---------------- 摇速卡（固定总时长计时 + 回位约束 + 跟拍复核） ----------------

def _parse_speed_payload(payload):
    """解析并规范化摇速卡试算输入；非法输入抛 SpeedInputError。"""
    if not isinstance(payload, dict):
        raise SpeedInputError("请求体必须是 JSON 对象")
    inputs = {
        "total_ms": payload.get("total_ms"),
        "min_step_ms": payload.get("min_step_ms"),
        "max_step_ms": payload.get("max_step_ms"),
        "return_ms": payload.get("return_ms") or {},
        "change_columns": payload.get("change_columns") or [],
    }
    # 提前做类型校验，错误信息直接面向摇手
    as_int(inputs["total_ms"], "总用时")
    as_int(inputs["min_step_ms"], "走一列用时下限")
    as_int(inputs["max_step_ms"], "走一列用时上限")
    if not isinstance(inputs["return_ms"], dict):
        raise SpeedInputError("各有孔音行最短回位时间必须是对象")
    if not isinstance(inputs["change_columns"], list):
        raise SpeedInputError("换速候选列必须是数组")
    return inputs


@bp.route("/api/tapes/<int:tape_id>/speed-card", methods=["POST"])
def api_speed_card(tape_id):
    """按服务端最新实孔试算摇速卡。请求体携带计时参数与勾选的空列候选。"""
    if models.get_tape(tape_id) is None:
        return jsonify({"error": "纸带不存在"}), 404
    try:
        inputs = _parse_speed_payload(request.get_json(silent=True) or {})
    except SpeedInputError as e:
        return jsonify({"error": str(e)}), 400

    holes = models.get_holes(tape_id)   # 始终以库里的最新实孔为准
    try:
        card = solve_speed_card(
            holes,
            total_ms=inputs["total_ms"],
            min_step_ms=inputs["min_step_ms"],
            max_step_ms=inputs["max_step_ms"],
            return_ms=inputs["return_ms"],
            change_columns=inputs["change_columns"],
        )
    except SpeedInputError as e:
        return jsonify({"error": str(e)}), 400

    card_id = models.save_speed_card(
        tape_id, inputs, card.get("holes_fingerprint"), card
    )
    return jsonify({"card_id": card_id, **card})


@bp.route("/api/tapes/<int:tape_id>/speed-cards/<int:card_id>/verify",
          methods=["POST"])
def api_verify_speed_card(tape_id, card_id):
    """点跟拍前按最新实孔复核已留档卡片；不合用返回 usable=false 与中文原因。"""
    if models.get_tape(tape_id) is None:
        return jsonify({"error": "纸带不存在"}), 404
    card_row = models.get_speed_card(card_id)
    if card_row is None or card_row["tape_id"] != tape_id:
        return jsonify({"error": "摇速卡不存在"}), 404

    holes = models.get_holes(tape_id)
    usable, reasons = verify_card(card_row["result"], holes, card_row["inputs"])
    return jsonify(
        {
            "card_id": card_id,
            "usable": usable,
            "reasons": reasons,
            "reason": "；".join(reasons) if reasons else None,
            "holes": holes,
            "current_holes_fingerprint": holes_fingerprint(holes),
            "card_holes_fingerprint": card_row.get("holes_fp"),
            "holes_changed": holes_fingerprint(holes) != card_row.get("holes_fp"),
        }
    )


@bp.route("/api/demo/seed", methods=["POST"])
def api_demo_seed():
    """一键载入“跨段回位”演示纸带（排孔台演示用夹具，写入 SQLite）。"""
    tape_id = models.create_tape("演示纸带·跨段回位")
    for h in DEMO_HOLES:
        models.add_hole(tape_id, h["col"], h["pitch"])
    return (
        jsonify(
            {
                "tape_id": tape_id,
                "name": "演示纸带·跨段回位",
                "holes": models.get_holes(tape_id),
                "inputs": DEMO_SPEED_INPUTS,
            }
        ),
        201,
    )


@bp.route("/healthz")
def healthz():
    return {"status": "ok"}
