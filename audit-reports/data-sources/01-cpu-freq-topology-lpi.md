# 01 CPU 拓扑、频率/配置与 cpuidle LPI 数据源审计

- 仓库：`/Volumes/LinuxDev/armstat`，HEAD `b86e849`；工作树另有 15 个既有修改（文档/绘图/AGENTS），行号基于 2027-01-01 审计时的工作树。
- 范围：CPU 行 `package`/`core`/`numa_node`；`-c core`/`-c package` 的拓扑语义；CPU `freq_mhz`/`min_freq_mhz`/`max_freq_mhz`/`governor`/`boost`；summary `summary_freq_mhz`、package `pkg_freq_mhz`；CPU `idle_state0..7`/`idle_state_usage0..7`、summary `sum_idle_state0..7`（文本 `LPI-0..7`）。
- 方法：只读精读 `cpufreq.c`、`cpuidle.c`、`topology.c`、`cpu_inventory.c`、`sample_cache.c`、`aggregator.c`、`formatter_record.c`、`formatter_values.c`、`idle_display.c`、`columns.c`、`probe.c`、`sysfs_util.c`、相关测试与文档；对照 Linux v6.6 的 cpufreq/arch_topology/PPTT/cpuidle 实现。未修改任何生产代码或现有文档。
- 判定：A 合适；B 有条件合适（需文档/实现改进）；C 不合适/需替换或收窄；D 缺失/无法通用。**本范围无字段判 D**；`min_freq_mhz`、`max_freq_mhz`、`governor` 判 A，其余多数为 B；`-c core` 与 summary LPI 判 C。
- 严重度：P0 2 项（DT `core_id` 跨 cluster 冲突、summary LPI 跨 CPU 按索引混合不同 state）；P1 4 项（`cpuinfo_cur_freq` 无回退、拓扑回退/`-1` 不一致、package 语义、boost 能力/使能混淆）；P2 5 项。

## 0. 摘要

1. **频率与配置的主源基本选对，但 `Freq` 的可用性依赖驱动**：`min`/`max`/`governor` 读 `scaling_*`（per-policy、慢速缓存），语义与字段名匹配；`freq_mhz` 只读 `cpuinfo_cur_freq`，而该文件在 Linux v6.6 中仅在 cpufreq 驱动实现 `.get` 时创建。ARM64 常见的 `cpufreq-dt`、`scmi`、`qcom-cpufreq-hw`、`cppc_cpufreq` 都提供 `.get`，所以 Kunpeng 上通常存在；但“通常存在”不是“总是存在”，无 `scaling_cur_freq` 回退是明确的可用性缺口（文档已声明，不是未声明 bug）。
2. **最大的正确性风险在 `core_id` 的 ARM64 语义**：DT `cpu-map` 的 `core_id` 是 cluster 内序号，不同 cluster 可重复；armstat 用 `(package, core_id)` 作为物理核键，`-c core`、`cores_per_socket`、`cpus_per_core` 以及绘图 `-c core` 都会在大核/小核 SoC 上漏选或误算。Kunpeng ACPI PPTT 通常提供唯一的 core 节点 ID，因此典型 Kunpeng 目标不一定触发；这是其他 ARM64 系统上的 P0。
3. **summary LPI 是第二个 P0**：代码只在名称冲突时把全局标签换成通用 `LPI-N`，但 SUM 仍按 `state` 索引对所有 CPU 求平均。若不同 CPU 的同索引状态名称/语义不同（异构 cpuidle 表），SUM 会把不同状态混在一个数里；每 CPU 的真实状态名也没有任何输出通道。
4. **补充核查点 1 确认**：`topology.c:113-121` 仅在读取失败时回退 `core_id=cpu_id`/`package_id=0`；读取成功但值为 `-1` 时保留 `-1`。`cpu_inventory.c:593-597` 对 `-1` 回退为 `0`/`cpu_id`，`aggregator.c:510-519` 跳过 `package_id<0`，因此 package 行缺失、`-c package` 与 package 行不一致、`probe` 的 `sockets`/`cores_per_socket` 为 0（全为 `-1` 时）均成立。但主线 ARM64 在线 CPU 通常会被内核 `store_cpu_topology()` 填成 `core_id=cpuid, package_id=cpu_to_node`，所以 `-1` 更可能出现在 present-offline、未走该路径的厂商内核或读取异常时；严重度标 P1，触发面小于静态阅读印象。
5. **补充核查点 2 确认**：`read_cpu_freq()` 只读 `cpuinfo_cur_freq`；在 cpufreq 可用时，`probe.c:351-353` 的 `freq_source` 只有 `cpuinfo_cur_freq` 或 `none`（没有可用 CPU 时为 null/unavailable），即使 `scaling_cur_freq` 可用也只报 `yes`、不参与采样。文档（REFERENCE/README 中英文）已明确说明这一点；probe 同时报两者让用户能看到 scaling 文件存在，但 `source` 只描述当前实际采样路径，不是矛盾；可操作性仍不足。
6. **补充核查点 3 确认**：名称冲突时仅标签回退，summary 仍按索引平均；建议 SUM 在名称不一致时不可用，或按名称对齐后再聚合；至少应暴露每 CPU 名称/冲突标记。不能把“标签通用化”当成已解决聚合语义。
7. **补充核查点 4**：ARM64 上 boost 是驱动/固件可选能力，不是通用接口。`cpufreq-dt` 只有 OPP 带 boost 频率时才创建 boost 文件；`cppc_cpufreq` 因始终提供 `set_boost`，即使硬件不支持也可能创建 global/per-policy boost 文件并读出 0。Kunpeng 920 硬件不支持 boost，但 `cppc_cpufreq` 下 `Boost=0` 仍可能被输出——它是“未使能”，不是“支持但关闭”；无 boost 文件时只是不可用，没有通用 ARM64 替代源。
8. **文档与测试**：LPI 单位/公式、退出结算、无 100% 上限、SUM 要求全 CPU、慢速配置层、`Freq` 只读 cpuinfo 等已写清楚；缺的是 ARM64 拓扑语义与回退、`-1` 行为、boost 能力、LPI 名称冲突/每 CPU 名称、`numa_nodes` 定义。fixture 测试证明公式/调度/缓存/渲染，不能证明真实 sysfs 可用性或 ARM64 语义；target 测试用同一 `(package, core)` 键计算期望，且拓扑不可读时跳过，抓不到 DT cluster 冲突。

## 1. 逐字段结论

### 1.1 拓扑/身份与 `-c core`/`-c package`

