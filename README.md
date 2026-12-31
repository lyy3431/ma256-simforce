# MA256 随身 WiFi：强制切卡 + 去云控

> 品胜 MA256（中兴微 **ZX297520V3T** 平台，主板 `M605 V1.1`）随身 WiFi 逆向工程记录。
> 不刷机、不换固件、不改 IMEI：只改 **5 个字节**，让设备放弃内置 eSIM，固定使用实体 SIM 卡槽，同时切断厂商云控与 OTA。

**状态：已在实机验证（2026-12-20）。** 实体卡驻网、PDP 建立、PC 经设备上网 HTTP 200，改动可完整回退。

**English** · Pisen MA256 (ZTE **ZX297520V3T**) pocket WiFi. A **3-site / 5-byte** binary patch makes the modem keep the physical SIM slot instead of the built-in eSIM — no firmware reflash, no IMEI change. The repo contains the reverse-engineering notes, an anchor-based re-patcher for after OTA (with self-test), an iptables-based OTA/cloud block, and a complete rollback path.

---

## 结果

| 观测项 | 改动前 | 改动后 |
|---|---|---|
| `alk_sim_current`（当前卡槽） | `2` = eSIM | `1` = 实体卡 |
| `cardType`（modem 上报卡类型） | `4` | `1` |
| `ziccid`（**modem 侧**读到的 ICCID） | 内置 eSIM 卡号 | 实体卡卡号 |
| `creg_stat` / `cereg_stat` | `2` / `2`（页面仍显示 No Service） | `1` / `1` |
| `network_num_oper` | 空 | `46000`（中国移动） |
| `pdp_status` / `ppp_status` | `0` / `ppp_disconnected` | `1` / `ppp_connected` |
| 云控域名 `hostName` 等 | `dm.wo.com.cn` 等 | `127.0.0.1` |
| 厂商服务器外联 | `114.55.75.49:80` 周期连接 | iptables `DROP`（命中计数持续增长） |

改动量：`/bin/iccid_check` 1 字节、`/sbin/zte_mifi` 4 字节，**文件大小与 ELF 结构不变**。

| 文件 | 原版 md5 | 补丁版 md5 |
|---|---|---|
| `iccid_check` | `4d0a5df98410c88d919c21f01a90e2e1` | `9cea66dac7a19f6147bdca4eeb1a51f7` |
| `zte_mifi` | `76957d997e13f57244a99b6850315bd0` | `c0a13148fd09f4efbcdb31a69933e8df` |

---

## 设备与平台

| 项目 | 值 |
|---|---|
| 机身 | 品胜 Pisen MA256 随身 WiFi |
| 基带/平台 | 中兴微 ZX297520V3T，4G LTE，WiFi6 双频，3000mAh |
| 出厂形态 | 机卡一体 eSIM，标称"免插卡" |
| 主板丝印 | `M605 V1.1`（对应型号 MF605LDW） |
| 固件版本 | `MF605LDW-MA256_BC_JJ_SL_V01.01.02P42U28_02` |
| USB ID（默认） | `VID_19D2` / `PID_0558`：`MI_00` RNDIS 网卡 + `MI_02` MMC 存储 |
| USB ID（debug 后） | `PID_0536`：`MI_00` RNDIS、`MI_02~04` 厂商自定义（AT/MODEM，Win 下需专用驱动）、`MI_05` ADB（WinUSB） |
| 管理后台 | `http://192.168.0.1`，`Server: Demo-Webs`（goahead），前端 require.js 模块化 |
| 关键系统 | `/etc/rc`、`/sbin/zte_mifi`、`/bin/goahead`、`/bin/iccid_check`、`/dev/root` 为只读 jffs2 |

技术细节见 [`docs/01-device.md`](docs/01-device.md)。

---

## 为什么"简单办法"都不行

这是本项目最花时间的部分，三条看起来可行的路全部堵死：

1. **`nv set alk_sim_select=1` 无效**：`nv save` 确实写进去了，但重启后 `zte_mifi` 的
   `alk_power_on_config`（`0x6a45c`）两轮循环会把目标槽**回退**到 `alk_sim_select` 的旧值，
   开机即被重置回 eSIM。
2. **`AT+ZCARDSWITCH=0` 无效**：AP 侧发这条 AT 只是把 `GPIO127` 翻一下，真正切槽要靠 modem；
   而 `zte_mifi`（PID 668）**独占** AT 通道（`/dev/rpm3~8`、`/dev/ttyGS0~1`、`/dev/cpnv`），
   外部进程写入 `/dev/at_ps` 会阻塞、拿不到回显，`goformId=ALK_EXC_AT_CMD1` 只回 `success/failure`。
3. **后台切卡接口要密码**：`goformId=ALK_SIM_SELECT`（`sim_select=1`）触发服务端加盐哈希校验，
   且**只在 `sim_select=1` 时校验**——也就是说，最想要的那个值恰恰是唯一要密码的。

于是回到二进制：直接让"配置槽位"和"目标槽位"恒等于 1，并让云控的 `switchSIM` 处理块永不执行。

---

## 补丁规格（共 5 字节）

