# 03 · AT 通道的真实拓扑

> 结论先行：**外部进程进不了 AT 通道，也拿不到 AT 回显。** 唯一可行的观测面是 `nv` 里由 modem 同步回来的字段 + `ALK_EXC_AT_CMD1` 的 success/failure 二值反馈。

## 1. 通道归谁所有

`zte_mifi`（PID 668）独占：

- `/dev/rpm3` ~ `/dev/rpm8`：只用于读（`read_rpm`）；写 `/dev/rpm0` 实测 `Operation not permitted`
- `/dev/ttyGS0`、`/dev/ttyGS1`：被 `zte_mifi` + `hostapd` 双占用
- `/dev/cpnv`：NV 分区
- 另有 `/dev/ttyS0`（AT 初始化入口）、`/dev/at_ps`（写入阻塞）、`/dev/gsmtty0`（代码里引用，**设备上不存在该节点**）

`ttyGS2` / `ttyGS3` 完全空闲（无进程持有，节点 `crw-rw---- 252,2 / 252,3`），但**没有人监听**，写进去也没有回显。`zte_mifi` 的 `linux_at_channel_init`（`at_context.c`）只打开 `ttyS0` / `ttyGS0` / `ttyGS1`。

## 2. 四条"想拿到回显"的路，全部失败

| 尝试 | 结果 |
|---|---|
| `cat /dev/at_ps > /tmp/at.log &` + 另进程 `printf "AT\r" > /dev/at_ps` | 日志 0 字节，**写端本身阻塞**（不是读的问题） |
| 单进程同时 `3</dev/at_ps 4>/dev/at_ps` 再 `head` | 整体阻塞。设备无 `timeout` 命令 |
| 读 `/dev/logcat_printf`、`/dev/console` | 均为只写，读 6 秒 0 字节；设备无 `dmesg` / `tail` / `which` |
| 读 `/proc/kmsg` | **可读**（`-r-------- admin root`），8 秒 32KB，但只有内核/驱动层（`aicwf_sdio_*` 温度轮询、`at_cdev_write`），**没有 `zte_mifi` 应用日志**（`printf` 不进 kmsg） |

补充：`syslog_level=4`、`path_log=/var/log/`（目录空），设备上**没有 syslogd 进程**（`killall -9 syslogd` 字符串说明 `zte_mifi` 会自己拉/杀）。二进制里的 `logger_syslog= 8` / `logger_stdout=8` 属于 hostapd 配置，与 `zte_mifi` 无关。

> `at_cdev_write` 在 kmsg 里刷屏是历史残留：首抓 371 条（间隔约 0.43ms），复查 8 秒 0 条，是自己此前写 `/dev/at_ps` 的测试痕迹，不影响设备。

## 3. 唯一可用的 AT 入口：goform

```
POST/GET http://192.168.0.1/reqproc/proc_post?goformId=ALK_EXC_AT_CMD1&AT_CMD1=<AT 指令去掉 AT+ 前缀>
```

- **必须已登录**后台，否则 `{"result":"failure"}`
- URL 里 `=` 写 `%3D`，`?` 写 `%3F`
- 返回只有 `{"result":"success"}` / `failure`，**不带 AT 回显** → 查询类指令读不到值，只能回后台页面看结果
- `ALK_EXC_AT_CMD2`（参数 `AT_CMD2`）是 `CMD1` 的字节级副本，同样不回显
- 设备没有独立 AT 工具（`/bin` 下无）；`/bin/cli` 直接执行只提示 "please enable wifi"

### 能确认执行的动作（有副作用可观测）

| 指令 | 观测方式 |
|---|---|
| `ZCARDSWITCH=0/3` | 看 `switch_card_complete`、`alk_sim_current`（本次实测：不生效） |
| `shell=/bin/adbd` | `adb devices` 从 `offline` 变 `device`（✓ 有效） |

> 反向结论：`shell=/bin/adbd` 是本项目最有用的一条 AT 指令——它把 adbd 拉起来，之后所有工作都走 adb，不必再碰 AT。

## 4. AP 侧切卡的真实动作

`sim_select_func`（`zte_mifi` 的 `alk_ext_at.c`，`0x714f8` / `0x7179e`）日志串：

```
sim_select_func: come in.
sim_select_func:iSimSelect == %d
```

动作只是 `echo 0|1 > /sys/class/gpio/gpio127/value`（实测 `gpio126`/`gpio127` 均已 export、`direction=out`、`value=0`）。

**所以"切卡"是两段式**：AP 翻 GPIO（姿态） + modem 收 `AT+ZCARDSWITCH`（真正换槽）。只做前段，槽位不会变。

## 5. Windows 侧装 AT 驱动为何走不通

| 阻塞点 | 说明 |
|---|---|
| 当前会话非提升 | 用户在 Administrators 组但 `IsAdmin=False`，UAC `ConsentPromptBehaviorAdmin=5`；`Get-WindowsDriver -Online` 报"需要提升" |
| 无内置驱动可匹配 | `MI_02/03/04` 兼容 ID 全是 `USB\Class_ff&SubClass_ff&Prot_ff`；`usbser.inf` 只匹配 `Class_02`；本机 `C:\Windows\INF` 无任何含 `VID_19D2` 的 inf |
| 虚拟光驱是空的 | `gadget/lun0` `cdrom=1` 但 `file=` 空（`inquiry=DEMO USB SCSI CD-ROM 2.31`）→ 拿不到官方驱动盘 |
| 未开测试签名 | `bcdedit` 无 `testsigning`；自签名 inf 需先开测试签名 + 重启 |
| 老驱动证书过期 | 2015 年的 `zteusbser.inf` 可能要把系统时间改到 2018-04-01 前 |

三条替代路（装第三方老驱动 / 自写 inf 绑 `usbser.sys` / 开测试签名）都要用户以管理员手动执行，且**即使装上也不一定有回显**（`MI_02` 是否对应 `ttyGS2/3` 无法验证——busybox 无 `readlink`，gadget 无 configfs）。

**最终选择：不装驱动。** 用 `shell=/bin/adbd` 拉起 adb，全程 adb shell，绕开整条 AT/COM 链条。