| 字段/选项 | 实际来源与采样 | 单位/语义 | 标准接口与 ARM64/Kunpeng 可用性 | 判定 | 关键限制 |
|---|---|---|---|---|---|
| `package`（JSON `package`） | `/sys/devices/system/cpu/cpuN/topology/physical_package_id`；初始化/热插拔读取并缓存（`src/platform/topology.c:116-121`） | 整数 ID；不是计数器 | 标准 sysfs；ARM64 上 ACPI PPTT physical package、DT socket 索引，缺拓扑时内核可回退 `cpu_to_node`；armstat 读取失败回退 0 | **B** | 不保证是 socket/die；`Pkg` 可能是 NUMA 节点；回退 0 会合并多 socket；文档称 physical package ID/socket 但未说明来源与回退 |
| `core`（JSON `core`） | `.../topology/core_id`；初始化/热插拔（`topology.c:109-114`） | 整数 ID | 标准 sysfs；ACPI PPTT core 节点；DT `cpu-map` 的 cluster 内序号；armstat 读取失败回退 `cpu_id` | **B** | 同一 package 内未必唯一：DT 多 cluster 重复；PPTT 缺 core 层时可能回退到父节点 ID；被错误用作 `-c core`/计数键（见 P0-1） |
| `numa_node`（JSON `node`） | 优先 `/sys/devices/system/cpu/cpuN/nodeM` 符号链接；失败再试 `.../topology/node_id`；再失败 0（`topology.c:50-86,123-135`） | 整数节点 ID | `cpuN/nodeM` 是标准 NUMA sysfs（CONFIG_NUMA/SRAT/DT 时存在）；`topology/node_id` 不是主线 Linux 属性（主线是 `cpuN/nodeM` 链接） | **B** | 失败统一为 0，混淆“未知”与“节点 0”；多节点缺链接时 Node/绘图分组全归 0；无 `-c numa`，不影响 `-c core/package`；`numa_nodes` 只数有 CPU 的节点 |
| `pkg_id`（package 行） | 与 `package` 同源；package 行仅对 `package_id>=0` 生成（`aggregator.c:510-519`） | 整数 ID | 同上 | **B** | `package_id<0` 的 CPU 被完全排除出 package 行；回退 0 时所有 CPU 合为一行；包频/包 Busy 因此可能跨 socket/节点平均 |
| `-c core` | 初始化/热插拔时直接读 `topology/core_id` 与 `physical_package_id`，按 `(package, core)` 去重选首个在线 CPU（`cpu_inventory.c:561-629`） | 每物理核一个代表 CPU | 需要两文件可读；读取失败硬失败 `cpu.keyword_topology`；`-1` 按 `cpu_id`/`0` 处理 | **C** | 不读 `cluster_id`/`thread_siblings_list`：DT 多 cluster 时漏选整簇；`-1`/读取失败时与采样回退不一致；Kunpeng ACPI 通常正常 |
| `-c package` | 同一函数，按 `package_id` 去重（`cpu_inventory.c:599-613`） | 每 package 一个代表 CPU | 同上；`-1` 按 0 处理 | **B** | 正常 PPTT/DT socket 时符合语义；`-1` 被并入 package 0，与 package 行（跳过 `<0`）不一致；`package_id=0` 回退时只选 1 个 CPU；不区分 socket/die/节点 |

### 1.2 频率与配置

| 字段 | 实际来源与计算 | 单位/采样 | 标准接口与 ARM64/Kunpeng 可用性 | 判定 | 关键限制 |
|---|---|---|---|---|---|
| `freq_mhz`（CPU `freq`） | `cpuN/cpufreq/cpuinfo_cur_freq`（symlink 到 policy）；被选中时每区间每 CPU 读取；kHz/1000（`cpufreq.c:357-383`；`aggregator.c:135-145`；`formatter_values.c:60-70`） | MHz；当前点采样，非区间平均 | 标准 sysfs，但仅驱动提供 `.get` 时创建；ARM64 常见驱动（cpufreq-dt/scmi/qcom-hw/cppc）多有 `.get`；部分 HiSilicon/Kunpeng 平台的 cppc `.get` 是 desired-perf workaround；无 `scaling_cur_freq` 回退 | **B** | 无 `.get` 或临时失败时不可用；不同驱动 `.get` 语义不同（CCF 实际时钟 vs CPPC desired/delivered）；无范围/合理性校验；每 CPU 每区间读一次可能较贵 |
| `min_freq_mhz`（CPU `min`） | `cpuN/cpufreq/scaling_min_freq`；被选中时慢速层点采样，per-policy 共享（`cpufreq.c:385-422`；`sample_cache.c:356-408`） | kHz/1000 → MHz；配置点采样 | 标准 per-policy sysfs；有 cpufreq policy 通常存在 | **A** | 是策略限值，不是硬件能力（`cpuinfo_min_freq` 未读）；慢速层可旧至 2×sweep/2×区间（默认约 10 s）；文档已说明 |
| `max_freq_mhz`（CPU `max`） | `.../scaling_max_freq`；同上 | kHz/1000 → MHz | 同上 | **A** | 同 `min`；boost 关闭时可能被压到 nominal，不能当硬件最大频率 |
| `governor` | `.../scaling_governor`；被选中时慢速层字符串，per-policy 共享（`cpufreq.c:424-446`） | 字符串 | 标准 sysfs；有 policy 通常存在 | **A** | 慢速缓存；名字长度截断到 32 字节（实际 governor 名较短）；不表示调频效果 |
| `boost` | 先 `cpuN/cpufreq/boost`（新内核 per-policy），失败再 `/sys/devices/system/cpu/cpufreq/boost`；被选中时慢速层布尔（`cpufreq.c:448-480`） | 0/1；无文件 → 不可用（-1） | 标准文件但驱动可选：cpufreq-dt 仅 boost OPP 时创建；qcom-hw 有 boost 频率时；cppc 始终有 `set_boost`，可能创建文件但硬件不支持；老内核只有 global | **B** | 只表示 boost 开关状态，不表示“支持 boost”；Kunpeng 920 可能读出 0 而非不可用；无通用 ARM64 替代源；probe 不报 boost 能力（见 P1-4） |
| `summary_freq_mhz`（SUM `freq`） | 无独立源；对有效 CPU `freq_mhz` 点采样做等权平均（`aggregator.c:124-149`；`formatter_record.c:140`） | MHz；有效样本均值 | 派生字段；依赖 `freq_mhz` | **B** | 不是区间平均/忙时频率；部分 CPU 无效时只平均有效子集，可能偏置；异构大小核的均值不是单一运行频率；文档已声明点采样与均值 |
| `pkg_freq_mhz`（package `Freq`） | 包内有效 CPU `freq_mhz` 点采样均值（`aggregator.c:568-611`） | MHz；有效样本均值 | 派生字段；依赖 `freq_mhz` 与 package 映射 | **B** | 同 `summary_freq_mhz`；package 回退 0 时跨 socket 平均；`package_id<0` 的 CPU 不进入 package 行 |

### 1.3 cpuidle / LPI

| 字段 | 实际来源与计算 | 单位/采样 | 标准接口与 ARM64/Kunpeng 可用性 | 判定 | 关键限制 |
|---|---|---|---|---|---|
| `idle_state0..7`（CPU `lpi0..7`） | `cpuN/cpuidle/stateN/time`；累计 counter delta / wall interval ×100（`cpuidle.c:223-290,515-541,543-636`；`idle_display.c:33-50`） | `time` 为 µs（`cpuidle.h:9-17`）；`%`，可 >100 | 标准 cpuidle sysfs（`drivers/cpuidle/sysfs.c` 用 `ktime_to_us`）；ARM64 需 cpuidle 驱动/state 存在；Kunpeng 通常有；无 cpuidle 时隐藏 | **B** | 状态退出才结算（`drivers/cpuidle/cpuidle.c` 在 enter 返回后累加），长空闲可先 0 后 >100；无 100% 上限是设计且已文档化；缺/禁用/失败独立不可用；每 CPU 索引语义、无每 CPU 名称输出 |
| `idle_state_usage0..7`（CPU `lpi0_usage..`） | `cpuN/cpuidle/stateN/usage`；累计 entry count delta / 区间秒数（`cpuidle.c:535-541,605-611`） | `/s`；entry rate | 标准 cpuidle sysfs；与 state 同存在条件 | **B** | `usage` 也在退出时递增（文档只写 time 退出结算）；无 100% 概念；每 CPU 索引/名称冲突同 residency；仅 CPU scope，无 SUM |
| `sum_idle_state0..7`（SUM `lpi0..7`） | 无独立源；对每个所选 CPU 的 stateN residency 做等权平均，要求全部 CPU 可用（`formatter_record.c:238-265`；`columns.c:100-110`） | `%`；跨 CPU 均值，可 >100 | 派生字段；依赖每 CPU LPI | **C** | 名称冲突时仍按索引平均，可能混合不同语义 state；只在名称冲突时改通用标签；名称缺失/同名异义不检测；SUM 要求全 CPU（已文档化）；无每 CPU 名称暴露 |
| LPI 名称/标签 | 初始化时读 `stateN/name`；全 CPU 同名则采用，冲突则清空，标签回退 `LPI-N`（`cpuidle.c:463-508`；`columns.c:645-653`；`probe.c:196-208`） | 字符串 | 标准 sysfs name；ARM64 通常有（WFI/LPI-N 等） | **C** | 名称冲突只影响标签，不影响聚合；`--probe`/raw dump 也只给全局名，无法看到各 CPU 真实名称；`strncmp` 32 字节截断后比较，长名可能漏判 |

## 2. 详细发现（按严重度）

