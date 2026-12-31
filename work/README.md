# work/ —— 放你自己的固件 dump

仓库**不包含**厂商二进制。第一次使用前先准备好（`adb` 需先拉起 adbd，见根目录 README）：

```bash
adb pull /bin/iccid_check   work/iccid_check.bin
adb pull /sbin/zte_mifi     work/zte_mifi.bin
```

然后：

```bash
python tools/repatch.py build              # 补丁文件与清单落在 repatch_work/<时间戳>/
python tools/repatch.py selftest --dir work
```

自检通过的标准：生成的 md5 与下面一致（出厂固件 `V01.01.02P42U28_02`）；换固件后 md5 会变，属正常。

| 文件 | 原版 md5 | 补丁版 md5 |
|---|---|---|
| `iccid_check` | `4d0a5df98410c88d919c21f01a90e2e1` | `9cea66dac7a19f6147bdca4eeb1a51f7` |
| `zte_mifi` | `76957d997e13f57244a99b6850315bd0` | `c0a13148fd09f4efbcdb31a69933e8df` |

> 本目录已被 `.gitignore` 忽略（`work/**` 只保留本说明），固件不会误传上 GitHub。
