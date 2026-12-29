"""The console's Tests page: what every suite checks, its saved results, and (on a test machine only) running them.

Running needs `SAARTHI_TEST_RUNS=true`, a checkout with the test files, and a server that is not production. Anywhere
else the page shows the results kept in the package, and the run call is refused.
"""

from __future__ import annotations

import asyncio
from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from saarthi.api.admin import _drained, admin
from saarthi.api.security import AdminPrincipal
from saarthi.evals import suites as st
from saarthi.evals.explain import explain

log = structlog.get_logger(__name__)
router = APIRouter(prefix="/v1/admin/tests", tags=["admin"], dependencies=[Depends(admin), Depends(_drained)])


class Session:
    """The suites being run now, one after another; one person's run at a time."""

    def __init__(self, picked: list[st.Suite]):
        self.picked = picked
        self.at = 0
        self.run: st.Run | None = None
        self.done: list[dict[str, Any]] = []
        self.task: asyncio.Task[None] | None = None

    @property
    def active(self) -> bool:
        return self.task is not None and not self.task.done()

    def view(self) -> dict[str, Any]:
        r = self.run
        return {
            "suites": [s.id for s in self.picked],
            "at": self.at,
            "suite": r.suite.id if r else None,
            "finished": len(r.cases) if r else 0,
            "total": r.total if r else 0,
            "counts": r.counts if r else {},
            "started": r.started.isoformat(timespec="seconds") if r else None,
            "cost_usd": round(sum(d["cost_usd"] for d in self.done) + (r.bench.cost if r and self.active else 0), 4),
            "last": [{k: c.get(k) for k in ("id", "name", "result")} for c in (r.cases[-6:] if r else [])][::-1],
        }


def _why_not(request: Request) -> str:
    s = request.app.state.rt.settings
    if not s.test_runs or s.env in ("staging", "prod"):
        return "Tests are not run on a server that answers customers: they would slow it down and cost model calls. They run on a test machine before each release, and their results are shown here. Open a set to see every check in it."
    if not st.can_run():
        return "The test files are not on this machine. These are the saved results."
    return ""


def _session(request: Request) -> Session | None:
    s: Session | None = getattr(request.app.state, "tests", None)
    return s if s and s.active else None


@router.get("")
async def overview(request: Request) -> dict[str, Any]:
    settings = request.app.state.rt.settings
    here = st.can_run()
    rows = []
    for s in st.SUITES:
        past = st.history(settings, s.id)
        whole = [h for h in past if not h["part"]]
        rows.append(
            {
                **{k: getattr(s, k) for k in ("id", "title", "kind", "what", "marked", "asks_model", "minutes")},
                "files": st.files_of(s),
                "count": (s.count() if here else 0) or (whole[0]["total"] if whole else 0),
                "cost_usd": st.cost_guess(settings, s),
                "last": whole[0] if whole else None,
                "history": past[:20],
            }
        )
    running = _session(request)
    return {
        "why_not": _why_not(request),
        "running": running.view() if running else None,
        "groups": [{"id": i, "title": t, "about": a} for i, t, a in st.GROUPS],
        "suites": rows,
    }


@router.get("/running")
async def running(request: Request) -> dict[str, Any]:
    s = _session(request)
    return {"running": s.view() if s else None}


@router.get("/{suite}/{run_id}")
async def one_run(request: Request, suite: str, run_id: str) -> dict[str, Any]:
    run = await asyncio.to_thread(st.read_run, request.app.state.rt.settings, suite, run_id)
    if not run:
        raise HTTPException(404, "no such run")
    return {**{k: v for k, v in run.items() if k != "history"}, "cases": [{**c, "does": explain(suite, c)} for c in run.get("cases", [])]}


class RunIn(BaseModel):
    suites: list[str] = Field(min_length=1, max_length=20)


@router.post("/run")
async def start(body: RunIn, request: Request, who: AdminPrincipal = Depends(admin)) -> dict[str, Any]:
    if why := _why_not(request):
        raise HTTPException(409, why)
    if _session(request):
        raise HTTPException(409, "tests are already running")
    if unknown := [i for i in body.suites if i not in st.BY_ID]:
        raise HTTPException(422, f"no such tests: {', '.join(unknown)}")
    app = request.app
    rt = app.state.rt
    session = Session([st.BY_ID[i] for i in dict.fromkeys(body.suites)])
    port = (request.scope.get("server") or ("", 8000))[1]

    async def work() -> None:
        for n, suite in enumerate(session.picked):
            session.at = n
            session.run = run = st.Run(suite, st.Bench(rt.settings, app.state.engine, f"http://127.0.0.1:{port}"), suite.count())
            await run.go()
            session.done.append(await asyncio.to_thread(run.save))

    await rt.db.audit(who.name, "tests.run", suites=body.suites)
    app.state.tests = session
    session.task = asyncio.create_task(work())
    return session.view()


@router.post("/stop")
async def stop(request: Request, who: AdminPrincipal = Depends(admin)) -> dict[str, bool]:
    s = _session(request)
    if s and s.task:
        s.task.cancel()
        await request.app.state.rt.db.audit(who.name, "tests.stop")
    return {"stopped": bool(s)}