### P0-1 ARM64 DT 多 cluster 下 `core_id` 可重复，`-c core`/`cores_per_socket`/`cpus_per_core` 误选与误算

**证据**

- `topology.c:109-114` 只读 `core_id`，`156-192` 的 `compute_cores_per_socket()` 按 package 内不同 `core_id` 计数，`194-217` 的 `compute_cpus_per_core()` 把同 `package_id+core_id` 的 CPU 当作同一物理核的线程。
- `cpu_inventory.c:583-614` 的 `-c core` 同样以 `(package_id, core_id)` 去重；全仓库没有任何 `cluster_id`、`thread_siblings_list`、`core_cpus_list` 读取（grep 无匹配）。
- 主线 ARM64 DT 的 `drivers/base/arch_topology.c` 中，`parse_cluster()` 每个 cluster 从 `core_id=0` 重新计数，`parse_core()` 把 cluster 内序号写入 `cpu_topology[cpu].core_id`；`package_id` 只来自顶层 socket（无 socket 节点时为 0）。典型 RK3399 `cpu-map`（cluster0 4 核、cluster1 2 核、无 socket 节点）会得到 `package_id=0`，`core_id` 序列 `0,1,2,3,0,1`。
- 因而在 RK3399 上：`-c core` 选中 CPU 0-3，漏掉大核 CPU 4-5；`cores_per_socket` 报 4（实际 6）；`cpus_per_core` 报 2（实际 1）；`--probe` 的 `sockets=1/cores_per_socket=4/cpus_per_core=2` 同样是错的。`scripts/plot_cpu.py:367-368` 的绘图 `-c core` 与 `407-408` 的 `--group-by core` 也都用 `("package","core")`，继承同一问题。
- ACPI 侧 `arch/arm64/kernel/topology.c` 的 `parse_acpi_topology()` 用 PPTT core 节点 ID 作为 `core_id`；若 PPTT 缺少 core 层，`find_acpi_cpu_topology(cpu, 1)` 会停在父/根节点（或 CPU 节点）并返回其 ID（`drivers/acpi/pptt.c` 的 level 语义），多个 CPU 可能得到相同 `core_id`，`-c core` 会退化为每 package 只选 1 个 CPU。Kunpeng 正常 PPTT 通常有 core 层，但固件不完整时不能假设。

**判定/建议**：P0（错误选择/错误聚合；Kunpeng ACPI PPTT 正常时不触发，其他 ARM64 DT 上真实存在）。`core_id` 只能当“内核暴露的 core ID”，不能当 package 内唯一物理核键。建议：
1. `-c core` 改用 `topology/thread_siblings_list`（每个 sibling 集合选最小 CPU）或至少把 `cluster_id` 加入键；`thread_siblings_list` 对 SMT 和非 SMT 都给出物理核分组，对 DT cluster 冲突最直接。
2. `cores_per_socket`/`cpus_per_core` 按 `thread_siblings_list` 分组计数；若必须保留 `core_id`，则把 `cluster_id` 纳入分组。
3. 若希望输出仍保留内核 `core_id`，新增 `cluster` 字段（ARM64 有 `topology/cluster_id`）或唯一的 `core_key` 供 `-c core`/绘图分组使用；否则至少把 `core` 语义改成“内核 core_id，不保证全局唯一”。
4. `--probe` 在 `core_id` 于同 package 重复时报警，并输出每 CPU package/cluster/core 映射；增加 DT `cpu-map`（cluster0 core0 + cluster1 core0）fixture 测试。

### P0-2 summary LPI 按索引平均跨 CPU 不同 state；名称冲突只换标签，不阻止混合

**证据**

- `cpuidle.c:475-508` 逐 CPU 读 `stateN/name`；只有同一索引名称不一致时把 `idle_state_names[s][0]` 清空。`columns.c:645-653` 因此回退 `LPI-N`；`probe.c:198-207` 同样回退 `LPI-N`；`formatter_raw.c:150-184` 也只打印全局名。
- `formatter_record.c:250-264` 对每个 `state` 累加各 CPU 的 `compute_idle_state_display()` 结果，再除以 `tracked_count`；聚合路径完全不比较名称，也不检查 `get_idle_state_name(s)` 是否为空。`idle_display.c:13-50` 只按 `(cpu, state index)` 取 `available/disabled/finite` 值。
- 名称缺失的 CPU 在 `cpuidle.c:491-492` 被直接跳过，不参与冲突判定；名称相同但语义不同（例如不同 cluster 复用同名 `LPI-0`）更无法检测。
- 例：CPU0 的 state1 名为 `cpu-sleep`、CPU4 的 state1 名为 `cluster-sleep`（或 `LPI-0` vs `LPI-1`）。代码检测到冲突，标签变成 `LPI-1`，但 SUM `lpi1` 仍是两者 residency 的算术平均；`--probe` 也只会显示 `idle_state_1_name: LPI-1`。用户在输出中看不到这是两个不同状态的混合。

**判定/建议**：P0（错误聚合；Kunpeng 同构 CPU 名称通常一致，异构 ARM64 上真实）。当前“通用标签”只解决了“不要把某一个 CPU 的名字硬贴给所有 CPU”，没有解决“不要把不同状态平均”。建议：
1. SUM 的每个 state 要求所有所选 CPU 的同索引名称一致（且非空）；不一致时该 SUM state 置为不可用（NAN），或改为按名称分组、只对同名 CPU 聚合并输出对应名称。
2. 每 CPU 行保留索引值，但至少提供每 CPU 名称/冲突标记（probe、diagnostics、raw dump，必要时 interval 导出）；通用 `LPI-N` 标签旁标注 `mixed`/`index-only`。
3. 文档/list 明确：SUM LPI 是“同索引同名称”的跨 CPU 均值；名称冲突时行为；同名异义无法检测，名称是唯一跨 CPU 语义键。
4. 增加名称冲突、名称缺失、同名异义的 fixture 测试；`ARMSTAT_REQUIRE_CPUIDLE` 增加名称一致性检查。

### P1-1 `Freq` 只读 `cpuinfo_cur_freq`，无 `scaling_cur_freq` 回退；probe `source` 只报 cpuinfo/none

**证据**

- `cpufreq.c:371-379` 只打开 `cpufreq/cpuinfo_cur_freq`；`read_cpu_freq()` 无第二条源路径。`cpufreq.c:347-352` 的 probe 同时检查 `cpuinfo_cur_freq` 和 `scaling_cur_freq` 是否存在，但只记录可用性。
- `probe.c:349-353`：`freq_source = cpuinfo_cur_freq_available ? "cpuinfo_cur_freq" : "none"`。`get_cpufreq_probe_info()` 只看 `tracked_idx 0`（`cpufreq.c:334-336`），且用 `sysfs_path_exists()`（`access(R_OK)`）而非实际解析。
- 文档已明确：`docs/REFERENCE.md:138,928-930`、`docs/REFERENCE.zh-CN.md:121,764-766`、`README.md:874-875`、`README.zh-CN.md:739-740` 都写“当前 Freq 只读 cpuinfo_cur_freq，scaling_cur_freq 仅报告可用性、不是回退”。因此这是**已声明限制**，不是未文档化 bug；但仍有可用性与语义代价。
- 内核 v6.6 `drivers/cpufreq/cpufreq.c`：`cpuinfo_cur_freq` 只在 `cpufreq_driver->get` 存在时创建，`show_cpuinfo_cur_freq()` 调 `__cpufreq_get()`（驱动 `.get`，可能较贵/失败/返回 `<unknown>`）；`scaling_cur_freq` 总是创建，先试 `arch_freq_get_on_cpu()`，ARM64 v6.6 的弱实现返回 0，之后对非 setpolicy 驱动取 `policy->cur`（最后一次请求/已知频率，软件视图）。
- ARM64 常见驱动：`cpufreq-dt` `.get = cpufreq_generic_get`（`clk_get_rate(policy->clk)/1000`，实际 CCF 时钟）、`scmi-cpufreq`/`qcom-cpufreq-hw`/`mediatek-cpufreq-hw`/`cppc_cpufreq` 都有 `.get`；因此 Kunpeng/多数 ARM64 平台上 `cpuinfo_cur_freq` 通常存在。但部分 HiSilicon/Kunpeng 平台的 `cppc_cpufreq` 把 `.get` 换成 `hisi_cppc_cpufreq_get_rate()`，读的是 CPPC `desired_perf` 换算值，不是独立硬件实测；这进一步说明 `cpuinfo_cur_freq` 在不同驱动上语义不同。
- 较新内核（Linux 6.15+）在支持 AMUv1 的 ARM64 上新增可选 `cpuinfo_avg_freq`（基于 AMU 的 tick 平均频率），armstat 未读取；Kunpeng 920 等较旧 ARMv8.2 平台通常不具备 AMUv1，不能依赖。
- 目标测试 `ARMSTAT_REQUIRE_FREQ` 要求 summary 正值且每个所选 CPU 至少一个正值（`docs/REFERENCE.md:1585-1598`；`tests/test_target_arm64.sh:1328-1340`）；在仅有 `scaling_cur_freq` 的驱动/环境下会直接失败。

