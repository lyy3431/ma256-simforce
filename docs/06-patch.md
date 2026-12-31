# 06 · 补丁规格

三处补丁、共 **5 字节**，文件大小与 ELF 结构完全不变（可以随时逐字节还原）。

## 1. 二进制布局（出厂固件 `V01.01.02P42U28_02`）

```
iccid_check.bin   26080 字节
  .text    addr=0x8da8  off=0x0da8  size=0x37e4
  .rodata  addr=0xc59c  off=0x459c  size=0x1456
  偏移 = vaddr - 0x8da8 + 0xda8      → 0xaca6 → 0x2ca6

zte_mifi.bin      675572 字节
  .text    addr=0xc460  off=0x4460  size=0x6a410
  .rodata  addr=0x76880 off=0x6e880 size=0x32729
  偏移 = vaddr - 0xc460 + 0x4460     → 0x6a496 → 0x62496
```

两套工具都用"读 ELF 段表 → `SHF_ALLOC` 段内做 vaddr↔offset 映射"，不手写偏移。

## 2. 三处补丁

| # | 文件 | vaddr | 原半字 | 补丁后半字 | 反汇编 | 作用 |
|---|---|---|---|---|---|---|
| **B** | `/bin/iccid_check` | `0xaca6` | `d046` | `e046` | `beq #0xad36` → `b #0xad36` | 整个 `switchSIM` 处理块无条件跳过，云控再也切不了卡 |
| **A1** | `/sbin/zte_mifi` | `0x6a496` | `4605` | `2501` | `mov r5, r0` → `movs r5, #1` | 配置槽位钉死为 1，不再取 `atoi(alk_sim_select)` |
| **A2** | `/sbin/zte_mifi` | `0x6a4aa` | `b928` | `e005` | `cbnz r0, #0x6a4b8` → `b #0x6a4b8` | 目标槽 `r4` 恒取第一轮的 1，不再受 `internal_card_flag` 运行时值影响 |

> 表中反汇编已用 capstone 5.0 独立复核（原版与补丁版字节均核对）。

校验值：

| 文件 | 原版 md5 | 补丁版 md5 |
|---|---|---|
| `iccid_check` | `4d0a5df98410c88d919c21f01a90e2e1` | `9cea66dac7a19f6147bdca4eeb1a51f7` |
| `zte_mifi` | `76957d997e13f57244a99b6850315bd0` | `c0a13148fd09f4efbcdb31a69933e8df` |

## 3. 为什么是这三处

### B：切断云控的切卡能力

`iccid_check` 里 HTTP 下发的 `switchSIM` 字段：`"0"` → `cfg_set("alk_sim_select","1")`（实体卡），`"1"` → `cfg_set(...,"2")`（eSIM），随后调用 `sub_a180` 执行 `CFUN=5 → GPIO127 → ZCARDSWITCH → CFUN=0/1`。

把 `0xaca6` 的 `beq` 改成 `b`，**整块处理被跳过**，`sub_a180` 永不被 `iccid_check` 调用：

```
0x00ac9c  ldr  r1, [pc, #0x18c]     ; "switchSIM"
0x00ac9e  bl   #0xba36              ; 取值
0x00aca2  mov  r5, r0
0x00aca4  cmp  r0, #0
0x00aca6  beq  #0xad36   ← 改成 b（无条件）
0x00aca8  ...                       ; 一段都不执行了
```

### A1 + A2：断开"开机把槽位谈回 eSIM"的两轮循环

真凶在 `zte_mifi` 的 `alk_power_on_config`（`0x6a45c` 起）：

- 第 1 轮：`internal_card_flag != 0`（内置 eSIM 标记）→ `0x6a4aa` 的 `cbnz` 跳到后面，**`r4 = 1`（强制实体槽）**
- 第 2 轮：`0x6a58a` 处 `cmp r4, r5` 不等 → `0x6a5a4` `mov r4, r5` → **回退到 `alk_sim_select`（=2）**

所以 `nv set alk_sim_select=1` 重启后必然被谈回 2。两处补丁分别堵住两个入口：

