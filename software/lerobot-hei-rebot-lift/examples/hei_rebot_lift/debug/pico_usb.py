#!/usr/bin/env python3
"""ADB USB ownership, read-only VR readiness and pose-free link benchmarks."""
from __future__ import annotations

import argparse
import json
import math
import os
import signal
import ssl
import statistics
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import urlopen

VR_ROOT = Path(__file__).resolve().parents[1] / 'VR_mujoco_ik'
CERT = VR_ROOT / 'telegrip/cert.pem'


def adb(*args: str) -> str:
    result = subprocess.run([os.environ.get('ADB', 'adb'), *args], capture_output=True,
                            text=True, timeout=10)
    if result.returncode:
        raise RuntimeError(f'ADB {args[0]} failed: {result.stderr.strip()}')
    return result.stdout.strip()


def select_device(serial: str | None = None) -> str:
    rows = [line.split() for line in adb('devices', '-l').splitlines()[1:] if line.strip()]
    rows = [row for row in rows if len(row) >= 2]
    if serial:
        rows = [row for row in rows if row[0] == serial]
    else:
        rows = [row for row in rows if any(field.startswith('usb:') for field in row[2:])]
    if len(rows) != 1:
        raise RuntimeError('需要唯一的 USB Pico；无设备/多设备时检查 USB 调试与授权，或用 --serial 指定。')
    serial, status = rows[0][:2]
    if status != 'device':
        raise RuntimeError(f'设备状态为 {status}；请在头显授权 USB 调试，确保设备在线。')
    if not adb('-s', serial, 'get-devpath').startswith('usb:'):
        raise RuntimeError('拒绝非 USB ADB 连接')
    model = adb('-s', serial, 'shell', 'getprop', 'ro.product.model')
    manufacturer = adb('-s', serial, 'shell', 'getprop', 'ro.product.manufacturer')
    if 'pico' not in (model + ' ' + manufacturer).lower():
        raise RuntimeError(f'所选设备不是 Pico：{model}')
    return serial


def mappings(serial: str) -> dict[str, str]:
    return {parts[-2]: parts[-1] for line in adb('-s', serial, 'reverse', '--list').splitlines()
            if len(parts := line.split()) >= 3}


def check_rules(serial: str) -> dict[str, str]:
    existing = mappings(serial)
    for port in ('tcp:8443', 'tcp:8442'):
        if port in existing and existing[port] != port:
            raise RuntimeError(f'已有冲突映射 {port} -> {existing[port]}；不覆盖')
    return existing


def create_rules(serial: str, created: list[str]) -> None:
    existing = check_rules(serial)
    for port in ('tcp:8443', 'tcp:8442'):
        if port not in existing:
            adb('-s', serial, 'reverse', '--no-rebind', port, port)
            created.append(port)
    actual = mappings(serial)
    if any(actual.get(port) != port for port in ('tcp:8443', 'tcp:8442')):
        raise RuntimeError('USB reverse 规则复核失败')


def cleanup_rules(serial: str, created: list[str]) -> None:
    if not created:
        return
    try:
        existing = mappings(serial)
        for port in reversed(created):
            if existing.get(port) == port:
                adb('-s', serial, 'reverse', '--remove', port)
    except (RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f'[USB] 清理未完成（可能已拔线）：{exc}；仅需检查 {created}', file=sys.stderr)