**判定/建议**：P1（典型 ARM64 上可用性/可操作性缺口；不产生错误数值，且文档已声明）。建议：
1. 实现回退链 `cpuinfo_cur_freq` → `scaling_cur_freq`（可再加 `cpuinfo_avg_freq`，仅当存在且平台支持 AMU 时优先/备选），并按 CPU 记录实际使用的 source；`Freq` 字段仍为当前值，但在 `--probe`/`--list`/诊断中暴露 source，避免把 software `policy->cur` 当作硬件实测。
2. `probe` 不要只报 `source=cpuinfo_cur_freq|none`：至少区分“cpuinfo 可用”“仅 scaling 可用”“两者皆无”，并说明 monitor 实际使用哪一个；检查范围至少覆盖每个 policy 或所有 selected CPU，而不是仅 CPU0。
3. 若坚持只读 cpuinfo，则 probe 文本/JSON 和 man 应明确“scaling 可用但不使用”，并在 `ARMSTAT_REQUIRE_FREQ` 失败时给出“可能只有 scaling_cur_freq”的提示；更新 FD 预算/目标资源公式（当前只预算 cpuinfo 路径）。
4. 文档说明 `cpuinfo_cur_freq` 与 `scaling_cur_freq` 的语义差异、ARM64 常见驱动差异、以及 `cpuinfo_avg_freq` 的可用性；不要宣称 `Freq` 是硬件实测频率。

### P1-2 拓扑回退与 `-1` 哨兵语义不一致：package 行缺失、`-c package` 与 package 行不一致、probe 拓扑计数为 0

**证据（补充核查点 1 的确认）**

- `topology.c:113-121` 只在 `sysfs_read_int_checked()` 返回 `<0`（打开/解析失败）时回退 `core_id=cpu_id`、`package_id=0`。`sysfs_read_int_checked()` 允许负整数（`sysfs_util.c:178-197,236-259`），所以文件内容为 `-1` 时读取成功，`cpu->core_id`/`package_id` 保留 `-1`。
- `cpu_inventory.c:593-597` 对 `core_id<0` 回退 `cpu_id`、对 `package_id<0` 回退 0；注释声称“Match topology.c fallbacks for kernels exposing -1 sentinels”，但 `topology.c` 对 `-1` 并不回退，注释与实现不符。
- `aggregator.c:510-519` 在构建 package 映射时 `if (package_id < 0) continue;`，因此 `package_id=-1` 的 CPU 不进入任何 package 行；若全部为 `-1`，`package_map_count=0`，`stats->package_count=0`，所有 package 行消失。
- `topology.c:138-154` 的 `compute_socket_count()` 和 `156-192` 的 `compute_cores_per_socket()` 都跳过 `package_id<0`，全部为 `-1` 时 `sockets=0`、`cores_per_socket=0`。`194-217` 的 `compute_cpus_per_core()` 不跳过负值：若 `package_id` 和 `core_id` 都为 `-1`，所有 present CPU 互为 peer，`cpus_per_core` 变成 present CPU 数；若仅 package 为 `-1`、core 唯一，则为 1。
- `-c package` 把 `-1` 当 0（`cpu_inventory.c:596-597`），只选第一个在线 CPU；而 package 行对 `-1` 完全跳过。于是 `-c package` 选出的代表 CPU 可能没有对应 package 行；若同时存在真实 package 0，`-1` 组会被并入 0，可能漏选。
- `-c core` 把 `core_id<0` 当 `cpu_id`、`package_id<0` 当 0，会选择所有 CPU（若 core 唯一）；但输出 `core`/`package` 仍是 `-1`，与选择键不一致。`-c core`/`-c package` 遇到读取失败则直接 `goto fail`（`cpu_inventory.c:586-592,623-628`），而采样路径会回退；同一拓扑在两种路径下行为不同。

**现实触发面（对静态结论的限定）**

- 主线 ARM64 的 `drivers/base/arch_topology.c` 在 CPU online 时调用 `store_cpu_topology()`：若 `package_id == -1`，会填 `core_id = cpuid`、`package_id = cpu_to_node(cpuid)`（通常不是 `-1`，也不是固定 0）。因此正常在线的 ARM64 CPU 通常不会暴露 `-1`；`-1` 更可能出现在 present-but-offline、未执行该回退的厂商内核、解析部分失败，或 `cpu_to_node()` 本身返回 `NUMA_NO_NODE` 时。`-c` 只遍历 online CPU，所以 `-1` 对选择的影响面比静态阅读小。但 sysfs 读取失败（权限/容器/文件缺失）仍会触发 `package_id=0` 回退，此时多 socket 会被合并，`-c package` 只选 1 个 CPU。
- 结论：代码级确认 lead 的三个后果；严重度 P1（条件触发；典型 Kunpeng ACPI 在线 CPU 不触发），但应作为一致性/健壮性修复，而非等触发后再处理。

**建议**

1. 统一“未知”语义：`package_id<0`/`core_id<0` 不应被当作有效 ID 参与 `-c` 或 package 行；要么明确标记 unknown 并让相关字段不可用/失败，要么在读取失败时统一走一个显式 fallback 函数（采样与 `-c` 共用），不要在 `topology.c` 与 `cpu_inventory.c` 各写一套。
2. 若保留 `-1` 作为 unknown，则 `-c package` 不应把 `-1` 并入 0；应把 `-1` 组单列或报错；package 行应显示 unknown 组或明确不可用，而不是静默消失。`probe` 应输出 `topology_fallback_cpus`/`unknown_topology_cpus`，避免 `sockets=0/cores_per_socket=0` 被当成真实拓扑。
3. `-c core/package` 读取失败时是否硬失败可保留（文档已说明需要可读拓扑），但应在 `--probe`/错误信息中说明“采样字段会回退，而 -c 不会”；或让 `-c` 使用与采样相同的 fallback（但 fallback 可能误选，需谨慎）。
4. 文档补充回退规则、`-1` 行为与 `probe` 计数含义；测试增加 `-1`、读取失败、混合有效/`-1` 的 fixture。

### P1-3 ARM64 的 `physical_package_id` 不保证是 socket；`Pkg` 可能是 die/SoC/PPTT 根节点/NUMA 节点

**证据**

