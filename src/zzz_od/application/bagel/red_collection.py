# -*- coding: utf-8 -*-
"""贝果红色品质收集：内置资料库、图鉴拥有状态与完成判定。

资料库随仓库分发，记录当前版本每件红色物品是仍可收集、已绝版，还是
无法在局内拾取。只有 ``collectible`` 项进入收集清单；已绝版与非局内
拾取项保留在库中但不计入完成条件，也不应成为优先拾取目标。
"""
from __future__ import annotations

import json
import os
import unicodedata
from collections import Counter
from difflib import SequenceMatcher
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Iterable

import yaml
from onedragon.utils.log_utils import log

from .defs import RESOURCE_ROOT, get_plugin_data_dir

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext

DATABASE_VERSION: int = 1
DATABASE_PATH: tuple[str, ...] = ('assets', 'game_data', 'bagel', 'red_collection.yml')
STATE_VERSION: int = 1
STATE_FILE_NAME: str = 'red_collection_state.json'
STATUS_RED_DONE: str = '红色品质物品已全部收集'

AVAILABILITY_COLLECTIBLE: str = 'collectible'
AVAILABILITY_OUT_OF_PRINT: str = 'out_of_print'
AVAILABILITY_NOT_PICKABLE: str = 'not_pickable'
AVAILABILITY_LABELS: dict[str, str] = {
    AVAILABILITY_COLLECTIBLE: '可收集',
    AVAILABILITY_OUT_OF_PRINT: '已绝版',
    AVAILABILITY_NOT_PICKABLE: '非局内拾取',
}


class RedCollectionError(Exception):
    """资料库或状态文件不可用。"""


def normalize_item_name(value: object) -> str:
    """归一化物品名：全半角统一，只保留字母、数字与汉字，去掉引号书名号等标点。"""
    text = unicodedata.normalize('NFKC', str(value or ''))
    return ''.join(ch for ch in text if ch.isalnum())


def red_catalog_path() -> Path:
    return RESOURCE_ROOT.joinpath(*DATABASE_PATH)


def _parse_key(value: object) -> str:
    key = normalize_item_name(value)
    if not key:
        raise RedCollectionError('红色物品名为空或无法识别')
    return key


@dataclass(frozen=True)
class RedCollectionItem:
    """资料库中的一件红色物品。"""

    item_id: int
    name: str
    category: str
    availability: str
    maps: tuple[str, ...] = ()
    source: str = ''

    @property
    def key(self) -> str:
        return _parse_key(self.name)

    @property
    def collectible(self) -> bool:
        return self.availability == AVAILABILITY_COLLECTIBLE

    @property
    def excluded_reason(self) -> str:
        return AVAILABILITY_LABELS.get(self.availability, self.availability)


