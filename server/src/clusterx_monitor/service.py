from __future__ import annotations

import asyncio
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import hashlib
import hmac
import json
import logging
import time
import uuid
from pathlib import Path
from typing import Any, AsyncIterator, Literal, TYPE_CHECKING
from urllib.parse import unquote

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import Message, Receive, Scope, Send
import yaml

from . import __version__
from .auth import AdminAuth, AdminSession, SESSION_COOKIE
from .elastic import ElasticCollector
from .models import GroupConfig, NodeAllocationConfig
from .policy import ConfigConflictError

if TYPE_CHECKING:
    pass

logger = logging.getLogger("clusterx_monitor")


class RequestRateLimiter:
    def __init__(self, *, limit: int, window_seconds: float, max_keys: int = 4096) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self.max_keys = max_keys
        self._events: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        events = self._events[key]
        while events and now - events[0] >= self.window_seconds:
            events.popleft()
        if len(events) >= self.limit:
            return False
        events.append(now)
        if len(self._events) > self.max_keys:
            oldest = min(self._events, key=lambda name: self._events[name][-1] if self._events[name] else 0)
            self._events.pop(oldest, None)
        return True


class StructuredGroupRequest(GroupConfig):
    """Editable group fields plus the server-derived count shown in the UI."""

    effective_member_count: int | None = Field(default=None, ge=0)


class StructuredGroupsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str = Field(min_length=1, max_length=128)
    node_allocation: NodeAllocationConfig = NodeAllocationConfig()
    groups: dict[str, StructuredGroupRequest]


from .runtime import MonitorRuntime as MonitorRuntime

class AdminLoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=1024)


class ConfigUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str = Field(min_length=1, max_length=128)
    text: str = Field(max_length=1_048_576)


class ConfigRollbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str = Field(min_length=1, max_length=128)
    backup_revision: str = Field(min_length=1, max_length=128)


class SnapshotResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    schema_version: Literal[2, 3]
    snapshot_id: str
    generated_at: str


class HistoryResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    points: list[dict[str, Any]] = Field(default_factory=list)
    storage: str | None = None


class ErrorResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    detail: str
    error_code: str | None = None
    request_id: str | None = None


class RequestBodyLimitMiddleware:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = str(scope.get("path") or "")
        method = str(scope.get("method") or "GET").upper()
        limit = (
            1_048_576 if path.startswith("/api/v1/admin/") and method in {"POST", "PUT", "PATCH"}
            else 4096 if path.startswith("/api/v1/subscriptions") and method in {"POST", "PUT", "DELETE"}
            else 262_144 if path == "/api/v1/plans" and method == "POST"
            else None
        )
        if limit is None:
            await self.app(scope, receive, send)
            return
        request_id = next((value.decode("latin1") for key, value in scope.get("headers", []) if key.lower() == b"x-request-id"), None) or uuid.uuid4().hex
        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        try:
            declared = int(headers.get(b"content-length", b"0"))
        except ValueError:
            declared = limit + 1
        if declared > limit:
            await JSONResponse({"detail": "request body is too large", "error_code": "request_too_large", "request_id": request_id[:128]}, status_code=413, headers={"X-Request-ID": request_id[:128]})(scope, receive, send)
            return
        consumed = 0
        buffered: list[Message] = []
        while True:
            message = await receive()
            buffered.append(message)
            if message["type"] == "http.request":
                consumed += len(message.get("body", b""))
                if consumed > limit:
                    await JSONResponse({"detail": "request body is too large", "error_code": "request_too_large", "request_id": request_id[:128]}, status_code=413, headers={"X-Request-ID": request_id[:128]})(scope, receive, send)
                    return
                if not message.get("more_body", False):
                    break
            elif message["type"] == "http.disconnect":
                break

        async def replay_receive() -> Message:
            if buffered:
                return buffered.pop(0)
            return {"type": "http.disconnect"}

        await self.app(scope, replay_receive, send)


