---
name: vos3000-toolkit
description: Diagnose and repair 昆石 VOS3000 / MBX3000 softswitch stack (audiorecord, mbx3000, eudpd, empd) on CentOS 7. Use when the user asks about VOS3000 recording not working, audiorecord/mbx3000/empd/eudpd failures, "Not support your kernel" errors, "Unknown symbol nf_hook_slow", mbx3000 stuck in restart loop, /proc/emp missing, or auto-start not coming up cleanly after reboot.
---

# VOS3000 / MBX3000 排障与硬化工具包

针对**昆石科技 VOS3000 + MBX3000**(CentOS 7,/home/kunshi 安装目录)的呼叫+录音栈完整排障与开机自启硬化方案。

## 何时调用本 skill

匹配以下任一场景:
- 用户说"录音不工作"、"VOS 录音怎么开"、"audiorecord 没运行"
- mbx3000d / audiorecordd / empd / eudpd 任一服务异常
- 错误日志含 `Not support your kernel`、`Unknown symbol nf_hook_slow`、`Need to start emp first`、`log dir create failed`
- 服务在 systemd 显示 `activating (auto-restart)` 或 `Result: protocol`
- 重启后 VOS 业务不能自动恢复

## 系统架构速查

| 组件 | 路径 | 作用 | 内核依赖 |
|---|---|---|---|
| **vos3000** | `/home/kunshi/vos3000/` | 主控服务 (运维 / 计费) | 无 |
| **mbx3000** | `/home/kunshi/mbx3000/` | 媒体网关 (SIP 信令) | `emp.ko` |
| **mgc** | `/home/kunshi/mgc/` | 媒体控制器 | 无 |
| **callservice** | `/home/kunshi/callservice/` | 呼叫服务 | 无 |
| **audiorecord** | `/home/kunshi/audiorecord/` | 录音 (RTP 抓包写盘) | `eudp.ko` |
| **audioplayer** | `/home/kunshi/audioplayer/` | 放音 (IVR) | 无 |
| **webdata** | `/home/kunshi/webdata/` | Web API | 无 |
| **empd** | `/usr/local/sbin/empd` + `/home/kunshiroot/emp/` | 加载 emp.ko (媒体代理内核模块) | 内核版本 |
| **eudpd** | `/usr/local/sbin/eudpd` + `/home/kunshiroot/eudp/` | 加载 eudp.ko (RTP RxRing 零拷贝) | 内核版本 |

**录音路径**: `/home/kunshi/audiorecord/record/`(配置在 `audiorecord/etc/audiorecord.conf` 的 `RECORD_DIRECTORY`)
**关键端口**: 5060/6060 (SIP)、5070-5080 (SIP 加密)、1203/1204/1250 (MGC API)、5916 (GUI)、7942 (DB)

## 4 个已确认的故障模式

### 模式 A — 内核与 eudp/emp ko 版本不匹配

**症状**: `eudpd` 报 `Not support your kernel` 退出 6;`/proc/emp` 不存在;录音目录无文件

**根因**: 内核 yum 更新后,`/home/kunshiroot/eudp/bin/<kernel>.eudp.ko` 不匹配当前 `uname -r`。eudpd 启动脚本以文件名严格匹配。

**排查**:
```bash
uname -r
ls /home/kunshiroot/{eudp,emp}/bin/*.ko
modinfo /home/kunshiroot/eudp/bin/*.eudp.ko | grep vermagic
rpm -qa kernel | sort
```

**修复**: 切到匹配的内核(用 `scripts/switch_kernel.py`),或向昆石索取新内核的 .ko。

### 模式 B — audiorecord 启动失败,僵尸 root-owned .pid.lock

**症状**: `systemctl status audiorecordd` 显示 `Result: protocol` 反复重启;journal 报 `Can't open PID file (yet?) No such file or directory`

**根因**: 之前有人以 root 直接运行 `audiorecordd start_system`,留下 `/home/kunshi/.run/audiorecord.pid.lock` 文件 mode 0440 owner=root,kunshi 用户读不了(尽管 systemd unit 中 `User=kunshi`)

**修复**:
```bash
systemctl stop audiorecordd
rm -f /home/kunshi/.run/audiorecord.pid.lock /home/kunshi/.run/audiorecord.pid
systemctl reset-failed audiorecordd
systemctl start audiorecordd
```

**预防**: 永远不要以 root 跑 `audiorecordd start_system`;只用 `systemctl start audiorecordd`。

### 模式 C — empd "active" 但 emp 模块未加载(早期 boot vermagic 不稳定)

**症状**: `systemctl is-active empd` = active,但 `lsmod | grep emp` 为空、`/proc/emp` 不存在;`dmesg` 报 `emp: Unknown symbol nf_hook_slow (err -22)`;mbx3000d 报 `Need to start emp first` 退出 1 循环

**根因**: 启动早期(uptime < ~15s)内核 netfilter 子系统还没完全初始化,emp.ko 加载时 `nf_hook_slow` 符号版本检查失败。但 empd 脚本捕获不到这个错误(`insmod` 返回 0,stderr 空),误报成功。uptime > 60s 后再加载就稳定。