```
0x06a496  mov r5, r0        ← A1: 改成 movs r5,#1（r5 不再来自 alk_sim_select）
0x06a498  ldr r0, [pc, #0x138]
0x06a49a  stm.w sp, {r4, r5}
0x06a49e  blx #0xbe38
0x06a4a2  mov r0, r4
0x06a4aa  cbnz r0, #0x6a4b8 ← A2: 改成 b（恒跳到 0x6a4b8）
0x06a4ac  mov  r0, r5
0x06a4ae  movs r1, #1
0x06a4b0  bl   #0x6a26c      ; map() —— 被 A2 跳过
0x06a4b4  mov  r4, r0        ; ← 原来 r4 会被 map() 改值
0x06a4b6  b    #0x6a4bc
0x06a4b8  movs r6, #1        ; ← 补丁后恒走到这里，r4 保留第 1 轮的 1
```

`map()`（`0x6a26c`）的映射本身是"反的"：`map(1,1)=2`、`map(2,1)=1`、`map(3,1)=1`、其他=0 —— 这也是为什么只改 `alk_sim_select` 往往得到相反结果。

## 4. 为什么不能写死地址（`repatch.py` 的存在理由）

OTA / 固件升级会把这两个文件换回原版，补丁失效；而且新固件的 `.text` 布局、字符串地址、寄存器分配都可能变，**照抄偏移必然打错位置**。`repatch.py` 改为"锚点 + 结构 + 回读"三步定位：

1. 在代码里找 `ldr rX,[pc,#imm]`（或 `movw/movt` 对）引用了目标字符串（`switchSIM` / `alk_power_on_config` / `alk_sim_select`）的指令，作为锚点；
2. 从锚点向前/向后固定窗口内，要求出现**唯一**一条符合指令结构的候选：
   - **B**：`cmp rX,#0` + 条件跳转 → 等长无条件 `b`（按目标重算 imm11 / T4）
   - **A1**：锚点前 12 条内引用 `alk_sim_select`，其后紧跟 `mov rD, r0` → `movs rD, #1`（寄存器从原指令取）
   - **A2**：同区域首个 `cbz/cbnz`，要求前一条是 `mov rD, r0`、目标是 `movs rX, #1`、落空路径含 `bl/blx` → 等长无条件 `b`
3. 生成新指令后用 capstone **回读校验**助记符与跳转目标；**文件大小必须不变**；
4. 任一条件不满足（0 个或多个候选、回读不符、大小变化）→ 立刻中止，不写设备。有告警时 `build` 默认不产出文件（`--force` 才覆盖）。

### 幂等

已打过补丁的文件应被识别为 `patched` 而不是"再打一次"。识别依据是**指令状态**（`b` 已经在那里），md5 只用于快速判断（`KNOWN` 表），不作为打补丁的依据。

### 自检（`selftest`）

用原版文件重新定位并生成补丁，md5 必须与已知补丁版**完全一致**；补丁版必须被识别为 `patched`。实测结果：

```
iccid_check  B   patched  → 9cea66dac7a19f6147bdca4eeb1a51f7  一致
zte_mifi     A1  patched  → c0a13148fd09f4efbcdb31a69933e8df  一致
zte_mifi     A2  patched
selftest 通过
```

负面测试（全部按预期拒绝或只打部分）：破坏 `cmp+beq` 结构、删掉锚点字符串、破坏 `cbnz`。

## 5. 打补丁与写入的约定

- `patch.py`（v1）：固定偏移，只对出厂固件成立，适合一次性使用。
- `repatch.py`（v2）：默认只读；`install` 必须显式 `--yes`，顺序为
  **备份（按 md5 命名，落 `/mnt/userdata/bak/`）→ 上传 → 覆盖 → 回读 md5**；**不自动重启**（`reboot` 是独立子命令）。
- 设备端备份：`/mnt/userdata/bak/{iccid_check,zte_mifi}.orig`（重启不丢）。
- `install` 的全链路（备份→上传→覆盖）在真机上未完整跑过一次——12-20 是手工执行同一套步骤完成的；`analyze` 的真机只读验证已通过。

## 6. 生效边界的实测记录

| 字段 | 补丁前 | 补丁后 |
|---|---|---|
| `alk_sim_current` | 2 | **1** |
| `cardType` | 4 | **1** |
| `ziccid` | eSIM 卡号 | **实体卡 ICCID（modem 侧读到）** |
| `network_num_oper` / `mcc` `mnc` | 空 | `46000` / `460` `00` |
| `simcard_roam` | — | `Home` |
| `creg_stat` / `cereg_stat` | 2 / 2 | **1 / 1** |
| `pdp_status` / `ppp_status` | 0 / disconnected | **1 / ppp_connected** |
| `msisdn` | 空 | 有值 |

`sim_zpbic_status=no_card`、`slot_in=` 空在这个路径下**不再更新**，属遗留字段，不代表没卡。
