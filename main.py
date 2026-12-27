import sys

if __name__ == '__main__':
    if getattr(sys, 'frozen', False) and sys.argv[1:2] == ['--apply-update']:
        from src.desktop.updates import complete_update
        raise SystemExit(complete_update(int(sys.argv[2]), sys.argv[3] == '1'))
    if getattr(sys, 'frozen', False) and sys.argv[1:2] == ['--verify-update']:
        from pathlib import Path
        from src.runtime.startup import ensure_output_streams
        import os
        ensure_output_streams(os.devnull)
        try:
            from src.config import version
            from src.desktop.host import executable
            from src.desktop.updates import MARKER
            from src.runtime.bundle import verify_resources
            import ok
            import cv2
            import onnxruntime
            ui = executable().parent
            for name in ('flutter_windows.dll', 'file_selector_windows_plugin.dll', 'data/app.so', 'data/icudtl.dat'):
                if not (ui / name).is_file():
                    raise FileNotFoundError(name)
            verify_resources(Path(sys.executable).parent)
            tag = Path(sys.executable).with_name(MARKER).read_text(encoding='utf8').strip()
            raise SystemExit(0 if tag == 'v' + version.lstrip('v') else 1)
        except Exception:
            import traceback
            traceback.print_exc()
            raise SystemExit(1)
    from src.runtime.performance_policy import configure_native_threads
    configure_native_threads()
    from src.runtime.startup import ensure_output_streams, prepare_runtime_directory, prepare_source_directory
    if '--live-client' in sys.argv:
        from src.runtime.startup import prepare_client_directory
        from src.live.client import run
        arguments = list(sys.argv[1:])
        arguments.remove('--live-client')
        raise SystemExit(run(arguments, default_root=prepare_client_directory()))
    prepare_runtime_directory()
    prepare_source_directory()
    check_output = None
    if '--check-package-output' in sys.argv:
        index = sys.argv.index('--check-package-output')
        if index + 1 < len(sys.argv):
            check_output = sys.argv[index + 1]
    ensure_output_streams(check_output)
    if '--check-package' in sys.argv:
        try:
            from src.diagnostics.package_check import run_package_check
            raise SystemExit(run_package_check())
        except Exception:
            # The windowed bootloader would otherwise wait for a dialog dismissal.
            import traceback
            traceback.print_exc()
            raise SystemExit(1)
    else:
        desktop = '--headless' not in sys.argv and '--task' not in sys.argv
        if desktop:
            from src.desktop.elevation import initial_setup, relaunch_if_requested
            setup = initial_setup()
            if relaunch_if_requested():
                raise SystemExit(0)
        import ok
        from src.config import config
        from src.controls.interaction import migrate_saved_interaction
        migrate_saved_interaction(config['config_folder'])
        from src.runtime.gpu_ocr import install_gpu_ocr
        install_gpu_ocr()  # Before TaskExecutor starts its background OCR initialization.
        if desktop:
            from src.desktop.host import run
            raise SystemExit(run(config, first_setup=setup))
        application = ok.OK(config)
        try:
            application.start()
        finally:
            if ok.og.my_app is not None:
                ok.og.my_app.stop()
