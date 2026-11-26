# PICO 4 USB 有线遥操

入口：仓库根目录 `./start_real_teleop_usb.sh`。仅遥操，不采数据；默认机器人
`192.168.50.2`，后台运行 IK，不打开 MuJoCo viewer。笔记本到 AGX 继续用网线。

## 本次实测状态

USB 单轮 RTT 中位数 4.63 ms（Wi-Fi 14.00 ms），P95 8.99 ms（Wi-Fi 45.49 ms）。
用户已完成双臂、夹爪实机遥操并反馈更流畅。补测时出现一次非人为 USB 断线与枚举错误 -71，
用户选择结束补测；底盘、升降仍未验收。下次先检查插头/数据线/接口，用 `--vr-only`
确认移动头显时连接稳定，再启动机器人。详见 [实测记录](../reports/PICO_USB_WIRED_TELEOP_RESULTS.md)。

## 首次准备

1. 笔记本安装 `adb android-sdk-platform-tools-common`（sudo 由用户执行）。
2. Pico：设置 → 通用 → 关于，连续点击软件版本解锁开发者菜单，开启 USB 调试。
   连接数据线并在头显中允许这台电脑。`adb devices -l` 应显示 `device usb:...`。
   本机 Pico 固件 5.13.7 的型号属性为 A8110、制造商 Pico。
3. 确保没有旧 host、IK、客户端或 Telegrip 服务；启动器遇到占用会报错，不接管旧进程。
4. 先检查，再做仅 VR 数据验证：

```bash
./start_real_teleop_usb.sh --dry-run
./start_real_teleop_usb.sh --check
./start_real_teleop_usb.sh --vr-only
```

`--dry-run` 不执行 ADB 或 SSH；`--check` 不创建转发、不启动服务，但 ADB 查询可能启动
ADB server，且会通过 SSH 只读检查机器人。`--vr-only` 不连接 AGX。

仅 VR 模式打开一个 Telegrip 终端，建立 8443、8442 的 USB reverse 映射。Pico 浏览器
打开 **https://localhost:8443**，关闭原 Wi-Fi 遥操页面，点击 Start VR，唤醒双手柄，
松开左右 grip。首次可能需要处理本机自签证书的信任提示；不要全局关闭浏览器安全检查。
网页有画面但无手柄数据不算成功；必须存在左右 WebXR grip 跟踪姿态，未开机手柄的
默认零位置不能通过就绪检查。启动器最多等待 120 秒。

Pico 离线时可能恢复不执行脚本的网页快照，表现为 Start VR 无响应。此时重新从地址栏
加载 localhost 实际页面，并处理该本地页面的证书提示；不要使用离线保存页。可先保持
Wi-Fi 开启以便浏览器正常加载，确认 USB WSS 已接通后再关闭头显 Wi-Fi 验证；USB
模式的控制通道仍只接收本机 ADB 转发。

## 真机启动和退出

仅 VR 验证完成后，先在 Telegrip 窗口按 Ctrl+C 正常退出，再启动完整流程：

```bash
./start_real_teleop_usb.sh
# 可选参数
./start_real_teleop_usb.sh --robot-ip 192.168.50.2 --serial <USB设备序列号>
./start_real_teleop_usb.sh --viewer
```

完整流程：检查 → USB Telegrip → 等待有效双手柄输入 → AGX host → 客户端 → IK。
**host 启动会使能电机并执行升降归零；应在运行命令前清空运动区域。**
头显进入 VR、调试授权与现场条件仍需人操作，脚本不会代为确认。

四个组件保持独立交互终端。IK 初始化可能在端口就绪后继续运行一段时间；保持头显佩戴、双手柄被跟踪。
等待机器人新鲜反馈、双 grip 松开后，IK 输出
`command bridge ARMED` 才能开始操作。USB 断流或手柄跟踪丢失后 IK 锁定，恢复连接也不会自动重新
解锁：确认链路后正常退出并重新启动 IK 或整套流程。不要并行启动第二套控制器。