| 目标 | vaddr | 原指令 | 补丁后 | 作用 |
|---|---|---|---|---|
| `/bin/iccid_check` | `0xaca6` | `beq #0xad36` (`d046`) | `b #0xad36` (`e046`) | **B**：整个 `switchSIM` 块无条件跳过，云控再也切不了卡 |
| `/sbin/zte_mifi` | `0x6a496` | `mov r5, r0` (`4605`) | `movs r5, #1` (`2501`) | **A1**：配置槽位钉死为 1，不再取 `atoi(alk_sim_select)` |
| `/sbin/zte_mifi` | `0x6a4aa` | `cbnz r0, #0x6a4b8` (`b928`) | `b #0x6a4b8` (`e005`) | **A2**：目标槽 `r4` 恒为 1，不再依赖 `internal_card_flag` 运行时值 |

地址只对出厂固件 `V01.01.02P42U28_02` 成立；换固件必须用锚点定位（见下）。

---

## 快速开始

### 0. 前置条件

- 一台你自己拥有的 MA256；一条能通数据的 USB 线
- Windows 侧：`adb`（本项目用的是 `C:\adb\adb.exe`，1.0.41）
- Python 3.9+：`pip install -r requirements.txt`（只需 `capstone`）

### 1. 开 ADB

```
# 浏览器先登录后台 http://192.168.0.1（默认 admin/admin）
http://192.168.0.1/reqproc/proc_post?goformId=SET_DEVICE_MODE&debug_enable=1
# → {"result":"set_devicemode successfully!"}，拔插数据线后 PID 变为 0536，出现 MI_05 ADB
```

adbd 默认没起，需要借 AT 通道拉起（**必须已登录**，否则返回 `failure`）：

```
http://192.168.0.1/reqproc/proc_post?goformId=ALK_EXC_AT_CMD1&AT_CMD1=shell%3D/bin/adbd
adb devices            # 状态应为 device
```

> `=` 要写成 `%3D`，`?` 写成 `%3F`；响应体没有 AT 回显，只有 `success` / `failure`。

### 2. 取回你自己的固件

```
adb pull /bin/iccid_check        work/iccid_check.bin
adb pull /sbin/zte_mifi          work/zte_mifi.bin
```

> 仓库里**不包含**任何厂商二进制（版权原因），补丁由脚本在你自己的机器上从你的 dump 生成。
> `adb pull` 可用；**`adb push` 在这台设备上不可用**（报 "1 file pushed" 但文件不落地，之后 adb 会挂住）。

### 3. 生成补丁（不改设备）

```bash
python tools/repatch.py analyze      # 只读：拉取 + 定位 + 报告，不改任何东西
python tools/repatch.py build        # 同上，并生成 repatch_work/<时间戳>/*.patched.bin 与 manifest.json
```

定位不依赖固定偏移：按"字符串锚点 + 指令结构 + capstone 回读校验"重新找补丁点，任一条件不满足即拒绝打补丁。
工作目录默认 `repatch_work/<时间戳>/`（可用 `--work` 指定），`install` / `rollback` 会自动沿用最近一次 build。
自检（用仓库外的原版/补丁版文件验证定位逻辑，md5 必须与上表一致）：

```bash
python tools/repatch.py selftest --dir work
```

### 4. 写入设备

```bash
python tools/repatch.py install --yes     # 备份到 /mnt/userdata/bak/ → 上传 → 覆盖 → 回读 md5（不重启）
python tools/repatch.py reboot  --yes
```

上传走 `gzip` + 八进制 `printf` 分块（每块 800 字节，设备命令行上限约 3600 字符），约 2 分钟。

### 5. 验证

```bash
adb shell 'nv get alk_sim_current'   # → 1
adb shell 'nv get cardType'          # → 1
adb shell 'nv get ziccid'            # → 你实体卡的 ICCID
adb shell 'nv get ppp_status'        # → ppp_connected
```

### 6. 回退

```bash
python tools/repatch.py rollback --yes
```

完整手工回退步骤见 [`docs/09-rollback.md`](docs/09-rollback.md)。

---

## 目录结构