- `topology.c:116-121` 注释写“socket/package”；`README.md:232-233`、`man/armstat.8:445-446`、`docs/REFERENCE.md:448` 写“package rows group selected CPUs by physical package ID”；`docs/REFERENCE.md:137` 写 `CPU/Pkg/Core/Node` 是“Real IDs”。这些表述把内核拓扑 ID 当成稳定的 socket/物理核身份。
- 内核 v6.6：ARM64 ACPI 用 `parse_acpi_topology()`；`package_id = find_acpi_cpu_topology_package(cpu)`，该函数沿 PPTT 向上找带 `ACPI_PPTT_PHYSICAL_PACKAGE` 的节点，找不到就返回根节点 ID（`drivers/acpi/pptt.c`）。所以 `package_id` 可以是 socket、SoC、die 或 PPTT 根，取决于固件标注；`core_id = find_acpi_cpu_topology(cpu, 1)`，PPTT 层级不足时会停在父/根节点（或 CPU 节点）并返回其 ID，多个 CPU 可能相同。
- ARM64 DT：`parse_socket()` 读 `socketN` 顶层节点；没有 socket 节点时 `parse_cluster(socket, 0, -1, 0)`，所有 cluster 的 `package_id=0`；`core_id` 是 cluster 内序号（见 P0-1）。若既无 ACPI PPTT 也无 DT `cpu-map`，内核 `store_cpu_topology()` 回退 `package_id = cpu_to_node(cpuid)`、`core_id = cpuid`——此时 armstat 的 `Pkg` 就是 NUMA 节点号，`-c package` 是“每 NUMA 节点一个 CPU”，不是每 socket 一个。
- `cores_per_socket` 的名字暗示 socket，但其实现只是“每 package 内不同 core_id 的最大数量”；package 为 NUMA 节点或 die 时名字与语义不符。`numa_node` 另有回退（P2-2），但 package/core 与 NUMA 的关系在代码中未建模。

**判定/建议**：P1（典型 Kunpeng ACPI PPTT 正常时 package≈socket、core≈core；其他 ARM64 固件/DT 上会误导）。建议：
1. 文档把 `Pkg` 定义为“内核 `physical_package_id`（ACPI PPTT physical package / DT socket / 内核回退 `cpu_to_node` / armstat 回退 0）”，不要承诺 socket；`cores_per_socket` 改称或注明“每 package 的 core 数（按内核 core_id）”。
2. 读取并在 `--probe`/诊断中暴露 `cluster_id`（ARM64 标准 sysfs；`die_id` 在 ARM64 主线通常不存在，不应假设），至少能区分“同 package 不同 cluster”。若新增 interval 字段需按仓库约定同步 schema/list/docs。
3. `--probe` 增加每 CPU `package/core/cluster/node` 与 fallback 标记；当 `package_id` 等于 node ID、`core_id` 等于 package/根节点或同 package core 重复时给出警告。
4. 明确 `-c package` 是“每内核 package ID 一个 CPU”，在 package=NUMA 节点/die 时不是“每 socket 一个 CPU”。

### P1-4 boost 是驱动/固件可选能力；Kunpeng 920 可能“有文件但恒 0”，无文件只是不可用

**证据**

- `cpufreq.c:458-477` 先读 `cpuN/cpufreq/boost`（per-policy），失败再读 `/sys/devices/system/cpu/cpufreq/boost`（global）；只接受 `0/1`。`sample_cache.c:395-401` 只在慢速刷新时读，失败保留 `-1`（不可用）。`columns.c:315-318` 的字段语义是“Whether cpufreq boost is enabled (1 = enabled, 0 = disabled)”，availability 只要求“可读的 per-CPU 或 global boost 文件”。
- 内核 v6.6：per-policy boost 文件在 `cpufreq_driver->set_boost` 存在时创建（主线 per-policy boost 从 v6.6 起；更早内核只有 global）；global boost 文件也在 `cpufreq_boost_supported()`（即 `set_boost` 非空）时创建。`cppc_cpufreq` 始终定义 `.set_boost = cppc_cpufreq_set_boost`，因此即使 `boost_supported` 为 false（`highest_perf <= nominal_perf`），global/per-policy boost 文件仍可能存在，`show` 返回 `boost_enabled=0`。
- `cpufreq-dt` 只有在 `policy_has_boost_freq(policy)` 时才调用 `cpufreq_enable_boost_support()`（设置 `set_boost` 并创建 boost 文件），因此没有 boost OPP 的 ARM64 DT 平台通常没有 boost 文件；`qcom-cpufreq-hw` 类似（有 boost 频率时）。
- Kunpeng 920：公开的 openEuler LTP 记录明确写“Kunpeng920 arm64 服务器硬件不支持 CPU 超频（boost）”，在 BIOS efficient/`cppc_cpufreq` 下操作 `/sys/devices/system/cpu/cpufreq/boost` 不能使能 boost，因为硬件不支持（见附录链接）。因此 armstat 在 Kunpeng 920 + cppc 上可能读到 0 并输出 `Boost=0`，而不是不可用。
- 没有 boost 文件时：`read_cpu_boost()` 返回 -1，`snapshot.freqs[i].boost=-1`，getter 返回 -1，格式化输出为 `-`/`null`，不会伪造 0；这是正确的不可用路径。per-CPU/global 的选择与 policy 共享（`sample_cache.c:370-400`）也合理：per-policy boost 按 policy 共享，global 对所有 policy 相同。

**判定/建议**：P1（典型 Kunpeng 920 上可能把“不支持”读成“未使能”；数值 0 本身可辩护，问题是能力/使能混淆）。建议：
1. 把字段语义收窄为“cpufreq boost 开关是否使能”，文档/man/list 明确：0 只表示未使能，不证明支持；无文件才表示该驱动/平台未暴露 boost 控制。
2. `--probe` 增加 boost 文件存在性/来源（per-policy vs global），若可行再报告能力（如 `scaling_boost_freq` 是否存在、`cpuinfo_max_freq` 与 `scaling_max_freq` 的关系；注意 cppc 下这些也不完全可靠）。不要在没有通用源时伪造 `boost_supported`。
3. 对 Kunpeng 920 这类已知无 boost 的目标，文档给出“Boost=0 不代表支持”的说明；若字段用于部署判定，建议改成可选/明确标注“driver-specific”。
4. 替代源评估：`scaling_boost_freq` 只在部分驱动存在（cpufreq-dt/qcom-hw 等），`cppc` 通常没有；`cpuinfo_max_freq`/`scaling_max_freq` 可间接观察 boost 关闭时的上限变化，但受 thermal/用户策略影响，不能作为通用能力位。结论：**没有通用 ARM64 替代源，最佳做法是收窄语义 + probe 暴露来源/能力**。

### P2-1 `summary_freq_mhz`/`pkg_freq_mhz` 是有效点样本均值，不是区间平均；部分有效/异构时含义有限

**证据**：`aggregator.c:124-149` 只累加 `cur_freq_valid && cur_freq != 0` 的 CPU，除以 `valid_cpus`；`aggregator.c:568-611` 包内同理，除以 `freq_count`；`formatter_values.c:60-72` 只按 validity 返回；`columns.c:201-204,219-222` 与 `docs/REFERENCE.md:156-158` 已明确“point samples, not interval average / busy frequency”。`README.md:273-274` 也说明 `Freq` 是点采样。

**问题**：当部分 CPU 的 `cpuinfo_cur_freq` 失败时，SUM/package 均值只覆盖有效子集，可能偏向某类核（例如小核 `.get` 成功、大核失败）；异构 big.LITTLE 的均值也不是“系统运行频率”。文档说“有效样本均值”，但没有提示偏置/异构含义；`--probe` 只报 CPU0 的 source，不能提前发现部分 CPU 不可用。

**判定/建议**：P2（语义已文档化，但需补充限制与可观测性）。建议：list/REFERENCE 增加“valid sample count / total selected CPUs”说明；`--probe` 或诊断输出每 CPU `freq` 可用性与 source；若需要系统频率，考虑按 policy/核型分组或额外字段，而不是一个 SUM 均值；测试覆盖部分 CPU 无效时均值只含有效样本。

### P2-2 `numa_node` 回退 0、非标准 `topology/node_id`、`numa_nodes` 只数有 CPU 的节点

**证据**：`topology.c:50-86` 扫描 `cpuN/nodeM` 链接；`123-132` 回退 `.../topology/node_id`；`134-135` 失败置 0。主线 Linux 的 NUMA sysfs 是 `cpuN/nodeM` 符号链接（`drivers/base/node.c:register_cpu_under_node()`），`topology/node_id` 不是 `drivers/base/topology.c` 的默认属性；该回退在主线基本是死代码（厂商内核可能有）。`topology.c:219-235` 的 `numa_nodes` 只统计 present CPU 上出现的节点 ID；`probe.c:173-176` 直接上报。

