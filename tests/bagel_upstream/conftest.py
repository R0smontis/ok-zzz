"""插件操作用 Mock 控制器，禁止给测试进程注册真实的退出清理。"""
import pytest


@pytest.fixture(autouse=True)
def no_controller_cleanup(monkeypatch):
    from zzz_od.application.bagel.operation import operation
    monkeypatch.setattr(operation, 'register_release_at_exit', lambda _ctx: None)