def create_app(
    runtime: MonitorRuntime, *, static_dir: str | Path | None = None,
    auth: AdminAuth | None = None, allowed_hosts: list[str] | None = None,
    allowed_origins: list[str] | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        task = asyncio.create_task(runtime.run(), name="clusterx-monitor-refresh")
        try:
            yield
        finally:
            await runtime.close()
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    from .dashboard import router
    app = FastAPI(title="Clusterx Monitor", version=__version__, lifespan=lifespan)
    app.include_router(router(runtime))
    if runtime.notifications is not None:
        from .notifications.http import router as subscription_router
        app.include_router(subscription_router(runtime.notifications, runtime))
    app.add_middleware(RequestBodyLimitMiddleware)
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=allowed_hosts or ["127.0.0.1", "localhost", "[::1]", "testserver"],
    )
    if allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=allowed_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "OPTIONS"],
            allow_headers=["Content-Type", "X-CSRF-Token", "X-Request-ID"],
        )

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
        request.state.request_id = request_id[:128]
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        return response

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, error: HTTPException):
        detail = error.detail if isinstance(error.detail, str) else "request failed"
        response = JSONResponse({
            "detail": detail,
            "error_code": f"http_{error.status_code}",
            "request_id": getattr(request.state, "request_id", None),
        }, status_code=error.status_code, headers=error.headers)
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, _error: RequestValidationError):
        return JSONResponse({
            "detail": "request validation failed",
            "error_code": "validation_error",
            "request_id": getattr(request.state, "request_id", None),
        }, status_code=422)

    @app.exception_handler(Exception)
    async def unhandled_error(request: Request, error: Exception):
        logger.exception("unhandled monitor request error", extra={"request_id": getattr(request.state, "request_id", None)})
        return JSONResponse({
            "detail": "internal server error",
            "error_code": "internal_error",
            "request_id": getattr(request.state, "request_id", None),
        }, status_code=500)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        raw_path = request.scope.get("raw_path", request.url.path.encode("utf-8", errors="replace"))
        decoded_path = raw_path.decode("utf-8", errors="replace")
        for _ in range(2):
            decoded_path = unquote(decoded_path)
        normalized = decoded_path.replace("\\", "/")
        if normalized.startswith("//") or ".." in normalized.split("/") or "\\" in decoded_path:
            response = JSONResponse({"detail": "not found"}, status_code=404)
        else:
            response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "connect-src 'self'; img-src 'self' data:; object-src 'none'; "
            "frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if (
            request.url.path.startswith("/api/v1/admin/")
            or request.url.path.startswith("/api/v1/workloads/")
            or request.url.path.startswith("/api/v1/subscriptions")
        ):
            response.headers["Cache-Control"] = "no-store"
        if request.url.scheme == "https":
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    @app.get("/healthz")
    async def healthz() -> dict[str, Any]:
        return {"status": "ok", "service": "clusterx-monitor", "version": __version__}

    @app.get("/readyz")
    def readyz(response: Response) -> dict[str, Any]:
        interval = runtime.policy.policy.refresh_seconds if runtime.policy.configured else 30
        state = runtime.snapshots.status(interval * 2)
        ready = bool(runtime.policy.configured and state["ready"] and not state["stale"])
        if not ready:
            response.status_code = 503
        return {"status": "ready" if ready else "not_ready", "snapshot": state}

    @app.get("/metrics")
    def metrics() -> Response:
        status_data = runtime.snapshots.status(
            runtime.policy.policy.refresh_seconds * 2 if runtime.policy.configured else 60,
        )
        values = dict(runtime.metrics)
        values["snapshot_age_seconds"] = float(status_data.get("age_seconds") or 0)
        values["snapshot_stale"] = 1.0 if status_data.get("stale") else 0.0
        history = status_data.get("history") or {}
        values["sqlite_database_bytes"] = float(history.get("database_bytes") or 0)
        lines = []
        for key, value in sorted(values.items()):
            metric_type = "counter" if key.endswith("_total") else "gauge"
            lines.append(f"# TYPE clusterx_monitor_{key} {metric_type}")
            lines.append(f"clusterx_monitor_{key} {float(value):.6f}")
        return Response("\n".join(lines) + "\n", media_type="text/plain; version=0.0.4")

    @app.get("/api/v1/status")
    def status() -> dict[str, Any]:
        interval = runtime.policy.policy.refresh_seconds if runtime.policy.configured else 30
        return {
            "service": "clusterx-monitor",
            "version": __version__,
            "collecting": runtime.collecting,
            "skipped_refreshes": runtime.skipped_refreshes,
            "snapshot": runtime.snapshots.status(interval * 2),
            "policy": {
                "valid": runtime.policy.public_status()["valid"],
                "error": runtime.policy.error,
                "audit_error": runtime.policy.audit_error,
            },
            "setup_required": not runtime.policy.configured,
            "admin_enabled": auth is not None,
            "admin_configured": bool(auth and auth.configured),
            "history_init_error": runtime.history_init_error,
        }

    def snapshot_or_404(snapshot_id: str | None = None) -> dict[str, Any]:
        snapshot = runtime.snapshots.latest() if snapshot_id is None else runtime.snapshots.get(snapshot_id)
        if snapshot is None:
            raise HTTPException(status_code=404, detail="complete snapshot is unavailable")
        status_data = runtime.snapshots.status(runtime.policy.policy.refresh_seconds * 2)
        age=max(0,(datetime.now(timezone.utc)-datetime.fromisoformat(snapshot["generated_at"])).total_seconds())
        snapshot["freshness"] = {
            "age_seconds": age,
            "stale": age > runtime.policy.policy.refresh_seconds*2,
            "last_error": status_data["last_error"],
        }
        return snapshot

    @app.get("/api/v1/snapshots/latest", response_model=SnapshotResponse)
    def latest_snapshot(request: Request, response: Response) -> dict[str, Any] | Response:
        snapshot = snapshot_or_404()
        immutable = {**snapshot, "freshness": {k:v for k,v in snapshot["freshness"].items() if k!="age_seconds"}}
        etag = hashlib.sha256(json.dumps(immutable, sort_keys=True, default=str).encode()).hexdigest()
        response.headers["ETag"] = f'"{etag}"'
        if request.headers.get("if-none-match") == f'"{etag}"':
            return Response(status_code=304, headers={"ETag": f'"{etag}"'})
        return snapshot

    @app.get("/api/v1/snapshots")
    def snapshot_index() -> dict[str, Any]:
        return {"snapshots": runtime.snapshots.index()}

    @app.get("/api/v1/snapshots/compare")
    def compare_snapshots(from_snapshot_id: str, to_snapshot_id: str) -> dict[str, Any]:
        comparison = runtime.snapshots.compare(from_snapshot_id, to_snapshot_id)
        if comparison is None:
            raise HTTPException(status_code=404, detail="one or both snapshots are not retained")
        return comparison

    @app.get("/api/v1/snapshots/{snapshot_id}", response_model=SnapshotResponse)
    def get_snapshot(snapshot_id: str, request: Request, response: Response) -> dict[str, Any] | Response:
        snapshot = snapshot_or_404(snapshot_id)
        immutable = {**snapshot, "freshness": {k:v for k,v in snapshot["freshness"].items() if k!="age_seconds"}}
        etag = hashlib.sha256(json.dumps(immutable, sort_keys=True, default=str).encode()).hexdigest()
        response.headers["ETag"] = f'"{etag}"'
        if request.headers.get("if-none-match") == f'"{etag}"':
            return Response(status_code=304, headers={"ETag": f'"{etag}"'})
        return snapshot

    @app.get("/api/v1/snapshots/latest/workloads")
    def snapshot_workloads(
        limit: int = Query(default=100, ge=1, le=1000),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        snapshot = snapshot_or_404()
        rows = list(snapshot.get("workloads") or [])
        if snapshot.get("queue_mode") == "elastic":
            rows.extend(snapshot["pending_workloads"])
        return {"snapshot_id": snapshot["snapshot_id"], "offset": offset, "limit": limit,
                "total": len(rows), "workloads": rows[offset:offset + limit]}

    @app.get("/api/v1/access/nodes")
    def access_nodes(
        user: str | None = Query(default=None, max_length=256),
    ) -> dict[str, Any]:
        """Return public node access information for an explicitly named user."""
        snapshot = snapshot_or_404()
        if snapshot.get("queue_mode") == "elastic":
            raise HTTPException(410, "Fixed node assignments and planning are unavailable on elastic queues")
        allocation = snapshot.get("node_allocation") or {
            "enabled": False, "access_scope": "all",
        }
        all_nodes = list(snapshot.get("nodes") or [])
        if not allocation.get("enabled"):
            return {
                "snapshot_id": snapshot["snapshot_id"],
                "generated_at": snapshot["generated_at"],
                "freshness": snapshot.get("freshness"),
                "node_allocation": {
                    "enabled": False, "access_scope": "all",
                    "message": "node allocation policy is disabled; all queue nodes are available",
                },
                "identity": {
                    "requested_user": user,
                    "normalized_user": None if user is None else user.strip().lower(),
                    "group": None,
                    "status": "not-required",
                },
                "nodes": all_nodes,
            }
        normalized = (user or "").strip().lower()
        if not normalized:
            raise HTTPException(status_code=422, detail="user is required when node allocation is enabled")
        policy = runtime.policy.policy
        group = next(
            (name for name, config in policy.groups.items() if normalized in config.members),
            "default",
        )
        identity_status = "assigned" if any(
            normalized in config.members for config in policy.groups.values()
        ) else "unassigned"
        owned = [node for node in all_nodes if node.get("assigned_group") == group]
        return {
            "snapshot_id": snapshot["snapshot_id"],
            "generated_at": snapshot["generated_at"],
            "freshness": snapshot.get("freshness"),
            "node_allocation": {
                "enabled": True, "access_scope": "group-owned",
                "message": "nodes are selected from the resolved group-owned pool",
            },
            "identity": {
                "requested_user": user,
                "normalized_user": normalized,
                "group": group,
                "status": identity_status,
            },
            "nodes": owned,
        }

    @app.get("/api/v1/history", response_model=HistoryResponse)
    async def history(
        request: Request, response: Response,
        limit: int = Query(default=240, ge=2, le=800),
        since: str | None = Query(default=None), until: str | None = Query(default=None),
        resolution_seconds: int | None = Query(default=None, ge=1, le=604_800),
    ) -> dict[str, Any]:
        try:
            since_dt = None
            until_dt = None
            if since:
                since_dt = datetime.fromisoformat(since.replace("Z", "+00:00"))
            if until:
                until_dt = datetime.fromisoformat(until.replace("Z", "+00:00"))
            if since_dt and since_dt.tzinfo is None:
                since_dt = since_dt.replace(tzinfo=timezone.utc)
            if until_dt and until_dt.tzinfo is None:
                until_dt = until_dt.replace(tzinfo=timezone.utc)
            if since_dt and until_dt and since_dt > until_dt:
                raise ValueError("since must not be after until")
        except ValueError as error:
            raise HTTPException(status_code=422, detail="since and until must be ISO-8601 timestamps") from error
        result = await asyncio.to_thread(
            runtime.snapshots.history, limit, since=since, until=until,
            resolution_seconds=resolution_seconds,
        )
        etag = hashlib.sha256(json.dumps(result, sort_keys=True, default=str).encode()).hexdigest()
        response.headers["ETag"] = f'"{etag}"'
        if request.headers.get("if-none-match") == f'"{etag}"':
            return Response(status_code=304, headers={"ETag": f'"{etag}"'})
        return result

    def known_policy_users() -> set[str]:
        """Return the current user inventory used to derive default members."""
        latest = runtime.snapshots.latest() or {}
        users = {
            str(item.get("user")).strip().lower()
            for item in [*(latest.get("users") or []), *(latest.get("pending_workloads") or [])]
            if item.get("user") and item.get("user") != "unknown"
        }
        if runtime.policy.configured:
            users.update(
                member
                for group_name, group in runtime.policy.policy.groups.items()
                if group_name != "default"
                for member in group.members
            )
        return users

    @app.get("/api/v1/policy")
    def policy() -> dict[str, Any]:
        result = runtime.policy.public_status(known_users=known_policy_users())
        if isinstance(runtime.collector, ElasticCollector):
            result["queue_mode"] = "elastic"
            result["evaluation_behavior"] = {
                "gpu_quota": "Soft GPU targets allow sharing. Only unmet demand from other groups triggers coordination.",
                "default_group": "Remainder uses queue GPU quota after explicit targets, floored at zero.",
                "node_allocation": "No fixed node assignments or placement recommendations.",
            }
            result["status_definitions"] = {"burst": "Sharing", "coordinate": "Coordination requested", "unknown": "Incomplete evidence", "compliant": "Within target"}
            result.pop("rule_catalog", None)
        return result

    async def require_auth(request: Request) -> AdminSession:
        if auth is None:
            raise HTTPException(status_code=503, detail="administrator authentication is not configured")
        try:
            session = auth.session(request.cookies.get(SESSION_COOKIE))
        except RuntimeError as error:
            raise HTTPException(status_code=503, detail="administrator authentication is not initialized or is invalid") from error
        if session is None:
            raise HTTPException(status_code=401, detail="administrator authentication required")
        return session

    log_fetch_slots = asyncio.Semaphore(4)

    @app.get("/api/v1/workloads/{workload_id}/logs")
    async def workload_logs(
        workload_id: str,
        snapshot_id: str,
        worker: str,
        lines: int = Query(default=200, ge=1, le=2000),
    ) -> dict[str, Any]:
        runtime.metrics["realtime_log_requests_total"] += 1
        snapshot = runtime.snapshots.get(snapshot_id)
        if snapshot is None:
            raise HTTPException(status_code=404, detail="snapshot is not retained")
        workload = next(
            (
                item for item in [
                    *(snapshot.get("workloads") or []),
                    *(snapshot.get("pending_workloads") or []),
                ]
                if str(item.get("workload_id") or "") == workload_id
            ),
            None,
        )
        if workload is None:
            raise HTTPException(status_code=404, detail="workload is not in the snapshot")
        if workload.get("type") != "trainingJob" or workload.get("resource_basis") != "attributed":
            raise HTTPException(status_code=422, detail="realtime logs require a running training workload")
        resource_name = str(workload.get("resource_name") or "")
        allowed_workers = {
            str(item.get("pod") or "")
            for item in workload.get("placements") or []
            if item.get("pod")
        }
        if not resource_name:
            raise HTTPException(status_code=422, detail="workload log target is unavailable")
        if worker not in allowed_workers:
            raise HTTPException(status_code=422, detail="worker is not part of this snapshot workload")
        try:
            async with log_fetch_slots:
                content = await asyncio.wait_for(
                    asyncio.to_thread(
                        runtime.collector.get_realtime_log,
                        resource_name,
                        worker,
                        lines,
                    ),
                    timeout=30,
                )
        except TimeoutError as error:
            runtime.metrics["realtime_log_failures_total"] += 1
            raise HTTPException(status_code=504, detail="workload log request timed out") from error
        except ValueError as error:
            runtime.metrics["realtime_log_failures_total"] += 1
            raise HTTPException(status_code=422, detail="workload log request is invalid") from error
        except Exception as error:
            runtime.metrics["realtime_log_failures_total"] += 1
            raise HTTPException(status_code=502, detail="workload log is unavailable") from error
        return {
            "snapshot_id": snapshot_id,
            "workload_id": workload_id,
            "worker": worker,
            "lines": lines,
            "content": str(content or ""),
        }

    def require_same_origin_json(request: Request) -> None:
        origin = request.headers.get("origin")
        expected = f"{request.url.scheme}://{request.headers.get('host', '')}"
        if not origin or origin.rstrip("/") != expected.rstrip("/"):
            raise HTTPException(status_code=403, detail="same-origin request required")
        fetch_site = request.headers.get("sec-fetch-site")
        if fetch_site and fetch_site != "same-origin":
            raise HTTPException(status_code=403, detail="cross-site request rejected")
        if not request.headers.get("content-type", "").lower().startswith("application/json"):
            raise HTTPException(status_code=415, detail="application/json is required")

    async def require_admin_write(
        request: Request, session: AdminSession = Depends(require_auth),
    ) -> AdminSession:
        require_same_origin_json(request)
        if not hmac.compare_digest(
            request.headers.get("x-csrf-token", ""), session.csrf_token,
        ):
            raise HTTPException(status_code=403, detail="invalid CSRF token")
        return session

    @app.post("/api/v1/admin/login")
    async def admin_login(payload: AdminLoginRequest, request: Request, response: Response) -> dict[str, Any]:
        if auth is None:
            raise HTTPException(status_code=503, detail="administrator authentication is not configured")
        require_same_origin_json(request)
        client = request.client.host if request.client else "unknown"
        try:
            # Argon2's native verifier can deadlock when called from the
            # Python 3.14 thread helpers used by FastAPI/AnyIO.  Login is a
            # deliberately infrequent operation, so keep this security-
            # sensitive verification on the request loop instead of leaving
            # a request waiting forever in a worker thread.
            token, session = auth.login(payload.username, payload.password, client)
        except PermissionError as error:
            raise HTTPException(status_code=429, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=401, detail=str(error)) from error
        except (OSError, RuntimeError) as error:
            raise HTTPException(status_code=503, detail="administrator authentication is not initialized or is invalid") from error
        response.set_cookie(
            SESSION_COOKIE, token, httponly=True, secure=request.url.scheme == "https",
            samesite="strict", path="/", max_age=auth.session_ttl_hours * 3600,
        )
        return auth.public_session(session)

    @app.get("/api/v1/admin/session")
    async def admin_session(session: AdminSession = Depends(require_auth)) -> dict[str, Any]:
        assert auth is not None
        return auth.public_session(session)

    @app.post("/api/v1/admin/logout")
    async def admin_logout(
        request: Request, response: Response,
        _: AdminSession = Depends(require_admin_write),
    ) -> dict[str, bool]:
        assert auth is not None
        auth.logout(request.cookies.get(SESSION_COOKIE))
        response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="strict")
        return {"ok": True}

    def admin_config_payload() -> dict[str, Any]:
        result = runtime.policy.admin_config()
        latest = runtime.snapshots.latest() or {}
        result["snapshot_id"] = latest.get("snapshot_id")
        result["snapshot_generated_at"] = latest.get("generated_at")
        nodes = list(latest.get("nodes") or [])
        users = known_policy_users()
        if runtime.policy.configured:
            policy = runtime.policy.policy
            explicit_members = {
                member
                for group_name, group in policy.groups.items()
                if group_name != "default"
                for member in group.members
            }
            result["groups_structured"] = {
                "node_allocation": policy.node_allocation.model_dump(mode="json"),
                "groups": {
                    name: {
                        **group.model_dump(mode="json"),
                        "effective_member_count": (
                            len(users - explicit_members)
                            if name == "default" else len(group.members)
                        ),
                    }
                    for name, group in policy.groups.items()
                },
            }
        else:
            result["groups_structured"] = None
        if runtime.policy.configured:
            users.update(
                member for group in runtime.policy.policy.groups.values()
                for member in group.members
            )
        result["node_options"] = nodes
        result["member_options"] = sorted(users)
        return result

    @app.get("/api/v1/admin/config")
    async def admin_config(_: AdminSession = Depends(require_auth)) -> dict[str, Any]:
        return admin_config_payload()

    async def update_config(kind: str, payload: ConfigUpdateRequest, session: AdminSession) -> dict[str, Any]:
        try:
            # Policy updates are short, administrator-only operations.  Keep
            # them on the request loop: returning Pydantic/YAML objects from
            # the Python 3.14 thread helper can leave the request future
            # unresolved after the worker has finished.
            if kind == "groups" and isinstance(runtime.collector, ElasticCollector):
                groups = yaml.safe_load(payload.text) or {}
                if not isinstance(groups, dict) or not isinstance(groups.get("groups"), dict):
                    raise ValueError("分组配置格式错误")
                assignment = groups.get("node_allocation", {})
                if not isinstance(assignment, dict) or assignment.get("enabled") or any(
                    not isinstance(g, dict) or g.get("nodes") for g in groups["groups"].values()
                ):
                    raise ValueError("弹性队列不支持固定节点划分")
            runtime.policy.update_config(
                kind, payload.text, payload.revision, actor=session.username,
            )
        except ConfigConflictError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except (OSError, ValueError, ValidationError, yaml.YAMLError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        if runtime.policy.configured:
            runtime.request_config_refresh()
        # Keep every admin mutation response shape identical to GET /config so
        # the editor can continue working without a second privileged request.
        return admin_config_payload()

    @app.put("/api/v1/admin/config/resource")
    async def update_resource_config(
        payload: ConfigUpdateRequest,
        session: AdminSession = Depends(require_admin_write),
    ) -> dict[str, Any]:
        return await update_config("resource", payload, session)

    @app.put("/api/v1/admin/config/groups")
    async def update_group_config(
        payload: ConfigUpdateRequest,
        session: AdminSession = Depends(require_admin_write),
    ) -> dict[str, Any]:
        return await update_config("groups", payload, session)

    @app.put("/api/v1/admin/config/groups-structured")
    async def update_structured_group_config(
        payload: StructuredGroupsRequest,
        session: AdminSession = Depends(require_admin_write),
    ) -> dict[str, Any]:
        text = yaml.safe_dump({
            "schema_version": 1,
            "node_allocation": payload.node_allocation.model_dump(mode="json"),
            "groups": {
                name: group.model_dump(
                    mode="json", exclude_none=True, exclude={"effective_member_count"},
                )
                for name, group in payload.groups.items()
            },
        }, sort_keys=False, allow_unicode=True)
        return await update_config(
            "groups", ConfigUpdateRequest(revision=payload.revision, text=text), session,
        )

    async def rollback_config(
        kind: str, payload: ConfigRollbackRequest, session: AdminSession,
    ) -> dict[str, Any]:
        try:
            result = runtime.policy.rollback_config(
                kind, payload.revision, payload.backup_revision, actor=session.username,
            )
        except ConfigConflictError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except (OSError, ValueError, ValidationError, yaml.YAMLError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        runtime.request_config_refresh()
        return result

    @app.post("/api/v1/admin/config/resource/rollback")
    async def rollback_resource_config(
        payload: ConfigRollbackRequest,
        session: AdminSession = Depends(require_admin_write),
    ) -> dict[str, Any]:
        return await rollback_config("resource", payload, session)

    @app.post("/api/v1/admin/config/groups/rollback")
    async def rollback_group_config(
        payload: ConfigRollbackRequest,
        session: AdminSession = Depends(require_admin_write),
    ) -> dict[str, Any]:
        return await rollback_config("groups", payload, session)

    sse_slots = asyncio.Semaphore(100)

    @app.get("/api/v1/events")
    async def events() -> StreamingResponse:
        async def generate() -> AsyncIterator[str]:
            await sse_slots.acquire()
            last_id: str | None = None
            try:
                while not runtime.stop_event.is_set():
                    latest = runtime.snapshots.head()[0]
                    current = str(latest["snapshot_id"]) if latest else None
                    if current and current != last_id:
                        last_id = current
                        yield "event: snapshot\ndata: " + json.dumps({
                            "snapshot_id": current,
                            "generated_at": latest["generated_at"],
                        }) + "\n\n"
                    try:
                        async with runtime.snapshot_event:
                            await asyncio.wait_for(runtime.snapshot_event.wait(), 15)
                    except asyncio.TimeoutError:
                        yield "event: health\ndata: " + json.dumps({"failed":bool(runtime.snapshots.last_error)})+"\n\n"
            finally:
                sse_slots.release()
        return StreamingResponse(
            generate(), media_type="text/event-stream",
            headers={"Cache-Control": "no-cache, no-store", "X-Accel-Buffering": "no"},
        )

    if static_dir is None:
        return app
    root = Path(static_dir)
    assets = root / "assets"
    if assets.is_dir() and not assets.is_symlink():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")
    index_file = root / "index.html"
    if index_file.is_file() and not index_file.is_symlink():
        @app.get("/", include_in_schema=False)
        async def index() -> FileResponse:
            return FileResponse(index_file)

        @app.get("/config.js", include_in_schema=False)
        async def web_config():
            config = root / "config.js"
            if config.is_file() and not config.is_symlink():
                return FileResponse(config, media_type="application/javascript", headers={"Cache-Control":"no-store"})
            return Response("", media_type="application/javascript")

        @app.get("/clusterx-icon.svg", include_in_schema=False)
        async def clusterx_icon():
            icon_file = root / "clusterx-icon.svg"
            if not icon_file.is_file() or icon_file.is_symlink():
                return JSONResponse({"detail": "not found"}, status_code=404)
            return FileResponse(icon_file, media_type="image/svg+xml")

        @app.get("/{path:path}", include_in_schema=False)
        async def spa(path: str):
            parts = Path(path.replace("\\", "/")).parts
            if path == "assets" or path.startswith(("api/", "assets/", "/")) or ".." in parts or "\\" in path:
                return JSONResponse({"detail": "not found"}, status_code=404)
            return FileResponse(index_file)
    return app