退出顺序：IK Ctrl+C → 客户端 Ctrl+C → host Ctrl+C，等待双臂正常回零并退出
→ Telegrip Ctrl+C。若 host 提示回零失败，按该窗口提示处理支撑及 `DISABLE`；不要强杀。
Telegrip 退出后，仅清理本次创建的两条映射；原有相同映射保留，不覆盖冲突规则。
如果启动中途失败，已有服务窗口保留，请按上述顺序正常退出后重试。

## 延迟、波动与 USB 路由验证

USB 模式的 WSS 只监听 `127.0.0.1:8442`，并拒绝第二个同时连接的网页。关闭头显
Wi-Fi 后仍持续收到有效手柄数据，才能证明走 USB；不能拿 Wi-Fi IP 的 ping 代替此证明。
USB 2.0 的 480 Mbps 是协商速率，不是应用层吞吐量或延迟保证。

浏览器在实际控制 WebSocket 上回应 10 Hz 探针，服务器用同一台电脑的单调时钟测 RTT。
诊断数据只通过本机 HTTPS 接口读取，绝不发布至控制 ZMQ，避免诊断包刷新 IK 看门狗。
USB 控制帧携带服务器发出的短期标识，过期超过 0.5 秒的标识会被拒绝，防止积压动作回放。
原 IK 的 1 秒 VR 超时保护继续有效，USB 模式额外要求断流后重启 IK。

采样工具（不接收 AGX 观测流，不发送控制命令）：

```bash
python3 software/lerobot-hei-rebot-lift/examples/hei_rebot_lift/debug/pico_usb.py benchmark \
  --label usb --hz 72 --warmup 15 --duration 120 \
  --conditions '填写固件、刷新率、Wi-Fi/USB状态、负载及操作方式' \
  --output /tmp/usb-1.json
```

`--hz` 填实际确认的 WebXR 采样频率。Wi-Fi 轮使用普通 Telegrip，打开笔记本 Wi-Fi IP
页面，`--label wifi`；在机器人未运行时交替测试，两种链路各至少三轮。每轮先预热
15 秒，然后有效采样 120 秒，操作方式、负载和刷新率保持一致。

报告 RTT 均值/P50/P95/P99/最大值、相邻 RTT 差值、超时、帧间隔和中断。报告包含
有限的无姿态事件以便复核；不保存原始手柄位置，不包含 ADB 序列号。RTT 是应用层
往返时间，帧间隔是数据到达节奏，两者都不是“手柄到电机”的完整执行延迟。

## 故障处理

- ADB 空列表：检查开发者模式和 USB 调试；若 `lsusb` 也没有 Pico，检查插头、接口和数据线。
- `unauthorized`：在头显中允许调试。不要用 sudo 启动 ADB 绕过授权。
- 多设备：用 `--serial` 指定；不接受无线 ADB 地址。
- 8442/8443 已映射到别处：脚本拒绝覆盖，先确认原用途。
- USB 拔插或意外掉线后：即使 ADB 重新显示 device，转发规则也可能已经丢失。先按正常顺序停止旧服务，
  再重新运行脚本建立转发、刷新 localhost 页面；IK 断流锁定后需要正常重启，反复点击 Start VR 不能修复丢失的转发。
- 超时没有控制数据：确认 Start VR、双手柄跟踪、grip 松开及 WSS 证书信任。
- 不会自动回退 Wi-Fi；恢复 Wi-Fi 时退出 USB 服务，恢复头显 Wi-Fi，再用旧入口。

依据：[Android 官方 ADB reverse](https://developer.android.com/develop/ui/views/layout/webapps/access-local-server)、
[PICO 官方开发者选项](https://developer.picoxr.com/document/distribute/functional-requirement-checklist-for-official-apps/)。
实测结果与未验证项另见 [实测记录](../reports/PICO_USB_WIRED_TELEOP_RESULTS.md)。
