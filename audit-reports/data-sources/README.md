# armstat 指标数据源审计（2027-01-01）

- 仓库：`/Volumes/LinuxDev/armstat`，工作树快照 `b86e849`（含既有文档/绘图修改）；行号基于审计时工作树。
- 方法：只读审计；5 个并行 agent 分别覆盖 CPU/拓扑/频率/LPI、电源/温度/带宽/Uncore、利用率/计数器/IRQ、PMU/IPC、Linux ABI 与文档契约。未修改生产代码或现有文档。
- 目标背景：初始目标为 Huawei Kunpeng ARM64 Linux 服务器；其他 ARM64 只承诺基本指标。Kunpeng 型号/内核差异很大，以下“目标机”结论需用 `--probe` 和目标验收逐机确认。

## 总体结论

> 后续处理记录（2027-01-01）：根据用户确认，UncoreFreq 已按 ACPI UID 改为
> summary-only 的 `uncore00`–`uncore03` 四个字段（来源 `HISI04F1:00`–`:03`，
> 旧关键词 devfreq 回退填充剩余 UID 槽位）；`uncore_freq` 字段移除，`uncore`/
> `uncore_freq` 作为仅汇总组别名，`-s freq` 仍包含全部 UID 字段。probe 增加
> `uncore_frequency.devices[]`。本节及下文保留的是修复前的审计发现与证据。
>
> 随后按用户确认重做 Power/Energy：删除单值 `power_mw`、`energy_joules`、
> `energy` 列组和 `-J`/`--joules`；改为最多 6 个 summary-only、common、mW
> 字段 `power00`–`power05`，逐表计读取 ACPI `power_meter` 的
> `power1_average`（`hwmonX/` 与旧内核 `hwmonX/device/` 两条路径），按 hwmon
> 数字序排序；标签优先 `power1_label`，否则按槽位回退 `power1`–`power6`。
> probe 增加 `package_power.meters[]`，raw dump 改为 per-meter；多表计不再
> 视为歧义，候选可多于 6 个（仅前 6 个成为字段）。Energy 不再提供。下文保留
> 修复前的审计发现与证据。
>
> 随后按用户确认重做 Temperature：删除 `temp_vdie0`–`temp_vdie3` 字段 ID，
> 改为最多 16 个 summary-only、common、degC 字段 `temp0`–`temp15`（发现即
> 显示，未发现隐藏）；标签优先用发现传感器 label（thermal_zone `type` /
> hwmon `tempM_label`），缺失回退 `thermal_zoneN` / `tempM`，不再带
> `<chip>/` 前缀；重复 label 仍加 `#2`，SCMI 等跨来源重复不做自动去重，文档
> 明确说明。interval JSON/CSV 仅数值，slot/label/source/path 看 `--probe`/
> `-D`。字段总数 81（55 common），summary 46（37 common、9 uncommon），
> 16 组。下文保留修复前的审计发现与证据。
>
> 随后按用户确认删除 MemBW：移除 `mem_bw` 字段、`membw` 组、probe
> `memory_bandwidth` 段、raw dump `memory_read[bytes]`、
> `ARMSTAT_REQUIRE_MEMBW` 及绘图/loader 支持。理由是
> `/sys/class/memory/mem*/mem_bytes_read` 非主线 ABI、未找到 Kunpeng 正面
> 证据、只读且多实例 unique 不可用；主线 DDRC/CMN PMU 方案尚未实现。字段
> 总数 80（55 common），summary 45（37 common、8 uncommon），15 组；probe
> schema 仍为 2，但 `memory_bandwidth` 段已移除。下文保留修复前的审计发现与
> 证据。
>
> 随后按用户确认修复 ARM64 `Err:` 单 CPU IRQ 误计：
> `sysstat_parse_interrupts_line()` 对 `Err`/`ERR`/`MIS` 标签改为大小写不敏感
> 跳过；ARM64 `Err:` 即使只有一列 CPU 计数也不会再计入 CPU0，完整每 CPU 行
> （含 ARM64 IPI）仍计入。补单 CPU/多 CPU `Err:`、大小写变体与 NMI 正例
> fixture，并同步字段描述、man/AGENTS/文档。其余审计项保留。下文保留修复前
> 的审计发现与证据。
>
> 随后按用户确认仅更新 Busy/Idle 语义文档（不改实现行为）：明确 procstat
> `Busy%` 是非空闲补集（含 `steal` 及已计入 `user`/`nice` 的 `guest`，排除
> `idle`/`iowait`），VM 上不是硬件 C0；`iowait` 不可靠/可能回退，idle 与
> iowait 独立校验，summary/package IOWait 使用独立有效集/分母，可能超过 Idle
> 且不保证子集（schedstat 模式同样不保证）；超区间 idle/iowait/runtime 增量
> 被截断到区间（可能显示 100%/0%），仅换算溢出或非法 `USER_HZ` 不可用；短
> 区间存在 USER_HZ 量化与 procfs 读取偏移；`auto` 当前等于 procstat（含
> `nohz_full`），nohz mask 仅用于 probe 计数，NO_HZ 记账可能偏离墙钟；
> schedstat 为诊断路径（运行时间在任务切换结算、空闲 IRQ/软中断不计入、
> 长跑/nohz_full 可能遗漏、runtime 截断到 100% Busy、缺 `CONFIG_SCHEDSTATS`
> 或非法记录按 CPU 回退、仅接受版本号 10–17 的九字段 CPU 行，v14 12 字段
> 布局会回退；probe `effective` 仅表示策略）；summary/package 均值只对有效
> CPU 求平均、分母可变，package `CPUs` 是 tracked 数；AnyBusy 改为 procstat
> 模式下的保证上下界（可能很松、非时间 min/max，schedstat 不适用）。同步
> README/zh、REFERENCE/zh、man、AGENTS、`--list` 字段描述与 probe schema
> 描述，并重新生成 schema。实现逻辑（clamp、独立 iowait 有效集、schedstat
> 版本解析等）未改。下文保留修复前的审计发现与证据。

