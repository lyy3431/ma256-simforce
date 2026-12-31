# tools

| 文件 | 运行位置 | 作用 |
|---|---|---|
| `repatch.py` | PC（Python 3 + capstone + adb） | **推荐入口**。锚点定位、幂等、可自检；子命令 `analyze` / `build` / `install --yes` / `reboot --yes` / `rollback --yes` / `selftest --dir` |
| `patch.py` | PC | v1，固定偏移打补丁（只对出厂固件 `V01.01.02P42U28_02`）。换固件必报"原值不符"并跳过 |
| `arm.py` | PC（capstone） | Thumb-2 / ELF 分析辅助：段表、PLT 导入映射、带注释的反汇编、字符串交叉引用（`xrefs_rel`） |
| `xfer.py` | PC | 八进制 `printf` 分块上传 + md5 校验（设备不支持 `adb push`） |
| `tftpd.py` | PC（需放行 69/UDP） | 极简**只读** TFTP 服务端，备用通道；拒绝 WRQ |
| `at_readonly.sh` | 设备 | 尝试只读抓 `/dev/at_ps` 的 AT 回显。**实测无效**（写入阻塞），留作记录 |
| `block_ota.sh` | 设备 | 建 `BLOCK_OTA` 链阻断 ADUPS FOTA 与云控 IP（重建版，见脚本头注释） |

## 典型流程

```bash
pip install -r requirements.txt

# 1) 开 ADB 并拉起 adbd（浏览器已登录后台后访问这两条 URL）
#    /reqproc/proc_post?goformId=SET_DEVICE_MODE&debug_enable=1     → 拔插数据线
#    /reqproc/proc_post?goformId=ALK_EXC_AT_CMD1&AT_CMD1=shell%3D/bin/adbd
adb devices

# 2) 只读分析
python tools/repatch.py analyze

# 3) 生成补丁（不动设备）
python tools/repatch.py build

# 4) 写入 + 重启
python tools/repatch.py install --yes
python tools/repatch.py reboot  --yes

# 5) 回退
python tools/repatch.py rollback --yes
```

## 约定

- `repatch.py` **内部直接调用 `adb.exe`**（不经过 shell），设备路径写死，不受 Git Bash 的 `MSYS_NO_PATHCONV` 影响。
- 所有写设备的动作都要显式 `--yes`；`install` 不自动重启。
- 传输每块 800 字节（设备单条命令行上限约 3600 字符）。
- 本目录不放任何厂商二进制；先 `adb pull /bin/iccid_check /sbin/zte_mifi` 到 `work/`。