**问题**：多节点系统若 `nodeM` 链接缺失/部分缺失，失败 CPU 被归到 node 0，`Node` 字段与绘图 `--group-by node` 误聚合；`numa_nodes` 只数有 present CPU 的节点，存在无 CPU 的 memory-only 节点时可能少于 `/sys/devices/system/node/` 中的总节点数（Kunpeng 上 CPU NUMA 与 memory NUMA 数量也可能不同），`--probe` 未说明是“CPU 关联节点数”。无 `-c numa`，不影响 `-c core/package`；但会影响 `Node` 输出与按 node 分组。

**判定/建议**：P2（标准链接存在时正确；缺链接/多节点时误导）。建议：删除或明确标注 `topology/node_id` 为非标准兜底；区分 unknown 与 node 0（或至少在 probe 报 `numa_fallback_cpus`）；`numa_nodes` 改名为/说明为“含 present CPU 的节点数”；文档说明 `nodeM` 来源与 CONFIG_NUMA 依赖；测试覆盖无 NUMA、部分链接缺失、多节点。

### P2-3 `--probe`/`--list` 元数据缺口与措辞

**证据与问题**

- `get_cpufreq_probe_info()` 只看 `tracked_idx 0`（`cpufreq.c:334-336`），用 `access(R_OK)` 判存在（`cpufreq.c:347-352`），不实际读值；若 CPU0 有 `cpuinfo_cur_freq` 但其他 CPU 无，probe 仍报 `source: cpuinfo_cur_freq`；若文件存在但内容 `<unknown>`/驱动返回错误，probe 仍报可用。README 已声明 probe 只检查首个所选 CPU 的 cycles/events、不验证每 CPU 可用性（`README.md:872-874`），但 cpufreq 的同一限制未在 probe 文档中明说。
- `--probe` 不报告 `min_freq_mhz`/`max_freq_mhz`/`governor`/`boost` 的可用性、source、per-policy 差异；不报告每 CPU package/core/cluster/node 与 fallback；`sockets`/`cores_per_socket`/`cpus_per_core` 在 P0-1/P1-2/P1-3 场景下会是错误值但无标记，且这些计数按 present（含 offline）而非 online/selected 计算，probe 文档未说明；`idle_states` 是各 CPU 最大 state 数（`get_global_idle_state_count()`），不是每 CPU 的 state 计数，probe 文档未说明；`idle_state_N_name` 在名称冲突时显示 `LPI-N`，与 REFERENCE 中“内核未提供名称时使用 LPI-N”的措辞不完全一致（`docs/REFERENCE.md:918-919`）；无名称冲突标记/每 CPU 名称。
- `--list`：`package`/`core`/`numa_node` 的 availability 为 null（`columns.c:290-298`），未说明拓扑回退/语义；`sum_idle_stateN` 的 availability 只写“missing or failed”（`columns.c:107-108`），未写 disabled 也会不可用、名称冲突/索引对齐；LPI 字段描述未写“时间退出结算/无 100% 上限/可混合”等（REFERENCE 已写，但 list 自身不完整）；`boost` 未区分能力/使能；`freq_mhz` 描述准确写 cpuinfo_cur_freq，`summary_freq_mhz`/`pkg_freq_mhz` 写 point samples（准确）。
- `--list` notes 未涉及拓扑回退、LPI 名称冲突；probe JSON schema 无相关字段（`schemas/armstat-probe-v2.schema.json`）。

**判定/建议**：P2（元数据/可观测性）。建议增加 probe 字段：每 CPU/每 policy 的 cpufreq source 与可用性、config/boost 可用性、拓扑 fallback/cluster 信息、idle 名称冲突与每 CPU 名称；`--list` 的 availability 补充 disabled/名称冲突/回退语义；同步 `schemas/armstat-probe-v2.schema.json`、list v2 schema、`--help`、文档与目标测试（若改 schema 需按仓库约定评估版本）。

### P2-4 fixture 测试能证明什么、不能证明什么

**证据**

| 测试 | 实际覆盖 | 能证明 | 不能证明/未覆盖 |
|---|---|---|---|
| `tests/test_cpuidle_cache.c` | 包含真实 `cpuidle.c`，临时 sysfs 树，2 CPU × 16 state，所有 state 都命名 `LPI`（`210-218`）；测 count/caching/backoff/state15（`250-295`） | 状态发现、FD 缓存、缺失 time 回退、usage/time 独立、计数/百分比公式 | 名称冲突（全同名）、不同 state 数、disabled、>100%、summary 聚合、每 CPU 名称 |
| `tests/test_core_logic.c` | `test_idle_states_are_independent()`（138-180）、`test_cpuidle_interval_delta_helpers()`（184-200） | 不重分配、disabled/无效→NAN、200% 保留、零/回退/重置→NAN | 跨 CPU 名称/索引、summary 混合、每 CPU 名称 |
| `tests/test_runtime_smoke.c` | `test_lpi_records_preserve_independent_states()`（3790-3885）合成 2 CPU/2 state，断言 SUM 均值、缺失/disabled→NAN、>100% 保留 | 记录构建、SUM 要求全 CPU、序列化保留 >100 | 名称（测试未设置 name）、名称冲突、真实 cpuidle sysfs |
| `tests/test_sample_collection.c` | 慢速层依赖/共享/新鲜度/失败恢复（312-419）；mocks `read_cpu_freq`/minmax/governor/boost（20-120） | 字段选择只读所需源、per-policy 共享、5s/10s 过期、失败不可用 | 真实 cpufreq sysfs 路径、`cpuinfo_cur_freq` 可用性/语义、boost 能力、DT 拓扑 |
| `tests/test_cpu_inventory.c` | 范围/关键字解析（269-327）；仅验证 `core`/`package` 解析期接受，明确不调用 `init_cpu_inventory` | 解析规则、混合错误、延迟解析 | `-c core/package` 真实 sysfs 解析、cluster-local core_id、-1/回退 |
| `tests/test_probe_output.c` | 手工填 `probe_report` 后测文本/JSON 渲染（89-112, 280-322） | probe 字段输出格式、source 字符串渲染 | `get_cpufreq_probe_info()` 真实判断、scaling-only、每 CPU 可用性、拓扑计数 |
| `tests/test_target_arm64.sh` | 真实 sysfs 检查拓扑（1704-1746）；按 `(package, core)` 计算期望并 `-c core/package` 对比；拓扑不可读则跳过；`ARMSTAT_REQUIRE_FREQ` 检查每 CPU 正值（1328-1340）；probe source 只允许 cpuinfo/none（682-695） | 真实 ARM64 上关键字选择、JSON 契约、probe 一致性、LPI 需求检查 | DT cluster-local core_id（用同一错误键计算期望，会“通过”）；-1/回退；scaling-only；名称冲突；boost 0/不支持；每 CPU 名称 |

**结论**：fixture 测试主要证明公式、状态机、缓存/预算和渲染；target 测试证明目标硬件上能跑通，但它的拓扑期望与实现共用 `(package, core)` 键，且拓扑不可读时跳过，因此无法发现 P0-1；`ARMSTAT_REQUIRE_FREQ` 只接受 cpuinfo 正值，无法验证 scaling 回退（因为未实现）；`ARMSTAT_REQUIRE_CPUIDLE` 的名称检查只要求 `idle_state_N_name` 非空，名称冲突回退 `LPI-N` 也能通过。建议补：DT `cpu-map` fixture（同 package 两个 cluster、core_id 0 重复）、-1/读取失败/混合 package、`thread_siblings_list` SMT/非 SMT、scaling-only、LPI 名称冲突/不同 state 数/disabled、cppc boost 文件存在但 0 的 probe 用例；target 测试改用 sibling/cluster 键并在跳过时明确记录原因。

### P2-5 慢速配置层与 `cpuinfo_cur_freq` 每区间读取的时效/开销

**证据**：`sample_cache.c:330-470,472-477,911-924`：min/max/governor/boost 以 5 s 为目标 sweep，`slow_expiry_us` 默认 2×sweep（10 s），长区间取 2×interval；值来自上次成功读取，失败/策略替换按 generation 失效；`sample_cache.c:534-593` 每区间拷贝。`cpufreq.c:371-379` 每 CPU 每区间读 `cpuinfo_cur_freq`；`cpufreq.c:204-217`/`sample_cache.c:102-133` 有 FD 预算。`docs/REFERENCE.md:99-115` 已说明慢速层与过期规则。