1. **公式、单位换算和聚合设计总体正确**：`/proc/stat` 的 `idle+iowait`、USER_HZ 换算、cpuidle `time`（µs）、hwmon 功率（µW）/温度（m°C）、devfreq `cur_freq`（Hz）、perf group 缩放与 IPC 公式均与主线 ABI 一致；未发现无条件导致所有平台明显错值的 P0。
2. **主源选择多数合理**：Busy/Idle、sysstat、per-CPU IRQ、LPI、Min/Max/Governor、PMU/IPC 都基于标准 Linux 接口，属于“合适”或“有条件合适”。
3. **真正需要优先处理的是“源过窄/平台特定/可读性”**：
   - **UncoreFreq**：Kunpeng 主线 HiSilicon uncore devfreq 设备名为 `HISI04F1:00/:01`，当前关键词表不匹配且多设备 unique 会失败，目标上很可能不可用。
   - **Power**：只匹配 hwmon `name=power_meter` 的 `power1_average`；旧内核（v6.15 前）ACPI power_meter 属性在 `hwmonX/device/` 下，当前代码只找 `hwmonX/`，4.19/5.10/6.6 BSP 上可能直接不可用；多表计/多 socket 也会因 unique 失败。
   - **Freq**：只读 `cpuinfo_cur_freq`；该文件主线为 `0400`（root-only）、仅驱动实现 `.get` 时存在，Kunpeng 性能模式下也可能查不到；非 root 或该模式下 `Freq` 会缺失，文档未说明 root 要求。
   - **MemBW**：`/sys/class/memory/mem*/mem_bytes_read` 不是 Linux 主线 ABI；未找到 Kunpeng 正面证据。主线 Kunpeng 带宽路径是 HiSilicon DDRC PMU（`hisi_sccl*_ddrc*`）或 resctrl MBM。应作为厂商/BSP/未证实来源，而不是通用 Linux 指标。
