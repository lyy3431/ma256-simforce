> 原始排查记录（公开版已脱敏：IMEI / ICCID / IMSI / MSISDN / WiFi SSID / 设备序列号均已替换为占位符）。
> 本文为过程记录，结论以 `docs/` 各专题文档为准。

# 2026-12-20（续）— 屏蔽恢复出厂设置：事故记录

## ⚠️ 严重失误：测试时触发了真实的恢复出厂

### 事故经过
1. 在 `/bin/goahead` 的 goform 表里把 `RESTORE_FACTORY_SETTINGS` 改名为
   `RESTORE_FACTORY_SETTINGX`（偏移 0x3055b，1 字节 S→X），覆盖并重启
2. 覆盖后用 **未登录的 curl POST** 测试接口是否失效：
   ```
   curl -X POST http://192.168.0.1/reqproc/proc_post -d "goformId=RESTORE_FACTORY_SETTINGS"
   ```
3. **`/reqproc/proc_post` 没有登录保护**，请求被真实执行 → 恢复出厂
4. 设备重启，去云控 NV 全部被重置为出厂值

### 教训（必须遵守）
- **改完二进制后绝不能直接发请求"验证是否失效"**。请求可能真的执行。
- 验证应先静态确认（字节对比、md5），确认补丁机制**真的被代码使用**后，
  才能做功能测试；功能测试要用**无害的对照物**（如改 handler 指向只读接口）
- 之前对 iccid_check / zte_mifi 的补丁都是靠"重启后看 NV 状态"验证，
  从未直接 POST 触发目标功能——这次破了规矩
- `/reqproc/proc_post` 无需登录即可调用任何 goform，这是个高危接口

## 事故影响与已恢复项

### 被重置并已恢复
去云控 7 条 NV（`nv set` + `nv save`，退出码 0，已核对）：
```
hostName=127.0.0.1        os_url=http://127.0.0.1
safecare_hostname=127.0.0.1   safecare_mobsite=http://127.0.0.1
mqtt_host=127.0.0.1       terminal_mgmt_enable=0
nofast_port=(空)          safecare_enbale=0
```
注：这次 `mqtt_host` / `terminal_mgmt_enable` 真正写入了（此前一直是空值）。

### 未受影响（已验证）
- 补丁文件：`/bin/iccid_check` `9cea66da…`、`/sbin/zte_mifi` `c0a13148…`
- `/mnt/userdata` 全部保留：`bak/`（8 个备份）、`etc_rw/block_ota.sh`、
  `iccid_check.patched`、`zte_mifi.patched`
- 防火墙屏蔽仍生效（规则 6 条，命中 4 包 240 字节）
- WiFi：`SSID1=MIFI_XXXX`、`m_SSID=MIFI_XXXX_2`、`WPA2PSK/AES` 均未变
- SIM：实体卡正常（`alk_sim_current=1`、`ziccid=898600910115FXXXXX`）、
  上网 HTTP 200、Web 后台 HTTP 200

### 疑似被重置、需用户确认是否要恢复
| 键 | 12-15 备份值 | 现在 | 说明 |
|---|---|---|---|
| `tc_enable` | 1 | 0 | 限速开关（现在不限速） |
| `tc_downlink` / `tc_uplink` | 2621440 | 空 | 限速值 ≈2.5MB/s |
| `wps_mode` | PBC | 空 | WPS 模式 |
| `TURNOFF_CHR_NUM` | 201 | 空 | 关机相关 |
其余 NV 差异经逐项比对，均属切卡/流量统计/网络状态等正常变化。

## goahead 改名补丁无效——原因未查明

已确认的事实：
- `RESTORE_FACTORY_SETTINGS` 在 goahead.bin 中只出现 1 次（偏移 0x30544），
  zte_mifi.bin / iccid_check.bin 中 0 次
- goform 表结构确认：每项 60 字节 `{u32 handler, char name[56]}`，
  基址文件偏移 0x30540，handler=`0x011d79`（Thumb，入口 0x11d78）
- 设备上 `/proc/<pid>/exe -> /bin/goahead`，md5 与补丁版一致
- 改名后 `RESTORE_FACTORY_SETTINGX` 返回 `{"result":"success"}`，
  `RESTORE_FACTORY_SETTINGS` 仍真实执行恢复出厂

矛盾点：字符串唯一、进程加载的是新文件，但请求仍被处理 → 说明 goform 匹配
机制**不是**"按表内名字做完整字符串比较"，或该表项并非实际分发路径。
**待查**：goform 分发逻辑（`goformId` 字符串 vaddr 0x2b2ba、`proc_post` 0x2b6aa
在 Code 扫描中未找到 ldr 引用，可能用了非 PC 相对寻址）。

handler 0x11d78 逻辑（已反汇编）：遍历 10 项回调指针数组逐个 `blx`，然后
尾调用 `0x1b6f0`（websDone）。真正的清 NV 逻辑在这 10 个回调里。

## 当前文件状态
- `/bin/goahead` md5 `c33aceeaae706cbb407e71ef8c942e7d`（改名版，**无效**）
- 原版备份：`/mnt/userdata/bak/goahead.orig` md5 `ed176a21876ae0959b5ce66307c79fee`
- `/etc_ro/web/subpg/adm_others.html` md5 `4b7aa30b02c866f7c479d7679e05915f`
  （按钮已 `disabled` + `opacity:0.4` + 移除 `click: restore`，**前端灰化已生效**）
- 备份：`/mnt/userdata/bak/adm_others.html.orig`、`com.js.orig`
- 本地：`restore_work/`（goahead.bin / .patched.bin / .gz、adm_others*.html）

## 回退
```sh
mount -o remount,rw /
cp /mnt/userdata/bak/goahead.orig /bin/goahead && chmod 755 /bin/goahead
cp /mnt/userdata/bak/adm_others.html.orig /etc_ro/web/subpg/adm_others.html
sync && reboot
```

## 收工状态（2026-12-20 21:07，用户要求今天到此为止）

设备当前可正常使用，已确认：
- 实体卡在用、驻网正常、ppp_connected、PC 上网 HTTP 200、Web 后台 HTTP 200
- SIM 补丁（iccid_check / zte_mifi）md5 未变
- 防火墙 OTA/云控屏蔽仍生效（firewall_init.sh 追加段完好）
- 去云控 7 条 NV 已恢复并 nv save

### 遗留待办（下次继续）
1. **goahead 仍是改名版（无效补丁）**，未回退。下次需先决定：回退成原版，
   还是继续逆向 goform 真正分发点。**在查明匹配机制前禁止再发任何 POST 测试。**
2. `/reqproc/proc_post` 无登录保护 → 局域网内任何人可触发恢复出厂，
   这是当前最大隐患，需评估单独封堵方案。
3. 待用户确认是否恢复：`tc_enable`（现 0，原 1）、`tc_downlink`/`tc_uplink`
   （现空，原 2621440）、`wps_mode`（现空，原 PBC）、`TURNOFF_CHR_NUM`（现空，原 201）
4. 用户尚未回答：恢复出厂前自己改过哪些设置（APN、端口转发、WiFi 密码、
   管理员密码、限速等）——12-15 之后的改动无法从备份比对。
5. 信号偏弱（rssi ≈ -98~-104，PCI 70 / CellID 14 / EARFCN 38544 / Band 39），
   已确认非设置导致，建议调设备位置或朝向。
