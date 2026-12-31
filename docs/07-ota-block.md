# 07 · 屏蔽 OTA 与云控

> 结论：**NV 层关不掉**，只能走网络层 iptables；而且不能只挂在 `/etc/rc` 里——它会被后运行的 `/sbin/firewall_init.sh` 清掉。

## 1. 三条升级 / 控制通道

| 通道 | 位置 | 现状 |
|---|---|---|
| **A. ADUPS FOTA** | `zte_mifi` 硬编码 `mg.adups.cn` → `43.143.48.199` | `fota_dm` 线程在跑（PID 687 / 751 `fota_dm-work`） |
| **B. 云控** | `iccid_check` 硬编码 `server.shoushuwulian.cn` → `114.55.75.49` | 设备周期性外联（`TIME_WAIT` 源端口持续变化） |
| **C. 本地 Web 上传** | `goahead`：`cgi-bin/upload/`、`upload.cgi`、`WEBS_CGI_FIRMWARE_UPLOAD`、`IF_UPGRADE` | 可用，**本项目未屏蔽（TODO）** |

无法用软件屏蔽的：USB 强制刷机、按键 recovery、拆机烧录。

## 2. 为什么 NV 关不掉

- `is_updateMode()` @`0x4eab4` 只是 `fota_updateMode == 1`；`is_pwron_auto_check()` @`0x4eacc` 只是 `pwron_auto_check == 1`。
- 调用点 `0x4c6b8`：**mode 0 与 mode 1 两条分支都会走 `schedule_next_polling`** → `fota_updateMode` 没有"关闭"取值。
- 当前 NV 已经是 `fota_updateMode=0`、`pwron_auto_check=0`、`fota_upgrade_selector=none`，轮询照旧。
- `fota_*_url_*`（chk/dl/reg/report、zx/gs）全为空，但 `mg.adups.cn` 在 `.rodata` 里紧邻 `fota_updateMode` / `pwron_auto_check`，是 FOTA_DM 的默认服务器（`zte_mifi` 内**无任何 http(s):// 硬编码 URL**）。
- 设备 **没有 `/etc/hosts`**，DNS 是 `zte_mifi` 自建的 `127.0.0.1` → **用域名屏蔽不可行**。
- 设备**有 iptables**（INPUT 已有 DROP 规则）→ 按目的 IP 阻断可行。

归因未完成的部分：`114.55.75.49` 的连接是 `TIME_WAIT`（inode 0），`iccid_check`(740) 此刻无 socket，`zte_mifi`(668) 持 5 个 socket，无法 100% 确认归属进程。

## 3. 实现

### 3.1 `BLOCK_OTA` 链

脚本：[`tools/block_ota.sh`](../tools/block_ota.sh)（放设备上为 `/etc_rw/block_ota.sh`，`/etc_rw` → `/mnt/userdata/etc_rw`，重启不丢）

思路：建一条自定义链，对两个 IP 在**四个方向**（入/出 × 源/目的）DROP，再从 `INPUT` / `OUTPUT` / `FORWARD` 各跳一次；脚本幂等（先 `-D` 再 `-I`），可重复执行。

### 3.2 挂在 `firewall_init.sh` 末尾，而不是 `/etc/rc`

**踩过的坑**：先按直觉把调用追加到 `/etc/rc` 第 231–235 行，开机后 `BLOCK_OTA` 链**存在但为空**、`INPUT`/`OUTPUT` 引用数为 0。

根因：`/sbin/firewall_init.sh` 第 20 行 `iptables -t filter -F` **清空整个 filter 表**，而该脚本由 `zte_mifi`（二进制内引用）在网络就绪后调用，**时机晚于 `/etc/rc`**。

修复：把调用追加到 `/sbin/firewall_init.sh` **末尾**（第 73–78 行）：

```sh
# ---- block OTA / cloud servers (added 2026-12-20) ----
if [ -x /etc_rw/block_ota.sh ]; then
    /etc_rw/block_ota.sh
fi
# ---- end block OTA ----
```

| 项目 | 值 |
|---|---|
| 备份 | `/mnt/userdata/bak/firewall_init.sh.before`（md5 `df34b69c8016add339f1d8baad9f0551`） |
| 修改后 | md5 `65061516f1214c3f497e31be7e47ab93`（2513 → 2662 字节） |
| 语法检查 | `sh -n` 通过；试跑返回 0，规则自动重建，其余 10 条 zte 链正常，上网 HTTP 200 |

### 3.3 验证

- `uptime` 18 秒时 `BLOCK_OTA` 7 条规则已全部存在 → **开机场景生效**
- 命中计数：`114.55.75.49` 累计 DROP 3 包 180 字节；开机早期 `iccid_check` 先建了 `ESTABLISHED`（规则生效前的泄漏），后续重传被 DROP，约 90 秒后连接彻底消失
- 补丁 md5 未变；去云控 NV 完好；上网 HTTP 200（1.35s）

## 4. 已知局限

1. **只挡这两个 IP**：对方换 IP、或走重定向到别的域名仍可能绕过，需要定期复查。
2. **INPUT 方向的跳转会被冲掉**：开机后 `BLOCK_OTA` 只剩 OUTPUT 引用，`-A INPUT -j BLOCK_OTA` 丢失。原因是 `zte_mifi` 运行时用**代码**（不是脚本）重建 INPUT 链——当前 INPUT 里的规则（wan1 的 1900/67/80/443/icmp DROP）与 `firewall_init.sh` 生成的（7777、53 端口）不是同一套，说明其后又被重建过，任何"脚本末尾追加"都挡不住。影响很小：云控是设备主动外联，OUTPUT 阻断即已断链。
3. **IPv6 未处理**：两个服务器域名都有 IPv6 解析（`2409:8000:2000:0:370::1`），若将来走 IPv6 需加 `ip6tables` 规则（当前 `/proc/net/tcp6` 只有局域网连接）。
4. `nat.sh` 只动 nat 表和 `-P` 策略，不是元凶。

## 5. 回退

```sh
mount -o remount,rw /
cp /mnt/userdata/bak/firewall_init.sh.before /sbin/firewall_init.sh
iptables -D INPUT -j BLOCK_OTA 2>/dev/null
iptables -D OUTPUT -j BLOCK_OTA 2>/dev/null
iptables -D FORWARD -j BLOCK_OTA 2>/dev/null
iptables -F BLOCK_OTA 2>/dev/null
iptables -X BLOCK_OTA 2>/dev/null
sync && reboot
```

> 注意：`switchSIM` 已被补丁 B 屏蔽，**即使恢复云控，设备也不会被远程切回 eSIM**。这是先打补丁、后断网的好处。
