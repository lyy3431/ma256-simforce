# 02 · 排查时间线

按会话记录整理。✗ = 失败路线（保留，因为它是别人会重复踩的坑）；✓ = 有效路线。

## 阶段一：定位设备（12-15）

| 时间 | 尝试 | 结果 |
|---|---|---|
| 20:22 | 确认拆机看到的卡槽是 **SIM 卡座**而非 TF | ✓ 切卡路线可行 |
| 20:22 | `goformId=SET_DEVICE_MODE&debug_enable=1` | ✓ 返回 success，但接口未立即变化 |
| 20:28 | 拔插数据线 | ✓ PID `0558` → `0536`，5 个接口，出现 ADB（`MI_05`） |
| 20:32 | `adb devices` | ✗ 设备 `offline`（adbd 未起） |
| 20:36 | **免驱 AT 通道** `ALK_EXC_AT_CMD1`（已登录浏览器内） | ✓ 走通，`ZCARDSWITCH=0` 返回 success |
| 21:05 | 拉起 adbd：`AT_CMD1=shell%3D/bin/adbd` | ✓ `adb devices` 变 `device` |
| 21:05 | 去云控 7 条 NV + `nv save` | ✓ 生效（重启后仍保持） |

第一次的教训：`ALK_EXC_AT_CMD1` 与未知 `goformId` 在**未登录**时都返回 `failure`，无法区分"接口不存在"和"缺会话"。必须在已登录的浏览器里发。

## 阶段二：三次切卡失败（12-19）

| 路线 | 做法 | 结果 | 根因 |
|---|---|---|---|
| ① NV 直改 | `nv set alk_sim_select=1` + `nv save`（回读确认写入） | ✗ 重启后回到 `2` | `zte_mifi` `alk_power_on_config` 第二轮回退 |
| ② AT 切槽 | 按原厂序列 `CFUN=5 → ZCARDSWITCH=0 → CFUN=0/1` | ✗ `switch_card_complete=1` 但 `alk_sim_current` 仍 2 | AP 侧只翻 GPIO127；modem 不认，`sim_zpbic_status=no_card` |
| ③ 后台接口 | `goformId=ALK_SIM_SELECT&sim_select=1` | ✗ 一律 `failure` | 该值触发服务端加盐哈希密码校验 |

其中路线③还产生过一条**后来被推翻的结论**：一度以为"未登录即可绕过密码"，实测发现是**条件性校验**——`sim_select=2`（或非法值 9）不校验、`sim_select=1` 才校验。这是本次排查里最关键的一次自我纠错。

### 阶段二的副产物（有价值的侦察结论）

- `iccid_check` 的 `switchSIM` 逻辑反汇编清楚了：HTTP 下发 `"0"` → 切实体卡，`"1"` → 切 eSIM，内部走 `sub_a180`。
- 云控还能下发：`force_reset` / `force_restart`（`sleep 2` 后重启）、`limitSpeed`（`AT+TC_CONTROL=%d,%d`）、`webPassword`、`ssidName/ssidPass`、`srvCurrTime`（`date -s` 改系统时间）。
- **`/dev/at_ps` 写入阻塞**，`cat` 也会阻塞，设备无 `timeout` 命令 → 想直接读写 modem AT 不可行。
- `goahead` 有第二个 AT 接口 `ALK_EXC_AT_CMD2`，实测只是 `CMD1` 的副本，同样不回显。
- 设备存在 vSIM 机制（`cardType`、`vsim_bin_path=/mnt/userdata/vSim.bin`），但 `/mnt/userdata/vSim.bin` 不存在、三个二进制里 `vsim` 零引用 → 未启用，不是失败原因。

## 阶段三：找到真凶并打补丁（12-20）

| 步骤 | 内容 |
|---|---|
| 逆向纠正 | `AT+ZCARDSWITCH` 映射表（1→`SC=0`、2→`SC=3`、3→`SC=3`+`GPIO127=1`）；`zte_mifi` `0x6a320` 会把目标槽写回 NV（仅当第 3 个入参 `r2==1`，开机路径传 0 不触发） |
| 真凶 | `alk_power_on_config` @ `0x6a45c` 两轮循环：第一轮 `internal_card_flag!=0` → `r4=1`；第二轮 `cmp r4,r5` 不等 → **回退到 `alk_sim_select`(=2)** |
| 补丁 | 3 处 5 字节（`iccid_check` 1 + `zte_mifi` 4），见 [`06-patch.md`](06-patch.md) |
| 传输 | `adb push` 不可用 → `gzip` + 八进制 `printf` 分块 800 字节，约 2 分钟 |
| 验证 | `alk_sim_current` 2→1、`cardType` 4→1、`ziccid` 变实体卡、`creg_stat=1`、`ppp_connected`、PC 上网 HTTP 200 |

同日还完成：

- **升级后重打脚本 `repatch.py`**：锚点定位 + capstone 回读校验 + 幂等识别 + `selftest`（用原版重生成，md5 与已知补丁版完全一致）。
- **OTA 屏蔽**：确认三条升级/控制通道（ADUPS FOTA、云控、`goahead` 本地 Web 上传），NV 层关不掉轮询，改用 iptables `BLOCK_OTA` 链；发现 `/sbin/firewall_init.sh` 第 20 行 `iptables -t filter -F` 会清表，遂把调用追加到该脚本末尾。
- **事故**：为验证 `RESTORE_FACTORY_SETTINGS` 是否失效，直接 POST 测试 → 真实触发恢复出厂，去云控 NV 全部被重置。详见 [`10-pitfalls.md`](10-pitfalls.md)。

## 阶段四：善后与外部问题（12-20 晚 ~ 12-21）

- 去云控 7 条 NV 已恢复并 `nv save`；补丁 md5 未变；实体卡、上网、Web 后台均正常。
- 遗留：`goahead` 仍是**无效的改名补丁**（改名后原接口依然生效，说明分发不是按完整字符串匹配）→ 未回退，也未查明。
- 发现 `hostapd` 可能被 `zte_mifi` 周期性重启（12-20 曾需手动 `/bin/hostapd -d /etc_rw/wifi/hostapd.conf -c 2` 拉起）。
- 12-21 转到电脑侧：Intel AC 7260 连本机热点 30~55 秒掉线一次，事件 11004「无线安全功能已停止」+ 8003「网络被驱动程序断开连接」。结论倾向 AP 侧周期性 deauth + 2.4G 拥挤（信道 6 有 4 个 AP、信道 11 有 3 个），**未定论**。

## 一句话总结

> 切卡这件事，NV 改不动、AT 发不进、后台要密码——能动的只有二进制。真凶是 `zte_mifi` 开机时把槽位"谈"回 eSIM 的两轮循环，而不是 modem 或硬件。