4. **两个通用 ARM64 条件性正确性问题**：
   - ARM64 DT 的 `core_id` 是 cluster 内序号，可跨 cluster 重复；`-c core`、`cores_per_socket`、`cpus_per_core` 和绘图按 `(package, core_id)` 分组会漏选/误算（Kunpeng ACPI PPTT 正常时通常不触发）。
   - summary LPI 在跨 CPU 名称冲突时只把标签换成 `LPI-N`，仍按 state 索引平均，可能把不同语义的 idle state 混进一个 SUM 值（异构 ARM64 上真实存在）。
5. **一个确定的 ARM64 解析边界 bug**：ARM64 `/proc/interrupts` 的全局行是 `Err:`，代码只大小写精确跳过 `ERR:`/`MIS:`；多 CPU 时因列数不足偶然跳过，**单 CPU（含 1 vCPU VM）在 `Err` 非零时会计入 CPU0 IRQ**。
6. **语义/文档问题集中在**：`steal`/`guest` 计入 Busy、`nohz_full`/iowait 记账限制、超区间 delta 被 clamp、`AnyBusyMin/Max` 命名与 “strict bounds” 措辞、`boost` 的“使能/支持”混淆、`temp_vdie` 槽位任意性、`branches` 事件语义、raw 事件 open 不等于可用、`schedstat` 版本 10–14 与文档不一致。
7. **测试覆盖**：fixture 能证明公式/解析/缓存/渲染，不能证明真实 sysfs 来源、权限、拓扑语义和 ARM64 事件可用性；Power/MemBW/Uncore 发现、cpufreq 权限/回退、DT cluster、LPI 名称冲突、ARM64 `Err:` 均无 host 测试，target 验收的 `ARMSTAT_REQUIRE_*` 默认关闭且无语义真值对照。

## 数据源判定总表

判定：**A** 合适；**B** 有条件合适（可用但有平台/语义/可用性限制，需补强或标注）；**C** 需收窄/替换或平台特定；**D** 未证实/不通用。本表无字段直接判 D；`MemBW` 按通用 Linux 口径可视为 D。