@dataclass(frozen=True)
class RedCollectionCatalog:
    """红色物品资料库快照。"""

    version: int
    game_version: str
    season: str
    checked_at: str
    rules: dict[str, str]
    excluded_categories: dict[str, str]
    items: tuple[RedCollectionItem, ...]
    by_key: dict[str, RedCollectionItem] = field(compare=False, repr=False)

    @classmethod
    def from_dict(cls, raw: object) -> 'RedCollectionCatalog':
        if not isinstance(raw, dict):
            raise RedCollectionError('资料库顶层必须是对象')
        version = raw.get('version')
        if type(version) is not int or version != DATABASE_VERSION:
            raise RedCollectionError(f'资料库版本不受支持：{version!r}')
        game_version = str(raw.get('game_version') or '').strip()
        if not game_version:
            raise RedCollectionError('资料库缺少 game_version')
        raw_items = raw.get('items')
        if not isinstance(raw_items, list) or not raw_items:
            raise RedCollectionError('资料库没有物品清单')
        rules = raw.get('rules')
        if not isinstance(rules, dict):
            rules = {}
        excluded = raw.get('excluded_categories')
        if not isinstance(excluded, dict):
            excluded = {}
        items: list[RedCollectionItem] = []
        seen: dict[str, str] = {}
        by_key: dict[str, RedCollectionItem] = {}
        for row in raw_items:
            if not isinstance(row, dict):
                raise RedCollectionError('资料库物品条目必须是对象')
            item_id = row.get('id')
            if type(item_id) is not int or item_id <= 0:
                raise RedCollectionError(f'物品编号无效：{item_id!r}')
            name = str(row.get('name') or '').strip()
            key = _parse_key(name)
            if key in seen:
                raise RedCollectionError(f'资料库物品重名：{name} 与 {seen[key]}')
            availability = row.get('availability')
            if availability not in AVAILABILITY_LABELS:
                raise RedCollectionError(f'{name} 的 availability 无效：{availability!r}')
            raw_maps = row.get('maps') or []
            if not isinstance(raw_maps, list) or any(not isinstance(item, str) for item in raw_maps):
                raise RedCollectionError(f'{name} 的 maps 必须是文本列表')
            item = RedCollectionItem(
                item_id=item_id,
                name=name,
                category=str(row.get('category') or '').strip(),
                availability=availability,
                maps=tuple(raw_maps),
                source=str(row.get('source') or '').strip(),
            )
            seen[key] = name
            by_key[key] = item
            items.append(item)
        return cls(
            version=version,
            game_version=game_version,
            season=str(raw.get('season') or ''),
            checked_at=str(raw.get('checked_at') or ''),
            rules={str(k): str(v) for k, v in rules.items()},
            excluded_categories={str(k): str(v) for k, v in excluded.items()},
            items=tuple(items),
            by_key=by_key,
        )

    @property
    def checklist(self) -> tuple[RedCollectionItem, ...]:
        return tuple(item for item in self.items if item.collectible)

    @property
    def excluded_items(self) -> tuple[RedCollectionItem, ...]:
        return tuple(item for item in self.items if not item.collectible)

    def availability_counts(self) -> dict[str, int]:
        return dict(Counter(item.availability for item in self.items))

    def match(self, text: object) -> RedCollectionItem | None:
        """把 OCR 标题匹配到资料库条目；只接受唯一匹配，避免短名误配。"""
        key = normalize_item_name(text)
        if not key:
            return None
        exact = self.by_key.get(key)
        if exact is not None:
            return exact
        if len(key) < 3:
            return None  # 单字残片即便只命中一条，也不能据此判定已拥有。
        # OCR 偶尔把前后缀或标点一并读入；仅在唯一候选时接受包含匹配。
        candidates = [
            item for item in self.items
            if len(item.key) >= 3 and (item.key in key or key in item.key)
        ]
        if len(candidates) == 1:
            return candidates[0]
        if len(key) < 4:
            return None
        # OCR 偶发同形字或漏掉一个偏旁：只在唯一明显最相似时接受模糊匹配。
        scored = [
            (SequenceMatcher(None, key, item.key).ratio(), item)
            for item in self.items
            if abs(len(item.key) - len(key)) <= max(2, len(item.key) // 4)
        ]
        if not scored:
            return None
        scored.sort(key=lambda pair: pair[0], reverse=True)
        best_ratio, best_item = scored[0]
        second_ratio = scored[1][0] if len(scored) > 1 else 0.0
        if best_ratio >= 0.75 and best_ratio - second_ratio >= 0.10:
            return best_item
        return None

    def match_canonical(self, text: object) -> str | None:
        """返回匹配到的规范物品名；无匹配时返回 None。"""
        item = self.match(text)
        return None if item is None else item.name


def load_red_collection_catalog(path: Path | None = None) -> RedCollectionCatalog:
    """读取内置红色物品资料库；文件缺失或损坏抛出 RedCollectionError。"""
    target = red_catalog_path() if path is None else Path(path)
    try:
        raw = yaml.safe_load(target.read_text(encoding='utf-8'))
    except FileNotFoundError as error:
        raise RedCollectionError(f'缺少红色物品资料库：{target}') from error
    except (OSError, yaml.YAMLError) as error:
        raise RedCollectionError(f'红色物品资料库读取失败：{error}') from error
    return RedCollectionCatalog.from_dict(raw)


def red_state_path(ctx: 'ZContext') -> Path:
    return get_plugin_data_dir(ctx) / STATE_FILE_NAME


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec='seconds')


@dataclass
class RedCollectionState:
    """持久化的图鉴拥有记录；只保存在本账号插件数据目录。"""

    version: int = STATE_VERSION
    database_game_version: str = ''
    scanned_at: str = ''
    owned: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return {
            'version': self.version,
            'database_game_version': self.database_game_version,
            'scanned_at': self.scanned_at,
            'owned': sorted(set(self.owned)),
        }

    @classmethod
    def from_dict(cls, raw: object) -> 'RedCollectionState':
        if not isinstance(raw, dict):
            raise RedCollectionError('红品图鉴状态顶层必须是对象')
        version = raw.get('version')
        if type(version) is not int or version != STATE_VERSION:
            raise RedCollectionError(f'红品图鉴状态版本不受支持：{version!r}')
        owned = raw.get('owned', [])
        if not isinstance(owned, list) or any(not isinstance(name, str) for name in owned):
            raise RedCollectionError('红品图鉴状态的 owned 必须是文本列表')
        return cls(
            version=version,
            database_game_version=str(raw.get('database_game_version') or ''),
            scanned_at=str(raw.get('scanned_at') or ''),
            owned=sorted({name.strip() for name in owned if name.strip()}),
        )


