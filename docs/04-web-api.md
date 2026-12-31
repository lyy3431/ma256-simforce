# 04 · Web 后台接口（goahead）

设备 Web 服务是 **goahead**（`Server: Demo-Webs`），前端为 require.js 模块化（`js/main.js` 把模块映射到 `com/net/wifi/sim_device/set/ext`，直接猜 `js/com/*.js` 会 404）。

## 1. 两个入口

| 入口 | 方法 | 鉴权 | 用途 |
|---|---|---|---|
| `/reqproc/proc_post` | POST（form-urlencoded） | **无全局登录保护**，只有 goform 级白名单/密码 | 所有写操作，`goformId=...` |
| `/reqproc/proc_get?cmd=a,b,c&multi_data=1` | GET | 免登录可读 | 读状态字段 |

> `/goform/goform_set_cmd_process` 在本机返回 `Access Error`（路径不存在），不要用 UFI 通用文档里的路径。

## 2. 登录

```
POST /reqproc/proc_post
body: goformId=LOGIN&password=YWRtaW4=      # base64("admin")
→ {"result":"0"}
```

| 返回 | 含义 |
|---|---|
| `0` | 成功（**不设 Cookie**，无 `Set-Cookie`） |
| `1` | 密码错（或明文提交） |
| `3` | base64 解出来的密码错 |

前端 `set.js` 里 `PASSWORD_ENCODE:true` → 登录走 base64；而**切卡接口传明文**。设备存储默认 `admin_Password=admin`、`admin_user=admin`、`Login=admin`。

## 3. 切卡接口 `ALK_SIM_SELECT`

```
goformId=ALK_SIM_SELECT&sim_select=1&admin_pwd=<后台密码>
```

- 参数：`sim_select`（`1`=SIM 实体卡 / `2`=ESIM1，来自 `ext/set.js` 的 `SIM_SELECTS`）+ `admin_pwd`
- 成功后设备自动重启
- 查询当前值：`/reqproc/proc_get?cmd=alk_sim_select`
- 页面位置：后台「更多」菜单 → `#more` / `adm_others`；密码框 `visible: selectMode() == 1`（**只有选 SIM 时才显示**）

### 密码校验是条件性的（重要）

| 请求 | 结果 |
|---|---|
| `sim_select=2`，密码明文 / base64 / 错密码 / 空 / 不传 | **全部 `success`** |
| `sim_select=9`（非法值） | `success`，且 `alk_sim_select` 真的被写成 `9`（已验证会写入，已还原） |
| `sim_select=1`，无论登录与否、任何密码 | **全部 `failure`** |

结论：密码校验**只在 `sim_select=1` 时触发**——最想要的那个值恰好是唯一要密码的。服务端走**加盐哈希**（`[goahead]salt_base64=%s`），不是明文比对，猜密码基本无望。

### 白名单机制

`ALK_SIM_SELECT` 在 `zte_goform_whitelist_check` 的**免认证白名单**里（日志串 `zte_goform_id:[%s] is OK.` / `... is black.`）：未登录请求走白名单直接放行、不校验密码；已登录请求才走 `zte_mgmt_check_password`，不匹配即 `alk_sim_select:password no match!!`。

这解释了"后台页面填密码报失败"与"curl 未登录任何密码都 success（但只对 `sim_select=2`）"这两个看似矛盾的现象。

## 4. AT 通道

```
goformId=ALK_EXC_AT_CMD1&AT_CMD1=<AT 去掉 AT+ 前缀>
goformId=ALK_EXC_AT_CMD2&AT_CMD2=<同上>     # CMD1 的字节级副本
```

`=` → `%3D`，`?` → `%3F`；需登录；只回 `success/failure`，无回显。详见 [`03-at-channel.md`](03-at-channel.md)。

## 5. 其他有价值的 goformId

从 `zte_mifi` / 前端提取，与切卡、云控、风控相关：

| goformId | 作用 | 备注 |
|---|---|---|
| `SET_DEVICE_MODE` | `debug_enable=1` 开 ADB（拔插后生效） | ✓ 本项目用它开 adb |
| `ALK_EXC_AT_CMD1/2` | 发 AT（无回显） | 唯一 AT 入口 |
| `ALK_SIM_SELECT` | 切卡（条件性密码） | ✗ 密码拿不到 |
| `RESTORE_FACTORY_SETTINGS` | 恢复出厂 | ⚠️ **未登录即可执行** |
| `ALK_WRITE_IMEI` | 写 IMEI | ⛔ 本项目**明确禁止**触碰 |
| `ALK_WRITE_TTL` | 改 TTL | 属"免流"类改机手段，本项目未使用 |
| `ALK_SET_NET_MODE` / `ALK_NETDET_SWITCH` / `ALK_REBOOT_SWITCH` | 网络模式 / 网络检测 / 定时重启 | — |
| `UNLOCK_NETWORK` | 网络解锁 | — |
| `SCAN_NETWORK` / `SET_NETWORK` / `APN_PROC_EX` | 扫网 / 选网 / APN | — |
| `SET_WIFI_INFO` / `SET_WIFI_SSID1_SETTINGS` / `SET_WIFI_SSID2_SETTINGS` | WiFi 配置 | — |
| `FOTA` 相关（`SET_UPGRADE_NOTICE`、`cgi-bin/upload`、`upload.cgi`、`IF_UPGRADE`） | 升级 / 本地上传 | 未屏蔽，见 [`07-ota-block.md`](07-ota-block.md) |

## 6. 高危：`proc_post` 不校验登录

```
POST /reqproc/proc_post
body: goformId=RESTORE_FACTORY_SETTINGS
→ 无需登录，直接恢复出厂
```

这是本项目**唯一一次真实事故**的直接原因（见 [`10-pitfalls.md`](10-pitfalls.md)）。局域网内任何设备都能触发，属于厂商侧设计缺陷；本仓库只做记录，不提供利用工具，建议向厂商反馈而不是把管理口暴露在不可信网络里。

## 7. 想靠反查前端拿接口的坑

- 前端 `com.js` 里 `goformId` 是**字符串常量拼接**，`goformId=([A-Za-z0-9_]+)` 正则匹配不到，要按 `goformId:"XXX"` 和 `goformId="XXX"` 两种形态找。
- `set.js` / `ext_set.js` 是纯能力声明（`PRODUCT_TYPE:"UFI"`、`HAS_BATTERY:true`、`WIFI_HAS_5G:true`、`MAX_STATION_NUMBER:10`），`SIM_SELECTS` 就在 `set.js`。
- 服务端的 goform 分发表在 `goahead` 的 `.data`（文件偏移 `0x31a00` 起），表项 `{u32 handler, char name[56]}`，共 60 字节/项；`RESTORE_FACTORY_SETTINGS` 名字在 `0x30544`，handler `0x11d79`。
- **但**：把表里的名字改掉（`S`→`X`）之后原接口**依然生效**（`{"result":"success"}` 且真的恢复出厂），说明匹配机制不是"按表内名字完整比较"，或该表项不是实际分发路径。**未查明**——这是当前最大的未解问题。