**修复**(临时): 见模式 D 中的 `recover.py`,本质上是 `rmmod emp; systemctl restart empd`

**修复**(永久): 部署 `scripts/install_hardening.py`,详见下方。

### 模式 D — mbx3000 启动太早导致自杀拖垮 emp

**症状**: mbx3000 启动后 0.85 秒就自己 shutdown,日志显示干净退出("system shutdown successful"),之后 emp 模块也消失了

**根因**: boot 早期 vos3000/mgc/callservice 的 MGC API 端口(1203/1204/1250)还没监听,mbx3000 启动后无法 register softswitch 就触发优雅 shutdown。**关键副作用**: mbx3000 shutdown 过程中释放 emp 引用时,内核的延迟符号解析发现 nf_hook_slow 版本错,卸载 emp。一旦 /proc/emp 消失,后续 mbx3000 retry 全部失败。

**完整时间线**:
```
boot+6s   ensure-emp.sh 看到 /proc/emp 存在
boot+10s  mbx3000 加载 SIP 端口
boot+12s  mbx3000 检测到 vos3000 没 ready,自杀
boot+15s  dmesg 报 emp: Unknown symbol nf_hook_slow err -22
之后      emp 卸载,mbx3000 无限重启失败
```

**修复**: 部署完整硬化方案。

## 完整硬化方案

由 4 个文件组成 (`files/` 目录),通过 `scripts/install_hardening.py` 安装:

1. **`/usr/local/sbin/emp-stable-load.sh`** — 等 uptime ≥ 60s 后强制 rmmod + 重新加载 emp
2. **`/etc/systemd/system/emp-watchdog.service`** — oneshot 单元,root 执行上面的脚本
3. **`/usr/local/sbin/wait-vos-ready.sh`** — mbx3000d 启动前等 vos3000 MGC 端口 listening
4. **`/etc/systemd/system/mbx3000d.service.d/depends.conf`** — drop-in override,加 `Requires=emp-watchdog.service` + `ExecStartPre=wait-vos-ready.sh`

**部署后启动顺序**:
```
multi-user.target
  ├── vos3000d / mgcd / callserviced (并行启动)
  ├── empd → 第一次 insmod emp(可能不稳)
  ├── emp-watchdog → 等 uptime ≥ 60s → rmmod + reload empd → emp 稳定
  └── mbx3000d (依赖 emp-watchdog) → wait-vos-ready (等端口) → 启动 mbx3000
```

实测从 cold boot 到全栈 active 约 70 秒,**0 retry,0 失败**。

## 标准操作流程

### 第一步:全栈健康检查

调用 `scripts/health_check.py <host> <port> <user> <password>`,它返回:
- 各服务 systemd 状态
- emp / eudp 模块是否加载
- /proc/emp 和 /dev/audiorecord_RxRing* 是否存在
- SIP 端口监听情况
- 配置文件中的录音路径
- 当前内核 vs 可用 .ko 匹配情况
- 最近的 dmesg 错误

### 第二步:根据症状定位故障模式

| health_check 结果 | 命中模式 | 修复脚本 |
|---|---|---|
| eudpd Active=inactive,日志含 "Not support your kernel" | A | `switch_kernel.py` |
| audiorecord.pid.lock owner=root | B | `recover.py audiorecord` |
| empd active 但 lsmod 无 emp,dmesg 有 nf_hook_slow | C/D | `install_hardening.py` |
| mbx3000d activating + journal "Failed to start" loop | D | `install_hardening.py` |
| 一切正常但 record 目录空的 | 后台 UI 没勾录音 | 让用户登录管理后台勾选录音开关 |

### 第三步:执行修复

修复脚本都接受 4 个位置参数 `<host> <port> <user> <password>`,通过 paramiko SSH 远程执行,不假设本地有 ssh 或 sshpass。

### 第四步:验证

可选的复盘式重启:`scripts/install_hardening.py --reboot-verify <args>` 会触发重启并验证 cold boot 后全栈在 ~70 秒内自动恢复。

## 重要使用注意

1. **凭据管理**:本 skill 的脚本接受密码作为命令行参数。**实际使用时**应让用户用环境变量或 stdin 传入,**不要保存到 memory**。
2. **以 root 执行**:所有修复需要 root SSH 权限。
3. **修改 systemd 单元**:硬化方案只用 drop-in override 文件(`.service.d/*.conf`)和新单元(`emp-watchdog.service`),**不修改昆石原始 unit 文件**,vendor 升级也覆盖不掉。
4. **重启代价**:复盘式重启业务中断 ~70 秒,要提前告知用户。
5. **录音功能开关**:**硬化只保证服务跑起来**。是否真的产生录音文件还得用户在管理后台(http://<host>:5916)勾选客户/网关/费率的"启用录音"开关。
6. **录音存储位置**:默认 `/home/kunshi/audiorecord/record/<日期>/`,改路径要编辑 `audiorecord/etc/audiorecord.conf` 的 `RECORD_DIRECTORY=` 后重启 `audiorecordd`。

## 不属于本 skill 的范畴

- VOS3000 业务配置(费率/网关/客户)
- 后台 UI 操作步骤
- 数据库(MySQL)维护
- Web 前端问题(`webdata` / `kunshiweb` tomcat)