| 范围 | 字段 | 当前来源 | 判定 | 关键说明 |
|---|---|---|---|---|
| Package 身份/计数 | `pkg_id`, `pkg_cpu_count` | topology | B | 依赖 `physical_package_id`；ARM64 上可能是 socket/die/PPTT 根/NUMA 节点；读取失败回退 0 会合并多 socket；`package_id<0` 的 CPU 不进入 package 行 |
| Package 频率 | `pkg_freq_mhz` | `cpuinfo_cur_freq` 点样本均值 | B | 点采样非区间平均；只平均有效 CPU；依赖 Freq 可用性 |
| Package 利用率 | `pkg_busy_percent`, `pkg_idle_percent`, `pkg_iowait_percent` | `/proc/stat` | B | 标准源；有效 CPU 等权平均，分母随有效集变化；`steal` 计入 Busy；iowait 不可靠 |
| Summary 频率 | `summary_freq_mhz` | `cpuinfo_cur_freq` 点样本均值 | B | 同上；root-only/无 `.get` 时缺数 |
| Uncore | 原 `uncore_freq`，已改为 `uncore00`–`uncore03` | `HISI04F1:00..03/cur_freq`；旧关键词 devfreq 回退 | **已修复；待目标机验证** | 原审计发现：关键词不匹配 Kunpeng `HISI04F1:00/:01`、多 domain unique 失败；现按 UID 独立出字段，最多 4 个，更多候选进 probe |
| 利用率 | `busy_percent`, `idle_percent`, `iowait_percent` | `/proc/stat`（或 schedstat 诊断） | **文档已更新；实现未改** | 标准源；现文档写明 Busy 为非空闲补集（steal 计入、guest 已在 user/nice、idle/iowait 排除）、iowait 不可靠/独立有效集、超区间 clamp、NO_HZ 记账偏差、短区间量化与 schedstat 诊断语义；实现仍保留独立 iowait 分母与 clamp 行为 |
| Busy 边界 | `total_busy_percent`, `any_busy_min_percent`, `any_busy_max_percent` | 每 CPU Busy% 派生 | **文档已更新；实现未改** | 数学正确：`max_i Busy_i ≤ P_any ≤ min(100, Σ Busy_i)`；现改称保证上下界（可能很松、非时间 min/max、仅 procstat 模式、schedstat 不适用）；未改标签或实现 |
| IPC | `ipc` | perf `cycles,instructions` | B | 标准 perf；需权限/PMUv3；summary 为所选 CPU 的 `ΣI/ΣC`，不是全机墙钟；KVM/容器/大小核限制未文档化 |
| 功耗/能量 | 原 `power_mw`, `energy_joules`；现 `power00`–`power05`，Energy 移除 | hwmon `name=power_meter` 的 `power1_average`（`hwmonX/` 与旧内核 `hwmonX/device/`），逐表计 | **已修复；待目标机验证** | 原审计发现：旧内核路径未探测、多表计 unique 失败、Energy 是估计而非硬件计数器；现最多 6 个表计独立出字段（`power` 组），probe 增加 `meters[]`，移除 Energy/`-J`；PMBus/INA 仍不支持，表计可能是整机/电源而非 CPU package |
| 温度 | 原 `temp_vdie0`..`temp_vdie3`；现 `temp0`–`temp15` | thermal_zone（`type`）再 hwmon（`tempM_label`/`tempM`），数字序最多 16 槽 | **已修复；待目标机验证** | 原审计发现：前 4 槽可能为 board/环境/NVMe/SCMI 重复，`temp_vdie` 暗示 die；现改为通用传感器槽位、最多 16 个且发现即显示，标签优先发现 label、缺失回退 `temp1`–`temp16`，SCMI 跨来源重复仅文档说明；interval 仍只有数值，映射看 probe/raw |
| Summary LPI | `sum_idle_state0`..`sum_idle_state7` | cpuidle `stateN/time` 跨 CPU 均值 | **C** | 名称冲突只换标签，仍按索引平均，可能混合不同 state；SUM 要求全 CPU 可用；每 CPU 名称不可见 |
| 内存带宽 | 原 `mem_bw`（已删除） | `/sys/class/memory/mem*/mem_bytes_read`（已移除） | **已删除；待主线方案** | 原审计发现：非主线 ABI、未找到 Kunpeng 正面证据、多 `mem*`/NUMA unique 失败、只读却命名 `MemBW`；主线 Kunpeng 带宽走 DDRC PMU/resctrl。现移除字段/组/probe/raw/验收与绘图支持 |
| 系统计数器 | `ctx_switches`, `interrupts`, `soft_interrupts` | `/proc/stat` 全局 delta | A | 标准源；全局口径，不受 `-c` 影响；count/interval 非每秒速率；summary IRQs 与 per-CPU IRQ 不同测量 |
| CPU 身份/拓扑 | `package`, `core`, `numa_node` | sysfs topology | B | 标准源；`core_id` 在 ARM64 DT 可跨 cluster 重复；`package_id` 语义不保证 socket；`-1`/读取失败回退与 `-c` 不一致；`numa_node` 失败归 0 |
| CPU 频率/配置 | `freq_mhz`, `min_freq_mhz`, `max_freq_mhz`, `governor`, `boost` | `cpuinfo_cur_freq`; `scaling_min/max_freq`; `scaling_governor`; cpufreq boost | B/A | Min/Max 是配置限制不是硬件能力；Governor 慢速缓存；Boost 只表示开关使能，0 不证明支持；Freq 只读 root-only cpuinfo 且无 scaling 回退 |
| CPU 利用率 | `cpu_busy_percent`, `cpu_idle_percent`, `cpu_iowait_percent` | `/proc/stat` | B | 标准源；短区间 USER_HZ 量化；超区间 delta clamp 成 100%；iowait 可回退/不可靠 |
| CPU IPC | `cpu_ipc` | perf 每 CPU group | B | 标准 perf；cycles/instructions 任一无效则该 CPU 不可用；PMU 权限/事件可用性限制 |
| CPU LPI | `idle_state0`..`idle_state7`, `idle_state_usage0`..`idle_state_usage7` | cpuidle `stateN/time`, `stateN/usage` | B | 标准源；`time` µs、`usage` 计数；二者都在状态退出时结算；可 >100% 无上限；缺/禁用/失败独立不可用；每 CPU 索引语义 |
| CPU IRQ | `cpu_irq` | `/proc/interrupts` 每 CPU 列求和 | **已修复单 CPU `Err:` 误计；其余边界保留** | 标准 procfs；含 IPI/timer，大小写不敏感跳过全局 `Err`/`ERR`/`MIS` 与不完整行；原审计发现单 CPU ARM64 `Err:` 误计已修；32 位 per-IRQ 计数、新行/热插拔/>1024 CPU 边界仍存在 |