class RedCollectionTracker:
    """封装资料库、图鉴扫描结果与局内带出更新，供应用和界面共用。"""

    def __init__(
        self, ctx: 'ZContext', catalog: RedCollectionCatalog | None = None,
        state_path: Path | None = None,
    ) -> None:
        self.ctx = ctx
        self.catalog = catalog if catalog is not None else load_red_collection_catalog()
        self.path = red_state_path(ctx) if state_path is None else Path(state_path)
        self.state = self._load_state()
        self._owned_keys: set[str] = self._known_keys(self.state.owned)

    def _load_state(self) -> RedCollectionState:
        if not self.path.exists():
            return RedCollectionState(database_game_version=self.catalog.game_version)
        try:
            raw = json.loads(self.path.read_text(encoding='utf-8'))
            return RedCollectionState.from_dict(raw)
        except (OSError, ValueError, RedCollectionError) as error:
            raise RedCollectionError(f'红品图鉴状态读取失败：{error}') from error

    def _known_keys(self, names: Iterable[str]) -> set[str]:
        keys: set[str] = set()
        for name in names:
            item = self.catalog.match(name)
            if item is not None:
                keys.add(item.key)
        return keys

    def save(self) -> None:
        """原子写入状态文件，供下次任务继续使用。"""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(self.path.suffix + '.tmp')
        payload = self.state.to_dict()
        try:
            temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
            os.replace(temp, self.path)
        except OSError as error:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
            raise RedCollectionError(f'红品图鉴状态写入失败：{error}') from error

    @property
    def owned_catalog_items(self) -> tuple[RedCollectionItem, ...]:
        return tuple(item for item in self.catalog.items if item.key in self._owned_keys)

    @property
    def missing(self) -> tuple[RedCollectionItem, ...]:
        """当前仍需收集的清单项（仅当前可收集且尚未拥有）。"""
        return tuple(item for item in self.catalog.checklist if item.key not in self._owned_keys)

    @property
    def missing_keys(self) -> frozenset[str]:
        return frozenset(item.key for item in self.missing)

    @property
    def missing_names(self) -> tuple[str, ...]:
        return tuple(item.name for item in self.missing)

    @property
    def complete(self) -> bool:
        return not self.missing

    def owned_checklist_count(self) -> int:
        return sum(1 for item in self.catalog.checklist if item.key in self._owned_keys)

    def summary_text(self) -> str:
        total = len(self.catalog.checklist)
        owned = self.owned_checklist_count()
        missing = len(self.missing)
        return f'红品图鉴 {owned}/{total}，未收集 {missing}'

    def missing_preview(self, limit: int = 6) -> str:
        names = [item.name for item in self.missing[:limit]]
        suffix = '等' if len(self.missing) > limit else ''
        return '、'.join(names) + suffix if names else '无'

    def apply_scan(self, names: Iterable[str], *, matched_only: bool = True) -> int:
        """以图鉴扫描结果覆盖拥有集合；返回实际记录的数量。"""
        found: list[RedCollectionItem] = []
        for raw in names:
            item = self.catalog.match(raw)
            if item is not None:
                found.append(item)
        own = {item.key for item in found}
        internal = sorted({item.name for item in found})
        self._owned_keys = own
        self.state = RedCollectionState(
            version=STATE_VERSION,
            database_game_version=self.catalog.game_version,
            scanned_at=_now_iso(),
            owned=internal,
        )
        self.save()
        return len(found)

    def record_acquired(self, names: Iterable[str]) -> tuple[str, ...]:
        """把本局确认带出的红色物品并入拥有集合；返回新增的清单物品名。"""
        newly: list[str] = []
        changed = False
        for raw in names:
            item = self.catalog.match(raw)
            if item is None:
                continue
            if item.key not in self._owned_keys:
                self._owned_keys.add(item.key)
                changed = True
                if item.collectible:
                    newly.append(item.name)
        if changed:
            self.state = RedCollectionState(
                version=STATE_VERSION,
                database_game_version=self.catalog.game_version,
                scanned_at=self.state.scanned_at or _now_iso(),
                owned=sorted(item.name for item in self.owned_catalog_items),
            )
            self.save()
        return tuple(newly)

    def status_line(self) -> str:
        return self.summary_text()

    def publish(self, phase: str = '红品收集') -> None:
        """错误不阻断流程；状态栏写入由调用方决定。"""
        from .status import publish_status
        publish_status(
            f'{self.summary_text()}｜待收集：{self.missing_preview()}',
            phase=phase, kind='bagel_red',
        )
