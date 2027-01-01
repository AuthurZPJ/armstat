# 05 Linux/ARM64 ABI 与文档契约审计

- 审计对象：`/Volumes/LinuxDev/armstat`，工作树快照 `b86e849`（含审计期间工作树中已有的文档/脚本修改）；只读审计，未修改生产代码或现有文档。
- 对照基准：Linux mainline v7.4 文档与源码（2027-01-01 查阅；下文 URL 均指向 `torvalds/linux` 的 `master` 或对应稳定分支）、man-pages 6.20、Arm PMU 架构资料、Kunpeng/DevKit/openEuler 资料。
- 方法：先核对 ABI 事实，再核对 `src/platform/`、`src/output/columns.c`、`src/app/probe.c`、`src/app/armstat_cli.c`、README/REFERENCE/man 与 `tests/`。不做逐字段公式复算（由其他领域报告覆盖），只检查来源语义、单位、平台适用性、fallback、唯一匹配规则和契约/测试一致性。
- 证据分级：**A** = Linux 主线 ABI（文档/源码可证）；**B** = 平台/厂商驱动或非通用接口（可能已进主线，但非所有 ARM64 可用，或由 BSP/out-of-tree 提供）；**C** = 未找到证据或证据不足（明确标注不确定）。
- 行号以当前工作树为准；文档仍在被并行编辑，引用时同时给出章节名以便定位。

## 一、结论速览

1. **`/proc/stat`、`/proc/schedstat`、`cpuidle`、hwmon/thermal 单位与解析主体正确**；`/proc/stat` 的 `USER_HZ`、`idle+iowait`、`schedstat` 第 7 字段（runtime ns）与代码一致。
2. **`/proc/interrupts` 有一个真实 ARM64 边界缺陷**：ARM64 打印 `Err:`（不是 x86 的 `ERR:`/`MIS:`），多 CPU 时因列数不足被偶然跳过，单 CPU（含 1 vCPU VM）会在 `Err` 非零时把它计进 CPU0 的 `IRQ`。
3. **`Freq` 来源偏窄**：主线 `cpuinfo_cur_freq` 是 `0400`（root-only）、仅在驱动实现 `.get` 时存在、失败时可输出 `<unknown>`；Kunpeng 资料反而推荐 `scaling_cur_freq`，且性能模式下 `cpuinfo_cur_freq` 可能查不到。非 root 或该文件不可用的目标上，`Freq`/package `Freq` 会缺失，文档只说明“不是 fallback”，未说明 root 要求和目标机常态风险。
4. **`UncoreFreq` 在 Kunpeng 主线上很可能不可用**：主线 HiSilicon uncore devfreq 驱动（ACPI HID `HISI04F1`）注册 `HISI04F1:00`、`HISI04F1:01`；当前关键词表（`uncore/interconnect/fabric/noc/cci/ccn/cmn`）不匹配，且多设备 unique 规则会失败。文档未写匹配规则或该限制。
5. **`MemBW` 不是主线 ABI**：`/sys/class/memory/mem*/mem_bytes_read` 在 v7.4 源码标识符搜索无结果，也不在 ABI 文档中；主线 Kunpeng 带宽路径是 `hisi_sccl*_ddrc*` PMU（resctrl MBM 是另一条通用路径，HiSilicon 支持以具体内核为准）。未找到 Kunpeng 提供该 sysfs 的正面证据，应按厂商/BSP 接口对待。
6. **`Power` 的 ABI 是 ACPI 4.0 power meter（ACPI000D）**，`power1_average` 是 µW、且是“可配置平均区间内的平均功率”；把它无条件称为“Package power”并把 `power_meter/power1_average` 当路径简写，会误导平台边界。PMBus/INA 等 hwmon 的 `powerN_average` 会被当前精确 name 匹配忽略。
7. **温度槽位是任意 thermal/hwmon 源**：`thermal_zoneN/temp` 先于 `hwmonN/tempM_input`，槽位 0–3 未必是 CPU die；`temp_vdie*` 是稳定字段 ID（名称沿用 `vdie`，但不保证 die）。
8. **ARM64 PMU generic/raw 事件号与主线一致，但可用性不是“打开即证明”**：`branches` 依赖 PMCEID 的 `BR_RETIRED`/`PC_WRITE_RETIRED`；L3 raw 事件 `0x2A/0x2B` 属可选扩展；raw 打开不校验 PMCEID，`--probe` open-only 可能报 yes 但计数恒为 0。

## 二、ABI 事实表

### 2.1 procfs / sysfs / hwmon / devfreq / memory