## 重点发现与建议

### 1. UncoreFreq 在 Kunpeng 主线上很可能不可用（目标机 P0/P1；已按 UID 修复）

- 原审计发现（修复前）：主线 `drivers/devfreq/hisi_uncore_freq.c`（ACPI HID `HISI04F1`，Linux v6.17-rc1；openEuler 有回移）注册的 devfreq 设备名是父设备名：`/sys/class/devfreq/HISI04F1:00`、`:01`，且可能多 domain。
- 当前 `devfreq_name_looks_like_uncore()` 只匹配 `uncore/interconnect/fabric/noc/cci/ccn/cmn`；`discover_uncore_freq_source()` 要求恰好 1 个候选。
- 结果：`HISI04F1:00` 不匹配任何关键词；即使加入 HID，多设备也会因 unique 失败。文档/`--list` 未写匹配规则。
- 建议：识别 `HISI04F1`/`hisi_uncore`/父驱动，利用 `related_cpus` 映射 domain，明确多设备策略（按 package/domain 聚合或显式选择）；同步 `tests/target_resources.py` 关键词表；否则在目标文档中明确 UncoreFreq 不可用。

### 2. Power 旧内核路径与匹配范围（目标机 P1；已按多表计修复）

- 代码只检查 `/sys/class/hwmon/hwmonX/name == power_meter` 且 `hwmonX/power1_average`。
- 主线 ACPI power_meter 在 v6.15 前把属性挂在 `hwmonX/device/` 下；未回移的 4.19/5.10/6.6 BSP 内核上会 0 候选，Power 不可用。
- 只接受 `power_meter`，PMBus/INA 的 `powerN_average` 被忽略；多表计/多 socket 时 unique 失败；ACPI 表计可能是整机/电源而非 CPU package；`power1_average` 是硬件平均区间值。
- 建议：同时探测 `hwmonX/power1_average` 与 `hwmonX/device/power1_average`；明确“ACPI power meter / 平台相关”语义；评估多表计策略（求和/显式选择/明确不可用）；文档补全路径与 PMBus/INA 不支持说明。

### 3. Freq 只读 root-only `cpuinfo_cur_freq`（目标机 P1）

- 主线 `cpuinfo_cur_freq` 为 `0400`（root-only），仅驱动实现 `.get` 时存在；读取失败/策略未激活可输出 `<unknown>`；`scaling_cur_freq` 为 `0444`，通常是最后请求/预期频率。
- 当前 `read_cpu_freq()` 只读 `cpuinfo_cur_freq`；probe 用 `R_OK` 判断可用，但 `freq_source` 只报 cpuinfo/none；文档只说“scaling 不是 fallback”，未说明非 root/性能模式风险。
- Kunpeng 历史资料显示 performance 模式下 `cpuinfo_cur_freq` 可能查不到，FAQ 推荐 `scaling_cur_freq`。
- 建议：实现 `cpuinfo_cur_freq` → `scaling_cur_freq` 降级并记录每 CPU/每 policy source；probe/`--list`/诊断暴露实际 source 与 root 要求；评估 Linux 6.15+ `cpuinfo_avg_freq`（Kunpeng 920 通常无 AMUv1）；更新 FD 预算与 target 测试。

### 4. MemBW 是未证实的主线外接口（P1/C；已删除）