**问题**：配置字段是慢变量，点采样+10 s 过期通常合理；但 `scaling_min_freq`/`scaling_max_freq` 可能被 thermal/governor/用户快速改变，值可旧至 10 s；`cpuinfo_cur_freq` 每 CPU 每区间读，在 cppc/hisi `.get` 等路径上可能触发寄存器/ACPI 操作，开销与扰动未在文档中量化。`Freq` 作为“当前值”在读取时刻上也不与 Busy/PMU 严格同步。

**判定/建议**：P2（文档/性能）。建议：在 REFERENCE/list 说明配置字段的最大陈旧窗口与 `Freq` 的读取时刻；评估按 policy 共享 `cpuinfo_cur_freq`（同 policy 所有 CPU 同频时）或优先 `cpuinfo_avg_freq` 降低开销；若保留每 CPU 读取，记录/诊断每区间耗时；不要把这些字段描述为区间平均。

## 3. 文档、`--list`/`--probe` 与测试一致性

### 3.1 文档

- **一致/准确**：`docs/REFERENCE.md:138-140,147` 的源/公式表与代码一致；`docs/REFERENCE.md:928-930`（中文 `764-766`）、`README.md:874-875`（中文 `739-740`）明确 `Freq` 只读 `cpuinfo_cur_freq`、scaling 仅可用性；`docs/REFERENCE.md:197-208`、`README.md:298-305`、`man/armstat.8:552-562` 对 LPI 无残差、无 100% 上限、退出结算、SUM 全 CPU 的说明与实现/测试一致；`docs/REFERENCE.md:99-115` 对慢速层/过期的说明与 `sample_cache.c` 一致；`docs/REFERENCE.md:528-530`、`README.md:846-851`、`man/armstat.8:373-379` 对 `-c core/package` 需要可读拓扑、失败 `cpu.keyword_topology` 的说明与 `cpu_inventory.c` 一致。未发现“文档写 A、代码做 B”的已声明核心语义冲突（P1-1 是已声明限制）。
- **不足/过强表述**：
  1. `docs/REFERENCE.md:137` 称 `CPU/Pkg/Core/Node` 为“Real IDs”，`README.md:232-233`/`man:445-446` 称 package 行为“physical package ID”；在回退/-1/DT 多 cluster/PPTT 缺层时并不成立，且未说明回退规则。
  2. 未说明 ARM64 DT `core_id` 是 cluster 内序号、ACPI PPTT 的 package/core 语义、内核 `store_cpu_topology()` 的 `core_id=cpuid/package_id=cpu_to_node` 回退；未说明 `-c core` 与采样回退不一致。
  3. 未说明 boost 的 0 可能是“驱动暴露了文件但硬件不支持”；未说明 per-policy boost 仅较新内核、cppc 与 cpufreq-dt 的差异；`man` 未提 `scaling_cur_freq` 可用但不使用。
  4. 未说明 LPI 名称冲突时 SUM 仍按索引平均、每 CPU 名称不可见；`docs/REFERENCE.md:918-919` 的“内核未提供名称时使用 LPI-N”漏了“名称冲突时也用 LPI-N”。
  5. 未定义 `--probe numa_nodes` 是“含 present CPU 的节点数”；未说明 `Node` 的 `nodeM` 来源/回退 0。
  6. `man/armstat.8` 的 `Freq` 只写 cpuinfo_cur_freq，未写 scaling 可用性/不回退；`--list` 的 availability/description 未覆盖 disabled/名称冲突/回退（见 P2-3）。
- **中英文一致性**：REFERENCE 与 REFERENCE.zh-CN、README 与 README.zh-CN 在上述已声明语义上一致；缺口也基本对称。

### 3.2 `--list`/`--probe` 元数据

- `--list` 的 `freq_mhz`/`summary_freq_mhz`/`pkg_freq_mhz` 描述准确（`columns.c:201-204,219-222,299-302`）；`min/max/governor` 准确；`boost` 描述“是否使能”准确但 availability 未说明“0 不等于支持”；拓扑字段 availability 为 null；`sum_idle_stateN` availability 漏 disabled/名称冲突；LPI 描述未含延迟结算/无上限（REFERENCE 有）。
- `--probe` 的 cpufreq source 语义与文档一致（cpuinfo/none），但只检查首个所选 CPU、只判存在不判可读值、无 config/boost/每 CPU 拓扑/名称冲突；`idle_state_N_name` 在冲突时回退 `LPI-N`；`sockets/cores_per_socket/cpus_per_core` 在 P0-1/P1-2/P1-3 下可能错误且无 fallback 标记；`numa_nodes` 只数 CPU 节点。README 已说明 probe 只检查首个 CPU 的 PMU 事件/不验证每 CPU 可用性（`README.md:872-874`），但 cpufreq 的同一限制未在 probe 文档中明说。
- 结论：元数据没有与实现“相反”的硬矛盾，但覆盖不足，用户无法从 probe 区分“真实拓扑/回退”“cpuinfo 可用/仅 scaling 可用”“boost 使能/不支持”“LPI 同名/异名”。

### 3.3 测试（摘要，详见 P2-4）

- 已证明：LPI 公式/零增量/回退/无上限/disabled/独立不可用、SUM 均值与全 CPU 要求、慢速层调度与共享、策略身份替换、cpuidle 缓存/退避、-c 关键字解析、probe/list/JSON 渲染、目标机基本一致性。
- 未证明：真实 cpufreq sysfs 读取与回退、DT cluster-local core_id、-1/读取失败/混合拓扑、LPI 名称冲突/每 CPU 名称、boost 能力/0、scaling-only、probe 首个 CPU 局限；target 测试的期望计算与实现共用错误键，且拓扑不可读时跳过。

## 4. 建议清单

### P0（先修正确性）

1. **物理核键改为 sibling/cluster 感知**：`-c core`、`cores_per_socket`、`cpus_per_core`、绘图 `-c core` 统一使用 `topology/thread_siblings_list`（或 `cluster_id` + `core_id`）；新增 cluster/唯一 core key 或明确 `core` 仅内核 ID；补 DT cluster 冲突 fixture。
2. **SUM LPI 名称对齐**：同索引名称不一致/缺失时 SUM 置不可用，或按名称分组聚合；每 CPU 名称/冲突标记进入 probe/诊断/raw；补名称冲突测试；更新文档/list。

### P1（典型 ARM64/Kunpeng 的可用性/误导）

3. **`Freq` 回退与 source 元数据**：实现 `cpuinfo_cur_freq` → `scaling_cur_freq`（可选 `cpuinfo_avg_freq`）回退并记录每 CPU source；probe 区分可用性/实际使用；更新 FD 预算、文档、man、测试。
4. **统一拓扑未知/回退语义**：`topology.c` 与 `cpu_inventory.c` 共用 helper；`-1` 不得静默当作有效 ID；package 行与 `-c package` 对 `-1`/读取失败一致；probe 报 fallback/unknown CPU 数；文档说明。
5. **明确 `Pkg`/`Core` 的 ARM64 语义**：文档不再承诺 socket/Real IDs；读取并暴露 `cluster_id`；probe 报每 CPU 映射与可疑重复；`cores_per_socket` 更名或加限定。
6. **boost 语义收窄**：字段/文档明确“开关使能”而非“能力”；probe 报 boost 文件来源/能力（可行时）；Kunpeng 920 文档说明 `Boost=0` 不代表支持；不伪造替代能力位。

### P2（文档/元数据/测试/性能）

