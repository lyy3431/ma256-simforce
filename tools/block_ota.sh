#!/bin/sh
# block_ota.sh —— 阻断 ADUPS FOTA 与厂商云控服务器（只针对两个已知 IP）
#
# 部署：/etc_rw/block_ota.sh        （/etc_rw -> /mnt/userdata/etc_rw，重启不丢）
#       chmod 755
# 调用：/sbin/firewall_init.sh 末尾（不要在 /etc/rc 里挂——它的第 20 行
#       `iptables -t filter -F` 会把整张 filter 表清空，而它比 /etc/rc 更晚执行）
#
#       追加到 firewall_init.sh 末尾的片段：
#         # ---- block OTA / cloud servers (added 2026-12-20) ----
#         if [ -x /etc_rw/block_ota.sh ]; then
#             /etc_rw/block_ota.sh
#         fi
#         # ---- end block OTA ----
#
# 幂等：先 -D 再 -I，可重复执行。
# 注意：本文件是按排查记录重建的等价实现（原始脚本未留存），
#       规则条数与原脚本可能相差 1~2 条，行为等价。
#       只挡这两个 IP：对方换 IP 或走重定向仍可能绕过，需定期复查。

CHAIN=BLOCK_OTA
IPS="43.143.48.199 114.55.75.49"   # 43.143.48.199 = mg.adups.cn(ADUPS FOTA)
                                   # 114.55.75.49 = server.shoushuwulian.cn(云控)
HOOKS="INPUT OUTPUT FORWARD"

# 1. 清掉旧引用和旧链（-D 失败会打错误，全部吞掉）
for hook in $HOOKS; do
    while iptables -D "$hook" -j "$CHAIN" 2>/dev/null; do :; done
done
iptables -F "$CHAIN" 2>/dev/null
iptables -X "$CHAIN" 2>/dev/null

# 2. 建链
iptables -N "$CHAIN" 2>/dev/null

# 3. 四个方向 DROP：目的/源 × 出/入
for ip in $IPS; do
    iptables -A "$CHAIN" -d "$ip" -j DROP
    iptables -A "$CHAIN" -s "$ip" -j DROP
done

# 4. 挂到三个钩子（插到最前面）
for hook in $HOOKS; do
    iptables -I "$hook" 1 -j "$CHAIN"
done

echo "[block_ota] $CHAIN ready:"
iptables -L "$CHAIN" -n

IN_REFS=$(iptables -L INPUT   -n 2>/dev/null | grep -c "$CHAIN" || true)
OUT_REFS=$(iptables -L OUTPUT -n 2>/dev/null | grep -c "$CHAIN" || true)
echo "[block_ota] references: INPUT=$IN_REFS OUTPUT=$OUT_REFS"