```
ma256-simforce/
├── README.md
├── CHANGELOG.md
├── LICENSE                      MIT（仅覆盖本仓库的代码与文档）
├── requirements.txt             capstone
├── .gitignore / .gitattributes  固件、NV 备份、照片、前端 JS 均已排除
├── .github/workflows/ci.yml     语法检查 + 自检（无固件时自动跳过）
├── docs/
│   ├── 01-device.md             设备、硬件、固件、USB 接口枚举、拆机结论
│   ├── 02-timeline.md           12-15 → 12-21 完整排查时间线（含失败路线）
│   ├── 03-at-channel.md         AT 通道真实拓扑：为什么拿不到回显
│   ├── 04-web-api.md            goahead 接口清单、认证机制、条件性密码校验
│   ├── 05-nv.md                 NV 变量表与 nv 命令用法
│   ├── 06-patch.md              补丁字节级规格 + 锚点定位策略
│   ├── 07-ota-block.md          屏蔽 OTA / 云控（iptables + firewall_init.sh 钩子）
│   ├── 08-transfer.md           二进制传输通道（printf 八进制分块）
│   ├── 09-rollback.md           回退手册
│   ├── 10-pitfalls.md           踩坑、红线与事故复盘
│   └── journal/                 原始排查记录（已脱敏）
├── tools/
│   ├── patch.py                 v1：固定偏移打补丁（仅出厂固件）
│   ├── repatch.py               v2：锚点定位、幂等、可自检（推荐）
│   ├── arm.py                   Thumb-2/ELF 反汇编与字符串交叉引用辅助
│   ├── xfer.py                  八进制分块上传 + md5 校验
│   ├── tftpd.py                 极简只读 TFTP 服务端（备用通道）
│   ├── at_readonly.sh           设备端只读 AT 抓取脚本（实测无效，留作记录）
│   └── block_ota.sh             重建版 OTA/云控屏蔽脚本
├── data/
│   └── iccid_check.plt.json     iccid_check 的 PLT 导入表映射
└── work/                        你自己的固件 dump 放这里（git 忽略）
```

---

## 推送到 GitHub

```bash
cd ma256-simforce
git init -b main
git add .
git commit -m "feat: MA256 强制实体卡补丁 + 去云控/OTA 屏蔽"
git remote add origin git@github.com:<你的账号>/ma256-simforce.git
git push -u origin main
```

提交前扫一眼 `git status`：**不应该出现**任何 `.bin` / `*.gz` / `nv_backup_*.txt`（`.gitignore` 已排除固件、NV 备份、拆机照片与前端 JS）。若从未配置过 git 身份，先执行 `git config --global user.name/user.email`。

---

## 风险与合规

- **只对你自己拥有的设备操作。** 拆机、改固件可能失去保修，也可能因操作失误变砖（本设备可经 USB 强制刷机/按键 recovery 恢复）。
- **不要改 IMEI**（`AT+MODIMEI` / 前端 `ALK_WRITE_IMEI`）。本项目全程未触碰，篡改设备识别码在多数司法辖区违法。
- **不要用于规避运营商资费或设备销售合约。** 切卡的正当用途是"自己的卡插自己的设备"；把它当薅羊毛工具与本项目无关，风险自负。
- **不要直接删 `/sbin` 下的云控脚本**（`iccid_check`、`fota_*` 等），会导致设备反复重启甚至变砖。
- **`/reqproc/proc_post` 无登录保护**：局域网内任何人都能触发 `RESTORE_FACTORY_SETTINGS`（见 [`docs/10-pitfalls.md`](docs/10-pitfalls.md) 的事故记录）。这是厂商侧的设计缺陷，建议向厂商反馈，而不是在公网暴露管理口。
- 仓库不包含厂商二进制与前端 JS，请自行从设备 dump；`docs/` 中引用的片段仅用于说明。

---

## 已知问题 / TODO

1. **`goahead` 仍停在无效的改名版**（`RESTORE_FACTORY_SETTINGX`，`0x3055b`）。改名后原接口依然生效，说明 goform 分发表不是按完整字符串匹配——回退或用别的方式封堵，**在查明匹配机制前禁止再发任何 POST 测试**。
2. 前端"恢复出厂"按钮已在 `adm_others.html` 灰化（`disabled` + `opacity:0.4` + 移除 `click: restore`），但这只是 UI 层，挡不住直接 POST。
3. 重启后 Web `proc_get` 部分字段（`alk_sim_current` / `cardType` / `ziccid` / `rssi`）偶发返回空，而 `nv get` 真实值正常、上网也正常，**原因未查明**。
4. `BLOCK_OTA` 的 INPUT 方向跳转会被 `zte_mifi` 运行时重建冲掉，只有 OUTPUT 稳定保留（云控是设备主动外联，影响很小）；IPv6 侧尚未加 `ip6tables` 规则。
5. Web 本地上传升级入口（`goahead` `cgi-bin/upload`）**未屏蔽**。
6. 恢复出厂后 `tc_enable` / `tc_downlink` / `tc_uplink` / `wps_mode` / `TURNOFF_CHR_NUM` 被重置，待确认是否恢复。
7. 电脑（Intel AC 7260）连本机热点 30~55 秒必掉线一次，倾向 AP 侧周期性踢客户端 + 2.4G 拥挤（信道 6/11 各 3~4 个 AP），未定论。

---

## 参考

- [`yohoky/zx297520-simfix`](https://github.com/yohoky/zx297520-simfix)：同平台（ZX297520V3）的"卡被自动切回 eSIM"解决方案，用 `/mnt/userdata/etc_rw/sh` + `nv` 的 `path_sh` 做开机钩子，不刷机、可回滚。本项目最终走了二进制补丁路线，但它的三层根因分析（云控 `rmc` 下发 `AT+ZCARDSWITCH`、`fl_auto_switch_card_slot.sh` 定时探测换卡、Modem 上电默认落内置 eSIM）与实测一致。

---

## 许可

代码与文档以 MIT 发布（见 [LICENSE](LICENSE)）。厂商固件、前端 JS 等第三方内容的版权归原权利人，本仓库不含其副本。