- `mem_bytes_read` 在 Bootlin v7.4 标识符搜索无结果；无 ABI 文档；主线内存 sysfs 是 `/sys/devices/system/memory`（热插拔），不是 `/sys/class/memory`。
- 主线 Kunpeng 带宽路径是 HiSilicon DDRC PMU（`hisi_sccl*_ddrc*`，`Documentation/admin-guide/perf/hisi-pmu.rst`）或 resctrl MBM；未找到 Kunpeng 提供 `/sys/class/memory` 的正面证据。
- 当前 unique 匹配在多 `mem*`/NUMA 上不可用；只读带宽却叫 `MemBW`；若厂商接口是读后清零/按通道，累计 delta 公式可能错。
- 建议：文档明确“非主线、厂商/BSP、未证实 Kunpeng”；保持 opt-in/`--all`；目标验收增加来源确认；长期优先 DDRC PMU/resctrl。

### 5. ARM64 `/proc/interrupts` 的 `Err:` 单 CPU 误计（P1 正确性；已修复）

- ARM64 `arch_show_interrupts()` 打印 `Err: <count>`；x86 为 `ERR:`/`MIS:`。
- `sysstat_parse_interrupts_line()` 只精确跳过 `ERR`/`MIS`；单 CPU 表头下 `Err: N` 会被当作 CPU0 的一行并累加；多 CPU 时因只有一个数字、不满足 N 列而偶然跳过。
- 建议：label 比较改为大小写不敏感（或显式跳过 `Err`/`ERR`/`MIS`）；补 ARM64 单 CPU `Err:` fixture；文档同时列出 ARM64 `Err:` 与 x86 `ERR:`/`MIS:`。

### 6. 拓扑：`-c core` 与 `-1` 回退（通用 ARM64 条件性 P0/P1）

- ARM64 DT 的 `core_id` 是 cluster 内序号，跨 cluster 可重复；`-c core`/`cores_per_socket`/`cpus_per_core`/绘图按 `(package, core_id)` 分组会漏选整簇（RK3399 6 核只选 4 个，`cores_per_socket=4`、`cpus_per_core=2`）。
- `topology.c` 只在读取失败时回退 `core_id=cpu_id`/`package_id=0`；读取成功但值为 `-1` 时保留 `-1`。`cpu_inventory.c` 对 `-1` 回退 0/cpu_id，`aggregator.c` 又跳过 `package_id<0` → package 行缺失、`-c package` 与 package 行不一致、probe `sockets=0`。
- 建议：`-c core`/计数/绘图改用 `thread_siblings_list` 或 `cluster_id+core_id`；统一 unknown/fallback helper，`-1` 不作为有效 ID；probe 输出每 CPU 拓扑映射/fallback；文档不要把 `Pkg` 承诺为 socket。

### 7. Summary LPI 名称冲突仍按索引混合（通用 ARM64 条件性 P0）

- `cpuidle.c` 只在名称冲突时清空全局名，标签回退 `LPI-N`；`formatter_record.c` 的 SUM 仍按 state 索引对所有 CPU 求平均。
- 异构 CPU 同索引不同 state 名称/语义时，SUM 会把不同状态混在一个数里；`--probe`/raw 也无每 CPU 名称。
- 建议：SUM 要求同索引名称一致且非空，否则置不可用；或按名称分组聚合；probe/诊断/raw 暴露每 CPU 名称与冲突标记；补 fixture。

### 8. 温度槽位与 `temp_vdie` 命名（C；已按通用传感器槽位修复）

- thermal_zone 先于 hwmon、各自数字序填槽；0–3 映射 `temp_vdie0..3`。不保证是 CPU die；hwmon 可含 board/NVMe/GPU/电池等；SCMI 同传感器可能以不同标签双注册；JSON/CSV 只有 `temp0..3`，label/source 只在 probe/raw。
- 目标 Kunpeng 上 thermal_zone0/1 可能正是 CPU 温度，但这是机型相关，不是 ABI 保证。
- 建议：文档明确“发现顺序、非 CPU 来源、temp_vdie 仅稳定 ID”；考虑按 label/type 筛选或显式选择；避免“CPU temperature”措辞；在导出中保留 source/label 或强制附 probe。

### 9. PMU/IPC：事件可用性与语义（B）

