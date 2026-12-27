"""Standard-library client for the installed live debug interface."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import sys
import time
from urllib.request import Request, build_opener, ProxyHandler
from urllib.error import HTTPError
import uuid


class InputRejected(ValueError):
    """服务确认未执行本次输入。"""


class AnalysisExpired(ValueError):
    """只读分析未执行，需要更新截图。"""


class LiveClient:
    def __init__(self, session):
        self.session = Path(session)
        data = json.loads(self.session.read_text(encoding='utf-8'))
        if not re.fullmatch(r'http://127\.0\.0\.1:\d{1,5}', data['url']):
            raise ValueError('调试地址必须是127.0.0.1')
        self.url, self.token = data['url'], data['token']
        self.opener = build_opener(ProxyHandler({}))

    def request(self, path, body=None, binary=False):
        headers = {'Authorization': 'Bearer '+self.token}
        if body is not None:
            headers['Content-Type'] = 'application/json'
        request = Request(self.url+path, headers=headers,
                          data=None if body is None else json.dumps(body).encode('utf-8'))
        try:
            with self.opener.open(request, timeout=6) as response:
                value = response.read()
                return (value, dict(response.headers)) if binary else json.loads(value)
        except HTTPError as error:
            body = error.read()
            try:
                value = json.loads(body)
            except ValueError:
                value = None
            detail = value.get('error') if isinstance(value, dict) else None
            raise ValueError(detail or f'HTTP {error.code}') from error

    def command(self, command, timeout=15):
        command = dict(command)
        if command['op'] in ('click', 'drag', 'scroll', 'key', 'action'):
            frame = self.request('/status')['frame']
            if frame is None:
                raise ValueError('尚无游戏画面')
            command.setdefault('frame_id', frame['id'])
            command.setdefault('hwnd', frame['hwnd'])
        command.setdefault('request_id', uuid.uuid4().hex)
        job = self.request('/commands', command)
        deadline = time.monotonic()+timeout
        while job['state'] in ('queued', 'running'):
            if time.monotonic() >= deadline:
                self.request('/cancel/'+job['id'], {})
                raise TimeoutError('调试指令超时，已发送取消请求')
            time.sleep(.1)
            job = self.request('/jobs/'+job['id'])
        if job['state'] != 'done':
            if command['op'] == 'analyze' and job.get('frame_expired') is True:
                raise AnalysisExpired(job['error'])
            if command['op'] in ('action', 'action_once') and (
                    job.get('input_sent') is False or job['state'] == 'cancelled'):
                raise InputRejected(job.get('error', '指令已取消'))
            raise ValueError(job.get('error', job['state']))
        return job

    def save_frame(self, destination):
        from src.live.agent import _check_path
        path, _ = _check_path(self, Path(destination))
        status = self.request('/status')
        frame = status['frame']
        if frame is None:
            raise ValueError('尚无游戏画面')
        frame_id = frame['id']
        data, headers = self.request(f'/frame.png?id={frame_id}', binary=True)
        captured_id = int(headers['X-Frame-Id'])
        if captured_id != frame_id:
            raise ValueError('截图帧与状态帧不一致')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        sidecar = path.with_suffix('.json')
        sidecar.write_text(json.dumps({'image_frame_id': captured_id, 'status': status},
                                     ensure_ascii=False, indent=2), encoding='utf-8')
        return {'path': str(path), 'frame_id': captured_id, 'status_file': str(sidecar)}


def find_session(root):
    root = Path(root).resolve()
    candidates = [root/'debug/live/session.json', *root.glob('dist/ok-zzz-fixed-*/debug/live/session.json')]

    def modified_at(path):
        try:
            return path.stat().st_mtime
        except OSError:
            return 0

    candidates = sorted((p for p in candidates if p.is_file()), key=modified_at, reverse=True)
    for path in candidates:
        try:
            client = LiveClient(path)
            status = client.request('/status')
            if status['monitoring']:
                return path
        except Exception:
            continue
    raise ValueError('没有运行中的实时调试接口：在调试页点击「开始监控」，'
                     '或运行 tools/live_debug.py --root <运行目录> enable')


def enable_session(root, timeout=15.0):
    """Ask the ok-zzz running in `root` to start monitoring, then wait for its session."""
    from src.live.request import write_request
    root = Path(root).resolve()
    try:
        return find_session(root)
    except ValueError:
        pass
    folder = root/'debug/live'
    write_request(folder)
    deadline = time.monotonic()+timeout
    while time.monotonic() < deadline:
        time.sleep(.5)
        try:
            return find_session(root)
        except ValueError:
            continue
    (folder/'request').unlink(missing_ok=True)
    raise ValueError(f'{timeout:g}秒内未开启实时调试：请确认ok-zzz正在 {root} 运行（版本需支持按需开启）')


def _check_output(args, session):
    """在接管或发出指令之前，阻止结果文件覆盖会话、命令或证据。"""
    if not args.output:
        return
    output = Path(args.output).resolve()
    if args.operation == 'daily-plan':
        if output.exists() or any(output.is_relative_to((Path(args.root) / folder).resolve())
                                  for folder in ('config', 'configs')):
            raise ValueError('请为每日预检指定配置目录以外的新文件')
    reserved = [Path(session).resolve()]
    trace = getattr(args, 'trace', None)
    if trace is not None:
        reserved.append(trace)
        if output.is_relative_to(trace.resolve().with_suffix('.frames')):
            raise ValueError('结果文件不能写入关键帧目录')
    if args.operation == 'trace-summary':
        if output.is_relative_to(args.path.with_suffix('.frames').resolve()):
            raise ValueError('结果文件不能写入关键帧目录')
        if args.sheet:
            reserved.append(args.sheet)
    path = getattr(args, 'path', None) or getattr(args, 'save', None)
    if path:
        image = Path(path).resolve()
        reserved.extend([image, image.with_suffix('.json')])
    if args.operation == 'step':
        reserved.extend(args.folder/name for name in ('before.png', 'before.json', 'after.png', 'after.json'))
    if args.operation == 'bundle':
        reserved.extend(Path(args.folder)/name for name in ('frame.png', 'frame.json', 'events.json'))
    if args.operation == 'command' and args.json.startswith('@'):
        reserved.append(Path(args.json[1:]))
    if any(output == name.resolve() or output.exists() and name.exists() and output.samefile(name)
           for name in reserved):
        raise ValueError('结果文件与会话、输入或证据文件重名，请更换 --output')


def run(argv=None, *, default_root=None):
    # Chinese Windows consoles default to GBK; task names contain emoji that GBK cannot encode.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(errors='backslashreplace')
    parser = argparse.ArgumentParser(description='ok-zzz本机实时调试客户端')
    parser.add_argument('--session', help='debug/live/session.json的绝对路径')
    parser.add_argument('--root', default=str(default_root or Path.cwd()))
    parser.add_argument('--output', help='保存JSON结果，适用于无控制台EXE')
    subs = parser.add_subparsers(dest='operation', required=True)
    from src.live import agent
    agent.register(subs)
    subs.add_parser('daily-plan', help='只读检查每日队列、刷本计划和资源消耗选项')
    focus = subs.add_parser('focus-check', help='独立检测输入桌面和系统焦点，仅读取状态')
    focus.add_argument('--seconds', type=int, default=4, help='采样时长，1 到 30 秒')
    focus.add_argument('--details', action='store_true', help='分别统计各项系统查询的耗时和超时次数')
    summary = subs.add_parser('trace-summary', help='离线检查运行时间线的耗时、重复节点、战斗和手柄等待')
    summary.add_argument('path', type=Path)
    summary.add_argument('--limit', type=int, default=5, help='各类记录显示条数，默认 5')
    summary.add_argument('--sheet', type=Path, help='将关键帧拼成新的 .jpg 文件')
    summary.add_argument('--match', help='按任务、操作、步骤或中断原因筛选拼图')
    summary.add_argument('--between', nargs=2, type=float, metavar=('START', 'END'), help='筛选拼图的起止秒数')
    summary.add_argument('--tiles', type=int, help='拼图最多显示的张数，默认 12，范围 1 至 24')
    subs.add_parser('status')
    enable = subs.add_parser('enable', help='请求正在运行的ok-zzz开启实时调试并等待会话')
    enable.add_argument('--timeout', type=float, default=15)
    subs.add_parser('release')
    events = subs.add_parser('events')
    events.add_argument('--after', type=int, default=0)
    frame = subs.add_parser('frame')
    frame.add_argument('path')
    command = subs.add_parser('command')
    command.add_argument('json', help='JSON指令，或@文件路径')
    command.add_argument('--timeout', type=float, default=15)
    bundle = subs.add_parser('bundle')
    bundle.add_argument('folder')
    watch = subs.add_parser('watch')
    watch.add_argument('--seconds', type=float, default=0, help='0表示持续监控')
    watch.add_argument('--interval', type=float, default=1)
    args = parser.parse_args(argv)
    offline = args.operation in ('trace-summary', 'focus-check', 'daily-plan')
    try:
        if offline:
            session = args.session or Path(args.root) / 'debug/live/session.json'
            if args.output and Path(args.output).resolve().name.casefold() == 'session.json':
                raise ValueError('结果文件不能覆盖调试会话')
        else:
            session = args.session or (enable_session(args.root, args.timeout) if args.operation == 'enable'
                                       else find_session(args.root))
        _check_output(args, session)
    except Exception as error:
        print(json.dumps({'error': str(error)}, ensure_ascii=False))
        return 1
    try:
        client = None if offline else LiveClient(session)
        if args.operation == 'daily-plan':
            from src.live.daily_plan import daily_plan
            result = daily_plan(args.root)
        elif args.operation == 'focus-check':
            from src.live.focus_check import check_focus
            result = check_focus(args.seconds, details=args.details)
        elif args.operation == 'trace-summary':
            from src.live.trace_summary import summarize
            result = summarize(args.path, args.limit, sheet=args.sheet, match=args.match,
                               between=args.between, tiles=args.tiles)
        elif args.operation == 'enable':
            status = client.request('/status')
            result = {'session': str(session), 'url': client.url, 'monitoring': status['monitoring'],
                      'session_id': status['session_id']}
        elif args.operation in ('snapshot', 'wait', 'step', 'inspect', 'run', 'guards', 'patrol-routes'):
            result = agent.execute(client, args)
        elif args.operation == 'status':
            result = client.request('/status')
        elif args.operation == 'release':
            result = client.request('/release', {})
        elif args.operation == 'events':
            result = client.request('/events?after='+str(args.after))
        elif args.operation == 'frame':
            result = client.save_frame(args.path)
        elif args.operation == 'command':
            content = Path(args.json[1:]).read_text(encoding='utf-8-sig') if args.json.startswith('@') else args.json
            result = client.command(json.loads(content), timeout=args.timeout)
        elif args.operation == 'bundle':
            folder = Path(args.folder).resolve()
            folder.mkdir(parents=True, exist_ok=True)
            result = client.save_frame(folder/'frame.png')
            (folder/'events.json').write_text(json.dumps(client.request('/events'), ensure_ascii=False, indent=2), encoding='utf-8')
        elif args.operation == 'watch':
            if args.interval < .25:
                raise ValueError('监控间隔至少0.25秒')
            deadline = time.monotonic()+args.seconds if args.seconds else float('inf')
            while time.monotonic() < deadline:
                result = {'time': datetime.now().isoformat(), **client.request('/status')}
                line = json.dumps(result, ensure_ascii=False)
                if args.output:
                    with Path(args.output).open('a', encoding='utf-8') as file:
                        file.write(line+'\n')
                else:
                    print(line, flush=True)
                time.sleep(args.interval)
            return 0
    except Exception as error:
        result = {'error': str(error)}
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        output = Path(args.output)
        try:
            output.parent.mkdir(parents=True, exist_ok=True)
            with output.open('x' if args.operation == 'daily-plan' else 'w', encoding='utf-8') as file:
                file.write(text)
        except OSError:
            print(json.dumps({'error': '无法写入结果文件'}, ensure_ascii=False))
            return 1
    else:
        print(text)
    if 'error' in result or (args.operation == 'daily-plan' and not result['valid']):
        return 1
    return 1 if args.operation == 'focus-check' and not result['ready'] else 0
