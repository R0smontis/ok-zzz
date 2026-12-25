# -*- coding: utf-8 -*-
"""ok-zzz 总上下文（ZContext，兼容一条龙命名与属性面）。

装配一条龙全部框架能力：多账号实例、应用运行上下文、识别服务
（画面/模板/CV 流水线/OCR）、控制器（键鼠+虚拟手柄）、战斗引擎。
区别于原版 OneDragonContext：环境管理（envs）、代码自更新、
推送服务等由 ok-script / 后续阶段承担。
"""
from types import SimpleNamespace

from onedragon.base.config.game_account_config import GameAccountConfig
from onedragon.base.config.notify_config import NotifyConfig
from onedragon.base.config.one_dragon_config import OneDragonConfig
from onedragon.base.cv_process.cv_service import CvService
from onedragon.base.debug.debug_trace_bus import DebugTraceBus
from onedragon.base.matcher.ocr.ok_ocr_matcher import OkOcrMatcher
from onedragon.base.matcher.ocr.ocr_service import OcrService
from onedragon.base.matcher.template_matcher import TemplateMatcher
from onedragon.base.operation.application.application_run_context import (
    ApplicationRunContext,
)
from onedragon.base.operation.context_event_bus import ContextEventBus
from onedragon.base.screen.screen_loader import ScreenContext
from onedragon.base.screen.template_loader import TemplateLoader
from onedragon.envs.env_config import EnvConfig
from onedragon.envs.repo_config import RepoConfig
from onedragon.utils.log_utils import log
from src.desktop.preview_matches import match_session, record_matches
from zzz_od.config.game_config import GameConfig
from zzz_od.config.model_config import ModelConfig
from zzz_od.controller.zzz_controller import ZzzController

# 实例级配置：切换实例时需要清除的缓存属性名
_INSTANCE_CONFIG_PROPS = (
    'game_config',
    'battle_assistant_config',
    'team_config',
    'game_account_config',
    'notify_config',
    'env_config',
)


class _GameOcrService(OcrService):
    """Navigation and dialogue also read OCR rows directly, outside screen_utils."""

    def __init__(self, ctx, matcher):
        super().__init__(ocr_matcher=matcher)
        self.ctx = ctx

    def get_ocr_result_list(self, image, *args, **kwargs):
        session = match_session()
        rows = super().get_ocr_result_list(image, *args, **kwargs)
        if session and rows:
            # The service already applied its own crop offset. Callers may
            # additionally pass enlarged cutouts without a known screen origin.
            cfg = self.ctx.project_config
            if image.shape[:2] == (cfg.screen_standard_height, cfg.screen_standard_width):
                record_matches(session, self.ctx, image, rows)
        return rows