- `perf_event_open` 参数、group read/缩放、累计 totals + aggregator delta、IPC 公式均正确；raw 事件号与 `mem-read/mem-write` 描述正确。
- `branches` 映射 `PERF_COUNT_HW_BRANCH_INSTRUCTIONS`：Linux ≤6.5 固定 `PC_WRITE_RETIRED`（仅 taken branches），6.6+ 才可回退/优先 `BR_RETIRED`；Kunpeng 920 公开表有 `BR_RETIRED`、无 `PC_WRITE_RETIRED`，老内核上 `branches` 可能直接失败；armstat 不接受 perf 规范名 `branch-instructions`，描述“Branch instructions retired”未收窄。
- raw 事件绕过 PMCEID：不支持的内置 raw 事件仍可能 open 成功并显示 0/未定义计数；Kunpeng 920 公开表未列 `LD_RETIRED`/`ST_RETIRED`/`PC_WRITE_RETIRED`/`L3D_CACHE`（L3 在 uncore）；`--probe -p` 可能过于乐观。
- raw config 接受 64 位，但 ARM PMUv3 事件字段只有 16 位，高 16 位被内核静默 mask（`-p 0x10011` 实际 0x11）。
- 建议：增加 `branch-instructions` 别名/raw `br-retired`/`pc-write-retired` 并收窄描述；raw 事件加 PMCEID/目标机验证提示，限制 16 位或显式支持 config1；target 验收对 raw 事件检查非零/变化；文档补 generic 映射、CPU_CYCLES 语义、KVM/容器/大小核限制。

### 10. Busy/Idle 语义与文档（B）

- 默认 `/proc/stat` 源正确；`Idle=(idle+iowait)`，`Busy=100-Idle`；iowait 不计入 Busy；guest 已在 user/nice；**steal 通过补集计入 Busy**（VM 上 Busy 是“非空闲”不是“执行中”）。
- `nohz_full` 下 `/proc/stat` 有已知 dyntick/iowait 记账偏差；`auto` 恒选 procstat 是合理选择，但 mask 只进 probe；schedstat runtime 在长跑/隔离任务上更差。
- idle/iowait delta 超过 `delta_us` 被 clamp 到 100%，不是不可用；短区间 USER_HZ 量化（<10ms 直接 0/100）；文档“无法安全换算→不可用”只对应溢出。
- iowait 可回退/不可靠；idle 与 iowait 独立有效/独立分母，summary/package 可出现 `IOWait% > Idle%`（尤其 schedstat/部分有效）。
- `AnyBusyMin/Max` 数学正确，但名称/“strict bounds”易误读为时间 min/max；schedstat 下不是时间占比界。
- `schedstat` 版本 10–14 的 CPU 行是 12 字段，当前解析器只接受 9 字段；代码声称支持 10–17，实际 15–17 可用，10–14 会回退 procstat（目标 4.19+ 通常 v15+，影响小）。
- 建议：文档补 steal/guest/nohz/iowait/clamp、short interval、valid 分母；IOWait 以 idle 为上界或超界不可用；bounds 改称 guaranteed/may-be-loose，评估 `AnyBusyLo/Hi` 命名；schedstat 收窄版本或按版本解析；probe 报源可读性/回退。

### 11. 其他语义/元数据（P2）

- `boost`：只表示开关使能，0 不证明硬件支持；Kunpeng 920 已知不支持 boost，cppc 下可能输出 `Boost=0`；无通用 ARM64 替代源。建议文档/probe 明确“使能 vs 能力”。
- `Energy`：端点梯形估计，非硬件能量计数器；`power1_average` 有硬件平均窗口；零长度 helper 返回 0.0/当前功率，`--list` 写“zero-length unavailable”，主循环跳过零长度，当前不输出假零但属潜在契约不一致。
- `numa_node`：`cpuN/nodeM` 是标准；`topology/node_id` 非主线兜底；失败归 0；`numa_nodes` 只数有 present CPU 的节点（不是全部内存节点）。
- `--probe`：只检查首个所选 CPU 的 cpufreq/PMU；`freq_source` 只报 cpuinfo/none；不报告 boost/config/每 CPU 拓扑/LPI 名称冲突；`--list`/`--help` 未写 Power/MemBW/Uncore 平台边界。
- 测试缺口：Power/MemBW/Uncore 发现、cpufreq 0400/scaling-only、DT cluster core_id、`-1`/读取失败、LPI 名称冲突、ARM64 `Err:`、PMU PMCEID/raw 非零、KVM/容器/大小核均无 host 覆盖；target `ARMSTAT_REQUIRE_*` 默认关闭且无真值对照。

