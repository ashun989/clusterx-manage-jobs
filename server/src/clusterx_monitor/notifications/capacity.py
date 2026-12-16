"""Mailbox-scoped availability watches using the existing verified session and outbox."""

import json
import secrets
from pydantic import BaseModel, ConfigDict, Field
from ..planner import estimate

DDL = """
CREATE TABLE IF NOT EXISTS capacity_watch (
 id TEXT PRIMARY KEY, email TEXT NOT NULL, cluster TEXT NOT NULL, queue TEXT NOT NULL,
 spec TEXT NOT NULL, created REAL NOT NULL, expires REAL NOT NULL,
 observed REAL, since REAL, fired REAL, armed INTEGER DEFAULT 1,
 UNIQUE(email,cluster,queue)
);
"""


class Watch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    nodes: int = Field(ge=1, le=5000)
    gpu: int = Field(ge=1, le=1024)
    account: str | None = Field(default=None, max_length=160)
    quiet: bool = False
    minutes: int = Field(default=3, ge=1, le=60)
    hours: int = Field(default=24, ge=1, le=168)
    repeat: bool = False


def current(store, email, scope):
    with store.transaction(write=False) as db:
        row = db.execute(
            "SELECT * FROM capacity_watch WHERE email=? AND cluster=? AND queue=? AND expires>?",
            (email, *scope, store.clock()),
        ).fetchone()
        if row:
            return dict(
                **json.loads(row["spec"]),
                expires=row["expires"],
                since=row["since"],
                fired=row["fired"],
            )
    return None


def save(store, email, scope, spec):
    now = store.clock()
    with store.transaction() as db:
        db.execute(
            "DELETE FROM capacity_watch WHERE email=? AND cluster=? AND queue=?",
            (email, *scope),
        )
        if spec:
            db.execute(
                """INSERT INTO capacity_watch(id,email,cluster,queue,spec,created,expires)
                VALUES(?,?,?,?,?,?,?)""",
                (
                    secrets.token_urlsafe(32),
                    email,
                    *scope,
                    spec.model_dump_json(),
                    now,
                    now + 3600 * spec.hours,
                ),
            )


def observe(store, d, at, interval):
    if not d.get("planning") or store.paused:
        return
    now = store.clock()
    scope = (d["cluster"], d["queue"])
    with store.transaction() as db:
        rows = db.execute(
            "SELECT * FROM capacity_watch WHERE cluster=? AND queue=? AND expires>? AND created<=?",
            (*scope, now, at),
        ).fetchall()
        for row in rows:
            spec = Watch.model_validate_json(row["spec"])
            key = row["id"]
            last = row["observed"]
            if last is not None and last >= at:
                continue
            since = row["since"]
            fired = row["fired"]
            armed = row["armed"]
            if last is None or at - last > interval * 1.6:
                since = None
            try:
                plan = estimate(d, spec.gpu, spec.nodes, spec.account)
            except ValueError:
                plan = None
            valid = bool(
                plan
                and plan["fits"] is not None
                and d.get("pending_complete")
                and d.get("policy_config", {}).get("valid", True)
            )
            ok = valid and plan["fits"]
            if valid and spec.account:
                group = plan["group"]
                valid = bool(group)
                ok = valid and ok and not group["over"]
            if spec.quiet:
                ok = ok and not d["queues"]["elastic"]["waiting"]
            if not ok:
                since = None
                if valid and spec.repeat:
                    armed = 1
                db.execute(
                    "UPDATE delivery SET state='cancelled' WHERE ref=? AND category='capacity' AND state='pending'",
                    (key,),
                )
            else:
                if since is None:
                    since = at
                if (
                    armed
                    and at - since >= 60 * spec.minutes
                    and (not fired or at - fired >= 1800)
                ):
                    fired, armed = at, 0
                    store.enqueue(
                        db,
                        store.digest("capacity", f"{key}:{at}"),
                        "capacity",
                        key,
                        "capacity",
                        dict(
                            at=at,
                            gpu=spec.gpu,
                            nodes=spec.nodes,
                            minutes=spec.minutes,
                            available=plan["tier"]["fits"],
                        ),
                        now,
                        min(row["expires"], at + interval * 2),
                    )
            db.execute(
                "UPDATE capacity_watch SET observed=?,since=?,fired=?,armed=? WHERE id=?",
                (at, since, fired, armed, key),
            )
