"""Offline contact sheet for the numbered, UID-masked JPEGs of one trace."""
from io import BytesIO
import math
from pathlib import Path


def _label(item, chinese):
    phase = item['phase']
    if not chinese:
        return phase
    return item.get('step') or {
        'gamepad': '手柄拦截', 'stale': '画面过期', 'battle': '战斗中', 'other': '观察中',
    }.get(phase, phase)


def write_sheet(path: Path, output: Path, samples, tiles: int):
    if not samples:
        raise ValueError('筛选范围内没有关键帧，请检查时间线或 --trace-frames')
    if output.suffix.lower() not in ('.jpg', '.jpeg') or output.exists():
        raise ValueError('拼图请指定尚不存在的 .jpg 文件')
    folder = path.with_suffix('.frames')
    if (folder.resolve() != path.resolve().with_suffix('.frames') or folder.is_symlink()
            or folder.resolve().parent != path.resolve().parent):
        raise ValueError('关键帧目录必须与时间线位于同一目录')
    if output.resolve().is_relative_to(folder.resolve()):
        raise ValueError('请将拼图保存到原始关键帧目录之外')

    # 普通文本摘要保持仅依赖标准库。图片按需逐张解码。
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        raise ValueError('生成拼图需要 Pillow，请使用项目的 Python 环境') from None
    try:
        font = ImageFont.truetype('msyh.ttc', 15)
        chinese = True
    except OSError:
        font = ImageFont.load_default()
        chinese = False

    count = min(tiles, len(samples))
    indices = ([len(samples) - 1] if count == 1 else
               [round(i * (len(samples) - 1) / (count - 1)) for i in range(count)])
    columns = 2 if count == 4 else min(count, 3 if count <= 12 else 4)
    width, height, bar, gap = 416, 234, 34, 5
    canvas = Image.new('RGB', (columns * (width + gap) + gap,
                               math.ceil(count / columns) * (height + bar + gap) + gap), '#11151c')
    draw = ImageDraw.Draw(canvas)
    items = []
    for slot, index in enumerate(indices):
        item = samples[index]
        name = item['image']  # _events 已校验为对应帧号的十进制文件名。
        source = folder / name
        x = slot % columns * (width + gap) + gap
        y = slot // columns * (height + bar + gap) + gap
        if source.is_symlink() or source.resolve().parent != folder.resolve() or not source.is_file():
            raise ValueError(f'关键帧不存在或位置异常：{name}')
        try:
            with Image.open(source, formats=['JPEG']) as image:
                if image.width * image.height > 33_177_600:
                    raise ValueError(f'关键帧尺寸过大：{name}')
                image.draft('RGB', (width, height))
                image.thumbnail((width, height), Image.Resampling.LANCZOS)
                canvas.paste(image, (x + (width - image.width) // 2, y + (height - image.height) // 2))
        except OSError:
            raise ValueError(f'关键帧无法解码：{name}') from None
        phase = item['phase']
        color = {'gamepad': '#ffbb68', 'stale': '#ff8796', 'battle': '#7edbea'}.get(phase, '#e0e7f2')
        label = _label(item, chinese)
        caption = f"{item['elapsed']:.2f}s   #{item['frame_id']}   {label[:16]}"
        draw.text((x + 6, y + height + 5), caption, font=font, fill=color)
        items.append(item)
    data = BytesIO()
    canvas.save(data, 'JPEG', quality=89)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('xb') as stream:
        stream.write(data.getbuffer())
    return dict(path=str(output), matched=len(samples), frames=items)
