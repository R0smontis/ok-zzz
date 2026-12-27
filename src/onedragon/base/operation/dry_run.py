"""Debug dry-run gate: stop an application before it enters a named node.

Used by the live-debug interface to walk a feature up to its entrance and verify
recognition without the step that spends resources or cannot be undone. The gate is
process-wide, empty by default, and covers only the next application run: it is
cleared when that run ends so later normal starts never inherit it.
"""
import threading
from functools import wraps

_lock = threading.Lock()
_stop_before: frozenset[str] = frozenset()
_hits: list[dict] = []
_owner: str | None = None
_active = False
_launch_id: str | None = None
_task_error: str | None = None
_resume_anchor = False
_patrol_route: str | None = None
_squad_checkpoint: tuple[str, object] | None = None
_resume_squad: object | None = None
_scope = threading.local()


def set_stop_before(nodes, *, owner=None, launch_id=None, resume_anchor=False, squad_from=None, route=None) -> None:
    global _stop_before, _owner, _active, _launch_id, _task_error, _resume_anchor
    global _squad_checkpoint, _resume_squad, _patrol_route
    with _lock:
        if route is not None and (owner != 'App_WorldPatrol' or not route or not launch_id):
            raise ValueError('单条路线仅支持锄大地单次调试')
        if resume_anchor and (owner != 'App_Bagel' or not launch_id):
            raise ValueError('仅贝果单次调试可接手锚点')
        if (owner or launch_id) and _owner:
            raise ValueError('已有任务持有调试断点')
        if squad_from is not None and (
                not launch_id or not squad_from or squad_from != _launch_id or _task_error
                or _squad_checkpoint is None or _squad_checkpoint[0] != owner
                or getattr(_squad_checkpoint[1], 'expired', False)):
            raise ValueError('请先运行同一任务并在出战前中止，核验编队')
        _resume_squad = _squad_checkpoint[1] if squad_from else None
        _squad_checkpoint = None
        _stop_before = frozenset(str(n) for n in nodes or ())
        _owner = owner
        _active = False
        _launch_id = launch_id
        _resume_anchor = resume_anchor
        _patrol_route = route
        _task_error = None
        _hits.clear()


def end_run(*, owner=None, pending_only=False, unowned_only=False) -> None:
    """Clear the gate after an application run; hits stay readable for the debug client."""
    global _stop_before, _owner, _active, _resume_anchor, _resume_squad, _patrol_route
    with _lock:
        if owner is not None and _owner != owner:
            return
        if (pending_only and _active) or (unowned_only and _owner is not None):
            return
        _stop_before = frozenset()
        _owner = None
        _active = False
        _resume_anchor = False
        _patrol_route = None
        _resume_squad = None


def task_scope(run):
    """排队时仅登记名称，执行本任务时才启用。准备配置和创建应用失败也要回收。"""
    @wraps(run)
    def guarded(task, *args, **kwargs):
        global _active, _task_error, _squad_checkpoint
        owner = type(task).__name__
        with _lock:
            if _owner is None:
                _squad_checkpoint = None
            claimed = _owner == owner and not _active
            if claimed:
                _active = True
            previous = getattr(_scope, 'launch_id', None)
            _scope.launch_id = _launch_id if claimed else None
        try:
            return run(task, *args, **kwargs)
        except Exception as exc:
            if claimed:
                # 任务配置失败可能早于应用创建，两次状态采样之间即可结束。
                # 仅记录异常类型，原文和参数留在本机日志。
                with _lock:
                    if _active and _owner == owner:
                        _task_error = type(exc).__name__
            raise
        finally:
            _scope.launch_id = previous
            if claimed:
                end_run(owner=owner)
    return guarded


def stop_before() -> frozenset[str]:
    return _stop_before


def previewing() -> bool:
    """断点属于当前执行中的任务时才延后写入应用记录。"""
    with _lock:
        return bool(_stop_before) and (_owner is None or _active)


def active_launch_id() -> str | None:
    """仅运行中的任务可为其应用结果绑定调试批次。"""
    with _lock:
        return _launch_id if _active else None


def resuming_anchor() -> bool:
    """只在本次贝果应用获得执行权后允许从锚点开始。"""
    with _lock:
        return (_resume_anchor and _active and _owner == 'App_Bagel'
                and getattr(_scope, 'launch_id', None) == _launch_id)


def patrol_route() -> str | None:
    """仅向持有本次调试批次的锄大地任务线程提供指定路线。"""
    with _lock:
        if (_active and _owner == 'App_WorldPatrol'
                and getattr(_scope, 'launch_id', None) == _launch_id):
            return _patrol_route
        return None


def resuming_squad(owner='App_WitheredDomain'):
    """只向执行同一应用的任务线程提供上次核验的编队。"""
    with _lock:
        if (_active and _owner == owner
                and getattr(_scope, 'launch_id', None) == _launch_id):
            return _resume_squad
        return None


def record_hit(operation: str, node: str) -> None:
    with _lock:
        _hits.append({'operation': operation, 'node': node})


def checkpoint(op, name: str) -> bool:
    """Stop at a node or immediately before an action inside a multi-step node."""
    global _squad_checkpoint
    if name not in _stop_before:
        return False
    with _lock:
        if name not in _stop_before or (_owner and not _active):
            return False
        _hits.append({'operation': op.op_name, 'node': name})
        if name == '出战' and _launch_id and getattr(_scope, 'launch_id', None) == _launch_id:
            if (_owner == 'App_WitheredDomain' and getattr(op, '_hollow_leader', None)
                    and getattr(op, 'mission_name', None)):
                _squad_checkpoint = (_owner, (op.mission_name, op._hollow_leader))
            if _owner in ('App_LostVoid', 'App_ShiyuDefense') and getattr(op, '_verified_squad', None) is not None:
                _squad_checkpoint = (_owner, op._verified_squad)
    # stop_running can itself notify listeners that read the current breakpoint.
    op.ctx.run_context.stop_running()
    return True


def hits() -> list[dict]:
    with _lock:
        return list(_hits)


def snapshot() -> dict:
    with _lock:
        ready = (_squad_checkpoint and not _active and not _task_error
                 and not getattr(_squad_checkpoint[1], 'expired', False))
        return dict(stop_before=sorted(_stop_before), hits=list(_hits), launch_id=_launch_id,
                    task_error=_task_error, squad_checkpoint=_squad_checkpoint[0] if ready else None)
