# -*- coding: utf-8 -*-
"""SQLite 存储层。

四张表：
- tapes          一条纸带（一份曲谱 + 其上全部实孔 + 最近一次排孔方案）
- score_notes    曲谱音符：原拍位、原音高、是否可降八度（最多 16 个）
- actual_holes   制带人在图上点记的实孔（误打也照录，只能显式撤销点记）
- plans          每次求解的方案留档（含无解记录，用于撤下旧纸样的审计）
"""
import sqlite3
from datetime import datetime, timezone

from flask import current_app, g


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(
            current_app.config["DATABASE"],
            detect_types=sqlite3.PARSE_DECLTYPES,
        )
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    db = get_db()
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS tapes (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            name        TEXT NOT NULL DEFAULT '未命名纸带',
            created_at  TEXT NOT NULL,
            updated_at  TEXT NOT NULL,
            -- 最近一次求解结论；无解时 feasible=0，前端据此撤下旧纸样
            last_feasible INTEGER,
            last_reason   TEXT,
            last_solved_at TEXT
        );

        CREATE TABLE IF NOT EXISTS score_notes (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            tape_id   INTEGER NOT NULL REFERENCES tapes(id) ON DELETE CASCADE,
            position  INTEGER NOT NULL,      -- 录入顺序 0..15
            beat      INTEGER NOT NULL,      -- 原拍位（列号 1..32）
            pitch     TEXT NOT NULL,         -- 原音高 C4..C6 自然音
            can_drop  INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS actual_holes (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            tape_id   INTEGER NOT NULL REFERENCES tapes(id) ON DELETE CASCADE,
            col       INTEGER NOT NULL,
            pitch     TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(tape_id, col, pitch)      -- 同格重复点记幂等
        );

        CREATE TABLE IF NOT EXISTS plans (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            tape_id     INTEGER NOT NULL REFERENCES tapes(id) ON DELETE CASCADE,
            feasible    INTEGER NOT NULL,
            reason      TEXT,
            result_json TEXT NOT NULL,       -- solve() 完整返回值快照
            created_at  TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS speed_cards (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            tape_id       INTEGER NOT NULL REFERENCES tapes(id) ON DELETE CASCADE,
            feasible      INTEGER NOT NULL,
            mode          TEXT,              -- constant / change / NULL(无解)
            change_col    INTEGER,           -- 换速列（仅 change）
            inputs_json   TEXT NOT NULL,     -- 计时输入（总用时/上下限/回位表/候选列）
            holes_fp      TEXT NOT NULL,     -- 试算时最新实孔指纹
            result_json   TEXT NOT NULL,     -- speed.solve_speed_card() 完整卡片
            created_at    TEXT NOT NULL
        );
        """
    )
    db.commit()


def init_app(app):
    app.teardown_appcontext(close_db)
    with app.app_context():
        init_db()


# ---------------- 纸带 ----------------

def create_tape(name):
    db = get_db()
    now = _now()
    cur = db.execute(
        "INSERT INTO tapes (name, created_at, updated_at) VALUES (?, ?, ?)",
        (name or "未命名纸带", now, now),
    )
    db.commit()
    return cur.lastrowid


def get_tape(tape_id):
    row = get_db().execute("SELECT * FROM tapes WHERE id = ?", (tape_id,)).fetchone()
    return dict(row) if row else None


def list_tapes():
    rows = get_db().execute(
        "SELECT id, name, updated_at, last_feasible FROM tapes ORDER BY id DESC"
    ).fetchall()
    return [dict(r) for r in rows]


# ---------------- 曲谱 ----------------

def replace_score(tape_id, notes):
    db = get_db()
    db.execute("DELETE FROM score_notes WHERE tape_id = ?", (tape_id,))
    for pos, n in enumerate(notes):
        db.execute(
            "INSERT INTO score_notes (tape_id, position, beat, pitch, can_drop)"
            " VALUES (?, ?, ?, ?, ?)",
            (tape_id, pos, int(n["beat"]), n["pitch"], 1 if n.get("can_drop") else 0),
        )
    db.execute("UPDATE tapes SET updated_at = ? WHERE id = ?", (_now(), tape_id))
    db.commit()


def get_score(tape_id):
    rows = get_db().execute(
        "SELECT beat, pitch, can_drop FROM score_notes"
        " WHERE tape_id = ? ORDER BY position",
        (tape_id,),
    ).fetchall()
    return [
        {"beat": r["beat"], "pitch": r["pitch"], "can_drop": bool(r["can_drop"])}
        for r in rows
    ]


# ---------------- 实孔 ----------------

def add_hole(tape_id, col, pitch):
    """点记一个实孔；重复点记同一格幂等。返回 (记录数, 是否已存在)。"""
    db = get_db()
    exists = db.execute(
        "SELECT 1 FROM actual_holes WHERE tape_id = ? AND col = ? AND pitch = ?",
        (tape_id, col, pitch),
    ).fetchone()
    if exists:
        return 0, True
    db.execute(
        "INSERT INTO actual_holes (tape_id, col, pitch, created_at)"
        " VALUES (?, ?, ?, ?)",
        (tape_id, col, pitch, _now()),
    )
    db.execute("UPDATE tapes SET updated_at = ? WHERE id = ?", (_now(), tape_id))
    db.commit()
    return 1, False


def remove_hole(tape_id, col, pitch):
    db = get_db()
    cur = db.execute(
        "DELETE FROM actual_holes WHERE tape_id = ? AND col = ? AND pitch = ?",
        (tape_id, col, pitch),
    )
    db.execute("UPDATE tapes SET updated_at = ? WHERE id = ?", (_now(), tape_id))
    db.commit()
    return cur.rowcount


def get_holes(tape_id):
    rows = get_db().execute(
        "SELECT col, pitch FROM actual_holes WHERE tape_id = ? ORDER BY col, pitch",
        (tape_id,),
    ).fetchall()
    return [{"col": r["col"], "pitch": r["pitch"]} for r in rows]


# ---------------- 方案留档 ----------------

def save_plan(tape_id, result):
    import json

    db = get_db()
    now = _now()
    db.execute(
        "INSERT INTO plans (tape_id, feasible, reason, result_json, created_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (
            tape_id,
            1 if result["feasible"] else 0,
            result.get("reason"),
            json.dumps(result, ensure_ascii=False),
            now,
        ),
    )
    db.execute(
        "UPDATE tapes SET last_feasible = ?, last_reason = ?, last_solved_at = ?,"
        " updated_at = ? WHERE id = ?",
        (
            1 if result["feasible"] else 0,
            result.get("reason"),
            now,
            now,
            tape_id,
        ),
    )
    db.commit()


def get_latest_plan(tape_id):
    import json

    row = get_db().execute(
        "SELECT * FROM plans WHERE tape_id = ? ORDER BY id DESC LIMIT 1",
        (tape_id,),
    ).fetchone()
    if not row:
        return None
    out = dict(row)
    out["result"] = json.loads(out.pop("result_json"))
    return out


# ---------------- 摇速卡留档 ----------------

def save_speed_card(tape_id, inputs, holes_fp, result):
    """每次摇速卡试算都留档（可行/无解均存），返回卡片 id。"""
    import json

    db = get_db()
    cur = db.execute(
        "INSERT INTO speed_cards"
        " (tape_id, feasible, mode, change_col, inputs_json, holes_fp,"
        "  result_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            tape_id,
            1 if result.get("feasible") else 0,
            result.get("mode"),
            result.get("change_col"),
            json.dumps(inputs, ensure_ascii=False),
            holes_fp,
            json.dumps(result, ensure_ascii=False),
            _now(),
        ),
    )
    db.commit()
    return cur.lastrowid


def _row_to_speed_card(row):
    import json

    out = dict(row)
    out["inputs"] = json.loads(out.pop("inputs_json"))
    out["result"] = json.loads(out.pop("result_json"))
    return out


def get_speed_card(card_id):
    row = get_db().execute(
        "SELECT * FROM speed_cards WHERE id = ?", (card_id,)
    ).fetchone()
    return _row_to_speed_card(row) if row else None


def get_latest_speed_card(tape_id):
    row = get_db().execute(
        "SELECT * FROM speed_cards WHERE tape_id = ? ORDER BY id DESC LIMIT 1",
        (tape_id,),
    ).fetchone()
    return _row_to_speed_card(row) if row else None
