# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: zzz_od/application/hollow_zero/lost_void/context/lost_void_detector.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
from typing import ClassVar

import cv2
import numpy as np
from cv2.typing import MatLike

from onedragon.base.debug.debug_trace_bus import DebugTraceBus
from onedragon.utils import yolo_config_utils
from onedragon.yolo.detect_utils import DetectClass, DetectFrameResult, DetectObjectResult
from onedragon.yolo.yolov8_onnx_det import Yolov8Detector


class LostVoidDetector(Yolov8Detector):

    CLASS_INTERACT: ClassVar[str] = '0000-感叹号'
    CLASS_DISTANCE: ClassVar[str] = '0001-距离'
    CLASS_ENTRY: ClassVar[str] = 'xxxx-入口'

    # 战斗画面左上头像整片区域(1080p)，包住 头像-3-1/3-2/3-3
    # 角色头像易被误检为目标，推理前统一涂黑
    BATTLE_AVATAR_MASK_RECT: ClassVar[tuple[int, int, int, int]] = (104, 40, 844, 110)
    # 进入楼层后右上角地名旁的圆标会被当成距离路标。保留下方场景内的白点。
    REGION_ICON_RECT: ClassVar[tuple[int, int, int, int]] = (1762, 34, 1850, 119)

    def __init__(self,
                 model_name: str,
                 backup_model_name: str,
                 model_download_url: str,
                 gh_proxy: bool = True,
                 gh_proxy_url: str | None = None,
                 personal_proxy: str | None = None,
                 gpu: bool = False,
                 keep_result_seconds: float = 2,
                 debug_trace_bus: DebugTraceBus | None = None
                 ) -> None:
        """
        崩铁用的YOLO模型 参考自 https://github.com/ibaiGorordo/ONNX-YOLOv8-Object-Detection
        :param model_name: 模型名称 在根目录下会有一个以模型名称创建的子文件夹
        :param backup_model_name: 放置所有模型的根目录
        :param gpu: 是否启用GPU运算
        :param keep_result_seconds: 保留多长时间的识别结果
        """
        Yolov8Detector.__init__(
            self,
            model_name=model_name,
            backup_model_name=backup_model_name,
            model_parent_dir_path=yolo_config_utils.get_model_category_dir('lost_void_det'),
            model_download_url=model_download_url,
            gh_proxy=gh_proxy,
            gh_proxy_url=gh_proxy_url,
            personal_proxy=personal_proxy,
            gpu=gpu,
            keep_result_seconds=keep_result_seconds,
            debug_trace_bus=debug_trace_bus
        )

    def mask_battle_avatars(self, image: MatLike) -> MatLike:
        """
        将战斗画面左上角色头像区域涂黑，避免 YOLO 误检
        :param image: 原始游戏画面
        :return: 涂黑头像后的画面副本
        """
        masked = image.copy()
        for x1, y1, x2, y2 in (self.BATTLE_AVATAR_MASK_RECT, self.REGION_ICON_RECT):
            cv2.rectangle(masked, (x1, y1), (x2, y2), (0, 0, 0), thickness=-1)
        return masked

    def run(
        self,
        image: MatLike,
        conf: float = 0.6,
        iou: float = 0.5,
        run_time: float | None = None,
        label_list: list[str] | None = None,
        category_list: list[str] | None = None,
    ) -> DetectFrameResult:
        """
        对图片进行识别，推理前移除固定的头像和楼层标志。
        """
        return Yolov8Detector.run(
            self,
            image=self.mask_battle_avatars(image),
            conf=conf,
            iou=iou,
            run_time=run_time,
            label_list=label_list,
            category_list=category_list,
        )

    def is_frame_with_all(self, frame_result: DetectFrameResult | None = None) -> tuple[bool, bool, bool]:
        """
        判断某帧的识别结果里 是否存在 感叹号、距离、入口
        @param frame_result: 帧识别结果 不传入时使用最后一帧
        @return: 三个bool 是否存在 感叹号、距离、入口
        """
        if frame_result is None:
            frame_result = self.last_run_result
        if frame_result is None:
            return False, False, False

        with_interact = False
        with_distance = False
        with_entry = False
        for result in frame_result.results:
            if result.detect_class.class_name == LostVoidDetector.CLASS_INTERACT:
                with_interact = True
            elif result.detect_class.class_name == LostVoidDetector.CLASS_DISTANCE:
                with_distance = True
            else:
                with_entry = True

        return with_interact, with_distance, with_entry

    def is_frame_with(self, frame_result: DetectFrameResult | None = None,
                      target_type: list[str] | str = None) -> bool:
        """
        判断某帧的识别结果里 是否存在特定的类别
        @param frame_result: 帧识别结果 不传入时使用最后一帧
        @param target_type: 特定的类别 可一个或多个
        @return: 是否存在
        """
        if frame_result is None:
            frame_result = self.last_run_result
        if frame_result is None:
            return False
        target_type_set = set()
        if isinstance(target_type, str):
            target_type_set.add(target_type)
        elif isinstance(target_type, list):
            target_type_set.update(target_type)
        for result in frame_result.results:
            if result.detect_class.class_name in target_type_set:
                return True
        return False

    @classmethod
    def shop_dialog_marker(cls, screen: MatLike) -> DetectObjectResult | None:
        """商店两条对白会遮挡感叹号。只用残留的蓝色上弧及相邻对白定位柜台。"""
        if screen is None or screen.shape[:2] != (1080, 1920):
            return None
        top = 160
        hsv = cv2.cvtColor(screen[top:664], cv2.COLOR_RGB2HSV)
        blue = cv2.inRange(hsv, (85, 125, 145), (113, 255, 255))
        found = None
        for contour in cv2.findContours(blue, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
            x, y, w, h = cv2.boundingRect(contour)
            if not (32 <= w <= 65 and 20 <= h <= 50 and 85 < x < 1770 and 0 < y < len(hsv) - 80):
                continue
            points = contour[:, 0, :]
            # 弧的右半边常被对白盖住，用顶端像素确定朝向。
            apex = points[points[:, 1] <= y + 4, 0]
            cx = int(apex.min() + apex.max()) // 2
            cy = y + w // 2
            radii = np.linalg.norm(points - (cx, cy), axis=1)
            fit = float(np.mean(np.abs(radii - w / 2) < 5))
            if fit < .8:
                continue
            icon = hsv[cy-14:cy+20, cx-17:cx+17, 2]
            dialog = hsv[cy-8:cy+48, cx-84:cx+84]
            if (np.mean(icon <= 55) < .42 or np.mean(dialog[:, :, 2] <= 55) < .36
                    or cv2.inRange(dialog, (0, 0, 190), (179, 85, 255)).mean() < 32):
                continue
            if found is not None:
                return None
            found = DetectObjectResult([cx - w // 2, top + y, cx + w // 2, top + y + w], fit,
                                       DetectClass(0, cls.CLASS_INTERACT))
        return found

    def get_result_by_x(self, frame_result: DetectFrameResult | None = None,
                        target_type: str = None, by_max_x: bool = True) -> DetectObjectResult | None:
        """
        获取某帧的识别结果里 特定类别的最右方结果
        @param frame_result: 帧识别结果 不传入时使用最后一帧
        @param target_type: 特定的类别
        @param by_max_x: 选择最大的x
        @return: 最右方的结果
        """
        if frame_result is None:
            frame_result = self.last_run_result
        if frame_result is None:
            return None
        target: DetectObjectResult | None = None
        for result in frame_result.results:
            if result.detect_class.class_name == target_type:
                if (target is None
                        or (by_max_x and result.center[0] > target.center[0])
                        or (not by_max_x and result.center[0] < target.center[0])
                ):
                    target = result

        return target


def __debug():
    from zzz_od.context.zzz_context import ZContext
    ctx = ZContext()
    detector = LostVoidDetector(model_name=ctx.model_config.lost_void_det,
                                backup_model_name=ctx.model_config.lost_void_det_backup,
                                model_download_url=ctx.model_config.get_model_download_base_url(
                                    'lost_void_det',
                                ))

    from onedragon.utils import debug_utils
    screen = debug_utils.get_debug_image('_1736869628156')
    frame_result = detector.run(screen)

    from onedragon.yolo import detect_utils
    result_image = detect_utils.draw_detections(frame_result)
    from onedragon.utils import cv2_utils
    cv2_utils.show_image(result_image, win_name='lost_void_detector', wait=0)
    import cv2
    cv2.destroyAllWindows()
    print(detector.is_frame_with(frame_result, LostVoidDetector.CLASS_INTERACT))


if __name__ == '__main__':
    __debug()
