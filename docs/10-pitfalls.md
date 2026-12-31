# 10 · 踩坑、红线与事故复盘

## 事故：为了"验证"一个补丁，真的把设备恢复出厂了

### 经过

1. 为封堵恢复出厂，把 `/bin/goahead` goform 表里的 `RESTORE_FACTORY_SETTINGS` 改名为
   `RESTORE_FACTORY_SETTINGX`（偏移 `0x3055b`，1 字节 `S`→`X`），覆盖后重启。
2. 用**未登录的 curl** 测试接口是否失效：

   ```
   curl -X POST http://192.168.0.1/reqproc/proc_post -d "goformId=RESTORE_FACTORY_SETTINGS"
   ```

3. `/reqproc/proc_post` **没有登录保护**，请求被真实执行 → **设备恢复出厂**，去云控 NV 全部被重置。

### 已恢复

去云控 7 条 NV 全部重新 `nv set` + `nv save`（这次 `mqtt_host` / `terminal_mgmt_enable` 才真正写入）；
补丁文件 md5 未变；防火墙屏蔽仍生效；WiFi SSID/密码未变；实体卡与上网正常。

### 被重置、待确认的键

| 键 | 原值 | 现值 | 说明 |
|---|---|---|---|
| `tc_enable` | `1` | `0` | 限速开关 |
| `tc_downlink` / `tc_uplink` | `2621440` | 空 | 限速值 ≈2.5MB/s |
| `wps_mode` | `PBC` | 空 | WPS 模式 |
| `TURNOFF_CHR_NUM` | `201` | 空 | 关机相关 |

### 教训（写进规矩）

1. **改完二进制，绝不用"直接发请求"验证是否失效**——请求可能真的执行。
2. 先做**静态确认**（字节对比、md5、反汇编），确认补丁机制**真的被代码使用**，再做功能测试。
3. 功能测试要用**无害对照物**（例如把 handler 指向只读接口），不要碰有破坏性的 goform。
4. 之前对 `iccid_check` / `zte_mifi` 的验证都是"重启后看 NV 状态"，从未直接 POST 触发目标功能——这次破了规矩。
5. `/reqproc/proc_post` 是高危接口（任何 goform 免登录可调），**在查明 goform 分发机制前，禁止再发任何 POST 测试**。

## 红线

| 红线 | 原因 |
|---|---|
| **不改 IMEI**（`AT+MODIMEI` / `ALK_WRITE_IMEI`） | 篡改设备识别码在多数辖区违法；本项目全程未触碰 |
| **不删 `/sbin` 下云控脚本**（`iccid_check`、`fota_se` 等） | 会导致设备反复重启甚至变砖。要断就用补丁或 iptables |
| **不做热插拔** | 设备不支持热插拔 SIM；换卡必须关机 |
| **切卡后不要恢复出厂** | 出厂默认 `alk_sim_select=2`；有补丁时不致命，但会丢所有 NV 改动 |
| **不照抄通用去控命令集** | 本机缺一半键，且有 4 条 `=1` 是"启用"、方向相反 |
| **不把管理口暴露到不可信网络** | `proc_post` 无鉴权 |

## 技术坑清单

### 设备侧

| 坑 | 正确做法 |
|---|---|
| busybox `printf "\n%s\n" a b c` 会把格式串套用到**每个**参数（每行之间多空行） | 用 `printf "%s\n" a b c` |
| `/dev/at_ps` 写入阻塞，`cat` 也阻塞，无 `timeout` | 不要试图直接读写 modem AT；走 `goformId=ALK_EXC_AT_CMD1`（无回显） |
| `nv set` 只改内存，重启即丢 | 必须 `nv save`，并在 adb 断连前完成 |
| `nv set alk_sim_select` 重启后被重置 | 不是 save 的问题，是 `zte_mifi` 开机循环覆盖（见 [`06-patch.md`](06-patch.md)） |
| `ak_sim_current` 看着是 2 但卡已插好 | `sim_zpbic_status` / `slot_in` 是遗留字段，判断要综合 5 个字段 |
| 根分区重启后回到 `ro` | `nv set` 不需要 remount；改 `/etc/rc`、`/sbin/*` 必须先 `mount -o remount,rw /` |
| `/tmp` 是 tmpfs，`adb push` 到那里不可靠 | 一律用内联 `adb shell` 或写到 `/mnt/userdata` |
| 前端 `js/com/*.js` 直接猜会 404 | require.js 把模块映射到 `com` / `net` / `wifi` / `sim_device` / `set` / `ext` |
| 老的 `zteusbser.inf` 证书过期 | 某些 Win10 需把系统时间改到 2018-04-01 前再装（本项目未装驱动，未采用） |

### 分析侧

| 坑 | 正确做法 |
|---|---|
| MinGW 的 objdump 不支持 ARM | 用 `capstone`（`tools/arm.py`、`repatch.py` 都是） |
| 全段线性反汇编遇到非法字节会中断（`zte_mifi` 只解出 189 条） | 双解码器：严格解码做局部精确分析，`skipdata` 做全段扫描 |
| 字符串引用不是绝对 literal | 常见 `ldr rX,[pc,#imm]` + `add rX,pc` 的 PC 相对形式；也有 `movw/movt` 对 |
| 想把 goform 表里名字改掉来禁用接口 | **实测无效**：改名后原接口照旧生效，匹配机制未查明 |
| 一度以为"未登录可绕过切卡密码" | 实测是**条件性校验**：只有 `sim_select=1` 才校验，其他值不校验——看着"能过"其实是没触发 |

## 心态总结

这个项目最大的效率损失，不是逆向本身，而是**三个"看起来对"的结论各花了半天**：

1. "改了 NV 就等于切了卡" —— 忽略了开机逻辑会覆盖。
2. "AT 发成功了就等于切了槽" —— 忽略了 `success` 只代表"指令被接受"，不代表 modem 照做。
3. "改了字符串就等于禁了接口" —— 忽略了分发路径可能根本不看那张表，而且验证手段本身有破坏性。

对这三条的共同解药是同一件事：**先找到一个能观测的、无破坏性的证据链**（这里是 `nv get` 的一组字段 + 重启前后对比），再动手改。
