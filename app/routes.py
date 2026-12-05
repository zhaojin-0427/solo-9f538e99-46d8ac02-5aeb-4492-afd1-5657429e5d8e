# -*- coding: utf-8 -*-
"""HTTP 路由：曲谱录入、实孔点记、排孔求解、补打纸样。"""
from flask import Blueprint, jsonify, render_template, request, abort

from . import config, models
from .solver import solve, SolverInputError

bp = Blueprint("main", __name__)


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


@bp.route("/healthz")
def healthz():
    return {"status": "ok"}
