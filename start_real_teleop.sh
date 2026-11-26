#!/usr/bin/env bash
# Laptop entry point. Starts teleoperation only; never invokes record.py.
set -euo pipefail

SCRIPT_PATH="$(readlink -f "${BASH_SOURCE[0]}")"
REPO_ROOT="$(dirname "$SCRIPT_PATH")"
LEROBOT_ROOT="$REPO_ROOT/software/lerobot-hei-rebot-lift"
VR_ROOT="$LEROBOT_ROOT/examples/hei_rebot_lift/VR_mujoco_ik"
ROBOT_IP="${HEI_ROBOT_IP:-192.168.50.2}"
ROBOT_USER="${HEI_ROBOT_USER:-user}"
ROBOT_ROOT="${HEI_ROBOT_ROOT:-/home/user/hei-rebot-lift}"
REMOTE_CONDA_BASE="${HEI_REMOTE_CONDA_BASE:-/home/user/miniforge3}"
LEROBOT_ENV="${HEI_REBOT_LEROBOT_CONDA_ENV:-lerobot5}"
VR_ENV="${HEI_REBOT_VR_CONDA_ENV:-hei-rebot-vr}"
MODE=start
COMPONENT=""
VIEWER_OPTION=()
USB_OPTION=()
USB_SERIAL=""
USB_TOOL="$LEROBOT_ROOT/examples/hei_rebot_lift/debug/pico_usb.py"