7. summary/package 频率：补充有效样本数、异构/部分无效偏置说明；probe/诊断输出每 CPU freq 可用性。
8. `numa_node`：移除/标注非标准 `topology/node_id`；区分 unknown 与 node 0；`numa_nodes` 定义；文档说明 `nodeM` 来源与 CPU-only 节点计数。
9. `--probe`/`--list` 元数据：增加 per-policy/per-CPU cpufreq source、config/boost 可用性、拓扑映射/回退、LPI 名称冲突/每 CPU 名称；list availability 补 disabled/名称冲突/回退；同步 schema/list/docs。
10. 测试：DT `cpu-map`（cluster0/cluster1 同 core_id）、SMT/non-SMT sibling、-1/读取失败/混合 package、scaling-only、LPI 名称冲突/不同 state 数/disabled、cppc boost 0；target 测试改用 sibling 键并在跳过时说明。
11. 文档/man：补充 ARM64 拓扑语义/回退、boost 能力、LPI 名称冲突、`numa_nodes`、man 的 scaling 不回退说明；修正“Real IDs”“physical package ID”措辞。
12. 时效/开销：文档说明配置字段最大陈旧窗口与 `Freq` 读取时刻；评估按 policy 共享 `cpuinfo_cur_freq` 或使用 `cpuinfo_avg_freq`；诊断记录耗时。

## 附录：主要内核接口核对（Linux v6.6，除非另注）

- cpufreq 当前频率/boost 属性：`drivers/cpufreq/cpufreq.c`（`show_scaling_cur_freq`、`show_cpuinfo_cur_freq`、`cpufreq_add_dev_interface` 中 `cpuinfo_cur_freq` 仅 `.get` 时创建、`scaling_cur_freq` 总创建、boost 文件创建条件）<https://github.com/torvalds/linux/blob/v6.6/drivers/cpufreq/cpufreq.c>；`cppc_cpufreq.c` 的 `hisi_cppc_cpufreq_get_rate()`/`set_boost` <https://github.com/torvalds/linux/blob/v6.6/drivers/cpufreq/cppc_cpufreq.c>；`cpufreq-dt.c` 的 boost OPP 条件 <https://github.com/torvalds/linux/blob/v6.6/drivers/cpufreq/cpufreq-dt.c>。
- ARM64 拓扑：`drivers/base/arch_topology.c`（`parse_core`/`parse_cluster` 的 cluster 内 core_id、`store_cpu_topology` 的 `core_id=cpuid/package_id=cpu_to_node` 回退、`parse_socket`）<https://github.com/torvalds/linux/blob/v6.6/drivers/base/arch_topology.c>；`arch/arm64/kernel/topology.c`（`parse_acpi_topology`）<https://github.com/torvalds/linux/blob/v6.6/arch/arm64/kernel/topology.c>；`drivers/acpi/pptt.c`（`find_acpi_cpu_topology_package` 的 PHYSICAL_PACKAGE/root 语义）<https://github.com/torvalds/linux/blob/v6.6/drivers/acpi/pptt.c>；`drivers/base/topology.c`（sysfs 属性，无 `node_id`）<https://github.com/torvalds/linux/blob/v6.6/drivers/base/topology.c>；`drivers/base/node.c`（`register_cpu_under_node` 创建 `cpuN/nodeM`）<https://github.com/torvalds/linux/blob/v6.6/drivers/base/node.c>。
- cpuidle：`drivers/cpuidle/sysfs.c`（`show_state_time` 用 `ktime_to_us`，`usage` 为 ull）<https://github.com/torvalds/linux/blob/v6.6/drivers/cpuidle/sysfs.c>；`drivers/cpuidle/cpuidle.c`（enter 返回后累加 `time_ns`/`usage`）<https://github.com/torvalds/linux/blob/v6.6/drivers/cpuidle/cpuidle.c>。
- per-policy boost：v6.6 已有 `local_boost`；LKML 补丁 “cpufreq: Support per-policy performance boost” <https://lkml.org/lkml/2023/8/22/608>。
- Kunpeng 920 boost 不支持：openEuler LTP 记录 <https://gitee.com/openeuler/kernel/issues/I493GF>（“Kunpeng920 arm64 服务器硬件不支持 CPU 超频（boost）”，cppc 下写 boost 文件无效）。
- ARM64 DT core_id 跨 cluster 重复的实例：scx 修复说明（同 package 不同 cluster 复用 core_id）<https://github.com/sched-ext/scx/pull/3987>。
- AMUv1 `cpuinfo_avg_freq`：Linux 6.15 合并（可选属性），见 <https://lkml.iu.edu/hypermail/linux/kernel/2501.2/04836.html>。

## 5. 返回给 lead 的最重要结论（5–8 条）

1. **P0-1（拓扑）**：ARM64 DT 的 `core_id` 是 cluster 内序号，可跨 cluster 重复；`-c core`/`cores_per_socket`/`cpus_per_core`/绘图按 `(package, core_id)` 去重会漏选整簇（RK3399：6 核只选 4 个，cores_per_socket=4、cpus_per_core=2）。Kunpeng ACPI PPTT 正常时通常不触发，但必须改为 `thread_siblings_list`/`cluster_id` 键；ACPI PPTT 缺 core 层时同样会退化。
2. **P0-2（LPI）**：名称冲突时 `cpuidle.c:475-508` 只清空全局名，`formatter_record.c:250-264` 仍按索引求 SUM 均值；`--probe`/raw 也只给通用 `LPI-N`，没有每 CPU 名称。异构 ARM64 上会把不同状态混在一个 SUM 值里；应名称不一致→SUM 不可用或按名称对齐，并暴露每 CPU 名称。
3. **补充核查 1 确认但需限定**：`topology.c` 对读取成功但值为 `-1` 保留 `-1`；`aggregator.c:510-519` 跳过 `package_id<0` → package 行缺失；`-c package` 把 `-1` 当 0（与 package 行不一致）；全 `-1` 时 `probe sockets/cores_per_socket=0`，`cpus_per_core` 可被放大。主线 ARM64 在线 CPU 通常由内核 `store_cpu_topology()` 填 `core_id=cpuid/package_id=cpu_to_node`，所以 `-1` 多出现在 offline/厂商内核/读取异常；读取失败回退 `package=0` 会合并多 socket。仍应统一 unknown 语义。
4. **补充核查 2 确认**：`Freq` 只读 `cpuinfo_cur_freq`，无 `scaling_cur_freq` 回退；cpufreq 可用时 `probe source` 只报 cpuinfo/none，即使 scaling 可用。ARM64 常见驱动（cpufreq-dt/scmi/qcom-hw/cppc）多有 `.get`，所以 Kunpeng 通常有 cpuinfo；但驱动可缺失/失败，且 cppc Hisi `.get` 读 desired perf。文档已声明此限制；建议加回退与 per-CPU source，并考虑 6.15+ 的 `cpuinfo_avg_freq`（Kunpeng 920 通常无 AMUv1）。
5. **补充核查 3 确认**：名称冲突仅换标签，summary 仍按索引平均；应标不可用或按名称对齐，并暴露每 CPU 名称/冲突。P0。
6. **补充核查 4**：boost 在 ARM64 是驱动/固件可选能力；per-policy boost 仅主线内核 v6.6+，cpufreq-dt 仅 boost OPP 时创建；cppc 始终有 `set_boost`，可能文件存在但硬件不支持（Kunpeng 920 已知不支持 boost，可能输出 `Boost=0`）。无文件时只是不可用（不伪造 0）；没有通用 ARM64 替代源，应把语义收窄为“开关使能”并在 probe/文档说明能力/使能区别。
7. **频率/配置源总体**：`min/max/governor` 用 `scaling_*` 合适；`Freq` 用 cpuinfo 在多数 ARM64 驱动可用但语义依驱动；SUM/package `Freq` 是有效点样本等权均值，不是区间/忙时频率，部分无效/大小核时有偏置，文档已声明但 probe/list 可观测性不足。
8. **测试/文档**：fixture 证明公式/缓存/渲染，不证明真实 sysfs；target 测试用同一 `(package, core)` 键算期望、拓扑不可读则跳过，抓不到 DT 冲突；无 scaling-only/名称冲突/-1/boost 0 测试。文档在 LPI 无上限/退出结算/SUM 全 CPU、`Freq` 无回退上准确；缺 ARM64 拓扑语义/回退、boost 能力、LPI 名称冲突、`numa_nodes` 定义与“Real IDs/physical package”措辞。