## 对初始 Kunpeng 目标机的检查清单

1. **UncoreFreq**：`ls /sys/class/devfreq` 是否出现 `HISI04F1:00/:01`；若是，当前 `uncore_freq` 很可能为不可用。`--probe` 的 `uncore_freq_supported` 应为 no。
2. **Power**：`--probe` 是否找到 `power_meter` 的 `power1_average`；同时检查 `hwmonX/power1_average` 与 `hwmonX/device/power1_average`；多 socket 时是否多个候选。
3. **Freq**：分别以 root 和非 root 运行 `--probe`，检查 `cpufreq_cpuinfo_cur_freq`、`cpufreq_scaling_cur_freq`、`freq_source`；performance 模式下 `cpuinfo_cur_freq` 是否可读。
4. **MemBW**：目标机是否存在 `/sys/class/memory/mem*/mem_bytes_read`，是否唯一；若不存在，`MemBW` 不可用，需走 DDRC PMU/resctrl 或明确标为不可用。
5. **温度**：`--probe -f json` 查看 `temp_sensor` 的 label/source；确认 `thermal_zone0/1` 是否 CPU/SoC，而不是 board/acpitz。
6. **IRQ**：多 CPU 目标不受 `Err:` 单 CPU bug 影响；若部署 1 vCPU VM/单核，需先修 `Err:`。
7. **PMU**：确认 `perf_event_paranoid`/root；检查 `cycles`、`instructions` 与所需 raw 事件；`branches` 在老内核/ Kunpeng 920 上可能不可用或仅 taken branches。
8. **拓扑**：`--probe` 的 `sockets/cores_per_socket/cpus_per_core/numa_nodes` 是否合理；Kunpeng ACPI PPTT 通常正常，但需确认 `Pkg` 是否 socket 而非 NUMA 节点。

## 建议优先级

- **P0/P1（目标机/正确性）**：UncoreFreq HISI04F1 匹配与多 domain 策略；Power 旧 ACPI 路径与多表计；Freq `scaling_cur_freq` 降级与 source；MemBW 平台边界/验证；ARM64 `Err:` 跳过；DT `core_id`/sibling key；summary LPI 名称对齐；拓扑 `-1`/fallback 统一。
- **P1/P2（语义/文档）**：温度槽位/`temp_vdie`；PMU `branches`/raw PMCEID/16 位 raw；Boost 使能 vs 能力；Busy/Idle steal/guest/nohz/clamp/iowait；AnyBusy 命名；schedstat 版本；probe/list 来源边界；Energy 零长度契约。
- **P2（测试/可观测性）**：补 Power/MemBW/Uncore 发现 fixture、cpufreq 0400/scaling-only、ARM64 `Err:`、DT cluster、LPI 冲突、PMU PMCEID/raw 非零、target 真值对照与来源检查。

## 报告索引

- [01 CPU/拓扑/频率/LPI](01-cpu-freq-topology-lpi.md)
- [02 电源/温度/内存带宽/Uncore](02-power-thermal-membw-uncore.md)
- [03 利用率/系统计数器/IRQ](03-utilization-counters-irq.md)
- [04 PMU/IPC](04-pmu-ipc.md)
- [05 Linux/ARM64 ABI 与文档契约](05-kernel-abi-and-contract.md)

## 说明

- 本轮只读审计，未修改任何生产代码、现有文档或测试；仅新增本目录下的审计报告。
- 工作树在审计前已有 15 个修改（文档/绘图/AGENTS），与本次数据源审计无关，未触碰。
- 目标机结论需以 `--probe`、`make target-test` 和实际内核版本/驱动为准；本报告中的平台判断基于当前主线 ABI、公开 Kunpeng/DevKit/openEuler 资料和代码静态审查。
