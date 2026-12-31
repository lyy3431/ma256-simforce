# 01 · 设备、硬件与固件

## 1. 机型与平台

| 项目 | 值 |
|---|---|
| 机身 | 品胜 Pisen MA256 随身 WiFi（4G 移动路由） |
| 基带/平台 | 中兴微 ZTE Micro **ZX297520V3T** |
| 无线 | WiFi6 双频（前端能力表：`802.11 b/g/n/ax` + `802.11 a/n/ac/ax`，`WIFI_HAS_5G:true`，`MAX_STATION_NUMBER:10`） |
| 电池 | 3000mAh |
| 出厂形态 | 机卡一体 eSIM，标称"免插卡"，出厂 `alk_sim_select=2` |
| 主板丝印 | `M605 V1.1` |
| 固件版本串 | `MF605LDW-MA256_BC_JJ_SL_V01.01.02P42U28_02`（取自 `zte_mifi` 内字符串，确认型号为 MA256） |

`zx297520` 平台**没有公开的第三方固件**，"刷机"这条路不存在。可行路线只有三条：开 ADB / 去云控 / 切卡（配合 AT 改参数）。

## 2. 文件系统与关键进程

| 路径 | 说明 |
|---|---|
| `/dev/root` → `/` | `jffs2`，**默认 `ro`**；`mount -o remount,rw /` 后可写 |
| `/etc/rc` | 启动脚本，**可写**；第 225 行 `iccid_check &`；第 231–235 行是本项目追加的 OTA 屏蔽调用 |
| `/sbin/zte_mifi` | 主控进程（PID 668），675572 字节，Thumb-2 ELF；AT 通道、云控、FOTA、hostapd 都由它拉起 |
| `/bin/goahead` | Web 服务（`Server: Demo-Webs`），209044 字节；`/reqproc/proc_post`、`/reqproc/proc_get` |
| `/bin/iccid_check` | 云控客户端（PID 728），26080 字节；硬编码 `server.shoushuwulian.cn` |
| `/etc_ro/web` | Web 根目录（只读），前端 `js/main.js` 用 require.js 把模块映射到 `com/net/wifi/sim_device/set/ext` |
| `/mnt/userdata` | 用户数据分区（`cache`/`etc_rw`/`var`），**重启不丢**；本项目所有备份放 `/mnt/userdata/bak/` |
| `/etc_rw` → `/mnt/userdata/etc_rw` | 可写目录，适合放持久化脚本（`block_ota.sh` 在此） |

实测 fd 快照（`ls -l /proc/668/fd`）显示 `zte_mifi` 独占：

```
fd 3,5   -> /dev/logcat_printf      （只写，读 6 秒 0 字节）
fd 6     -> /dev/rtc0
fd 9     -> /mnt/userdata/etc_rw/sms.db
fd 10~15 -> /dev/rpm3 ~ /dev/rpm8   （modem 收包通道）
fd 17,18 -> /dev/ttyGS0, /dev/ttyGS1
fd 19    -> /dev/cpnv                （NV 分区）
```

## 3. USB 接口枚举

### 默认态 `PID_0558`

| 接口 | 类型 | 状态 |
|---|---|---|
| `MI_00` | RNDIS 网卡（Remote NDIS） | 正常，IP `192.168.0.100`，网关 `192.168.0.1` |
| `MI_02` | USB 大容量存储（`ALK MMC Storage`） | 正常 |

**没有暴露 AT 串口**，设备管理器里没有 COM 口；ZTE 官方 `zteusbser.inf` 支持的 PID 列表也不含 `0558`，装了也不会自动匹配。

> 顺带排除：`192.168.0.1` 只开了 **80** 端口（扫过 23/80/443/5037/5555/8080/9090/8081/2222/2323/6000/902），没有 telnet 或别的调试口。

### debug 态 `PID_0536`（`goformId=SET_DEVICE_MODE&debug_enable=1` 并拔插数据线后）

| 接口 | 兼容 ID | 身份 | 状态 |
|---|---|---|---|
| `MI_00` | RNDIS | 网卡 | OK |
| `MI_01` | — | **不存在**（`MI_00` 后直接跳 `MI_02`） | — |
| `MI_02` | `USB\Class_ff&SubClass_ff&Prot_ff` | **AT 口** | 无驱动，错误代码 28 |
| `MI_03` | 同上 | **MODEM 口** | 无驱动 |
| `MI_04` | 同上 | 厂商自定义 | 无驱动 |
| `MI_05` | `Class_ff&SubClass_42&Prot_01` | **ADB**（WinUSB） | OK |

交叉验证：ZTE AT Interface 2.1.0.8（2015）官方 inf 的硬件 ID 列表含 `USB\VID_19D2&PID_0536&MI_02`（AT）、`...&MI_03`（MODEM）、`...&MI_05`（ADB），与实测一致。

**注意**：`debug_enable=1` 实际打开的是 **ADB**，不是 AT 口；`MI_02~04` 的驱动在 Windows 上仍需另装（本项目没装，见 [`03-at-channel.md`](03-at-channel.md)）。

## 4. 拆机与卡槽结论

拆机照片（丝印 `M605 V1.1`）确认：

- 卡槽是**滑动锁式 SIM 卡座**（金属盖刻 `OPEN ↑` / `LOCK ↓`，4 个圆孔为推针），**不是 TF/MMC**。
- 卡座上排 **8 个焊盘全部上锡**：对应标准 SIM 座 6 路信号（VCC/RST/CLK/GND/VPP/IO）+ 2 路卡检测开关。
- 卡座右侧可见 **45° 拐弯的等宽走线**（阻焊下），引到板边 4 个圆形金色测试点 → 是真实布线，不是空焊盘。

关键推论：AP 侧能读到实体卡的 `alk_iccid1` / `alk_imsi1`，而**读 ICCID/IMSI 需要完整 ISO7816 会话（ATR + READ BINARY）**，必须 VCC/RST/CLK/IO 四线全部导通 → **SIM 数据线是通的**，硬件无问题。

由此推翻了两条此前的假设："卡座是产线测试座、只接了检测线"和"切卡失败是硬件不支持"。真正的瓶颈在 **modem 侧选槽逻辑**（`internal_card_flag=1`、`alk_sim_current=2` 停在内部 eSIM）。

## 5. 卡槽编号：两套体系

这是最容易踩的坑——**前端和 AT 用的是两套编号**：

| 视角 | 实体卡 | eSIM | 第三槽 |
|---|---|---|---|
| 前端 `ext/set.js` `SIM_SELECTS` / `goformId=ALK_SIM_SELECT` 的 `sim_select` | `1` | `2` | — |
| NV `alk_sim_select` / `alk_sim_current` | `1` | `2` | `3` |
| `AT+ZCARDSWITCH=` | `0` | `3` | `3`（配合 `GPIO127=1`） |

`GPIO127` 只有目标槽为 3 时才拉高；1 和 2 都是拉低。真正切槽靠 modem 的 `AT+ZCARDSWITCH`，AP 侧翻 GPIO 只是配套动作。

切槽 AT 序列（原厂 `iccid_check` `sub_a180` 与 `zte_mifi` `0x6a320` 一致）：

```
AT+CFUN=5          # 关射频
AT+ZCARDSWITCH=0|3 # 切槽
AT+CFUN=0 → AT+CFUN=1   # 重启 modem
```
