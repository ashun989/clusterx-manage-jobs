"""Opt-in account rules. Manual task preferences and explicit opt-outs win."""

import json
from .rules import RULES, identity, key_for
from .store import RateLimit

DDL = """
CREATE TABLE IF NOT EXISTS account_watch(
 email TEXT,cluster TEXT,queue TEXT,account TEXT NOT NULL,events TEXT NOT NULL,
 minutes INTEGER NOT NULL,PRIMARY KEY(email,cluster,queue));
CREATE TABLE IF NOT EXISTS auto_follow(
 subscription TEXT PRIMARY KEY REFERENCES subscription(id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS watch_skip(
 email TEXT,cluster TEXT,queue TEXT,kind TEXT,uid TEXT,
 PRIMARY KEY(email,cluster,queue,kind,uid));
"""


def settings(store, email, scope):
    with store.transaction(write=False) as db:
        rec = db.execute(
            "SELECT * FROM account_watch WHERE email=? AND cluster=? AND queue=?",
            (email, *scope),
        ).fetchone()
        if rec:
            return dict(
                account=rec["account"],
                events=json.loads(rec["events"]),
                queue_minutes=rec["minutes"],
            )
        return None


def save(store, email, scope, payload):
    with store.transaction() as db:
        # Only remove follows created by this rule. Edited tasks are detached.
        prior = db.execute(
            """SELECT a.subscription FROM auto_follow a JOIN subscription s ON a.subscription=s.id
            JOIN target t ON s.target=t.id WHERE s.email=? AND t.cluster=? AND t.queue=?""",
            (email, *scope),
        ).fetchall()
        for row in prior:
            store.remove(db, row[0], skip=False)
        db.execute(
            "DELETE FROM account_watch WHERE email=? AND cluster=? AND queue=?",
            (email, *scope),
        )
        if payload.account:
            db.execute(
                "INSERT INTO account_watch VALUES(?,?,?,?,?,?)",
                (
                    email,
                    *scope,
                    payload.account,
                    json.dumps(payload.events),
                    payload.queue_minutes,
                ),
            )


def sync(store, snapshot):
    scope = (snapshot["cluster"], snapshot["queue"])
    with store.transaction(write=False) as db:
        if not db.execute(
            "SELECT 1 FROM account_watch WHERE cluster=? AND queue=?", scope
        ).fetchone():
            return
    with store.transaction() as db:
        for cfg in db.execute(
            "SELECT * FROM account_watch WHERE cluster=? AND queue=?", scope
        ).fetchall():
            email = cfg["email"]
            existing = set(
                db.execute(
                    """SELECT t.kind,t.uid FROM subscription s JOIN target t ON s.target=t.id
                WHERE s.email=? AND t.cluster=? AND t.queue=?
                UNION SELECT kind,uid FROM watch_skip WHERE email=? AND cluster=? AND queue=?""",
                    (email, *scope, email, *scope),
                ).fetchall()
            )
            keys = {tuple(k) for k in existing}
            for task in snapshot["workloads"] + snapshot.get("pending_workloads", []):
                key = identity(task)
                if task.get("user") != cfg["account"] or not key or key in keys:
                    continue
                rules = [
                    key_for(e, cfg["minutes"])
                    for e in json.loads(cfg["events"])
                    if e in RULES
                    and key[0] in RULES[e].kinds
                    and (not task.get("cpu_spot") or e == "policy.resources")
                ]
                try:
                    store.save_follow(db, email, scope, task, rules, replace=False)
                except RateLimit:
                    break
                db.execute(
                    """INSERT OR IGNORE INTO auto_follow SELECT s.id FROM subscription s
                    JOIN target t ON s.target=t.id WHERE s.email=? AND t.cluster=? AND t.queue=? AND t.kind=? AND t.uid=?""",
                    (email, *scope, *key),
                )
                keys.add(key)
