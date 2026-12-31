# 08 · 二进制传输通道

这台设备的 busybox 被裁得很干净，**没有** `dd` / `tail` / `base64` / `od` / `nc` / `wget` / `timeout` / `dmesg` / `which` / `strings` / `readlink`；`cut -b` 不是二进制安全的。这让"把 312KB 的补丁版传上去"变成了一件需要动脑子的事。

## 1. 失败通道

| 通道 | 现象 |
|---|---|
| `adb push` | 报 `1 file pushed`，**文件不落地**；之后 adb 连接会挂住 |
| `adb shell 'cat > f' < local` | 内容被打到 stdout，文件不落地 |
| `adb shell -T` | `device only supports allocating a pty` |
| `TFTP`（busybox 有 tftp 客户端） | 被 Windows 防火墙拦（以太网 = Public，无放行规则） |
| `head -c` 输出 | 字节数准确，但会多读 4096 字节缓冲，fd 定位技巧失效 |
| `adb push` 到 `/tmp` | 显示成功但文件不存在（`/tmp` 是 tmpfs） |

顺带确认：**`adb pull` 可用**（只有 push 不行）。

## 2. 可用通道：八进制 `printf` 分块

原理：`adb shell "printf '\NNN\NNN...' >> /path"`，把二进制按八进制转义逐块追加。

- 设备 shell 单条命令上限约 **3600 字符** → 每块数据 **≤ 900 字节**（实测 900 OK、1000 报 `shell command too long`）
- 先 `gzip` 再传，设备端 `gunzip -c` 解开：`zte_mifi` 312KB → gzip 后 391 块，约 2 分钟
- 传完用 `md5sum` 校验，必须与本地一致再覆盖

```
python tools/xfer.py work/zte_mifi.patched.gz /mnt/userdata/bak/zte_mifi.patched.gz 800
adb shell 'gunzip -c /mnt/userdata/bak/zte_mifi.patched.gz > /sbin/zte_mifi'
adb shell 'md5sum /sbin/zte_mifi'
```

`xfer.py` 会先 `rm -f` 目标、逐块重试（最多 3 次）、最后比对 md5；`repatch.py` 内部用的是同一套通道（`CHUNK = 800`）。

## 3. 其他坑

- **Git Bash 会改写路径**：`/mnt/userdata/...` 会被当成 Windows 路径，调用脚本要加 `MSYS_NO_PATHCONV=1`。`repatch.py` 内部**直接调用 `adb.exe`**（不经过 shell），且设备路径写死在脚本里、不接受命令行传入，正是为了绕开这个改写。
- `adb shell` 身份是 `uid=0(admin)`，设备节点 `crw-rw---- admin root`，权限没问题；所以问题从来不是权限，而是通道本身。
- `adb shell` 约 1 分钟不操作会断开 → 长命令要么分块短跑，要么在断开前把关键动作（`nv save`）做完。
- 备用通道：[`tools/tftpd.py`](../tools/tftpd.py) 是一个极简**只读** TFTP 服务端（拒绝 WRQ，带重传），需要先给 Windows 防火墙放行 69/UDP 才能用。

## 4. 实测耗时参考

| 内容 | 大小 | 块数（800B） | 耗时 |
|---|---|---|---|
| `iccid_check.patched.gz` | 14,055 B | 18 | < 10 秒 |
| `zte_mifi.patched.gz` | 312,433 B | 391 | ≈ 2 分钟 |