| 接口/路径 | 单位与语义 | ARM64 可用性 | 证据 URL | 与 armstat 对照 / 结论 |
|---|---|---|---|---|
| `/proc/stat` 的 `cpuN` 行 | 字段顺序 `user nice system idle iowait irq softirq steal guest guest_nice`；单位 `USER_HZ`（通常 100，`sysconf(_SC_CLK_TCK)`）；`idle` 不含 `iowait`；`iowait` 不可靠且可能回退；`guest` 已计入 `user`/`nice`，`guest_nice` 已计入 `nice`；`steal` 是虚拟化被偷时间 | 所有 Linux/ARM64；`cpuN` 只列在线 CPU | [proc.rst](https://github.com/torvalds/linux/blob/master/Documentation/filesystems/proc.rst)、[fs/proc/stat.c](https://github.com/torvalds/linux/blob/master/fs/proc/stat.c)、[proc_stat(5)](https://man7.org/linux/man-pages/man5/proc_stat.5.html)、[cputime.c](https://github.com/torvalds/linux/blob/master/kernel/sched/cputime.c) | `sysstat_parse_cpu_line` 读前 5 字段并令 idle=idle+iowait（`src/platform/sysstat.c:155-195`）；`get_kernel_hz` 用 `sysconf`，回退 100（`:709-733`）。与 ABI 一致。**未文档化**：`steal`/`guest` 计入 Busy、`iowait` 可能回退、`nohz_full` 记账限制 |
| `/proc/stat` 全局 `ctxt`/`intr`/`softirq` | 自启动累计的全局计数；`intr` 第一列是所有中断（含未编号 arch 中断）总和；`softirq` 第一列是所有 softirq 总和 | 所有 Linux/ARM64 | [proc.rst](https://github.com/torvalds/linux/blob/master/Documentation/filesystems/proc.rst)、[fs/proc/stat.c](https://github.com/torvalds/linux/blob/master/fs/proc/stat.c) | `refresh_proc_stat` 只取 `ctxt`/`intr`/`softirq` 首值（`src/platform/sysstat.c:283-301`）；正确，输出为区间 delta（`src/core/aggregator.c`） |
| `/proc/interrupts` 表头与行 | 表头按在线 CPU 输出 `CPU0 CPU1 ...`（`for_each_online_cpu`，可稀疏/乱序）；普通 IRQ 行和 ARM64 IPI 行有每 CPU 列；ARM64 `arch_show_interrupts` 末尾打印全局 `Err:`（x86 为 `ERR:`/`MIS:`） | 所有 ARM64（CONFIG_GENERIC_IRQ_SHOW 等）；行集合随 arch/驱动变化 | [kernel/irq/proc.c](https://github.com/torvalds/linux/blob/master/kernel/irq/proc.c)、[arch/arm64/kernel/smp.c](https://github.com/torvalds/linux/blob/master/arch/arm64/kernel/smp.c)、[v5.10 arm64 smp.c](https://github.com/torvalds/linux/blob/v5.10/arch/arm64/kernel/smp.c) | 解析器按表头 CPU 列和“前 N 个数字”判断完整行（`src/platform/sysstat.c:472-647`）。**偏差**：只精确跳过 `ERR`/`MIS`，不识别 `Err`；单 CPU 时 `Err:` 行被当作 CPU0 计数（见 §3.5） |
| `/proc/schedstat` | 当前主线 `SCHEDSTAT_VERSION 17`；`cpuN` 行 9 个数字：yld_count、legacy 0、sched_count、sched_goidle、ttwu_count、ttwu_local、`rq_cpu_time`（ns）、run_delay、pcount；第 7 字段是任务运行时间 ns；需 `CONFIG_SCHEDSTATS`（依赖 `PROC_FS`） | 所有 Linux/ARM64，但仅当 `CONFIG_SCHEDSTATS=y`；未启用时文件不存在 | [sched-stats.rst](https://docs.kernel.org/scheduler/sched-stats.html)、[kernel/sched/stats.c](https://github.com/torvalds/linux/blob/master/kernel/sched/stats.c)、[Kconfig.debug](https://github.com/torvalds/linux/blob/master/lib/Kconfig.debug)、[build_utility.c](https://github.com/torvalds/linux/blob/master/kernel/sched/build_utility.c) | 代码接受版本 10–17、要求恰好 9 字段、取 `fields[6]`（`src/platform/sysstat.c:121-122,197-229,401-431`）；与主线一致。文档已写明 10–17/第 7 字段（`docs/REFERENCE.md:189-195`），但未写 `CONFIG_SCHEDSTATS` 依赖 |
| `cpufreq/cpuinfo_cur_freq` | kHz；驱动 `.get` 返回的“硬件当前频率”；文件 mode `0400`；驱动无 `.get` 时文件不存在；读取失败/策略未激活时可输出 `<unknown>` | ARM64 取决于 cpufreq 驱动；`cpufreq-dt`/`scmi-cpufreq`/`cppc-cpufreq` 当前主线有 `.get`；**非 root 通常不可读** | [cpufreq.rst](https://docs.kernel.org/admin-guide/pm/cpufreq.html)、[cpufreq.c](https://github.com/torvalds/linux/blob/master/drivers/cpufreq/cpufreq.c#L949)、[cpufreq.h](https://github.com/torvalds/linux/blob/master/include/linux/cpufreq.h#L330-L336)、[cpufreq.c show](https://github.com/torvalds/linux/blob/master/drivers/cpufreq/cpufreq.c#L762-L775) | `read_cpu_freq` 只读该路径（`src/platform/cpufreq.c:357-383`）；probe 用 `R_OK` 判断（`src/platform/sysfs_util.c:311-316`、`src/platform/cpufreq.c:347-352`）。**风险**：非 root、性能模式、无 `.get`、`<unknown>` 时 `Freq` 不可用；文档未写 root 要求 |
| `cpufreq/scaling_cur_freq` | kHz；“最后一次请求/预期”频率（多数情况）；x86 可经 `CPUFREQ_ARCH_CUR_FREQ` 提供更接近实测的值；ARM64 通常不等于硬件实测 | 存在 cpufreq 时一般存在；`0444` 可读 | [cpufreq.rst](https://docs.kernel.org/admin-guide/pm/cpufreq.html)、[cpufreq.c](https://github.com/torvalds/linux/blob/master/drivers/cpufreq/cpufreq.c#L722-L740) | 代码不读取，仅 probe 报告文件可读（`src/platform/cpufreq.c:350-352`）；文档明确“不是 fallback”（`docs/REFERENCE.md:928-931`、`README.md:873-875`）。**建议**：把它作为带来源标注的降级候选，或至少在 Kunpeng/非 root 场景明确告知用户 |
| `cpufreq/scaling_min_freq`、`scaling_max_freq` | kHz；cpufreq policy 的配置上下限（用户/策略可写），不是硬件能力；硬件能力是 `cpuinfo_min_freq`/`cpuinfo_max_freq` | cpufreq 存在时；`0644` 可读 | [cpufreq.rst](https://docs.kernel.org/admin-guide/pm/cpufreq.html) | 代码读 `scaling_min/max_freq`（`src/platform/cpufreq.c:405-419`）；文档称“configured limits”（`docs/REFERENCE.md:139`、`man/armstat.8:530-531`）；正确 |
| `cpufreq/scaling_governor` | 当前 policy 的 governor/算法名（字符串） | cpufreq 存在时 | [cpufreq.rst](https://docs.kernel.org/admin-guide/pm/cpufreq.html) | 代码读每 CPU `scaling_governor` 并缓存（`src/platform/cpufreq.c:424-446`）；文档称“cached string”；正确 |
| `cpufreq/boost`（per-policy 与全局） | 全局 `/sys/devices/system/cpu/cpufreq/boost` 控制系统 boost 许可；当前主线在驱动支持 `set_boost` 时也创建 per-policy `cpuX/cpufreq/boost`；值 1 只表示“允许”，不表示正在 boost | 仅当 cpufreq 驱动实现 boost（`set_boost`）；ARM64 取决于驱动；无 boost 时文件不存在 | [cpufreq.rst](https://docs.kernel.org/admin-guide/pm/cpufreq.html)、[cpufreq.c boost](https://github.com/torvalds/linux/blob/master/drivers/cpufreq/cpufreq.c#L550-L631)、[sysfs-devices-system-cpu](https://github.com/torvalds/linux/blob/master/Documentation/ABI/testing/sysfs-devices-system-cpu) | 代码先试 per-CPU `boost`，再回退全局（`src/platform/cpufreq.c:448-480`）；与当前主线一致。文档“per-CPU or global”正确，但未说明两者都依赖驱动支持且“1≠正在 boost” |
| `cpuidle/stateN/time` | 微秒（`ktime_to_us(time_ns)`，截断到 µs）；状态退出时结算；长时间空闲可延迟、可导致区间 >100%；主线**没有** sysfs `stateN/time_ns`（只有内部 `time_ns` 字段） | ARM64 cpuidle 存在时；state0 等浅状态可能为 0 或增长很小 | [cpuidle sysfs ABI](https://github.com/torvalds/linux/blob/master/Documentation/ABI/testing/sysfs-devices-system-cpu)、[drivers/cpuidle/sysfs.c](https://github.com/torvalds/linux/blob/master/drivers/cpuidle/sysfs.c#L272-L276)、[drivers/cpuidle/cpuidle.c](https://github.com/torvalds/linux/blob/master/drivers/cpuidle/cpuidle.c#L300-L313) | 代码读 `state%d/time`（`src/platform/cpuidle.c:253-267`），按 µs/elapsed_us 计算百分比（`:515-532`）；正确。`usage` 同样在退出时更新，文档只提 time |
| `cpuidle/stateN/usage`、`stateN/name` | `usage`：状态成功进入并退出后递增的计数；`name`：字符串，可因 CPU 不同而冲突 | ARM64 cpuidle 存在时 | [cpuidle sysfs ABI](https://github.com/torvalds/linux/blob/master/Documentation/ABI/testing/sysfs-devices-system-cpu)、[cpuidle.c](https://github.com/torvalds/linux/blob/master/drivers/cpuidle/cpuidle.c#L300-L313) | 代码读 `usage`，名称初始化时缓存并检测冲突，冲突回退 `LPI-N`（`src/platform/cpuidle.c:463-511`）；正确 |
| hwmon `powerN_average` | µW（hwmon ABI）；`power1_average` 是平均功率，很多驱动可选；PMBus core 可生成 `powerN_average`（PIN/POUT average），INA2xx 的 SY24655 也提供 `power1_average` | 取决于传感器驱动；ARM64 服务器常见 PMBus/INA，但非 CPU 专用 | [hwmon sysfs-interface](https://docs.kernel.org/hwmon/sysfs-interface.html)、[pmbus_core.c](https://github.com/torvalds/linux/blob/master/drivers/hwmon/pmbus/pmbus_core.c#L1942-L1949)、[ina2xx.c](https://github.com/torvalds/linux/blob/master/drivers/hwmon/ina2xx.c#L245-L255) | 代码只接受 hwmon `name=="power_meter"` 的 `power1_average`（`src/platform/power_sensor.c:30-31,164-215`），会忽略 PMBus/INA 的 `powerN_average`；文档未说明这一限制 |
| ACPI power meter（hwmon name `power_meter`） | ACPI 4.0 power meter（ACPI000D）；`power1_average` 单位 µW，返回“可配置平均区间内的平均功率”，不是瞬时值；另有 `power1_average_interval` 等 | 仅 ACPI 系统；ARM64 服务器可支持 ACPI，但非通用；Kunpeng 新 SoC 有厂商 backport，Kunpeng 920 DevKit 从 hwmon `power1_average` 读 socket power 并可能告警缺失 | [acpi_power_meter.rst](https://docs.kernel.org/hwmon/acpi_power_meter.html)、[acpi_power_meter.c](https://github.com/torvalds/linux/blob/master/drivers/hwmon/acpi_power_meter.c)、[Kunpeng DevKit 用户指南](https://www.hikunpeng.com/doc_center/source/zh/kunpengdevps/profiler/profiler/Kunpeng%20DevKit%2026.2.RC1%20%E6%80%A7%E8%83%BD%E5%88%86%E6%9E%90%20%E7%94%A8%E6%88%B7%E6%8C%87%E5%8D%97.pdf) | 代码发现规则与驱动名一致，但文档/`--list`/probe 把它写成 `power_meter/power1_average`（非完整路径）和“Package power”；未说明 ACPI000D、平均区间、平台/package 语义及 PMBus/INA 被忽略 |
| hwmon `tempN_input` | m°C（`temp[1-*]_input`）；某些外部热敏电阻芯片可被驱动作为电压通道暴露，因此不会出现在 `tempN_input`；hwmon 传感器 N 不保证是 CPU | 任意 hwmon 芯片；ARM64 上可含 board/NVMe/GPU/电池等非 CPU 源 | [hwmon sysfs-interface](https://docs.kernel.org/hwmon/sysfs-interface.html) | 代码扫描所有 `hwmonN/tempM_input`，label 为 `name/tempM_label`（`src/platform/power_sensor.c:365-407`）；单位换算 `/1000` 在 `src/output/formatter_values.c:172-179`；正确，但槽位语义/非 CPU 来源需文档化 |
| `thermal_zoneN/temp`、`type` | `temp` 单位 m°C；`type` 是注册时给定的 zone 类型字符串（如 `acpitz`、`soc-thermal`），不是“CPU 标签” | 任意 thermal zone；ARM64 上可含 CPU cluster、GPU、电池、board 等 | [sysfs-class-thermal](https://github.com/torvalds/linux/blob/master/Documentation/ABI/testing/sysfs-class-thermal) | 代码先扫全部 thermal zone，再扫 hwmon（`src/platform/power_sensor.c:339-409`）；与文档顺序一致（`docs/REFERENCE.md:315-325`）。需说明“先 thermal 后 hwmon”只是顺序，不是 CPU 相关性排序 |
| devfreq `cur_freq` | Hz（devfreq 频率单位；summary 打印 `cur_freq_Hz`）；若驱动未实现 `get_cur_freq`，ABI 规定 `cur_freq` 等于 `target_freq`，未必是实测；sysfs 设备名是父设备名 | 任意 devfreq 设备；ARM64 上有 GPU/interconnect/DDR/uncore 等；Kunpeng 主线 `HISI04F1:00`/`:01` | [sysfs-class-devfreq](https://github.com/torvalds/linux/blob/master/Documentation/ABI/testing/sysfs-class-devfreq)、[devfreq.c](https://github.com/torvalds/linux/blob/master/drivers/devfreq/devfreq.c#L1515-L1530)、[hisi_uncore_freq.c](https://github.com/torvalds/linux/blob/master/drivers/devfreq/hisi_uncore_freq.c) | 代码按名字关键词匹配并只接受唯一设备（`src/platform/cpufreq.c:236-308`）；单位换算 Hz/1e6 正确（`src/output/columns.c:223-226`）。**Kunpeng 主线名 `HISI04F1:00` 不匹配，多设备 unique 会失败**；文档未写匹配规则 |
| `/sys/class/memory/mem*/mem_bytes_read` | 语义按接口名推定为累计“读字节数”；但**不是 Linux 主线 ABI**，没有 ABI 文档定义其计数范围/重置/单位 | **未找到主线证据**；Bootlin v7.4 标识符搜索无结果；主线内存 sysfs 是 `/sys/devices/system/memory`（热插拔），不是 `/sys/class/memory`；未找到 Kunpeng 正面文档 | [Bootlin ident 搜索（v7.4，无结果/404）](https://elixir.bootlin.com/linux/v7.4/A/ident/mem_bytes_read)、[memory-hotplug.rst](https://docs.kernel.org/admin-guide/mm/memory-hotplug.html)、[hisi-pmu.rst](https://docs.kernel.org/admin-guide/perf/hisi-pmu.html) | 代码扫描该路径并要求唯一匹配（`src/platform/membw.c:44-88`）；`MemBW` 公式按累计字节 delta 计算（`:151-215`）。**结论**：vendor/BSP 或 out-of-tree 接口；Kunpeng 可用性未证实；主线 Kunpeng 带宽是 `hisi_scclX_ddrcY` PMU（resctrl MBM 为另一通用路径） |
| `perf_event_open(pid=-1,cpu=N)` | 系统级每 CPU 事件；`pid==-1,cpu>=0` 需要 `CAP_PERFMON`（5.8+）或 `CAP_SYS_ADMIN`，或 `perf_event_paranoid<1`；`perf_event_paranoid>=1` 时非特权不能开 CPU 事件 | ARM64 有 PMUv3 且权限允许；KVM guest 需 VMM 启用 PMUv3 | [perf_event_open(2)](https://man7.org/linux/man-pages/man2/perf_event_open.2.html)、[KVM vCPU ABI](https://docs.kernel.org/virt/kvm/devices/vcpu.html) | 代码以 `pid=-1,cpu=cpu_id` 打开、未排除 kernel/hv（`src/platform/pmu.c:545-570`）；文档“root 或宽松 paranoid”方向正确，建议写清 `<1`/CAP 与 KVM 限制 |

### 2.2 ARM64 PMU 事件映射

| 事件/配置 | 主线映射或架构语义 | 可用性/限制 | 证据 URL | 与 armstat 对照 |
|---|---|---|---|---|
| generic `cycles` | `PERF_COUNT_HW_CPU_CYCLES` → `ARMV8_PMUV3_PERFCTR_CPU_CYCLES` (0x11) | PMUv3；`cpuinfo_avg_freq` 等另有 AMU 支持 | [arm_pmuv3.c](https://github.com/torvalds/linux/blob/master/drivers/perf/arm_pmuv3.c#L46-L56)、[arm_pmuv3.h](https://github.com/torvalds/linux/blob/master/include/linux/perf/arm_pmuv3.h#L33) | `pmu.c:239-241` 用 `PERF_TYPE_HARDWARE/0`；正确 |
| generic `instructions` | → `INST_RETIRED` (0x08) | PMUv3 | 同上 | `pmu.c:242-244`；正确 |
| generic `cache-references` | → `L1D_CACHE` (0x04)，**仅 L1D**，不是所有 cache | PMUv3；描述“Cache accesses”易被误解为全 cache | 同上、[ARM PMCEID0](https://developer.arm.com/documentation/100241/0001/debug/pmu-registers/performance-monitors-common-event-identification-register-0) | `pmu.c:245-247`；映射正确，描述/文档未说明 L1D |
| generic `cache-misses` | → `L1D_CACHE_REFILL` (0x03)，**L1D refill** | PMUv3 | 同上 | `pmu.c:248-250`；同上 |
| generic `branches` | 特判：若 PMCEID 有 `BR_RETIRED` (0x21) 用之，否则 `PC_WRITE_RETIRED` (0x0C)，否则 `HW_OP_UNSUPPORTED` → 打开失败 | **非必然可用**；若映射到 0x0C，语义是“写 PC 的指令”，不完全等于“分支指令退休” | [arm_pmuv3.c](https://github.com/torvalds/linux/blob/master/drivers/perf/arm_pmuv3.c#L1194-L1213)、[arm_pmuv3.h](https://github.com/torvalds/linux/blob/master/include/linux/perf/arm_pmuv3.h#L28-L49) | `pmu.c:251-253` 描述“Branch instructions retired”；未提示 PMCEID 依赖和 0x0C 语义差异 |
| generic `branch-misses` | → `BR_MIS_PRED` (0x10) | PMUv3 | 同上 | `pmu.c:254-256`；正确 |
| raw `0x01/0x03/0x04/0x06/0x07/0x13/0x14/0x16/0x17/0x2A/0x2B` | 与 `arm_pmuv3.h` 的 `L1I_CACHE_REFILL/L1D_CACHE_REFILL/L1D_CACHE/LD_RETIRED/ST_RETIRED/MEM_ACCESS/L1I_CACHE/L2D_CACHE/L2D_CACHE_REFILL/L3D_CACHE_REFILL/L3D_CACHE` 一致 | `0x2A/0x2B` 在 PMCEID1（0x20–0x3F）范围，属可选扩展；L3 不存在时计数无意义。raw 配置在主线映射路径不被 PMCEID 拒绝，打开成功不证明实现 | [arm_pmuv3.h](https://github.com/torvalds/linux/blob/master/include/linux/perf/arm_pmuv3.h#L17-L60)、[arm_pmuv3.c map](https://github.com/torvalds/linux/blob/master/drivers/perf/arm_pmuv3.c#L1216-L1268)、[arm_pmu.c](https://github.com/torvalds/linux/blob/master/drivers/perf/arm_pmu.c#L155-L205) | `pmu.c:257-291` 事件号正确；`mem-read/mem-write` 已注明“not bytes”；未提示 L3 可选、raw 打开不校验 PMCEID |

### 2.3 关键 ABI 核查细节（补充证据与边界）

**`/proc/stat`、`USER_HZ` 与 `nohz_full`**

- 单位：内核 `show_stat()` 用 `nsec_to_clock_t()` 输出，换算为 `USER_HZ`；`sysconf(_SC_CLK_TCK)` 是正确取值方式，ARM64 通常为 100。代码 `get_kernel_hz()` 的 100 回退只作为异常兜底，不改变主线语义。
- `idle` 与 `iowait` 是分开的字段；`idle` 不含 `iowait`。armstat 用 `idle+iowait` 构造 Idle%，再用 `100-Idle%` 得到 Busy%，因此 `steal`、`guest`（已含在 user/nice）都落在 Busy% 一侧。这是“非 idle 即 busy”的口径，不是“CPU 真正执行指令”的口径；VM 场景应明确。
- `iowait` 的不可靠性有三层：语义上 CPU 不一定等待 I/O；多核上难以归属；数值可能减少（[proc.rst](https://github.com/torvalds/linux/blob/master/Documentation/filesystems/proc.rst)、[proc_stat(5)](https://man7.org/linux/man-pages/man5/proc_stat.5.html)）。代码对 `iowait` 和 `idle+iowait` 分别做单调性检查，可避免负 delta，但不能修正内核记账偏差。
- `nohz_full`：内核 `no_hz.rst` 说明 adaptive-ticks 的调度统计可能与普通 CPU 不同；2023 年 seqcount 修复只覆盖 idle/iowait 读取竞态的一部分，远端更新 `nr_iowait` 的竞态仍存在（[LKML 2023](https://lkml.org/lkml/2023/4/18/750)）；2025 年有 NO_HZ 下 `user`/`sys` 回退、`idle` 超过墙钟的报告（[LKML 2025](https://lkml.indiana.edu/hypermail/linux/kernel/2508.2/00394.html)、[LKML 2026](https://lkml.iu.edu/hypermail/linux/kernel/2609.3/14278.html)）。因此“auto 在 nohz_full 上也读 `/proc/stat`”是事实，但不能等价于“在这些 CPU 上准确”。
- 量化：`USER_HZ=100` 时 1 tick=10ms；0 tick 是合法 delta，不是“无法换算”。代码只有在溢出/非法 hz 时才令该 CPU 的 idle 不可用；短区间内“空闲但 tick 未到”会表现为 `Idle%=0`、`Busy%=100`。文档已提示短区间量化，但“jiffy delta 无法安全换算则不可用”的表述应更精确。

**`/proc/interrupts` 与 ARM64 `Err:`**

- 主线 `kernel/irq/proc.c` 的表头是 `CPU0 CPU1 ...`（`CPU%-8d`），每个普通 IRQ 行按 `for_each_online_cpu` 输出计数；ARM64 的 `arch_show_interrupts()` 额外打印 IPI 行（同样每 CPU）和全局 `Err:`。x86 则打印 `ERR:`/`MIS:` 等全局行。并非“所有中断都有 per-CPU 列”：`Err:`/`ERR:`/`MIS:` 是全局计数，不应计入 per-CPU IRQ。
- 代码的“完整行”定义是“冒号后能读到 N 个数字”，不是“该行有 N 个 per-CPU 计数列 + 可选 type/chip 后缀”。这在多 CPU 的 ARM64 `Err:` 上碰巧正确（数字不足被跳过），在单 CPU 上错误（只读 1 个数字即返回成功）。如果未来/其他 arch 的全局行包含多个数字，也会被误计。
- 单 CPU 触发路径：`sysstat_parse_interrupts_stream()` 读到表头 `CPU0` → `cpu_count=1`；`Err: 5` → `sysstat_parse_interrupts_line(..., 1, ...)` 读取 5 后循环结束返回 0；最终 `counts[0]` 增加 5。1 vCPU VM、`maxcpus=1`、单核嵌入式板均可触发。

**`/proc/schedstat` 版本与字段**

- 主线 `kernel/sched/stats.c` 的 `SCHEDSTAT_VERSION` 当前为 17；`cpu%d` 行打印 9 个数字，第 7 个是 `rq_cpu_time`（ns）。版本 15/16/17 的变更集中在 domain/yield 字段，CPU 行仍为 9 字段；代码“版本 10–17 + 恰好 9 字段 + field 7”与文档一致。
- `stats.c` 由 `kernel/sched/build_utility.c` 在 `CONFIG_SCHEDSTATS` 下包含；Kconfig 说明该选项依赖 `PROC_FS`。关闭 `CONFIG_SCHEDSTATS` 时 `/proc/schedstat` 不存在，`--busy-source schedstat` 会全部回退 procstat；这是预期行为，但文档未说明配置依赖。

**cpufreq 权限、文件存在性与 Kunpeng 实况**

- 主线 `cpuinfo_cur_freq` 的 mode 是 `0400`，不是普通 0444；`scaling_cur_freq` 是 0444。4.19、5.10、7.4 的 `cpufreq.c` 均如此（[v4.19](https://github.com/torvalds/linux/blob/v4.19/drivers/cpufreq/cpufreq.c#L873)、[v5.10](https://github.com/torvalds/linux/blob/v5.10/drivers/cpufreq/cpufreq.c#L912)、[master](https://github.com/torvalds/linux/blob/master/drivers/cpufreq/cpufreq.c#L949)）。`cpufreq_add_dev_interface()` 仅在 `cpufreq_driver->get` 存在时创建 `cpuinfo_cur_freq`；`show_cpuinfo_cur_freq()` 在 `__cpufreq_get()` 返回 0 时输出 `<unknown>`。
- Kunpeng 历史资料：Huawei 支持文章 EKB1100050789 记录 Taishan 200 在 performance 模式下 `lscpu`、`/proc/cpuinfo`、`cpupower frequency-info`、`cpuinfo_cur_freq` 均查不到当前频率；Kunpeng FAQ 建议用 `cpufreq-info` 或 `scaling_cur_freq` 查看实时频率（[EKB1100050789](https://support.huawei.com/enterprise/zh/knowledge/EKB1100050789)、[鲲鹏硬件 FAQ](https://www.hikunpeng.com/doc_center/source/zh/kunpengfaq/productfaq/hardwarefaq/%E9%B2%B2%E9%B9%8F%E7%A1%AC%E4%BB%B6%E5%B8%B8%E8%A7%81%E9%97%AE%E9%A2%98.pdf)）。这些是历史/型号相关证据，不同内核/BIOS 可能不同，但足以说明“只读 cpuinfo_cur_freq”不是 Kunpeng 通用方案。
- `boost`：全局文件由 `create_boost_sysfs_file()` 在 `cpufreq_boost_supported()` 时创建；当前主线还为支持 boost 的 policy 创建 `local_boost`（`cpuX/cpufreq/boost`）。旧内核可能只有全局文件。ARM64 的 `cpufreq-dt`/`scmi-cpufreq`/`cppc-cpufreq` 当前主线实现 `set_boost`，但并非所有 ARM64 平台都如此；无 boost 文件时 `Boost` 不可用。

**cpuidle、hwmon/thermal 与电源**

- cpuidle：`time` 是 `ktime_to_us(state_usage->time_ns)`，即微秒截断；`time_ns` 是内核内部字段，不是 sysfs 文件（当前主线 `drivers/cpuidle/sysfs.c` 只注册 `time`/`usage` 等）。`time` 与 `usage` 都在 `cpuidle_enter_state()` 的退出路径更新；失败进入计入 `rejected`，不计入 `usage`。因此“退出结算”应同时覆盖 time 和 usage。
- hwmon：`power[1-*]_average` 单位 µW；`temp[1-*]_input` 单位 m°C；所有条目可选。hwmon 文档特别说明“没有标准保证第二个温度传感器接在 CPU 上”，且外部热敏电阻芯片可被驱动作为电压通道处理。armstat 扫全部 hwmon temp 输入，故 board/NVMe/GPU/电池等都可能进入槽位；只有 `name=="power_meter"` 且存在 `power1_average` 的 hwmon 才被当作 Power 源。
- ACPI power meter：`Documentation/hwmon/acpi_power_meter.rst` 说明它支持 ACPI 4.0 power meter（ACPI000D），`power1_average` 是“可配置区间内的平均功率”；驱动名/前缀是 `power_meter`。它并非 CPU package 专用传感器；Kunpeng DevKit 从 `/sys/class/hwmon/hwmonN/power1_average` 读 socket power，缺失时会告警（[DevKit 用户指南](https://www.hikunpeng.com/doc_center/source/zh/kunpengdevps/profiler/profiler/Kunpeng%20DevKit%2026.2.RC1%20%E6%80%A7%E8%83%BD%E5%88%86%E6%9E%90%20%E7%94%A8%E6%88%B7%E6%8C%87%E5%8D%97.pdf)）。
- PMBus/INA：PMBus core 的 PIN/POUT 平均寄存器会生成 `powerN_average`（`pmbus_core.c` 的 `PMBUS_VIRT_READ_PIN_AVG/POUT_AVG` + `attr="average"`）；INA2xx 的 SY24655 也提供 `power1_average`。armstat 的精确 name 匹配会跳过它们；如果未来要支持，需要定义“哪个 power 通道代表 CPU/平台”以及多源歧义策略。

**devfreq、Uncore 与内存带宽**

- devfreq：`cur_freq` 以 Hz 计；`devfreq.c` 在 `get_cur_freq` 存在时调用驱动，否则用 `previous_freq`（ABI 文档表述为与 `target_freq` 相同）；`devfreq_summary` 打印 `cur_freq_Hz`。`hisi_uncore_get_cur_freq()` 通过 PCC 命令取实际频率并乘 `HZ_PER_MHZ`。因此对 Kunpeng HiSilicon 驱动，`cur_freq` 是实际读取；对无 `get_cur_freq` 的通用 devfreq，可能只是目标值。
- Kunpeng uncore：主线 `drivers/devfreq/hisi_uncore_freq.c` 使用 ACPI HID `HISI04F1`，`platform_driver.driver.name="hisi_uncore_freq"`，devfreq 设备名取 ACPI 设备名（`dev_name(dev)`）；openEuler issue 直接列出 `/sys/class/devfreq/HISI04F1:00/related_events` 与 `:01`（[openEuler issue IBC4SJ](https://gitee.com/openeuler/kernel/issues/IBC4SJ)、[hisi_uncore_freq.c](https://github.com/torvalds/linux/blob/master/drivers/devfreq/hisi_uncore_freq.c)、[LWN 驱动提交](https://lwn.net/Articles/1026188/)）。当前 armstat 关键词表不包含 `HISI04F1`，且 `unique` 规则会拒绝多个设备；`--probe` 的 `uncore_freq_supported` 将报 no。
- 内存带宽：`/sys/class/memory` 不是主线类；主线内存热插拔使用 `/sys/devices/system/memory`。Kunpeng 主线带宽接口是 HiSilicon DDRC PMU（`/sys/bus/event_source/devices/hisi_scclX_ddrcY`，见 [hisi-pmu.rst](https://docs.kernel.org/admin-guide/perf/hisi-pmu.html)）；resctrl MBM 是另一条通用内存带宽路径（HiSilicon 支持以具体内核为准）。Bootlin v7.4 对 `mem_bytes_read` 无标识符结果（[链接](https://elixir.bootlin.com/linux/v7.4/A/ident/mem_bytes_read)）。未找到 Kunpeng 提供 `/sys/class/memory/mem*/mem_bytes_read` 的正面文档；该接口应标为 BSP/out-of-tree 或未证实。

**ARM64 PMU 与 KVM**

- generic 映射：`cycles→0x11`、`instructions→0x08`、`cache-references→0x04`（L1D_CACHE）、`cache-misses→0x03`（L1D_CACHE_REFILL）、`branch-misses→0x10`（BR_MIS_PRED）；`branches` 走特判 `BR_RETIRED(0x21)` 或 `PC_WRITE_RETIRED(0x0C)`，PMCEID 都没有则 `HW_OP_UNSUPPORTED`。`PERF_COUNT_HW_BRANCH_INSTRUCTIONS` 不在 `armv8_pmuv3_perf_map` 常规表中，必须走这个特判。
- PMCEID：PMCEID0 覆盖 0x00–0x1F，PMCEID1 覆盖 0x20–0x3F，位为 0 表示事件未实现/不计数；L3 事件 0x2A/0x2B 属 PMCEID1 范围，很多 ARM64 实现可能没有 L3。主线 `armv8pmu_event_attr_is_visible()` 用 PMCEID 隐藏 sysfs 事件；raw 配置在 `armpmu_map_raw_event()` 中直接返回，不被 PMCEID 拒绝，因此“打开成功”不能证明硬件会递增。
- 权限：`perf_event_open` 以 `pid=-1, cpu=N` 打开系统级每 CPU 事件时，需要 `CAP_PERFMON`（Linux 5.8+）或 `CAP_SYS_ADMIN`，或 `perf_event_paranoid<1`；许多发行版默认 `perf_event_paranoid=2`，此时非特权用户不能开。armstat 未设置 `exclude_kernel`/`exclude_guest`，计数域包含 kernel/hv。
- KVM：guest 内的 PMUv3 需要 VMM 通过 `KVM_ARM_VCPU_PMU_V3` 系列属性和 `KVM_ARM_VCPU_PMU_V3_INIT` 启用；VMM 可设置 `KVM_ARM_VCPU_PMU_V3_FILTER` 拒绝部分事件，也可通过 `SET_PMU`/`SET_NR_COUNTERS` 改变虚拟 PMU 形态。未启用时 guest 内核无 PMU 设备，`perf_event_open` 会失败；启用后 guest 计数是虚拟 PMU 计数，不等同于宿主实测。文档“VM/container 只验证契约”的通用说明正确，但 PMU 章节可补此边界。

### 2.4 各指标来源分级（“来源是否合适”的快速判断）

| 指标 | 当前来源 | 分级 | 判断与适用边界 |
|---|---|---|---|
| Busy%/Idle%/IOWait% | `/proc/stat`（或 schedstat 诊断） | A | 来源合适；需说明 iowait 不可靠、nohz_full 记账限制、steal/guest 口径 |
| CtxSw/IRQs/SoftIRQs | `/proc/stat` 全局计数 | A | 来源合适；全局计数与 per-CPU IRQ 不同，文档已说明 |
| CPU IRQ | `/proc/interrupts` | A（有 ARM64 边界 bug） | 来源合适；需修 `Err:`/单 CPU，并说明 IPI 计入、`Err` 不计入 |
| Freq | `cpufreq/cpuinfo_cur_freq` | A（条件可用） | ABI 上合适，但 0400/root-only、`.get`、`<unknown>`、Kunpeng 性能模式使实际可用性差；需文档化或降级 |
| Min/Max/Governor/Boost | cpufreq policy 配置 | A（条件可用） | 来源合适；Min/Max 是配置限制；Boost 依赖驱动且 1≠正在 boost |
| LPI/LPI usage | `cpuidle/stateN/{time,usage}` | A | 来源合适；µs、退出结算、无 `time_ns` sysfs；usage 也退出结算 |
| UncoreFreq | 唯一匹配 devfreq `cur_freq` | B（Kunpeng 专用驱动；当前匹配不兼容） | 来源在 Kunpeng 上可成立，但 `HISI04F1:00/:01` 不匹配 + 多设备 unique 会失败；通用 ARM64 无“uncore”保证 |
| Power/Energy | 唯一 hwmon `name=power_meter` 的 `power1_average` | A/B（ACPI000D，平台相关） | 来源是 ACPI power meter 平均功率；不保证 CPU package；PMBus/INA 被忽略；文档需限定 |
| Temp0–3 | thermal zone + hwmon temp 输入 | A/B（任意传感器） | 来源可读，但不保证 CPU die；槽位无相关性排序；`temp_vdie` 仅稳定 ID |
| MemBW | `/sys/class/memory/mem*/mem_bytes_read` | B/C（未证实） | 非主线 ABI，未找到 Kunpeng 证据；不适合作为“通用 Linux 指标”承诺 |
| PMU/IPC | `perf_event_open` generic/raw | A（条件可用） | 事件号正确；PMCEID/KVM/paranoid 限制；cache 是 L1D，branches 条件映射，raw 打开≠实现 |

分级说明：A = 主线 ABI 且语义/单位可证；B = 主线或厂商驱动存在，但平台/型号/驱动相关，非所有 ARM64 可用；C = 未找到主线或 Kunpeng 正面证据。分级不是“能否使用”，而是“文档承诺应写到什么边界”。

## 三、文档与实现偏差清单

以下按影响排序；`P0` = 目标机关键指标可能缺失/错误，`P1` = 契约或语义误导，`P2` = 精度/可维护性。

### 3.1 [P0] UncoreFreq 的 devfreq 匹配规则未文档化，且与 Kunpeng 主线设备名不兼容

- 实现：`devfreq_name_looks_like_uncore()` 只匹配 `uncore/interconnect/fabric/noc/cci/ccn/cmn` 子串（`src/platform/cpufreq.c:236-259`）；`discover_uncore_freq_source()` 要求候选数恰好 1（`:261-308`）。常见 ARM64 名 `ddr`/`dram`/`bus`/`hbm` 也不在关键词表中。
- 主线 Kunpeng：HiSilicon uncore devfreq 驱动（ACPI HID `HISI04F1`）以 ACPI 设备名注册 devfreq；devfreq 类设备名取父设备名（`dev_set_name(&devfreq->dev, "%s", dev_name(dev))`），实际可见 `/sys/class/devfreq/HISI04F1:00/related_events`、`HISI04F1:01`（[openEuler issue IBC4SJ](https://gitee.com/openeuler/kernel/issues/IBC4SJ)、[主线驱动源码](https://github.com/torvalds/linux/blob/master/drivers/devfreq/hisi_uncore_freq.c)、[LWN 提交](https://lwn.net/Articles/1026188/)）。
- 结果：`HISI04F1:00` 不匹配任何关键词；即使加入 `HISI04F1`，多 socket/多 die 的 `:00/:01` 也会因 unique 规则失败。`UncoreFreq` 在目标机上很可能恒为不可用。
- 文档：`README.md:827-829`、`docs/REFERENCE.md:141,310-313`、`man/armstat.8:532` 只说“unique matching devfreq source”，未写关键词、未写 `HISI04F1`、未写多设备处理；`--list` 同样只写“unique matching”（`src/output/columns.c:223-226`）。
- 建议：文档列出匹配规则与已知设备名；代码至少识别 `HISI04F1`，并明确多设备策略（按 socket/package 聚合、报歧义、或选择第一个并暴露来源）。`tests/target_resources.py:124-129` 复制了同一关键词表，需同步。

### 3.2 [P0] `Freq` 只读 root-only 的 `cpuinfo_cur_freq`，未说明非 root / Kunpeng 性能模式风险

- 主线 ABI：`cpuinfo_cur_freq` mode `0400`（`drivers/cpufreq/cpufreq.c:949`；4.19/5.10/7.4 均如此），只有驱动实现 `.get` 才创建文件；`show_cpuinfo_cur_freq()` 在取不到值时返回 `<unknown>`。`scaling_cur_freq` 是 `0444`、通常是“最后请求频率”。
- Kunpeng 资料：Huawei 支持文章明确“performance 模式下……`cpuinfo_cur_freq` 均无法查询”，Kunpeng FAQ 推荐用 `scaling_cur_freq` 查看实时频率（[EKB1100050789](https://support.huawei.com/enterprise/zh/knowledge/EKB1100050789)、[鲲鹏硬件 FAQ](https://www.hikunpeng.com/doc_center/source/zh/kunpengfaq/productfaq/hardwarefaq/%E9%B2%B2%E9%B9%8F%E7%A1%AC%E4%BB%B6%E5%B8%B8%E8%A7%81%E9%97%AE%E9%A2%98.pdf)）。这是历史/型号相关证据，不同内核/BIOS 可能不同，但足以说明“只读 cpuinfo_cur_freq”不是 Kunpeng 通用方案；初始目标机上当前实现可能在最常见模式下缺失 `Freq`。
- 实现：`read_cpu_freq()` 只读 `cpuinfo_cur_freq`（`src/platform/cpufreq.c:357-383`）；probe 用 `R_OK` 判“可用”（`src/platform/cpufreq.c:347-352`、`src/platform/sysfs_util.c:311-316`）。
- 文档：`docs/REFERENCE.md:928-931`、`README.md:873-875`、`man/armstat.8:528-532` 已说“只读 cpuinfo、scaling 不是 fallback”，但未说 root 要求、`<unknown>`/`.get` 缺失、Kunpeng 性能模式，也未说非 root 时 probe 会报 `cpuinfo_cur_freq: no`。`README.md:41-42` 只提示 PMU 通常需 root。
- 建议：至少补充“非 root 时 `Freq` 可能不可用；probe 检查的是当前进程可读性”；评估用 `scaling_cur_freq` 做带 `freq_source` 标注的降级（明确它是请求/预期频率），或保持现状但把限制写进平台边界与 `--list` 可用性说明。

### 3.3 [P0] `MemBW` 把厂商/BSP 接口写成通用 Linux 源

- 证据：`mem_bytes_read` 在 Bootlin v7.4 标识符搜索无结果，无 ABI 文档；主线内存 sysfs 是 `/sys/devices/system/memory`（热插拔）；主线 Kunpeng 带宽是 HiSilicon DDRC PMU（`/sys/bus/event_source/devices/hisi_scclX_ddrcY`，见 `Documentation/admin-guide/perf/hisi-pmu.rst`）；resctrl MBM 是另一条通用内存带宽路径（HiSilicon 支持以具体内核为准）。未找到 Kunpeng 提供 `/sys/class/memory` 的文档/源码。
- 文档：`docs/REFERENCE.md:151`、`README.md:251,827-828`、`README.zh-CN.md:213,701-702`、`man/armstat.8:573,916-917` 把它作为“平台内存读取字节计数器/唯一 mem_bytes_read 源”介绍，未标“非主线/BSP/目标机专用”；`--help`/`--list` 也只说 unique source（`src/app/armstat_cli.c:239`、`src/output/columns.c:275-278`）。
- 风险：用户会以为任何 ARM64 Linux 都应提供；目标验收默认 `ARMSTAT_REQUIRE_MEMBW=0`（`tests/test_target_arm64.sh:33`），无法证明 Kunpeng 可用；若 vendor 接口是“读后清零/按通道”等语义，当前累计 delta 公式会错。
- 建议：文档明确“非 Linux 主线 ABI，厂商/BSP 接口，未证实 Kunpeng 支持”；`MemBW` 保持 opt-in/`--all`，target 验收把“来源为已知主线接口或已登记 BSP 驱动”作为单独检查项；长期优先接入主线 DDRC PMU/resctrl。

### 3.4 [P1] Power 的 `power_meter/power1_average` 写法与“Package power”语义不准确

- ABI：`power_meter` 是 ACPI 4.0 power meter（ACPI000D）的 hwmon `name`；实际文件是 `/sys/class/hwmon/hwmonN/power1_average`；`power1_average` 单位 µW，是驱动平均区间内的平均功率，不是瞬时值，也不保证是 CPU package 功率。PMBus/INA 等也可能提供 `powerN_average`，但被当前 `name=="power_meter"` 过滤掉。
- 文档：`README.md:248,827`、`docs/REFERENCE.md:148`、`README.zh-CN.md:210,701`、`man/armstat.8:564,916`、`src/output/columns.c:234-237`、`src/app/probe.c:604-612` 均写“Package power”与 `power_meter/power1_average`。Kunpeng DevKit 把该源称为 CPU Socket Power，并从 `/sys/class/hwmon/hwmonN/power1_average` 读取；缺失时会告警（[DevKit 用户指南](https://www.hikunpeng.com/doc_center/source/zh/kunpengdevps/profiler/profiler/Kunpeng%20DevKit%2026.2.RC1%20%E6%80%A7%E8%83%BD%E5%88%86%E6%9E%90%20%E7%94%A8%E6%88%B7%E6%8C%87%E5%8D%97.pdf)）。这是目标机用法，不是 ABI 保证。
- 建议：改为“唯一 hwmon `name=power_meter` 的 `power1_average`（ACPI power meter，平均功率）；在 Kunpeng 上用作 socket/package 功耗，其他平台可能是整机/电源功率”；补全路径，注明 PMBus/INA 的 `powerN_average` 不参与；说明采样值是 meter 平均区间而非瞬时，短区间端点平均可能滞后/平滑。

### 3.5 [P1] `/proc/interrupts` 的 ARM64 `Err:` 行与单 CPU 误计

- 实现：`sysstat_parse_interrupts_line()` 只精确跳过 label 长度 3 且为 `ERR` 或 `MIS` 的行（`src/platform/sysstat.c:546-553`），随后按“能读到 cpu_count 个数字”判完整行（`:555-576`）。
- ARM64 实际：`arch_show_interrupts()` 打印 `Err: <count>`（大写 E、小写 rr；v5.10/v6.1/v6.6/v7.4 相同），没有 `MIS:`。多 CPU 时 `Err:` 只有一个数字，在 i=1 处因非数字返回 1 被跳过；**单 CPU（cpu_count==1）时循环只读第 1 个数字并返回 0，非零 `Err` 会计入 CPU0 IRQ**。1 vCPU 的 VM/单核系统可触发。
- 文档：`docs/REFERENCE.md:213-215`、`docs/REFERENCE.zh-CN.md:187` 写“包括 `ERR:`/`MIS:` 行会被跳过”，是 x86 视角，未列 ARM64 `Err:`；`src/output/columns.c:353-354`、`man/armstat.8:575-579` 也未说明。
- 测试：`tests/test_core_logic.c:613-690` fixture 只含 `ERR:`/`MIS:`；未含 `Err:`，也无单 CPU `Err:` 场景。
- 建议：按 label 大小写无关地跳过 `err`/`mis`（或直接按“是否为已知全局行”+列数校验），补单 CPU/稀疏 CPU/`Err:` 测试；文档改为 ARM64 `Err:` 与 x86 `ERR:`/`MIS:` 都说明。

### 3.6 [P1] 温度槽位与 `temp_vdie*` 命名未说明“任意传感器、非 CPU 来源”

- 实现：thermal zone 先于 hwmon，各自按编号扫描，槽位 0–15 填满；槽位 0–3 映射 `temp_vdie0`–`temp_vdie3` / JSON `temp0`–`temp3`（`src/platform/power_sensor.c:339-409`、`src/output/columns.c:113-124`）。
- 事实：hwmon 文档明确“没有标准保证第 2 个温度传感器接在 CPU 上”；thermal zone `type` 只是注册类型（`acpitz`、`soc-thermal` 等），可含 board/GPU/电池/硬盘。因此 `temp_vdie0` 可能不是 CPU die；若系统有多个 thermal zone，CPU die 传感器甚至可能落在槽位 4+ 而不在 `Temp0`–`Temp3`。
- 文档：`README.md:278-283,832-840`、`docs/REFERENCE.md:315-337`、`man/armstat.8:565-571` 已说明“discovered sensor slots”“不分配给 CPU”“不提供 per-core 温度”，方向正确；但未明确“可能包含非 CPU 源、槽位无 CPU 相关性排序、`temp_vdie` 只是稳定字段 ID”，且 `README.md:282` 的“does not report per-CPU or per-core temperature”容易被读成“报告的是 CPU 温度”。
- 建议：在温度章节加一句“槽位是发现顺序，不代表 CPU/die；请用 `--probe` 的 label/source 确认”；说明 `temp_vdie*` 名称沿用旧键，不代表 die；文档/绘图说明避免使用“CPU temperature”措辞（当前 `man/armstat.8:783-784` 的“CPU temperature is summary-only”仍以 CPU 温度命名）。

### 3.7 [P2] `/proc/stat` 的 `nohz_full`、`iowait` 与 `steal/guest` 语义未说明

- 文档：`README.md:287-296`、`docs/REFERENCE.md:169-173`、`man/armstat.8:535-540` 强调“auto/procstat 在所有 CPU 上使用，包括 nohz_full”。这句话作为实现选择是正确的，但未说 nohz_full 下 `/proc/stat` 的已知限制。
- 内核事实：iowait “not reliable”、值可能减少（proc.rst/proc_stat(5)）；NO_HZ 下 idle/iowait 读取与退出更新存在 seqcount 竞态（2023 修复只覆盖部分）、iowait 远端更新竞态仍存在；有报告 NO_HZ 下 user/sys 可回退、idle 可超过墙钟。代码对 idle+iowait 和 iowait 各自做单调性检查（`src/core/aggregator.c:220-247`），可避免负 delta，但不能修正被延迟/少记的时间。
- 另：`steal` 计入非 idle，故 VM 中 Busy% 包含被 hypervisor 偷走的时间；`guest` 已计入 user/nice，因此 guest 运行算 Busy。代码忽略这些字段（只取 idle/iowait），结论正确但未文档化。
- 另：`docs/REFERENCE.md:193-194` 说“a jiffy delta that cannot safely convert to µs is unavailable”；实际 `jiffies_delta_to_us()` 只在溢出/非法 hz 时失败，0 jiffy 是合法 0（`src/core/aggregator.c:64-71`），短区间空闲可能显示 `Idle%=0/Busy%=100` 而非不可用。README 已警告短区间量化，但该句可更精确。
- 建议：在 Busy/Idle 章节增加 nohz_full/iowait 不可靠、steal/guest 计入 Busy 的说明；`--probe` 已有 `nohz_full_cpus`，可在文档/诊断中提示“这些 CPU 的 procstat 利用率可能滞后/抖动”。

### 3.8 [P2] schedstat 的 `CONFIG_SCHEDSTATS` 依赖未写入文档

- 事实：`/proc/schedstat` 由 `kernel/sched/stats.c` 提供，仅 `CONFIG_SCHEDSTATS=y`（依赖 `PROC_FS`）时编译；版本 17 的 CPU 行 9 字段、第 7 字段 runtime ns。代码接受 10–17 并回退 procstat（`src/platform/sysstat.c:121-122,401-431`），与主线一致。
- 文档：`docs/REFERENCE.md:189-195`、`docs/REFERENCE.zh-CN.md:166-167` 写了版本/字段/回退，但未写 `CONFIG_SCHEDSTATS` 关闭时文件不存在，以及 `--busy-source schedstat` 会全部回退 procstat。
- 建议：补一句配置依赖；目标验收若要求 schedstat，应显式检查 `/proc/schedstat` 可读和版本范围，而不是只看 raw dump 标签。

### 3.9 [P2] cpuidle 的 `usage` 也在退出时更新；`time_ns` 不存在

- 事实：`time_ns` 与 `usage` 都在 `cpuidle_enter_state()` 退出路径累加（`drivers/cpuidle/cpuidle.c:300-313`）；sysfs `time` 用 `ktime_to_us()` 截断（`drivers/cpuidle/sysfs.c:272-276`），主线不暴露 `stateN/time_ns`。
- 文档：`README.md:298-305`、`docs/REFERENCE.md:197-208`、`man/armstat.8:551-561` 只提“time settles on exit”；`usage` 同样会滞后，文档未提。代码只用 `time` 是正确的（不存在可用的 `time_ns`）。
- 建议：把 `usage` 也纳入“退出结算”说明；无需引入 `time_ns`，但可注明 1 µs 截断/量化。

### 3.10 [P2] devfreq `cur_freq` 可能是 `target_freq`；`--probe` open-only 无法证明 PMU 可用

- devfreq：ABI 明确未实现 `get_cur_freq` 时 `cur_freq` 等于 `target_freq`；当前文档/`--list` 把它称为“current point sample”（`src/output/columns.c:225`、`docs/REFERENCE.md:141`）。Kunpeng HiSilicon 驱动实现了 `get_cur_freq`，但通用 devfreq 不一定。建议注明“devfreq cur_freq，可能等于请求目标值”。
- PMU：`--probe` 只对第一个所选 CPU 做 open-only 检查（`README.md:866-875`、`docs/REFERENCE.md:968-974`）。ARM64 上 `branches` 可能因 PMCEID 缺失打不开；raw `0x2A/0x2B` 等可选事件即使未实现也可能打开；因此 `pmu_cycles: yes`/请求事件 open 成功不等于计数有效。文档已写 open-only，但未写“raw/可选事件可能打开但恒为 0”，target 验收也只检查 `cycles>0 && instructions>0`（`tests/test_target_arm64.sh:1876-1903`），未检查 raw 事件非零。
- 建议：在 PMU 文档/`--list` 说明 generic 映射（尤其 cache=L1D、branches 条件）与 raw 事件 PMCEID 限制；target 验收对每个 raw 事件检查至少一个非零/变化样本。

### 3.11 [P2] `--probe` 的“存在”与“可读”措辞

- 实现：`sysfs_path_exists()` 用 `access(R_OK)`（`src/platform/sysfs_util.c:311-316`），所以 probe 的 `cpufreq_cpuinfo_cur_freq`/`scaling_cur_freq` 是“当前进程可读”而非单纯存在；`cpuinfo_cur_freq` 存在但 root-only 时非 root probe 报 no。
- 文档：`docs/REFERENCE.md:928-929` 写“source is cpuinfo_cur_freq only when that file exists”，`README.md:873-875` 写“scaling_cur_freq is availability-only”。建议统一为“当前进程可读/存在且可读”，并明确 `--probe` 以当前 euid 运行；`available` 只表示 cpufreq 目录/CPU 存在，不表示文件可读（文档已说 `available` true 即使文件缺失，`docs/REFERENCE.md:924-928`）。

### 3.12 [P2] `--list`/`--help` 未暴露来源边界

- `--help` 仅写“Current frequency fields, including uncore frequency”与“Memory bandwidth from the unique mem_bytes_read source”（`src/app/armstat_cli.c:207,239`），没有“vendor/BSP/目标机”提示。
- `--list` 的 Power/MemBW/Uncore 描述同样未写平台边界（`src/output/columns.c:223-237,275-278`）；用户若只看 `--list` 不会知道 `MemBW` 非主线、Power 是 ACPI meter、Uncore 依赖 devfreq 名。
- 建议：在 `--list` 的 `description`/`availability` 与 README 平台限制中统一加来源分级（mainline ABI / platform driver / target-specific）；`--probe` 已有实际路径/设备名，可在 text 中直接显示 `power_meter` 的 hwmon 路径与 devfreq 设备名（现在已有候选字段，但文档未解释）。

## 四、测试覆盖与缺口

### 4.1 现有覆盖（有效但多为 fixture/mock）

- `tests/test_core_logic.c:479-509` 覆盖 schedstat 第 7 字段、字段数/非法值；`:613-690` 覆盖 `/proc/interrupts` 稀疏表头、IPI、x86 `ERR:`/`MIS:`、overflow；`:211-330` 覆盖 Busy/Idle 与 schedstat 回退。
- `tests/test_temperature.c:180-345` 用私有 sysfs 树覆盖 thermal→hwmon 顺序、label/`#2`、16 槽上限、负温度、单传感器失败；但**未放任何 `power_meter`/`power1_average` 文件**，因此 package power 发现/歧义未覆盖。
- `tests/test_probe_output.c:100-260` 只验证 probe 文本/JSON 对合成字段（含 `uncore0`/`ddr0`、`power_meter` 路径）的格式化，不执行真实发现。
- `tests/test_sample_collection.c` 用 mock 读函数验证 FD/预算/schedstat 每轮重试；`tests/test_pmu_diagnostics.c` mock `read/ioctl/syscall` 验证 PMU 错误分类，不验证真实 PMCEID/事件。
- `tests/test_target_arm64.sh` 覆盖 probe/list/格式/资源/失败模式；`require_freq/pmu/cpuidle/power/temp/membw/uncore` 均为可选环境开关（`:28-34`）；默认只保证通用行为。

### 4.2 关键缺口

1. **devfreq 发现零覆盖**：无 host 测试调用 `discover_uncore_freq_source()`；无 `HISI04F1:00`、多设备、`ddr`/`bus`/`dram` 名称 fixture；`target_resources.py:124-129` 复制关键词表，测试与实现一起漏掉主线 Kunpeng 名。
2. **Power 发现零覆盖**：`test_temperature.c` 未构造 `hwmon*/name=power_meter` + `power1_average`；未测 name 大小写/其他 hwmon、零/多候选、µW→mW；未测 PMBus/INA 被忽略的行为。
3. **MemBW 发现零覆盖**：只测公式/失败/重基线（`tests/test_core_logic.c:817-837`），不测 `/sys/class/memory` 扫描、唯一匹配、无权限/空文件；无法证明主线来源。
4. **cpufreq 权限/来源零覆盖**：无 `cpuinfo_cur_freq` mode 0400 的非 root 场景、`<unknown>`、`.get` 缺失、`scaling_cur_freq` 存在但 cpuinfo 缺失的 fixture；target `require_freq` 只检查数值 >0（`:1242-1345`），不验证实际读取的路径。
5. **ARM64 `Err:`/单 CPU 未覆盖**：fixture 只有 x86 `ERR:`/`MIS:`；target `sysstat` 只检查 IRQ 为非负整数（`:1090-1140`），不核对 `/proc/interrupts` 求和或排除 `Err`。
6. **NO_HZ/iowait 运行时假设无法由 host tests 证明**：target 只检查 `0<=Busy<=100` 且 `Idle+Busy≈100`，不验证 nohz_full 准确度、iowait 回退、steal/guest 计入 Busy；默认 target 也不跑 `--busy-source schedstat`。
7. **cpuidle 运行时假设**：`test_cpuidle_cache.c` 只覆盖 state 路径/缓存/掩码；target `require_cpuidle` 只要求 LPI>=0，不验证 time 单位、退出结算、usage 与 time 的差异。
8. **PMU 可用性**：host mock 不验证 PMCEID；target 只要求 `cycles>0 && instructions>0`，不验证 `cache-*` 的 L1D 语义、`branches` 条件映射、raw `0x2A/0x2B` 是否实际递增、KVM/paranoid 场景。
9. **target 来源检查过弱**：`require_power` 只要求 probe `package_power_source` 以 `/` 开头且数值≥0；`require_membw` 只要求 `mem_bw_source` 以 `/` 开头且数值≥0；`require_uncore` 只要求 MHz>0。三者都不验证“来源是主线 ABI 还是 BSP”、设备 name/路径模式或数值合理性。

### 4.3 建议补充的测试

- 单元 fixture：`/sys/class/devfreq/HISI04F1:00/cur_freq`、`HISI04F1:01`、`soc:bus@...`、`ddr`/`dram` 名称；`/sys/class/hwmon/hwmon0/{name=power_meter,power1_average=1234567}` 与多个候选；PMBus/INA `name` 的 `power1_average` 被忽略；`/sys/class/memory/mem0/mem_bytes_read` 零/多候选。
- `/proc/interrupts` fixture：`CPU0` 单核 + `Err: 5`；`CPU0 CPU2` + `Err:`/`IPI`；验证 `Err` 不计入；另测 `Err` 为 0/非 0。
- cpufreq fixture：`cpuinfo_cur_freq` 不可读/`<unknown>`/缺失 + `scaling_cur_freq` 存在；非 root target 运行（或 `--probe` 以普通用户）记录 `Freq` 可用性；Kunpeng performance 模式 target 记录 `cpuinfo_cur_freq` 是否存在。
- target 验收：probe 输出 `package_power_source` 匹配 `/sys/class/hwmon/hwmon[0-9]+/power1_average` 且 `name=power_meter`；`mem_bw_source` 打印并人工/脚本登记来源类型；`uncore_freq_device` 打印；每个 raw PMU 事件至少一次非零；`--busy-source schedstat` 对比 procstat；1 vCPU VM 的 IRQ；`perf_event_paranoid`/非 root 的 PMU 失败模式。
- 测试应区分“解析/公式正确”与“来源存在且语义正确”：对 vendor/BSP 源保留 optional 开关，但在 CI 中至少对“目标 Kunpeng 型号”跑一次带 `ARMSTAT_REQUIRE_*` 的验收并记录 probe。

## 五、建议（按优先级）

1. **先修 Uncore 匹配/多设备**：把 `HISI04F1` 纳入识别（或按驱动/ACPI HID 匹配），支持多 socket/多 die（聚合或按 package 输出，至少暴露来源并明确歧义）；同步 `target_resources.py` 和文档。否则 `UncoreFreq` 在 Kunpeng 主线上基本不可用。
2. **明确 Freq 契约**：文档补 root-only、`.get`、`<unknown>`、Kunpeng performance 模式；评估 `scaling_cur_freq` 降级并标注 `freq_source`（`cpuinfo_cur_freq` vs `scaling_cur_freq`），或在平台限制中明确“非 root 无 Freq”。把 probe 的“存在”改成“可读”。
3. **给 vendor/BSP 源划边界**：在 README/REFERENCE/man/`--list` 明确 `MemBW` 非主线、`Power` 是 ACPI000D（仅 `power_meter` name）、`Uncore` 依赖 devfreq 名、温度槽位可为非 CPU 源；`--probe` 作为唯一权威来源清单，target 验收不要只验“数值存在”。
4. **修 ARM64 `/proc/interrupts` 边界**：大小写无关跳过 `Err`/`MIS`，并补单 CPU/稀疏表头测试；文档改 `ERR:/MIS:` 为 `Err:`（ARM64）与 `ERR:/MIS:`（x86）。
5. **补 nohz_full/iowait/steal/guest 说明**：文档明确这些是 `/proc/stat` 的已知限制，`--probe` 的 `nohz_full_cpus` 可作为提示；短区间 0 jiffy 语义写清。
6. **PMU 文档与验收**：列出 generic 映射（cache=L1D、branches 条件）与 raw 事件号/PMCEID 限制；`--probe` open-only 结果不要被解释为事件有效；target 对 raw 事件检查非零。
7. **测试分层**：增加 devfreq/power/mem 的 host 发现 fixture；target 验收增加来源路径/设备名、非 root、1 vCPU、raw PMU、schedstat 对比等失败模式测试。

## 六、证据强度与未决问题

- **已确认主线 ABI**：`/proc/stat` 字段/单位与 iowait 语义；`/proc/interrupts` 表头/每 CPU 列与 ARM64 `Err:`；`/proc/schedstat` v17/9 字段/runtime ns/`CONFIG_SCHEDSTATS`；cpufreq `cpuinfo_cur_freq` 0400/`.get`/`<unknown>` 与 `scaling_cur_freq`/limits/boost；cpuidle `time` µs/`usage`/无 `time_ns` sysfs；hwmon `powerN_average` µW、`tempN_input` m°C；thermal `temp` m°C/`type`；devfreq `cur_freq` Hz/可能等于 `target_freq`；ARM PMU generic/raw 事件号与 `perf_event_open` 权限。
- **厂商/BSP 特定或非通用**：ACPI power meter 在 ARM64 的可用性（ACPI000D 平台相关）；Kunpeng `HISI04F1` uncore devfreq（主线驱动但 Kunpeng 专用）；Kunpeng 温度/功耗传感器 label 与 socket 语义；`/sys/class/memory` 的 `mem_bytes_read`（未找到主线证据）。
- **未找到证据/不确定**：`mem_bytes_read` 的计数范围/重置语义、Kunpeng 是否提供该接口；Kunpeng 920 上 `cpuinfo_cur_freq` 在目标内核/模式下的实际可用性（不同内核/BIOS 模式差异大）；Kunpeng 目标机实际 `power_meter` hwmon 名与 power1_average 是否对应 CPU socket；`HISI04F1` 多设备在主线上是否同时存在（openEuler 资料显示 `:00/:01`）；raw L3 事件在具体 Kunpeng 型号上是否计数非零。

## 七、返回给 lead 的最重要结论（5–8 条）

1. **UncoreFreq 在 Kunpeng 主线上很可能缺失**：`HISI04F1:00/:01` 不匹配当前 devfreq 关键词表，且 unique 规则拒绝多设备；这是目标机关键指标的数据源可用性问题，需优先修。
2. **Freq 只读 root-only 的 `cpuinfo_cur_freq`**（0400；驱动无 `.get` 则不存在，失败可输出 `<unknown>`）；Kunpeng 官方推荐 `scaling_cur_freq`、性能模式可能无 `cpuinfo_cur_freq`。非 root/该模式下 Freq 缺失，文档未说明。
3. **MemBW 的 `mem_bytes_read` 非主线 ABI**：Bootlin v7.4 无标识符、无 ABI 文档；主线 Kunpeng 带宽是 `hisi_sccl*_ddrc*` PMU（resctrl MBM 为另一路径）。未找到 Kunpeng 正面证据，应按 BSP/目标机专用处理并保持 optional。
4. **Power 是 ACPI000D `power_meter` 的 `power1_average`（µW、平均区间）**，不是通用“package power”；PMBus/INA 的 `powerN_average` 被忽略；`power_meter/power1_average` 是 name/file 简写而非路径，需补全与限定语义。
5. **`/proc/interrupts` 有 ARM64 边界 bug**：`Err:` 未被显式识别，单 CPU 时全局 Err 计入 CPU0 IRQ；多 CPU 只是碰巧跳过；现有 fixture 只测 x86 `ERR:/MIS:`。
6. **温度槽位/`temp_vdie` 不是 CPU die 保证**：thermal→hwmon 按发现顺序填槽，可含非 CPU 源；`temp_vdie*` 是稳定字段 ID（名称暗示 die），应明确说明并用 `--probe` label/source 判别。
7. **`/proc/stat` 的 nohz_full/iowait/steal/guest 限制未文档化**：iowait 不可靠且可回退，nohz_full 有记账竞态/延迟，steal 计入 Busy、guest 已计入 user/nice；代码做单调性保护但不能修正准确度。
8. **PMU generic/raw 事件号正确但“打开≠可用”**：`branches` 依赖 PMCEID（0x21 或 0x0C），L3 raw 0x2A/0x2B 可选且 raw 打开不查 PMCEID；`--probe` open-only 不能证明计数，target 验收应检查 raw 非零并补 KVM/paranoid/非 root 失败模式。
