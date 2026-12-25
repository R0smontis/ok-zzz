# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: one_dragon/base/web/zip_downloader.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
import tempfile
from pathlib import Path

from onedragon.base.web.common_downloader import CommonDownloader, ResourceDownloadProgress
from onedragon.utils import file_utils, http_utils
from onedragon.utils.log_utils import log


class ZipDownloader(CommonDownloader):
    """缓存和每个下载源都必须独立提供完整的解压产物。"""

    def _install(self, archive: Path, progress_signal) -> bool:
        root = Path(self.param.unzip_dir_path or self.param.save_file_path)
        return file_utils.unzip_file(archive, root, self.param.check_existed_list, progress_signal)

    def _use_cache(self, progress_signal, status_callback) -> bool:
        if self.is_file_existed():
            return True
        archive = Path(self.param.save_file_path) / self.param.save_file_name
        if not file_utils.is_nonempty_file(archive):
            return False
        if status_callback:
            status_callback(ResourceDownloadProgress(phase='extracting', message='正在解压'))
        installed = self._install(archive, progress_signal)
        if installed and status_callback:
            status_callback(ResourceDownloadProgress(phase='downloaded', progress=1, message='解压完成'))
        if not installed and status_callback and progress_signal and progress_signal.get('signal') == 'cancel':
            status_callback(ResourceDownloadProgress(phase='cancelled', message='下载已取消'))
        return installed

    def _download_one(self, save_file_path, *, progress_signal, status_callback, **kwargs) -> bool:
        # 下载用独立临时路径，保留随安装包分发的归档，避免并发下载相互覆盖。
        target = Path(save_file_path)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=target.parent) as temp:
                archive = Path(temp) / target.name
                if not http_utils.download_file(save_file_path=str(archive), progress_signal=progress_signal,
                                                max_bytes=file_utils.MAX_MODEL_ARCHIVE_BYTES,
                                                status_callback=status_callback, **kwargs):
                    return False
                if status_callback:
                    status_callback(http_utils.HttpDownloadProgress(phase='extracting', message='正在解压'))
                if self._install(archive, progress_signal):
                    if status_callback:
                        status_callback(http_utils.HttpDownloadProgress(phase='downloaded', progress=1, message='解压完成'))
                    return True
        except OSError:
            log.exception('无法保存下载的资源：%s', target)
        if status_callback:
            cancelled = progress_signal and progress_signal.get('signal') == 'cancel'
            status_callback(http_utils.HttpDownloadProgress(
                phase='cancelled' if cancelled else 'failed',
                message='下载已取消' if cancelled else '资源解压或校验失败',
            ))
        return False
