# Changelog

## 2026-12-21

- 记录电脑侧（Intel AC 7260）连本机热点 30~55 秒周期性掉线的排查：倾向 AP 侧 deauth + 2.4G 拥挤，未定论。

## 2026-12-20

### 新增

- **强制实体卡补丁**（3 处 / 5 字节），实机验证通过：`alk_sim_current` 2→1、`cardType` 4→1、modem 侧读到实体卡 ICCID、`ppp_connected`、PC 上网 HTTP 200。
- `repatch.py`：固件升级后可重打补丁。锚点 + 指令结构定位，capstone 回读校验，幂等，`selftest` 用原版重生成后 md5 与已知补丁版一致；负面测试（破坏锚点/指令结构）按预期拒绝。
- **OTA / 云控屏蔽**：`BLOCK_OTA` iptables 链 + 挂到 `/sbin/firewall_init.sh` 末尾（根因：该脚本 `iptables -t filter -F` 会清表，且执行晚于 `/etc/rc`）。开机 18 秒即生效。

### 修复

- 恢复出厂事故后重建去云控 7 条 NV（`nv save` 确认）。

### 已知问题

- `goahead` 仍为无效的改名版（`RESTORE_FACTORY_SETTINGX`），未回退；goform 分发机制未查明。
- 重启后 Web `proc_get` 部分字段偶发为空，原因未查明。

## 2026-12-19

- 推翻"卡座只接检测线"的假设：拆机照片 + AP 侧可读 ICCID/IMSI 交叉验证 → 硬件与 ISO7816 数据线均正常，瓶颈在 modem 侧选槽。
- 澄清 `AT+ZCARDSWITCH` 与前端 `sim_select` 是**两套编号**（0/3 vs 1/2）。
- 确认密码校验是**条件性**的（只在 `sim_select=1` 触发），推翻"未登录可绕过"的错误结论。
- 确认 AT 通道被 `zte_mifi` 独占，`/dev/at_ps` 写入阻塞，回显不可得。

## 2026-12-15

- 定位设备（ZX297520V3T / M605 V1.1 / 固件 `V01.01.02P42U28_02`），确认平台无第三方固件。
- 开 ADB（`SET_DEVICE_MODE&debug_enable=1` → PID `0558`→`0536`），用 `AT_CMD1=shell%3D/bin/adbd` 拉起 adbd。
- 找到免驱 AT 通道 `goformId=ALK_EXC_AT_CMD1`（需登录，无回显）。
- 去云控 7 条 NV 生效并 `nv save`。
- 完成 `iccid_check` 的 `switchSIM` 逻辑反汇编。