class ZContext(ContextEventBus):
    """全功能总上下文。

    Attributes:
        run_context: 应用注册表 / 分组 / 运行记录 / 状态机
        one_dragon_config: 多账号实例配置
        controller: 绝区零控制器（键鼠 / 虚拟手柄 / 截图）
        auto_battle_context: 自动战斗引擎入口
    """

    def __init__(self, get_ocr_lib=None, frame_provider=None, window_provider=None,
                 game_config_sync=None, independent_frame_provider=None):
        """
        Args:
            get_ocr_lib: 返回 ok-script OCR 实例的 callable；None 时 OCR 不可用
            frame_provider: 控制器帧源 callable() -> (time, frame)
            independent_frame_provider: 使用选中截图方式独立取样 callable() -> frame
            window_provider: 截图层当前选择的游戏窗口句柄 callable() -> hwnd
            game_config_sync: 在任务启动时同步界面键位 callable(game_config)
        """
        ContextEventBus.__init__(self)

        # 多账号实例
        self.one_dragon_config: OneDragonConfig = OneDragonConfig()
        if self.one_dragon_config.current_active_instance is None:
            self.one_dragon_config.create_new_instance(True)
        self.current_instance_idx: int = self.one_dragon_config.current_active_instance.idx

        # 全局识别与调试
        self.debug_trace_bus: DebugTraceBus = DebugTraceBus()
        self.screen_loader: ScreenContext = ScreenContext()
        self.template_loader: TemplateLoader = TemplateLoader()
        self.tm: TemplateMatcher = TemplateMatcher(
            self.template_loader, debug_trace_bus=self.debug_trace_bus
        )
        self._get_ocr_lib = get_ocr_lib
        self._ocr: OkOcrMatcher | None = None
        self._ocr_service: OcrService | None = None

        self.cv_service: CvService = CvService(self)

        # 应用运行上下文（注册应用见 app_registry）
        self.run_context: ApplicationRunContext = ApplicationRunContext(self)

        # 控制器（惰性创建，见 init_controller）
        self.controller: ZzzController | None = None
        self._frame_provider = frame_provider
        self._independent_frame_provider = independent_frame_provider
        self._window_provider = window_provider
        self._game_config_sync = game_config_sync

        self._inited: bool = False

    # ------------------------------------------------------------------ #
    # 惰性组件
    # ------------------------------------------------------------------ #

    def _get_or_create(self, prop: str, factory):
        """实例级配置的缓存读取；switch_instance 时清除。"""
        if prop in self.__dict__:
            return self.__dict__[prop]
        value = factory()
        self.__dict__[prop] = value
        return value

    @property
    def map_service(self):
        from zzz_od.game_data.map_area import MapAreaService
        def create():
            service = MapAreaService()
            service.reload()
            return service
        return self._get_or_create('map_service', create)

    def dismiss_info_popup(self, operation):
        """Close a game notice covering the screen; Operation calls this before every node round."""
        from src.navigation.popups import dismiss_info_popup
        return dismiss_info_popup(operation)

    def navigate_background_screen(self, operation, screen, target, current=None):
        from src.navigation.menus import MAIN_MENU_ITEMS, compendium_tab, main_menu_target
        if current in ('仓库-音擎仓库', '仓库-材料道具', '仓库-驱动仓库'):
            from src.navigation.warehouse import TABS, warehouse_tab
            if target in TABS:
                return warehouse_tab(operation, screen, target)
            route = self.screen_loader.get_screen_route(current, target)
            if route is not None and route.can_go and route.node_list:
                next_screen = route.node_list[0].to_screen
                if next_screen in TABS:
                    return warehouse_tab(operation, screen, next_screen)
            # No validated pad equivalent yet: fail rather than repeatedly post ignored clicks.
            return operation.round_fail(f'仓库后台导航尚未核验：{current} → {target}')
        if current == '菜单':
            # Window-message clicks on the menu's bottom bar are ignored; move the controller focus instead.
            route = self.screen_loader.get_screen_route('菜单', target)
            area = route.node_list[0].from_area if route is not None and route.can_go else ''
            label = area.removeprefix('底部-')
            if area.startswith('底部-') and label in MAIN_MENU_ITEMS:
                return main_menu_target(operation, label)
            return None
        return compendium_tab(operation, screen, target)

    @property
    def compendium_service(self):
        from zzz_od.game_data.compendium import CompendiumService
        def create():
            service = CompendiumService()
            service.reload()
            return service
        return self._get_or_create('compendium_service', create)

    @property
    def model_config(self) -> ModelConfig:
        return self._get_or_create('model_config', lambda: ModelConfig(RepoConfig()))

    @property
    def game_config(self) -> GameConfig:
        return self._get_or_create(
            'game_config', lambda: GameConfig(self.current_instance_idx))

    @property
    def battle_assistant_config(self):
        from zzz_od.application.battle_assistant.battle_assistant_config import (
            BattleAssistantConfig,
        )
        return self._get_or_create(
            'battle_assistant_config',
            lambda: BattleAssistantConfig(self.current_instance_idx))

    @property
    def team_config(self):
        from zzz_od.config.team_config import TeamConfig
        return self._get_or_create(
            'team_config', lambda: TeamConfig(self.current_instance_idx))

    @property
    def game_account_config(self) -> GameAccountConfig:
        return self._get_or_create(
            'game_account_config',
            lambda: GameAccountConfig(self.current_instance_idx))

    @property
    def env_config(self) -> EnvConfig:
        return self._get_or_create(
            'env_config', lambda: EnvConfig(RepoConfig()))

    @property
    def project_config(self) -> SimpleNamespace:
        """标准分辨率（原版 project_config 中被引用的字段子集）。"""
        return self._get_or_create(
            'project_config',
            lambda: SimpleNamespace(screen_standard_width=1920,
                                    screen_standard_height=1080))

    @property
    def notify_config(self) -> NotifyConfig:
        return self._get_or_create(
            'notify_config',
            lambda: NotifyConfig(self.current_instance_idx,
                                 self.run_context.get_application_name_map()))

    @property
    def push_service(self):
        """推送服务（24 渠道，配置见 notify.yml）。"""
        return self._get_or_create('push_service', lambda: self._new_push_service())

    def _new_push_service(self):
        from onedragon.base.push.push_service import PushService
        try:
            return PushService(self)
        except Exception as e:
            log.warning(f'推送服务初始化失败（已停用）: {e}')
            return None

    @property
    def ocr(self) -> OkOcrMatcher | None:
        if self._ocr is None and self._get_ocr_lib is not None:
            self._ocr = OkOcrMatcher(self._get_ocr_lib, use_gpu=self.model_config.ocr_use_gpu)
            self._ocr_service = _GameOcrService(self, self._ocr)
        return self._ocr

    @property
    def ocr_service(self) -> OcrService | None:
        _ = self.ocr  # 确保成对初始化
        return self._ocr_service

    # ------------------------------------------------------------------ #
    # 控制器
    # ------------------------------------------------------------------ #

    @property
    def is_game_window_ready(self) -> bool:
        """使用控制器绑定的截图窗口；后台窗口也可以就绪。"""
        return self.controller is not None and self.controller.is_game_window_ready

    def init_controller(self, activate: bool = True, *, sync_input: bool = True) -> None:
        """创建控制器；剧情仅需窗口和截图，不初始化全局模式的虚拟手柄。"""
        if self._game_config_sync is not None:
            self._game_config_sync(self.game_config)
        if self.controller is None:
            self.controller = ZzzController(
                self.game_config,
                screenshot_method=self.env_config.screenshot_method,
                frame_provider=self._frame_provider,
                independent_frame_provider=getattr(self, '_independent_frame_provider', None),
            )
            self.controller.game_win.window_provider = self._window_provider
        if sync_input:
            self.controller.sync_game_config(self.game_config, activate=activate)

    def set_frame_provider(self, frame_provider) -> None:
        """注入 ok-script 帧源（Globals 在设备就绪后调用）。"""
        self._frame_provider = frame_provider
        if self.controller is not None:
            self.controller.frame_provider = frame_provider

    # ------------------------------------------------------------------ #
    # 多账号实例
    # ------------------------------------------------------------------ #

    def switch_instance(self, instance_idx: int) -> None:
        """切换账号实例：清实例级配置缓存 + 同步控制器。"""
        self.one_dragon_config.active_instance(instance_idx)
        self.current_instance_idx = self.one_dragon_config.current_active_instance.idx
        self.reload_instance_config()
        self.dispatch_event('instance_active', instance_idx)
        log.info(f'切换到实例 {instance_idx}')

    def reload_instance_config(self) -> None:
        for prop in _INSTANCE_CONFIG_PROPS:
            self.__dict__.pop(prop, None)
        if self.controller is not None:
            self.init_controller()

    @property
    def instance_list_in_od(self):
        """一条龙需要运行的实例列表（尊重临时实例 -i 参数）。"""
        return self.one_dragon_config.instance_list_in_od

    # ------------------------------------------------------------------ #
    # 事件与初始化
    # ------------------------------------------------------------------ #

    def notify_event(self, title: str, content: str) -> None:
        """上下文通知（原版分发到 overlay/推送；此处记录日志）。"""
        log.info(f'[通知] {title}: {content}')

    def init(self) -> None:
        """加载画面数据等运行前置（幂等）。"""
        if self._inited:
            return
        self.screen_loader.reload()
        self._inited = True
        log.info('ZzzContext 初始化完成')

    def init_for_application(self, activate: bool = True) -> None:
        """应用运行前刷新（与一条龙同名方法语义一致）。"""
        self.init()
        self.init_controller(activate=activate)
        self.auto_battle_context.init_screen_area()

    @property
    def lost_void(self):
        """迷失之地寻路、藏品与挑战配置，首次使用时装配。"""
        from zzz_od.application.hollow_zero.lost_void.context.lost_void_context import (
            LostVoidContext,
        )
        return self._get_or_create('lost_void', lambda: LostVoidContext(self))

    @property
    def withered_domain(self):
        """枯萎之都（零号空洞）的事件、代理人与挑战配置，首次使用时装配。"""
        from zzz_od.application.hollow_zero.withered_domain.withered_domain_context import (
            WitheredDomainContext,
        )
        return self._get_or_create('withered_domain', lambda: WitheredDomainContext(self))

    @property
    def world_patrol_service(self):
        """通用返回流程所需的小地图识别服务，无需先运行巡逻任务。"""
        from zzz_od.application.world_patrol.world_patrol_service import WorldPatrolService
        return self._get_or_create('world_patrol_service', lambda: WorldPatrolService(self))

    @property
    def auto_battle_context(self):
        """战斗引擎（惰性导入以打破循环依赖）。"""
        if '_auto_battle_context' not in self.__dict__:
            from zzz_od.auto_battle.auto_battle_context import AutoBattleContext
            self.__dict__['_auto_battle_context'] = AutoBattleContext(self)
        return self.__dict__['_auto_battle_context']

    def after_app_shutdown(self) -> None:
        """进程退出前清理资源。"""
        try:
            # 上层清理依赖框架服务(如 StateRecordService)，必须先于战斗引擎清理
            withered = self.__dict__.get('withered_domain')
            if withered is not None:
                withered.after_app_shutdown()
        except Exception as e:
            log.warning(f'枯萎之都清理异常: {e}')
        try:
            battle = self.__dict__.get('_auto_battle_context')
            if battle is not None:
                battle.after_app_shutdown()
        except Exception as e:
            log.warning(f'战斗引擎清理异常: {e}')