def serve(serial: str, command: list[str]) -> int:
    created: list[str] = []
    child = None
    interrupted = False

    def stop(signum, frame):
        nonlocal interrupted
        interrupted = True
        if child is not None and child.poll() is None:
            os.killpg(child.pid, signal.SIGINT)

    previous = {sig: signal.signal(sig, stop) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        create_rules(serial, created)
        if interrupted:
            return 130
        print('[USB] 转发就绪：https://localhost:8443；关闭旧 Wi-Fi 页面，进入 VR。', flush=True)
        child = subprocess.Popen(command, start_new_session=True,
                                 env={**os.environ, 'HEI_VR_USB_ONLY': '1'})
        return child.wait()
    finally:
        # Only this Telegrip process owns these mappings. No robot process is signalled.
        if child is not None and child.poll() is None:
            os.killpg(child.pid, signal.SIGINT)
            child.wait()
        cleanup_rules(serial, created)
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def snapshot(after: int = 0) -> dict:
    context = ssl.create_default_context(cafile=str(CERT))
    with urlopen(f'https://localhost:8443/api/vr/diagnostics?after={after}',
                 context=context, timeout=3) as response:
        return json.load(response)


def wait_ready(timeout: float, serial: str) -> None:
    run = None
    session = None
    initial = snapshot()
    cursor = initial['sequence']
    first = None
    last = None
    count = 0
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        data = snapshot(cursor)
        if not data.get('usb_only'):
            raise RuntimeError('Telegrip 未运行在 USB 专用模式；拒绝启动机器人')
        if run != data['run_id']:
            run, session, first, count = data['run_id'], None, None, 0
        for event in data['events']:
            if event['kind'] == 'disconnect' and event['session'] == session:
                first, last, count = None, None, 0
            if event['kind'] != 'frame':
                continue
            if (data['now'] - event['t'] > 0.5 or not event['valid'] or not event['released']
                    or session != event['session'] or (last is not None and event['t'] - last > .5)):
                session, first, count = event['session'], None, 0
            if data['now'] - event['t'] <= 0.5 and event['valid'] and event['released']:
                first = event['t'] if first is None else first
                count += 1
                last = event['t']
                if count >= 30 and event['t'] - first >= 2:
                    select_device(serial)
                    if any(mappings(serial).get(port) != port for port in ('tcp:8443', 'tcp:8442')):
                        raise RuntimeError('就绪检查时 USB 转发已失效')
                    print('[OK] USB 模式持续收到有效双手柄数据，双 grip 已松开。')
                    return
        cursor = data['sequence']
        if last is not None and data['now'] - last > .5:
            first, last, count = None, None, 0
        time.sleep(0.1)
    raise RuntimeError('等待 USB 双手柄有效数据超时；检查 localhost 页面、证书、Start VR 和手柄跟踪。')


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    rank = (len(ordered) - 1) * q
    lo, hi = math.floor(rank), math.ceil(rank)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (rank - lo)


def stats(values: list[float]) -> dict:
    return dict(n=len(values), mean=statistics.fmean(values) if values else None,
                p50=percentile(values, .5), p95=percentile(values, .95),
                p99=percentile(values, .99), max=max(values) if values else None)


def summarize(events: list[dict], start: float, end: float, hz: float) -> dict:
    window = [e for e in events if start <= e['t'] < end]
    sent = {e['request']: e for e in window if e['kind'] == 'sent'}
    replies = {e['request']: e for e in events if e['kind'] == 'rtt' and e['request'] in sent}
    ordered = [replies[k]['ms'] for k in sent if k in replies]
    jitter = [abs(b - a) for a, b in zip(ordered, ordered[1:])]
    frames = [e for e in window if e['kind'] == 'frame']
    intervals = [(b['t'] - a['t']) * 1000 for a, b in zip(frames, frames[1:])
                 if a['session'] == b['session']]
    duration = end - start
    rtt = stats(ordered)
    rtt['p95_minus_p50'] = rtt['p95'] - rtt['p50'] if ordered else None
    return dict(duration_s=duration, requests=len(sent), timeouts=len(sent) - len(replies),
                timeout_rate=(len(sent) - len(replies)) / len(sent) if sent else None,
                rtt_ms=rtt, adjacent_rtt_delta_ms=stats(jitter), frame_interval_ms=stats(intervals),
                frames=len(frames), valid_frames=sum(e['valid'] for e in frames),
                sessions=len({e['session'] for e in window}),
                disconnects=sum(e['kind'] == 'disconnect' for e in window),
                long_intervals={str(threshold): dict(count=sum(v > threshold for v in intervals),
                    per_minute=sum(v > threshold for v in intervals) * 60 / duration)
                    for threshold in (2000 / hz, 3000 / hz, 100)},
                leading_frame_silence_ms=(frames[0]['t'] - start) * 1000 if frames else duration * 1000,
                trailing_frame_silence_ms=(end - frames[-1]['t']) * 1000 if frames else duration * 1000)


def benchmark(args) -> None:
    initial = snapshot()
    cursor, run = initial['sequence'], initial['run_id']
    recent = [e for e in initial['events'] if e['kind'] == 'frame'
              and initial['now'] - e['t'] < .5 and e['valid']]
    if len(recent) < 10:
        raise RuntimeError('尚无持续有效的 VR 姿态；进入 VR 并唤醒手柄后再采样')
    if args.label == 'usb' and not initial['usb_only']:
        raise RuntimeError('USB 轮要求 USB 专用 Telegrip')
    if args.label == 'wifi' and initial['usb_only']:
        raise RuntimeError('Wi-Fi 轮不能使用 USB 专用 Telegrip')
    start = initial['now'] + args.warmup
    end = start + args.duration
    events = []
    print(f'预热 {args.warmup}s，采样 {args.duration}s；请保持 VR 页面与手柄跟踪。', flush=True)
    while True:
        data = snapshot(cursor)
        if data['run_id'] != run or data['oldest'] > cursor + 1:
            raise RuntimeError('服务重启或诊断事件丢失；本轮不能用于比较')
        events.extend(data['events'])
        cursor = data['sequence']
        if data['now'] >= end + 1.2:
            break
        time.sleep(.2)
    report = dict(label=args.label, conditions=args.conditions, expected_hz=args.hz,
                  start=start, end=end, summary=summarize(events, start, end, args.hz),
                  events=[e for e in events if start <= e['t'] <= end + 1.2])
    # Include transport identity without device serial numbers or controller poses.
    peers = {e['peer'] for e in initial['events'] + events if e['kind'] == 'connect'}
    report['peers'] = sorted(peers)
    Path(args.output).write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report['summary'], indent=2))
    if not report['summary']['frames'] or not report['summary']['rtt_ms']['n']:
        raise RuntimeError('结果已保存，但没有有效姿态帧或 RTT，不能作为性能验收')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='mode', required=True)
    for mode in ('check', 'serve', 'wait'):
        item = sub.add_parser(mode)
        item.add_argument('--serial')
        if mode == 'serve':
            item.add_argument('command', nargs=argparse.REMAINDER)
        if mode == 'wait':
            item.add_argument('--timeout', type=float, default=120)
    item = sub.add_parser('benchmark')
    item.add_argument('--label', choices=('usb', 'wifi'), required=True)
    item.add_argument('--duration', type=float, default=120)
    item.add_argument('--warmup', type=float, default=15)
    item.add_argument('--hz', type=float, required=True, help='已确认的 WebXR 帧率')
    item.add_argument('--conditions', required=True)
    item.add_argument('--output', required=True)
    args = parser.parse_args()
    if args.mode == 'benchmark':
        if args.hz <= 0 or args.duration <= 0 or args.warmup < 0:
            parser.error('采样参数无效')
        benchmark(args)
        return
    serial = select_device(args.serial)
    if args.mode == 'check':
        check_rules(serial)
        print(serial)
    elif args.mode == 'wait':
        wait_ready(args.timeout, serial)
    else:
        command = args.command[1:] if args.command[:1] == ['--'] else args.command
        if not command:
            parser.error('serve 需要 Telegrip 启动命令')
        raise SystemExit(serve(serial, command))


if __name__ == '__main__':
    try:
        main()
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(f'[错误] {exc}') from exc
