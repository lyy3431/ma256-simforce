# 09 · 回退手册

所有改动都在 `/mnt/userdata`（重启不丢）留了备份，**任何一步都能单独回退**。

## 0. 备份清单（设备端 `/mnt/userdata/bak/`）

| 文件 | 原文件 | 用途 |
|---|---|---|
| `iccid_check.orig` | `/bin/iccid_check` | 补丁 B 回退 |
| `zte_mifi.orig` | `/sbin/zte_mifi` | 补丁 A1/A2 回退 |
| `goahead.orig` | `/bin/goahead` | 取名补丁回退 |
| `adm_others.html.orig` | `/etc_ro/web/subpg/adm_others.html` | 恢复出厂按钮灰化回退 |
| `com.js.orig` | `/etc_ro/web/js/com.js` | 前端改动回退 |
| `rc.before` | `/etc/rc` | OTA 调用段回退（md5 `0f25c0c9bb6cc86ba2d5d7c46eea4594`） |
| `firewall_init.sh.before` | `/sbin/firewall_init.sh` | OTA 钩子回退（md5 `df34b69c8016add339f1d8baad9f0551`） |
| `iptables.before.txt` | `iptables-save` 输出 | 防火墙规则对照 |
| `nv_backup_before.txt` | `nv` 全量（改动前，1932 行） | NV 对照基线 |

## 1. 回退补丁（最常用）

```bash
python tools/repatch.py rollback --yes
```

手工等价操作：

```sh
mount -o remount,ro / ; mount -o remount,rw /
cp /mnt/userdata/bak/iccid_check.orig /bin/iccid_check
cp /mnt/userdata/bak/zte_mifi.orig  /sbin/zte_mifi
chmod 755 /bin/iccid_check /sbin/zte_mifi
md5sum /bin/iccid_check /sbin/zte_mifi
# 期望：4d0a5df98410c88d919c21f01a90e2e1 / 76957d997e13f57244a99b6850315bd0
sync && reboot
```

回退后设备回到"开机自动选内置 eSIM"的出厂行为。

## 2. 回退去云控 NV

把 4 个域名键还原成出厂值，然后 `nv save`：

```sh
nv set hostName=dm.wo.com.cn
nv set os_url=http://www.demo.com
nv set safecare_hostname=mob.3gcare.cn
nv set safecare_mobsite=http://mob.3gcare.cn
nv save
```

`mqtt_host` / `terminal_mgmt_enable` 是新建键，可用 `nv erase` 删除或保持 `127.0.0.1` / `0`。
`nofast_port` 的 28 个端口值可从 `nv_backup_before.txt` 里逐项拷回。

> 注意：**先回退 NV 还是先回退补丁，取决于你想回到什么状态**。切卡已经由补丁强制，回退 NV 不会把卡切回 eSIM；要彻底回出厂，必须两者都回退并重启。

## 3. 回退 OTA 屏蔽

```sh
mount -o remount,rw /
cp /mnt/userdata/bak/firewall_init.sh.before /sbin/firewall_init.sh
# 去掉 /etc/rc 里追加的调用段（如已添加）
iptables -D INPUT  -j BLOCK_OTA 2>/dev/null
iptables -D OUTPUT -j BLOCK_OTA 2>/dev/null
iptables -D FORWARD -j BLOCK_OTA 2>/dev/null
iptables -F BLOCK_OTA 2>/dev/null; iptables -X BLOCK_OTA 2>/dev/null
sync && reboot
```

## 4. 回退 `goahead` 改名补丁（待定）

```sh
mount -o remount,rw /
cp /mnt/userdata/bak/goahead.orig /bin/goahead && chmod 755 /bin/goahead
cp /mnt/userdata/bak/adm_others.html.orig /etc_ro/web/subpg/adm_others.html
sync && reboot
```

**现状**：`/bin/goahead` 仍是改名版（md5 `c33aceeaae706cbb407e71ef8c942e7d`，原版 `ed176a21876ae0959b5ce66307c79fee`），改名**无效**——原接口依然生效。未回退，也未查明匹配机制。回退是安全的（回退只是恢复原状，不会触发任何动作）。

## 5. 变成砖了怎么办

软件层回退不了时，还有三条路（本项目均未使用，仅记录）：

1. **USB 强制刷机**：厂商工具走 USB，不受系统内文件影响。
2. **按键 recovery**：开机时按住指定组合键进入恢复模式。
3. **拆机烧录**：直接对 flash 编程（需要夹具与镜像）。

## 6. 回退前的自检清单

- [ ] 当前 `alk_sim_current` / `cardType` / `ziccid` / `ppp_status` 记下来，回退后好对比
- [ ] `md5sum` 确认备份文件完整（`/mnt/userdata` 是唯一不受固件升级影响的地方）
- [ ] 不要在 `adb shell` 断连前中断 `nv save`
- [ ] **不要**为了"验证回退是否生效"去 POST 高危 goform（见 [`10-pitfalls.md`](10-pitfalls.md)）