usage() {
    cat <<'EOF'
用法：./start_real_teleop.sh [--check | --dry-run] [--robot-ip IP] [--viewer]

在笔记本启动四个独立终端：AGX host、Telegrip、遥操客户端、真机 IK 桥接。
不采集数据。默认启动会使能电机并让升降回上限位，请先清空运动区域。

  --usb              USB 专用模式（通常使用 start_real_teleop_usb.sh）
  --serial SERIAL    USB Pico 的序列号；多设备时必须指定
  --vr-only          仅启动 USB 转发和 Telegrip，不连接/启动 AGX
  --check            只检查环境、SSH、端口和设备占用，不开启硬件或服务
  --dry-run          只显示启动计划，不连接机器人
  --robot-ip IP      AGX 地址，默认 192.168.50.2
  --viewer           打开 MuJoCo 窗口；默认只运行后台 IK，不打开该窗口
  -h, --help         显示帮助

USB 检查可能启动 ADB server，但不写转发规则。--dry-run 不执行 ADB/SSH。
USB 首次需在头显授权调试、处理证书，并打开 https://localhost:8443 进入 VR。

可覆盖环境变量：HEI_ROBOT_USER、HEI_ROBOT_ROOT、HEI_REMOTE_CONDA_BASE、
HEI_REBOT_LEROBOT_CONDA_ENV、HEI_REBOT_VR_CONDA_ENV、CONDA_EXE。

退出顺序：IK 窗口 Ctrl+C → 客户端 Ctrl+C → host Ctrl+C 并等双臂回零退出
→ Telegrip Ctrl+C。不要直接关闭正在运行的 host 窗口。
EOF
}
die() { echo "[错误] $*" >&2; exit 1; }
while (($#)); do
    case "$1" in
        --usb) USB_OPTION=(--usb); shift ;;
        --serial) [[ $# -ge 2 ]] || die "--serial 缺少序列号"; USB_SERIAL="$2"; shift 2 ;;
        --vr-only) MODE=vr; shift ;;
        --check) MODE=check; shift ;;
        --dry-run) MODE=dry; shift ;;
        --viewer) VIEWER_OPTION=(--viewer); shift ;;
        --robot-ip) [[ $# -ge 2 ]] || die "--robot-ip 缺少地址"; ROBOT_IP="$2"; shift 2 ;;
        --component) [[ $# -ge 2 ]] || die "缺少组件名"; COMPONENT="$2"; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) die "未知参数：$1；请用 --help 查看帮助" ;;
    esac
done
[[ "$ROBOT_IP" =~ ^[a-zA-Z0-9][a-zA-Z0-9.-]*$ ]] || die "机器人地址必须是 IPv4 或主机名"
[[ "$ROBOT_USER" =~ ^[a-zA-Z_][a-zA-Z0-9_-]*$ ]] || die "机器人用户名无效"
[[ "$MODE" != vr || ${#USB_OPTION[@]} -gt 0 ]] || die "--vr-only 要求 USB 模式"
[[ -z "$USB_SERIAL" || ${#USB_OPTION[@]} -gt 0 ]] || die "--serial 要求 USB 模式"
SSH_TARGET="$ROBOT_USER@$ROBOT_IP"
SSH_OPTIONS=(-o BatchMode=yes -o ConnectTimeout=5 -o ServerAliveInterval=5 -o ServerAliveCountMax=3)
IK_ARGS=(--enable-real-publish)
if ((${#VIEWER_OPTION[@]} == 0)); then IK_ARGS+=(--no-viewer); fi

if [[ "$MODE" == dry ]]; then
    if ((${#USB_OPTION[@]})); then
        printf '%s\n' "USB：检查授权与转发冲突 → Telegrip → localhost 网页/双手柄就绪 → host → 客户端 → IK"
        printf '%s\n' "USB 页面 https://localhost:8443；不执行 ADB/SSH；默认后台 IK ${IK_ARGS[*]}；机器人 $ROBOT_IP"
        exit 0
    fi
    printf '仓库：%s\n机器人：%s\n机器人仓库：%s\n' "$REPO_ROOT" "$SSH_TARGET" "$ROBOT_ROOT"
    printf '%s\n' "1. AGX：$LEROBOT_ENV / hei-rebot-lift-host（升降归零后等待 6555/6556）" \
        "2. 笔记本：$VR_ENV / run_telegrip.sh（等待 8443/8442/5567）" \
        "3. 笔记本：$LEROBOT_ENV / teleoperate.py --remote-ip $ROBOT_IP（等待反馈 6559）" \
        "4. 笔记本：$VR_ENV / run_hei_robot_vr_real.sh ${IK_ARGS[*]}" \
        "只遥操，不启动 record.py，不保存数据集。"
    exit 0
fi

CONDA_COMMAND="${CONDA_EXE:-}"
if [[ ! -x "$CONDA_COMMAND" ]]; then
    CONDA_COMMAND="$(type -P conda || true)"
fi
if [[ ! -x "$CONDA_COMMAND" ]]; then
    for candidate in "$HOME/miniforge3/bin/conda" "$HOME/miniconda3/bin/conda"; do
        if [[ -x "$candidate" ]]; then CONDA_COMMAND="$candidate"; break; fi
    done
fi
[[ -x "$CONDA_COMMAND" ]] || die "未找到 conda，请设置 CONDA_EXE"
CONDA_BASE="$("$CONDA_COMMAND" info --base)"
LOCAL_PYTHON="$CONDA_BASE/envs/$LEROBOT_ENV/bin/python"
[[ -x "$LOCAL_PYTHON" ]] || die "缺少环境 $LEROBOT_ENV：$LOCAL_PYTHON"

# The same read-only preflight runs locally and on AGX; no serial/video open.
CHECK_CODE=$(cat <<'PY'
import os
import socket
import stat
import sys
from pathlib import Path

mode = sys.argv[1]
ports = (6555, 6556) if mode == 'robot' else (8443, 8442, 5567, 6558, 6559)
for port in ports:
    with socket.socket() as sock:
        # Match server restart semantics: TIME_WAIT is not a running listener.
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(('0.0.0.0', port))
        except OSError as exc:
            raise SystemExit(f'端口 {port} 已占用，先正常退出原服务：{exc}')

names = {'hei-rebot-lift-host', 'hei_rebot_lift_host.py',
         'lerobot.robots.hei_rebot_lift.hei_rebot_lift_host'} if mode == 'robot' else {
    'teleoperate.py', 'record.py', 'replay.py', 'evaluate.py', 'rollout.py',
    'hei_robot_vr_mujoco_real.py', 'run_hei_robot_vr_real.sh', 'run_telegrip.sh', 'telegrip'}
devices = {}
if mode == 'robot':
    from lerobot.robots.hei_rebot_lift.config_hei_rebot_lift import HeiRebotLiftConfig
    config = HeiRebotLiftConfig()
    for field in ('right_arm_port', 'left_arm_port', 'chassis_port', 'lift_motor_port', 'lift_io_port'):
        path = Path(getattr(config, field))
        info = path.stat()
        if not stat.S_ISCHR(info.st_mode) or not os.access(path, os.R_OK | os.W_OK):
            raise SystemExit(f'设备不可读写：{path}')
        if info.st_rdev in devices:
            raise SystemExit(f'串口映射重复：{path} / {devices[info.st_rdev]}')
        devices[info.st_rdev] = str(path)
    for name, camera in config.cameras.items():
        path = Path(str(camera.index_or_path)) if hasattr(camera, 'index_or_path') else None
        if path is None or not path.is_char_device() or not os.access(path, os.R_OK | os.W_OK):
            raise SystemExit(f'本启动器要求已绑定的 USB 彩色相机，检查 {name}')
        if path.stat().st_rdev in devices:
            raise SystemExit(f'相机映射重复：{name} / {path}')
        devices[path.stat().st_rdev] = str(path)

for process in Path('/proc').iterdir():
    if not process.name.isdigit() or int(process.name) == os.getpid():
        continue
    try:
        args = (process / 'cmdline').read_bytes().decode(errors='replace').split('\0')
        if any(Path(arg).name in names and
               (arg != 'telegrip' or (index > 0 and args[index - 1] == '-m'))
               for index, arg in enumerate(args) if arg):
            raise SystemExit(f'已有相关进程 PID {process.name}；请先正常退出，启动器不会强杀它')
        if devices:
            for fd in (process / 'fd').iterdir():
                try:
                    info = fd.stat()
                except (FileNotFoundError, PermissionError, ProcessLookupError):
                    continue
                if stat.S_ISCHR(info.st_mode) and info.st_rdev in devices:
                    raise SystemExit(f'{devices[info.st_rdev]} 被 PID {process.name} 占用')
    except (FileNotFoundError, PermissionError, ProcessLookupError):
        continue
print(f'[OK] {mode} 端口、进程和设备预检通过', flush=True)
PY
)

remote_command() {
    local action="$1" body quoted
    printf -v body 'set -euo pipefail\ncd %q\nsource %q\nconda activate %q\nexport PYTHONPATH=src\n' \
        "$ROBOT_ROOT/software/lerobot-hei-rebot-lift" "$REMOTE_CONDA_BASE/etc/profile.d/conda.sh" "$LEROBOT_ENV"
    # Same inode is kept after exit. Never remove a live lock file.
    body+=$'exec 9>"/tmp/hei-real-teleop-host-$UID.lock"\nflock -n 9 || { echo "已有一键启动的 host 正在运行"; exit 1; }\n'
    printf -v quoted 'python -c %q robot\n' "$CHECK_CODE"
    body+="$quoted"
    if [[ "$action" == start ]]; then
        body+=$'echo "停止时按 Ctrl+C，等待机械臂回零；失败时按原 host 提示处理。"\nexec python -u -m lerobot.robots.hei_rebot_lift.hei_rebot_lift_host\n'
    fi
    printf 'bash -lc %q' "$body"
}

component() {
    # Keep each service in its own interactive terminal, including host stdin.
    local result=0
    trap ':' INT
    case "$COMPONENT" in
        host) ssh -tt "${SSH_OPTIONS[@]}" "$SSH_TARGET" "$(remote_command start)" || result=$? ;;
        telegrip|client|ik)
            source "$CONDA_BASE/etc/profile.d/conda.sh"
            if [[ "$COMPONENT" == client ]]; then
                conda activate "$LEROBOT_ENV"
                cd "$LEROBOT_ROOT"
                PYTHONPATH=src python -u examples/hei_rebot_lift/teleoperate.py --remote-ip "$ROBOT_IP" || result=$?
            else
                conda activate "$VR_ENV"
                export HEI_REBOT_VR_CONDA_ENV="$VR_ENV"
                if [[ "$COMPONENT" == telegrip ]]; then
                    if ((${#USB_OPTION[@]})); then
                        "$LOCAL_PYTHON" "$USB_TOOL" serve --serial "$USB_SERIAL" -- bash "$VR_ROOT/run_telegrip.sh" || result=$?
                    else
                        unset HEI_VR_USB_ONLY
                        bash "$VR_ROOT/run_telegrip.sh" || result=$?
                    fi
                else
                    if ((${#USB_OPTION[@]})); then export HEI_VR_USB_ONLY=1; else unset HEI_VR_USB_ONLY; fi
                    bash "$VR_ROOT/run_hei_robot_vr_real.sh" "${IK_ARGS[@]}" || result=$?
                fi
            fi ;;
        *) die "未知组件：$COMPONENT" ;;
    esac
    echo "[$COMPONENT] 已退出，退出码 $result。其他窗口不会被自动结束。"
    read -r -p '按 Enter 关闭此窗口。' _ || true
    return "$result"
}
if [[ -n "$COMPONENT" ]]; then component; exit $?; fi

for command in ssh flock gnome-terminal; do
    command -v "$command" >/dev/null || die "缺少命令：$command"
done
[[ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]] || die "请在笔记本图形桌面的终端运行"
exec 9>"${XDG_RUNTIME_DIR:-/tmp}/hei-real-teleop-launch-$UID.lock"
flock -n 9 || die "另一个启动器正在执行"

if ((${#USB_OPTION[@]})); then
    SERIAL_ARGS=()
    if [[ -n "$USB_SERIAL" ]]; then SERIAL_ARGS=(--serial "$USB_SERIAL"); fi
    USB_SERIAL="$("$LOCAL_PYTHON" "$USB_TOOL" check "${SERIAL_ARGS[@]}")"
    [[ -n "$USB_SERIAL" ]] || die "未找到 USB Pico"
fi
echo '[检查] 本地环境与占用情况；不会开启机器人硬件。'
"$LOCAL_PYTHON" -c "$CHECK_CODE" laptop
(cd "$LEROBOT_ROOT" && PYTHONPATH=src "$LOCAL_PYTHON" -c \
    'import cv2, zmq, rerun; from lerobot.robots.hei_rebot_lift import HeiRebotLiftClient; print("[OK] LeRobot 客户端依赖")')
[[ -x "$CONDA_BASE/envs/$VR_ENV/bin/python" ]] || die "缺少 VR 环境：$VR_ENV"
(source "$CONDA_BASE/etc/profile.d/conda.sh"; conda activate "$VR_ENV"; cd "$VR_ROOT/mujoco_ik";
    env -u LD_LIBRARY_PATH python -c 'import mujoco, pinocchio, casadi, zmq; print("[OK] VR/IK 依赖")')
(source "$CONDA_BASE/etc/profile.d/conda.sh"; conda activate "$VR_ENV"; cd "$VR_ROOT/telegrip";
    python - <<'PY'
from telegrip.config import TelegripConfig, get_config_data
from telegrip import __main__
c = TelegripConfig()
d = get_config_data()
assert c.https_port == 8443 and c.websocket_port == 8442 and c.host_ip == '0.0.0.0', '启动器要求默认 VR 监听地址及端口'
assert d['vr']['zmq_publish_endpoint'] == 'tcp://*:5567' and d['vr']['enabled'], '请检查 VR 输入端口'
assert not d['vr_images']['enabled'], '请关闭 VR 图像回传，避免争抢 host 观测流'
assert c.ssl_files_exist, '缺少 Telegrip HTTPS 证书，请先按 VR 文档配置'
print('[OK] Telegrip 配置、依赖和 HTTPS 证书')
PY
)
if [[ "$MODE" != vr ]]; then
    echo "[检查] AGX：$SSH_TARGET"
    ssh "${SSH_OPTIONS[@]}" "$SSH_TARGET" "$(remote_command check)"
fi
if [[ "$MODE" == check ]]; then echo '[完成] 预检通过；未启动任何服务，未使能电机。'; exit 0; fi

wait_ports() {
    "$LOCAL_PYTHON" - "$1" "$2" "${@:3}" <<'PY'
import socket
import sys
import time
host, timeout = sys.argv[1], float(sys.argv[2])
ports = [int(p) for p in sys.argv[3:]]
deadline = time.monotonic() + timeout
while time.monotonic() < deadline:
    ready = True
    for port in ports:
        try:
            with socket.create_connection((host, port), timeout=.5):
                pass
        except OSError:
            ready = False
            break
    if ready:
        print(f'[OK] {host} 端口 {ports} 已就绪')
        break
    time.sleep(.5)
else:
    raise SystemExit(f'等待 {host}:{ports} 超时；查看对应终端。已启动的服务仍保留，请正常停机。')
PY
}
open_terminal() {
    local usb_args=()
    if ((${#USB_OPTION[@]})); then usb_args=(--usb --serial "$USB_SERIAL"); fi
    gnome-terminal --window --title="HEI $1" -- bash "$SCRIPT_PATH" --robot-ip "$ROBOT_IP" "${VIEWER_OPTION[@]}" "${usb_args[@]}" --component "$2"
}
# Explicit exports ensure every new terminal uses exactly the checked settings.
export CONDA_EXE="$CONDA_COMMAND" HEI_ROBOT_USER="$ROBOT_USER" HEI_ROBOT_ROOT="$ROBOT_ROOT"
export HEI_REMOTE_CONDA_BASE="$REMOTE_CONDA_BASE" HEI_REBOT_LEROBOT_CONDA_ENV="$LEROBOT_ENV" HEI_REBOT_VR_CONDA_ENV="$VR_ENV"
trap 'echo "启动流程已中断。已打开的服务窗口保留，请按 IK → 客户端 → host → Telegrip 正常停机。"; exit 130' INT TERM
if ((${#USB_OPTION[@]})); then
    open_terminal 'USB · Telegrip' telegrip
    wait_ports 127.0.0.1 30 8443 8442 5567
    echo '请在 Pico 打开 https://localhost:8443，关闭旧 Wi-Fi 页面，进入 VR 并松开双 grip。'
    "$LOCAL_PYTHON" "$USB_TOOL" wait --serial "$USB_SERIAL" --timeout 120
    if [[ "$MODE" == vr ]]; then
        echo '[完成] 仅 USB VR 数据链路就绪；未启动机器人。退出 Telegrip 时清理本次创建的转发。'
        exit 0
    fi
fi
echo '[启动] 机器人将使能并执行升降归零；只遥操，不采集数据。'
open_terminal '1 · AGX host' host
wait_ports "$ROBOT_IP" 90 6555 6556
if ((${#USB_OPTION[@]} == 0)); then
    open_terminal '2 · Telegrip' telegrip
    wait_ports 127.0.0.1 30 8443 8442 5567
else
    # Host homing takes time; reject a cable/page failure before starting the client.
    "$LOCAL_PYTHON" "$USB_TOOL" wait --serial "$USB_SERIAL" --timeout 10
fi
open_terminal '3 · 遥操客户端' client
wait_ports 127.0.0.1 30 6559
# PUB/SUB observation only: do not consume the host PUSH stream or send actions.
"$LOCAL_PYTHON" - <<'PY'
import time
import zmq
with zmq.Context() as context:
    with context.socket(zmq.SUB) as sock:
        sock.setsockopt(zmq.SUBSCRIBE, b'')
        sock.setsockopt(zmq.LINGER, 0)
        sock.connect('tcp://127.0.0.1:6559')
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if sock.poll(500):
                data = sock.recv_json()
                if data.get('type') == 'hei_rebot_lift_state' and abs(time.time() - data.get('timestamp_s', 0)) < 2:
                    print('[OK] 遥操客户端已发布机器人状态')
                    break
        else:
            raise SystemExit('未收到客户端状态，不启动真机 IK。查看客户端窗口并正常停机。')
PY
if ((${#USB_OPTION[@]})); then
    "$LOCAL_PYTHON" "$USB_TOOL" wait --serial "$USB_SERIAL" --timeout 10
fi
open_terminal '4 · 真机 IK 桥接' ik
wait_ports 127.0.0.1 60 6558
cat <<'EOF'
[完成] 四个服务已启动，未启用录制。桥接端口就绪不代表已解锁。
头显访问：Wi-Fi 模式 https://笔记本IP:8443；USB 模式 https://localhost:8443。
进入 VR；松开左右 grip，等待 IK 窗口显示
command bridge ARMED，再开始操作。
退出：IK Ctrl+C → 客户端 Ctrl+C → host Ctrl+C，等待双臂回零并退出 → Telegrip Ctrl+C。
如果 host 回零失败，请按该窗口的支撑机械臂及 DISABLE 提示处理，禁止强杀。
EOF
