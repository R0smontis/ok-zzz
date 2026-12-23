# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (v1.2.1, 1975f74b)
# 路径: bagel/gui/route_web_editor.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
"""贝果路线编辑器。共享原生任务的路线存储，浏览器端无游戏控制权限。"""
from __future__ import annotations

import atexit
import os
from threading import RLock
from typing import Any

from onedragon.utils.log_utils import log

from ..defs import RESOURCE_ROOT
from ..route.route_model import BagelKeycardRoom, BagelKeycardTag, BagelRoutePoint, BagelRouteRef
from ..route.route_store import BagelRouteConfigError, BagelRouteStore
from .local_web_server import LocalWebServer


class BagelRouteEditor:
    def __init__(self, store: BagelRouteStore, busy):
        self.store = store
        self.busy = busy
        self.lock = RLock()
        self.server: LocalWebServer | None = None

    def start(self) -> str:
        if self.server is None:
            self.server = LocalWebServer(
                RESOURCE_ROOT, state_provider=self.get_state_snapshot,
                command_handler=self.execute_command,
            )
            atexit.register(self.close)
        return self.server.index_url

    def close(self):
        if self.server:
            self.server.close()
            self.server = None
            atexit.unregister(self.close)

    def get_state_snapshot(self):
        with self.lock:
            payload, warning = self._build_catalog_payload()
            return dict(payload, status=warning or '就绪', status_error=bool(warning))

    def execute_command(self, cmd: str, args: dict[str, Any]):
        handlers = dict(create=self._cmd_create, copy=self._cmd_copy, save=self._cmd_save,
                        rename=self._cmd_rename, delete=self._cmd_delete, activate=self._cmd_activate,
                        activate_keycard=self._cmd_activate_keycard, validate=self._cmd_validate)
        with self.lock:
            try:
                if cmd not in handlers:
                    raise ValueError('未知路线操作')
                if cmd != 'validate' and self.busy():
                    raise ValueError('贝果计划运行中，请先停止任务')
                message, data = handlers[cmd](args)
            except (BagelRouteConfigError, ValueError, KeyError, TypeError, OSError) as error:
                return dict(ok=False, message=str(error), data=None)
            result = dict(ok=True, message=message, data=data)
            if cmd != 'validate':
                catalog, warning = self._build_catalog_payload()
                result['snapshot'] = catalog
                if self.server:
                    self.server.publish('data', catalog)
                if warning:
                    result['message'] += ' · ' + warning
            return result

    def _cmd_validate(self, args):
        route = self.store.trial_route(BagelRouteRef.from_json(args['ref']))
        return f'「{route.name}」校验通过 · {len(route.points)} 点', None

    def _build_catalog_payload(self) -> tuple[dict[str, Any], str | None]:
        """读取出生点、房间、路线与开启状态。

        配置损坏时仍返回出生点与路线供查看，开启状态全为关闭，并附带错误提示文字。
        """
        problems: dict[str, str] = {}
        room_problems: dict[str, str] = {}
        rooms: list[BagelKeycardRoom] = []
        warning: str | None = None
        try:
            catalog = self.store.load_catalog()
            spawns = catalog.spawns
            rooms = catalog.rooms
            routes = catalog.routes
            active = {route.ref for route in routes if catalog.is_active(route)}
            for spawn in spawns:
                problem = catalog.selection_problem(spawn.spawn_id)
                if problem is not None:
                    problems[spawn.spawn_id] = problem
            for room in rooms:
                problem = catalog.keycard_problem(room.room_id)
                if problem is not None:
                    room_problems[room.room_id] = problem
            if catalog.errors:
                warning = '；'.join(catalog.errors)
        except BagelRouteConfigError as error:
            log.error('读取贝果路线配置失败：%s', error)
            warning = f'路线配置无法使用：{error}'
            try:
                spawns = self.store.load_spawns()
            except BagelRouteConfigError:
                spawns = []
            try:
                rooms = self.store.load_rooms()
            except BagelRouteConfigError:
                rooms = []
            routes = self.store.load_routes()[0]
            active = set()
        payload = {
            'spawns': [
                dict(spawn.to_json(), problem=problems.get(spawn.spawn_id, ''))
                for spawn in spawns
            ],
            'rooms': [
                dict(room.to_json(), problem=room_problems.get(room.room_id, ''))
                for room in rooms
            ],
            'routes': [route.to_json(route.ref in active) for route in routes],
        }
        return payload, warning

    def _cmd_save(self, args: dict[str, Any]) -> tuple[str, Any]:
        """保存自定义路线的节点草稿；默认路线由存储模块拒绝。"""
        raw = args['points']
        if not isinstance(raw, list):
            raise ValueError('点位不是数组')
        points = [BagelRoutePoint.from_dict(item) for item in raw]
        route = self.store.save_custom_route(str(args['route_id']), points)
        log.info('贝果路线「%s」已保存 %s 点', route.name, len(points))
        return f'已保存「{route.name}」· {len(points)} 点', None

    def _cmd_activate(self, args: dict[str, Any]) -> tuple[str, Any]:
        """设置出生点当前开启的路线；ref 为 null 表示关闭。"""
        spawn_id = str(args['spawn_id'])
        ref = None if args.get('ref') is None else BagelRouteRef.from_json(args['ref'])
        self.store.set_active_route(spawn_id, ref)
        catalog = self.store.load_catalog()
        spawn = catalog.spawn(spawn_id)
        name = spawn.name if spawn is not None else spawn_id
        if ref is None:
            log.info('贝果出生点 %s 已关闭全部路线', name)
            return f'{name}已关闭路线，抽到时退出重开', None
        route = catalog.route(ref)
        log.info('贝果出生点 %s 开启路线 %s', name, ref)
        return f'{name}已开启「{route.name if route else ref.route_id}」', None

    def _cmd_activate_keycard(self, args: dict[str, Any]) -> tuple[str, Any]:
        """设置房间的开房卡开启选择：spawn_id 为 null 表示房间段，否则为该出生点的入口段。"""
        room_id = str(args['room_id'])
        spawn_id = None if args.get('spawn_id') is None else str(args['spawn_id'])
        ref = None if args.get('ref') is None else BagelRouteRef.from_json(args['ref'])
        self.store.set_keycard_route(room_id, spawn_id, ref)
        catalog = self.store.load_catalog()
        room = catalog.room(room_id)
        room_name = room.name if room is not None else room_id
        spawn = catalog.spawn(spawn_id) if spawn_id is not None else None
        where = (
            f'{room_name}的房间段'
            if spawn_id is None
            else f'{spawn.name if spawn else spawn_id}去{room_name}的入口段'
        )
        log.info('贝果开房卡 %s 设为 %s', where, ref)
        if ref is None:
            return f'已关闭{where}', None
        route = catalog.route(ref)
        return f'{where}已开启「{route.name if route else ref.route_id}」', None

    def _cmd_create(self, args: dict[str, Any]) -> tuple[str, Any]:
        """新增一条自定义路线，首点取出生点坐标；房间段取房间入口坐标。"""
        route = self.store.create_custom_route(
            str(args['name']),
            str(args.get('spawn_id') or ''),
            activate=bool(args.get('activate')),
            keycard=_keycard_arg(args),
        )
        log.info('贝果新增自定义路线「%s」（%s）', route.name, route.ref)
        return f'已新增「{route.name}」', route.ref.to_json()

    def _cmd_copy(self, args: dict[str, Any]) -> tuple[str, Any]:
        """复制路线为新的自定义路线，副本关闭。"""
        source = BagelRouteRef.from_json(args['ref'])
        route = self.store.copy_route(source, str(args['name']))
        log.info('贝果路线 %s 已复制为「%s」（%s）', source, route.name, route.ref)
        return f'已复制为「{route.name}」，副本未开启', route.ref.to_json()

    def _cmd_rename(self, args: dict[str, Any]) -> tuple[str, Any]:
        """修改自定义路线的显示名称。"""
        route = self.store.rename_custom_route(str(args['route_id']), str(args['name']))
        log.info('贝果路线 %s 改名为「%s」', route.ref, route.name)
        return f'已改名为「{route.name}」', None

    def _cmd_delete(self, args: dict[str, Any]) -> tuple[str, Any]:
        """删除自定义路线；开启中的先关闭。"""
        route_id = str(args['route_id'])
        self.store.delete_custom_route(route_id)
        log.info('贝果自定义路线 %s 已删除', route_id)
        return '已删除路线', None


def _keycard_arg(args: dict[str, Any]) -> BagelKeycardTag | None:
    """从命令参数取开房卡段标记；没有或为 null 表示跑刀路线。"""
    raw = args.get('keycard')
    return None if raw is None else BagelKeycardTag.from_json(raw)


_editor: BagelRouteEditor | None = None


def open_route_editor(ctx, busy):
    """仅在用户主动打开编辑器时启动系统浏览器。"""
    global _editor
    store = BagelRouteStore(ctx)
    if _editor and _editor.store.data_dir != store.data_dir:
        _editor.close()
        _editor = None
    if _editor is None:
        _editor = BagelRouteEditor(store, busy)
    os.startfile(_editor.start())
