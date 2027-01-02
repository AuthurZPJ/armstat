<!-- SPDX-License-Identifier: GPL-2.0 -->
# armstat 综合参考

<p align="center">
  <a href="../README.zh-CN.md">README</a> | <a href="REFERENCE.md">English</a>
</p>

本文是架构、公式、契约与验证的唯一来源。[README](../README.zh-CN.md) 面向日常使用；
`man armstat` 列出安装后的选项；[schemas/README.md](../schemas/README.md) 说明 schema 校验。

## 仓库布局与运行架构

| 目录 | 职责 |
|---|---|
| `src/app/` | CLI、启动、采样循环、信号、输出生命周期、命令组 |
| `src/core/` | 采集快照、样本缓存、聚合、CPU 清单、deadline |
| `src/platform/` | Linux/ARM procfs、sysfs、hwmon、cpufreq/cpuidle、功耗、PMU 后端 |
| `src/output/` | 字段注册表、区间记录、文本/JSON/CSV/NDJSON 序列化 |
| `scripts/` | 导出加载器、绘图工具、MCP 适配器（`armstat_mcp.py`）、schema 生成器 |
| `schemas/` | 机器可读输出的 JSON Schema 与校验指南 |
| `tests/` | 回归测试与 ARM64 目标机验收 |

头文件是私有接口，没有公开 C 库 API。流水线为
`collect sys_snapshot -> calculate interval_stats -> build interval_record -> serialize`。
采集读取原始样本，聚合推导 delta/百分比，序列化消费一条自包含记录；原始诊断使用
`output/formatter_raw.c` 直接输出一次快照，绕过聚合与视图选择。

首次快照是基线。后续样本使用锚定到它的单调 deadline；采集/输出耗时减少下一次等待，
错过的 deadline 被跳过，公式始终使用实测 `interval_delta_us`。`-d` 报告采集、聚合、
输出耗时与跳过的 deadline。输出是同步的，背压会增大测量区间。命令模式在释放子进程前
建立新基线，wait/reap 后输出一个区间，窗口包含采集、启动与等待开销。保留子进程状态：
找不到 127、其他 exec 失败 126、信号终止 128+signal；监控/输出失败返回 1。INT/TERM/
QUIT 转发给子进程组并覆盖继承的忽略；继承的 SIGHUP 忽略在两端保留。区间模式自行处理
INT/TERM/HUP/QUIT，闭合 JSON 数组并刷新已完成输出。

归属与改动地图见 `AGENTS.md`。

## 指标来源与计算

`armstat --list` 是字段注册表的权威来源。`Δ` 是有效相邻样本之差，`T_us` 是实测时长，
`T_s = T_us / 1e6`。

| 字段 | 来源 | 计算/单位 |
|---|---|---|
| `CPU`、`Pkg`、`Core`、`Node` | CPU 清单与 Linux 拓扑 | 真实 ID；CPU 行按 ID 排序 |
| `Freq` | CPU `cpufreq/cpuinfo_cur_freq` | kHz / 1000 → MHz；当前点采样 |
| `Min`、`Max` | `scaling_min_freq`、`scaling_max_freq` | kHz / 1000 → MHz；配置限制 |
| `Governor`、`Boost` | `scaling_governor`、per-CPU 或全局 `cpufreq/boost` | 缓存字符串/布尔 |
| `Uncore00`–`Uncore03` | `/sys/class/devfreq/HISI04F1:00`–`:03/cur_freq`（按 ACPI UID）；旧关键词 devfreq 填充剩余 UID | Hz / 1e6 → MHz；仅汇总当前点采样；最多 4 个 UID |
| `Idle%` | 每 CPU `/proc/stat` idle + iowait（或 schedstat runtime 补集） | `Δ` ticks → µs，再 `/ T_us * 100`；超区间 delta 被 clamp |
| `IOWait%` | 每 CPU `/proc/stat` iowait | `Δ` 转 µs 后 `/ T_us * 100`；超区间 clamp；独立有效集合 |
| `Busy%` | 所选利用率策略 | `100 - Idle%`；procstat 含 steal 与已计入 user/nice 的 guest 时间；schedstat 用 clamp 后的 runtime `Δ / elapsed_ns * 100` |
| `TotlBusy%` | 有效所选 CPU `Busy%` | 有效所选 CPU 的 `Σ Busy%` → 0..N*100；仅汇总；turbostat `Totl%C0` 的软件近似 |
| `AnyBusyMin%`、`AnyBusyMax%` | 有效所选 CPU `Busy%` | `max(valid selected CPU Busy%)` 与 `min(100, TotlBusy%)`；procstat 保证性（可能偏松）界，非时间 min/max，不适用于 schedstat |
| `LPI-N`、`LPI-N_usage` | CPU `cpuidle/stateN/time`、`usage` | `Δtime_us / T_us * 100`；`Δusage / T_s` |
| `power00`–`power05`（`power1`–`power6` 或发现的 `power1_label`） | 最多 6 个暴露 `power1_average`（`hwmonX/` 或 `hwmonX/device/`）的 `power_meter` hwmon 设备，按数字 hwmon 顺序 | 每表计端点样本均值（mW）；仅汇总；更多候选仅 probe |
| `temp0`–`temp15` | 下方温度发现 | 汇总槽位 0–15；m°C / 1000 → °C |
| `CtxSw`、`IRQs`、`SoftIRQs` | `/proc/stat` ctxt、intr、softirq（汇总 scope） | `Δ` → count/interval；全局计数器 |
| `IRQ`（`cpu_irq`） | 每 CPU `/proc/interrupts` 列 | 对该 CPU 列跨中断行求和；`Δ` → count/interval |
| PMU、`IPC` | 每 CPU perf group | 缩放后的区间计数；`instructions / cycles` |

SUM/插槽频率对有效当前样本取平均，不是区间平均或忙碌频率。每个功耗表计报告自己的端点
平均功耗，不是累计能量；armstat 不推导区间 joules。系统与 PMU 计数不是每秒速率；显示精度
不代表传感器精度。Uncore UID 字段是独立 per-device 点采样，不跨 UID 平均、不由 CPU 频率
推导、不被 `-c` 过滤。功耗字段是独立 per-meter 汇总槽位；文本 label 优先 `power1_label`，
否则按槽位 `power1`–`power6`（清理/截断到 31 字节，`#2` 冲突后缀）；JSON/CSV 键固定为
`power00`–`power05`。没有 Energy 字段、`energy` 组或 `-J`/`--joules` 选项。

不报告 MemBW：原 `mem_bw` 使用非主线、厂商 BSP 专用的
`/sys/class/memory/mem*/mem_bytes_read`（只读，不适合多实例 `unique`）；未实现主线
DDRC/CMN PMU 替代。`-s membw`、`-s mem`、`-s mem_bw`、`-H membw`、`-s all,membw` 都是
未知项；区间、probe、raw-dump 和绘图输出均不再暴露内存带宽。

温度字段是 16 个仅汇总常用 degC 槽位 `temp0`–`temp15`（字段 ID、JSON、CSV 键一致）；
静态 label 为 `Temp1`–`Temp16`，运行时文本表头使用发现的传感器 label；没有 hwmon
label 的传感器显示槽位 label `TempN`，与稳定 ID 或其他静态 label 冲突时加 `#N` 后缀。
区间 JSON/CSV 只带数值；slot、label、source、path 是由 `--probe`
和 `-D` 报告的发现元数据。

### Busy/Idle 与 LPI

**Procstat 记账。** `--busy-source auto` 和 `procstat` 读取每 CPU `/proc/stat` 的
`user nice system idle iowait`（其余字段不读）。`idle = idle + iowait`，因此
`Idle% = Δ(idle+iowait) / Δt * 100`、`Busy% = 100 - Idle%`。Busy% 是非空闲补集：包含
`user`、`nice`、`system`、`irq`、`softirq`、`steal` 以及 `guest`/`guest_nice` 时间
（guest 已计入 user/nice），不含 idle/iowait。VM 上 steal 计入 Busy%，因此 Busy% 表示
“非空闲”而非“执行中”，也不是硬件 C0。`auto` 当前始终选择 procstat，包括 `nohz_full`
CPU；nohz_full mask 只用于 `--probe` 计数。

**有效性与 clamp。** 每 CPU 的 idle、iowait 或 runtime delta 仅在相邻读数单调且有效时
使用，否则该分量不可用并在下一样本重建基线。`USER_HZ` 来自 `sysconf(_SC_CLK_TCK)`
（通常 100）。超过测量区间的 delta 会被 clamp：idle 可产生 `Idle% = 100`/`Busy% = 0`，
iowait 可产生 `IOWait% = 100`，schedstat runtime 可产生 `Busy% = 100`；只有换算溢出或
无效 `USER_HZ` 才使换算不可用。短区间同时受 tick 量化与读取偏移影响，请使用约一秒；
NO_HZ 下 idle/iowait 可能偏离墙钟时间，clamp 可能使其表现为完全空闲区间。

**IOWait 与分母。** `IOWait%` 是独立的每 CPU `iowait` delta。iowait 不可靠且可能下降；
armstat 独立校验其单调性，汇总/插槽 IOWait 使用自己的有效 CPU 集合与分母，因此
Idle/Busy 不可用时 IOWait 仍可能可用，且不保证是 Idle 的子集。procstat 模式下两者都有效
时 iowait 属于 idle 记账；schedstat 保留 IOWait 为独立 procstat 观测。IOWait% 是解释性
字段，不是第三个时间桶。均值只对有效 CPU 取平均，分母可能变化；插槽 `CPUs` 是跟踪数。

**Busy bounds。** `TotlBusy%`、`AnyBusyMin%`、`AnyBusyMax%` 是仅汇总的软件统计，来自
有效所选 CPU 的 `Busy%`。`TotlBusy%` 对有效所选 CPU 求和（范围 `0..N*100`）；
`AnyBusyMin%` 是有效所选 CPU 的最大 `Busy%`；`AnyBusyMax%` 是 `min(100, TotlBusy%)`。
在 procstat 时间分数下，“至少一个有效所选 CPU 忙碌”的时间分数位于
`AnyBusyMin%` 与 `AnyBusyMax%` 之间：它们是保证性、可能偏松的上下界，不是时间维度的
最小/最大值，也不适用于 schedstat 模式。只有有效 `Busy%` 的 CPU 参与；无有效 CPU 时
三者都不可用。它们近似 turbostat `Totl%C0`；ARM64 没有 Intel `MSR_PKG_ANY_CORE_C0_RES`
的通用等价物，因此 armstat 不伪造精确 `Any%C0`。三者非常用且仅汇总：默认、`-S`、
`--with-cpu` 不包含；`-s idle`、`-a`/`--all`/`-s all`、`-S -s idle` 包含。

**Schedstat（诊断）。** `--busy-source schedstat`（别名 `task-clock`）从
`/proc/schedstat` 第 7 字段 runtime 推导每 CPU `Busy%`，`Idle%` 为补集；`IOWait%` 仍是
独立 procstat 观测。runtime 在任务切换时结算，因此持续执行、idle 时的 IRQ/softirq 时间
以及长跑/nohz_full 任务可能缺失；runtime delta 会被 clamp。读取器只接受版本号 10–17 且
CPU 行含 9 个数值字段的格式；旧布局逐 CPU 回退到 procstat，缺失/不支持/无效记录同样回退，
因此一个区间可能混合来源。`--probe` 的 `busy_source.effective` 是所选策略名，不证明可读性
或回退。

LPI 状态是独立 sysfs 统计：无残差重分配、无 100% 上限、没有默认 `IdleGap`；其和不等于
Idle。只暴露状态 0–7 为列；`--probe` 报告最多 16 个发现状态的名字。时间在状态退出时结算，
因此长空闲可能先报告 0、退出后超过 100%；软件驻留不证明硬件深度。缺失/禁用/失败/重置的
状态值独立不可用；每个 SUM LPI 状态要求所有所选 CPU 都有有效数据才取平均。

### 每 CPU IRQ

`cpu_irq`（文本 `IRQ`，JSON/CSV `cpus[].irq`，组 `sysstat`）是该 CPU 在
`/proc/interrupts` 中对应列跨中断行的区间 delta 之和。全局错误/漏计行不区分大小写地跳过
（ARM64 `Err:`，即使只有一个 CPU 列；x86 `ERR:`/`MIS:`）；完整 per-CPU 行（如 ARM64
IPI 行）计入；缺少完整 per-CPU 列的行跳过。可读的 `/proc/interrupts` 若包含所选 CPU 列
且至少有一行完整 per-CPU 计数，该 CPU 的 IRQ 可用；非单调 delta 使该区间不可用。每 CPU
IRQ 与汇总 `IRQs`（全局 `/proc/stat` `intr` delta）是不同测量，两者不保证相等。
`/proc/interrupts` 不可读、缺少所选 CPU 列或没有完整行时，仅受影响 CPU 的 IRQ 不可用。
热插拔重建状态与基线。不可用值为 `-`/`null`/空。

`-s cpu_irq` 选择精确字段并使能 CPU 行；`-s IRQ` 解析为 `sysstat` 组，因为组别名优先于
label。`-s sysstat`/`-s irq` 选择汇总 CtxSw/IRQs/SoftIRQs 加 CPU IRQ 行；`-S -s sysstat`
仅保留汇总字段。默认、`-S`、`--with-cpu` 不含 CPU IRQ；`-a`/`--all`/`-s all` 包含。

### PMU

每 CPU IRQ 独立于 perf。PMU 采集独立于原始计数显示。常用视图（默认、`-S`、`--with-cpu`、
`-a`/`--all`、`-s all`、`-s cpu`）尝试用 `cycles,instructions` 计算 IPC；自动 IPC 不增加
原始列或行 scope，N 个所选 CPU 需要 2N 个 perf 描述符。任一 CPU group 启动失败时，自动
计数器全部关闭、IPC 隐藏，只有 `-d` 报告。`-H ipc` 隐藏 IPC，并在没有原始请求时阻止自动
采集；`-H pmu` 隐藏原始 PMU 而保留所选 IPC。`-P`/`--no-perf` 阻止 PMU 初始化并跳过
perf 探测；它与显式 PMU/IPC 请求冲突（与顺序无关），但与 `-a`/`--all`/`-s all`/
`--with-cpu` 兼容（此时 IPC 不可用、不采集原始 PMU）。Busy/Idle 源规则不变。

显式 `-I`、`-p` 或 IPC 字段/组请求保留诊断与不可用列。`-p` 在所选基础字段后追加原始事件
列，并关闭自动 PMU 发现。自定义列表若同时包含字面量 `cycles` 和 `instructions`（逗号
分隔，允许空白），在选择了 IPC 字段时也计算 IPC；不追加事件，自动发现保持关闭。显式 `-s`
未选 IPC 时，该对只加原始列；`-I` 或显式 IPC 才加 IPC。`-p cycles`、`-p instructions`、
`-p 0x11,instructions` 不计算 IPC。`-I` 补充缺失的基线事件，并显示原始 cycles/instructions
加汇总/CPU IPC。`-s ipc` 选择汇总/CPU IPC 而不含原始计数；`-s pmu` 选择原始 PMU（默认
`cycles,instructions`，除非 `-p` 自定义）而不含 IPC。无显式 `-s` 时，`-p`/`-I` 保留常用
SUM 列并包含常用 CPU 行（除非 `-S`、`-H cpu`、`-H all` 抑制行，或 `-H pmu` 去掉触发）；
有显式 `-s` 时，将请求列加入该选择。`-H pmu` 与 `-H ipc` 分离两者；`-H all` 清空一切，
正常启动以 `runtime.no_output_columns` 失败，即使同时有 `-a`、`-s`、`-I`、`-p`。若自定义
`-p` 列表的 PMU 初始化失败，显式诊断仍生效、列保持不可用。自动启动成功后，后续无效读取
使 IPC 显示为不可用，保持 CSV 布局。

perf group 按所选 CPU 打开。每区间计数为
`round(Δcount * Δtime_enabled / Δtime_running)`，使用精确整数运算。按时间 delta 分类：
没有 enabled 时间为未测量；enabled 推进但 running 未推进为未调度；running 推进为已调度；
基线读取不分类。失败、过短、重置或未调度的读取不可用；无效时间 delta、缩放溢出或 per-CPU
累计溢出使整个 CPU group 失效并开始新 epoch。group 可能成功打开但从不调度（事件数超过 PMU
实现或另一 perf 用户阻塞）。全 CPU 与部分未调度诊断相互独立，各自要求连续两个同类区间，
每个 episode 只告警一次，并在非该类或完全调度区间重新武装。强告警覆盖每个已测量 CPU；弱
告警报告未调度与已测量 CPU 数，标记这些 CPU 的计数器不可用，并提示汇总 PMU/IPC 需要所有
所选 CPU。显式请求不带 `-d` 也告警；自动 IPC 仅 `-d` 告警。显式启动失败按最后 errno 分类：
`EACCES`/`EPERM`（权限）、`EMFILE`/`ENFILE`（描述符限制）、`ENODEV`/`ENOENT`（CPU/事件
不可用）、`EINVAL`/`EOPNOTSUPP`（事件/组不支持）、`ENOSYS`（`perf_event_open()` 不可用）。
汇总计数对每 CPU delta 求和，要求每个所选 CPU 有效并拒绝 64 位求和溢出。IPC 要求有效命名
的 `cycles` 与 `instructions` 且 cycles 非零。

### 传感器映射与缺失数据

功耗发现按数字顺序扫描 `/sys/class/hwmon/hwmon*`，要求 `name = power_meter`，并在
`hwmonX/` 或 `hwmonX/device/`（pre-v6.15）下暴露 `power1_average`。前 6 个候选填充槽位
0–5，更多候选仅 probe。label 优先 `power1_label`，否则按槽位 `power1`–`power6`，重复加
`#2`/`#3` 后缀。每个发现槽位是仅汇总 `powerNN`，表计存在时字段存在；瞬时读取失败使值不可用。

Uncore 最多 4 个 UID 槽位：`/sys/class/devfreq/HISI04F1:00`–`:03` 按 ACPI UID 00–03，
名称包含 `uncore`、`interconnect`、`fabric` 或 `ccix`，或按 token 边界匹配
`noc`/`cci`/`ccn`/`cmn` 的 devfreq 设备按名称排序填充剩余 UID 槽位。每个发现 UID 成为仅汇总 `uncoreNN`；更多候选（包括
`HISI04F1` UID 大于 03 及超出 4 个的关键词匹配）只出现在 `--probe`。UID 读取不被 `-c`
过滤。

温度发现独立于 NUMA。先按数字 zone 顺序扫描 `/sys/class/thermal/thermal_zoneN/temp`，
用 trimmed `type` 作 label（回退 `thermal_zoneN`），再按数字 hwmon/channel 顺序扫描
`/sys/class/hwmon/hwmonN/tempM_input`，用 `tempM_label`（回退 `tempM`，不带 `<chip>/`
前缀）。最多 16 个存在传感器按该顺序填充槽位 0–15。重复 label 加 `#2`、`#3` 等；不做跨
来源去重，因此同一物理传感器（例如 SCMI）同时由 `thermal_zone` 和 hwmon 暴露时，可能以
不同 label 占两个槽位。负温度保留。CPU 行不带温度。没有温度策略覆盖或禁用开关：原
`ARMSTAT_TEMP_POLICY`、`thermal-zone-index`、`auto`、`none`/`disabled` 模式已移除。原
`temp_vdie0`–`temp_vdie3` 字段 ID 已移除（`-s temp_vdie0` 未知）。文本表头对发现 label
清理（ASCII 控制字符、空格、tab → `_`，截断到 31 字节）。hwmon 传感器使用合成
`tempM` 回退时显示槽位 label `TempN`；与稳定 ID 或其他槽位静态 label 冲突时加 `#2`/
`#3` 后缀；机器键保持稳定。汇总可用性跟随槽位 mask：缺失槽位隐藏，失败读数独立不可用。
不提供 per-core 功耗/温度或专用 core 聚合行。

不可用输入在聚合/序列化全程保持不可用。失败读取使依赖字段失效；累计源在恢复时重建基线；
有效零仍是数据。

## 输出契约

JSON/NDJSON/CSV 区间导出与绘图加载器使用 **schema version 9**。版本 8 的 LPI 字段经过
残差调整，不能与 v9 混用。机器可读契约：

| 契约 | 版本 | Schema |
|---|---|---|
| 区间导出对象 | `schema_version: 9` | [armstat-interval-v9.schema.json](../schemas/armstat-interval-v9.schema.json) |
| Probe JSON 报告 | `probe_schema_version: 2` | [armstat-probe-v2.schema.json](../schemas/armstat-probe-v2.schema.json) |
| List 元数据 | `list_schema_version: 2` | [armstat-list-v2.schema.json](../schemas/armstat-list-v2.schema.json) |
| 结构化诊断 | `diagnostic_schema_version: 1` | [armstat-diagnostics-v1.schema.json](../schemas/armstat-diagnostics-v1.schema.json) |
| 证据 manifest | `manifest_schema_version: 1` | [armstat-manifest-v1.schema.json](../schemas/armstat-manifest-v1.schema.json) |

`--list` 由序列化器的字段注册表生成；`--probe` 默认输出文本，`-f json` 输出单个 JSON
对象。Probe PMU 检查是 open-only。详细 schema 校验见
[schemas/README.md](../schemas/README.md)；安装后 schema 位于
`PREFIX/share/armstat/schemas`。

### 字段选择

常用列是默认输出；注册表为每个字段标记 `common`。人读顺序：

- **SUM 常用**：`summary_freq_mhz`（`Freq`）、`uncore00`–`uncore03`
  （`Uncore00`–`Uncore03`）、`busy_percent`（`Busy%`）、`ipc`（`IPC`）、
  `power00`–`power05`（`power1`–`power6` 或发现的 `power1_label`）、
  `temp0`–`temp15`（发现的 label，静态 label `Temp1`–`Temp16`）、
  `sum_idle_state0`–`sum_idle_state7`（`LPI-0`–`LPI-7`，发现的 cpuidle 状态）。
- **CPU 常用**：`package`（`Pkg`）、`core`（`Core`）、`numa_node`（`Node`）、
  `freq_mhz`（`Freq`）、`min_freq_mhz`（`Min`）、`max_freq_mhz`（`Max`）、
  `governor`（`Governor`）、`boost`（`Boost`）、`cpu_busy_percent`（`Busy%`）、
  `cpu_ipc`（`IPC`）、`idle_state0`–`idle_state7`（`LPI-0`–`LPI-7`）。

注册表有 80 个字段（55 常用）：插槽 6（全部非常用）、汇总 45（37 常用、8 非常用）、
CPU 29（18 常用、11 非常用）；15 个组、17 个内置 PMU 事件、9 条 notes。常用字段仅在
来源存在时出现：uncore/功耗/温度/LPI 槽位需被发现，IPC 需要 cycles/instructions 对。
`-P` 隐藏 IPC 可用性；`-H` 可隐藏任意字段或组。

选择声明式且与顺序无关：每个 `-s`/`--show` token 加入同一并集；`-H`/`--hide` 无论位置
始终做减法。没有首个 `-s` 重置、没有后续 `-a`/`-s` 恢复、没有依赖顺序的 `-H all` 恢复。
`-a`/`--all` 与 `-s all` 选择所有已注册字段加插槽与 CPU 行；`--with-cpu` 增加常用 CPU
字段/行；`-S` 保留仅汇总字段并抑制 CPU/插槽行。

| 调用 | SUM | CPU 行 | 插槽行 | 列 |
|---|---|---|---|---|
| 默认 / `-S` | 常用 SUM（37 静态；运行时约 21 + 发现的温度传感器） | 否 | 否 | 常用 SUM |
| `--with-cpu`（无 `-s`） | 常用 SUM | 常用 CPU | 否 | 37 常用 SUM + 18 常用 CPU |
| `--with-cpu` 带 `-s` | 所选汇总 | 是 | 跟随选择 | 所选 + 18 常用 CPU；不补常用 SUM；插槽行跟随选择 |
| `-s cpu` | 无 | 常用 CPU | 否 | 18 常用 CPU |
| `-a`、`--all`、`-s all` | 全部汇总 | 是 | 全部 6 | 全部 80 字段；原始 PMU 仍需显式 |
| `-S -a`、`-S --all`、`-S -s all` | 全部汇总 | 否 | 否 | 全部 45 汇总字段 |
| 显式 `-s ...` | 请求的 | 请求的组/字段 | 请求的 | 并集；不补常用默认 |
| `-p` / `-I` 无 `-s` | 常用 SUM + PMU/IPC | 常用 CPU | 否 | 常用 SUM/CPU + 请求的 PMU/IPC |
| `-p` / `-I` 带 `-s` | 所选 + PMU/IPC | 请求/PMU 行 | 请求的 | 所选 + 请求的 PMU/IPC |

选择 CPU 行的组是 `cpu`、`core`、`numa`、`freq`、`freq-config`、`idle`、`idle-usage`、
`pmu`、`sysstat`、`ipc`；除非 `-S` 抑制行或 `-H` 去掉，否则增加 CPU 行。`cpu` 是仅 CPU
常用快捷方式；`-S -s cpu` 无汇总字段并启动失败。`freq` 选择当前频率与全部
`Uncore00`–`Uncore03` UID 字段；仅汇总 `uncore` 组（别名 `uncore`、`uncore_freq`）选择
四个 UID，`-s uncore00` 选一个；`freq-config` 选择 Min/Max/Governor/Boost；`idle` 选择
LPI 驻留、Busy/Idle/IOWait 与汇总 Totl/Any bounds；`idle-usage` 选择 per-CPU 状态进入率；
`sysstat`/`irq` 选择汇总 CtxSw/IRQs/SoftIRQs 加 CPU IRQ；`ipc` 用 cycles/instructions 对
选择汇总/CPU IPC；`pmu` 选择原始 PMU（默认 `cycles,instructions`，除非 `-p` 自定义）；
`core`/`numa` 选择 CPU 身份字段。`power`、`temp`、`uncore` 仅汇总；`power` 选全部
`power00`–`power05`，`temp` 选全部 16 个 `temp0`–`temp15`（缺失槽位隐藏），
`pkg`/`package` 仅选插槽行。`uncore_freq` 是组别名，不是字段 ID。

`--with-cpu` 仅长选项且不是完整视图；行为见上表（`-S -s freq --with-cpu` 输出汇总
`Freq`；`-s cpu --with-cpu` 是仅 CPU 快捷方式）。`-a` 可用 `-H` 收窄，例如
`-a -H cpu`、`-a -H pkg`、`-a -H uncore`；`-a` 不是 `--with-cpu` 的别名；`--export` 与
`-O` 被拒绝。插槽字段是 `pkg_id`、`pkg_freq_mhz`、`pkg_busy_percent`、`pkg_idle_percent`、
`pkg_iowait_percent`、`pkg_cpu_count`，全部非常用；用 `-s pkg`/`-s package`、精确插槽
字段或 `-a`/`--all`/`-s all` 请求。

`-S` 仅输出汇总 scope 字段并抑制 CPU/插槽行。无显式选择时是常用 SUM；`-S -a`/`-S --all`/
`-S -s all` 输出全部 45 个汇总字段。`-S` 下没有汇总字段的选择（如 `-S -s cpu`、
`-S -s cpu_irq`、`-S -s pkg`）启动失败。

`-H` 始终做减法：`-H cpu` 去掉 CPU 行与 CPU 字段；`-H pkg` 去掉插槽行、插槽字段与 CPU
`Pkg`；`-H pmu` 隐藏原始 PMU 而保留 IPC；`-H ipc` 隐藏 IPC 而保留原始 PMU；`-H uncore`
隐藏 `uncore00`–`uncore03`；`-H power` 隐藏功耗；`-H temp` 隐藏温度；`-H freq` 隐藏
`Freq` 与四个 UID。`-H all` 清空所有字段与原始 PMU 列；与其他选项组合仍为空。结构性空选择（如 `-H all`、`-S -s cpu`、`-S -s cpu_irq`、
`-S -s pkg`、`-s pmu -H pmu`、`-s ipc -H ipc`）在参数解析阶段失败；仅在发现后才可能变空
的选择（无传感器时 `-s temp`、无 uncore 源时 `-s uncore`、无表计时 `-s power`/`-s power00`）
在发现后的启动检查失败。`--list`、`--probe`、`-D` 忽略视图选择，不受该错误影响。有不可用
值的可见列仍是有效选择。

`-p`、`-I`、`-P` 的原始 PMU/IPC 语义见 [PMU](#pmu)。`-D` 忽略视图选择，兼容
`-a`/`--all`/`-s all`/`-P`/`-H all`，与显式 PMU/IPC 请求冲突。

组名不区分大小写，优先于精确稳定 ID，再到文本/JSON 别名。共享别名选择字段但不扩展行
scope。稳定 CPU 字段 ID 和 CPU-only 别名（如 `Min`、`Governor`、`lpi0_usage`）使能 CPU
行；插槽字段 ID 与 `pkg`/`package` 使能插槽行。`irq` 选择 `sysstat`；`-s cpu_irq` 选择
精确 CPU IRQ；`-s IRQ` 解析为 `sysstat`，因为组别名优先于 label。`uncore_freq` 是组
别名，不是字段 ID。未知 token 在启动失败并指向 `--list`。

### CPU 过滤

`-c`/`--cpu` 过滤采样资源与 CPU 派生 SUM 值，而不只是显示行；平台传感器与全局计数器保留
自己的 scope。它接受真实 CPU ID/区间，如 `0,1,4-7` 或 `0..3`（`-` 与 `..` 等价；拒绝混合
或重复分隔符），或独立、不区分大小写的关键字 `core`、`package`（可带空白）。关键字必须
单独使用；与其他 token 混合报告 `cpu.keyword_mixed`。`core` 选择每个 `(package, core)`
的第一个在线 CPU，`package` 选择每个 package 的第一个在线 CPU，按 CPU ID 升序，读取
`/sys/devices/system/cpu/cpuN/topology/{core_id,physical_package_id}`。解析延迟到清单
初始化，因此 `-c core` 在解析阶段可用（如 `--list -c core`），但采样要求 topology 可读，
否则以 `cpu.keyword_topology` 失败；热插拔重新解析代表集合。非法区间/ID 给出简短错误和
`Next:` 提示。`--probe` 报告结果中的 selected/tracked CPU 与 topology。汇总覆盖过滤后的
CPU，并与展开的 CPU 行一起显示；`-s cpu` 仅 CPU，`-S --cpu ...` 仅输出过滤后的汇总。

### 命令行解析与别名

长选项不区分大小写且 `-`/`_` 等价：`--summary`/`--Summary`、`--dump`/`--Dump`、
`--num-iterations`/`--num_iterations`、`--header-iterations`/`--header_iterations`、
`--busy-source`/`--busy_source`、`--pmu-events`/`--pmu_events`、`--no-perf`/`--no_perf`、
`--with-cpu`/`--with_cpu`、`--out`/`--output`、`--quiet-all`/`--quiet_all`/`--no-headers`、
`--require-complete`/`--require_complete` 均可用。`--all` 有效；`--export` 与 `-O` 被拒绝。
短选项区分大小写：`-s` show vs `-S` summary、`-p` PMU vs `-P` no-perf、`-d` debug vs
`-D` dump、`-a` all；`--with-cpu` 无短形式。`-h` 与 `-?` 打印帮助。

未知选项输出两行简短错误而不是完整帮助：`Error: unrecognized option '--summry'`，有建议
时跟 `Next: did you mean '--summary'? Run 'armstat --help' for all options.`，否则给通用
Next。缺少参数、无参数选项带多余参数也是短错误。`--diagnostics=json` 下对应
`cli.unrecognized_option`、`cli.missing_option_argument`、`cli.unexpected_option_argument`
错误记录，随后是最终 result。

`--help` 包含简短目的行、`Common tasks` 示例、声明式选择说明、分组的
`Sampling`/`Views`/`Metrics`/`Output`/`Automation`/`Discovery and help`、notes（含
`--all` vs `--with-cpu`、`-H all`、窄终端指导、uncore/功耗选择、command/probe/list/
bundle/diagnostics 规则）以及列组列表。`--list` 文本用 `*` 标记常用字段，图例为
`* marks default/common fields (same as JSON "common": true).`；footer 说明
`-a`/`--all` 与 `-s all` 选择所有注册字段和插槽行、原始 PMU 保持显式
（`-p`/`-I` 或 `-s pmu`）、`--cpu` 接受 ID/区间或 `core`/`package`。

### 文本

仅 SUM 输出使用连续表，每区间一行带时间戳（默认、`-S` 及匹配的 `-s` 选择）；其他视图
使用区间标记、测量秒数与空行分隔。文本时间戳保留日期/时区与三位小数。表头带单位，并在
label、选择或宽度变化时重复；行键宽度容纳稀疏插槽 ID。`-q`/`--quiet` 只隐藏启动 banner；
`--quiet-all` 还移除标记、时间戳与表头。机器键不变。

默认常用 SUM 表使用 `Timestamp` 与 `SUM` 行键，随后是 `Freq[MHz]`、
`Uncore00[MHz]`...`Uncore03[MHz]`、`Busy%`、`IPC[insn/cyc]`、发现的功耗 label、发现的
温度 label 与 `LPI-0`...`LPI-N`。`--with-cpu` 使用区间块：SUM，然后是 CPU 行 `CPU`、
`Pkg`、`Core`、`Node`、`Freq`、`Min`、`Max`、`Governor`、`Boost`、`Busy%`、`IPC` 与
LPI。`-a`/`--all`/`-s all` 增加 Pkg 区与其余字段（按注册表顺序，CPU `IRQ` 在最后）；
`-p`/`-I` 追加原始 PMU 表头。

带可报告尺寸的终端会自动重复表头：仅 SUM 使用屏幕行预算；其他视图每区间以 section 表头
开始，并在长表中重复。`-N N` 覆盖（正 N 每 N 个样本重复；0 只在启动与布局变化时打印）；
管道/重定向/无尺寸终端默认 `-N 0`。`--quiet-all` 抑制区间表头。窄终端不会自动减少列：
8 个 LPI 状态和最多传感器时 SUM 表很宽。可靠窄配方是
`-S -s summary_freq_mhz,busy_percent`；`-S -s freq` 只在 uncore UID 很少/没有时窄；
`-S -s freq,idle` 增加 bounds 与每 LPI 列。交互式 TTY 文本自动表头超过终端宽度时输出一次
stderr 提示（`diag_info`；`--diagnostics=json` 下为一条 `info` JSON 行）；管道、重定向、
显式 `-N`、`--quiet-all` 不提示。提示不改变 stdout。

`-D`/`--Dump` 不睡眠地采集一次可用 proc/sysfs 源，忽略视图选择（`-c` 仍限制 CPU）：累计
procstat/schedstat 与 cpuidle 计数、CPU 配置、带单位的当前传感器；读取 schedstat 时不覆盖
源，最多 16 个 cpuidle 状态。传感器部分打印槽位 0–5 的
`power_meter_%02d_label`/`_source`/`[mW]`、hwmon-to-mW 说明、UID 0–3 的
`uncore_source_%02d`/`uncore_frequency_%02d[Hz]`、`temperature_policy` 以及
`Slot`/`Label`/`Temperature[mC]`/`Source` 行（发现 label、`#2` 后缀、不可用 `-`、无传感器
`temperature[mC]: -`）。不计算 delta/rate/百分比/能量，不打开 perf 事件；quiet 选项不改变
主体，`-N` 无效。`-D` 与 `-i`/`-n`、命令、`--probe`、`-l`、非文本格式、显式 PMU/IPC
请求冲突；与 `-a`/`--all`/`-s all`、`-P`、`-H all` 兼容。

### JSON

顶层数组每个区间一个对象。必需元数据：`schema_version`、从 1 开始的 `interval`、实测
`duration_us`、`timestamp`（样本结束 Unix 秒）、`timestamp_ns`（同一墙钟，程序化坐标轴
优先）与 `timestamp_iso`（本地 RFC 3339，9 位小数）；duration 描述测量窗口，不是请求间隔。
每个对象带所选 `summary`、`packages`、`cpus` 区。插槽使用
`package` 身份，CPU 使用真实 Linux `cpu` ID。默认与 `-S` 仅输出 summary 常用 SUM 字段；
`--with-cpu` 增加 `cpus`（18 个常用 CPU 字段，无 packages）；`-a`/`--all`/`-s all` 增加
`packages` 与 `cpus`（全部 80 字段与插槽行）；原始 PMU 仍需 `-p`/`-I` 或 `-s pmu`。显式
选择 CPU 行的组只有在同时选中 summary 字段时才输出 summary 与 CPU 区；仅 CPU 的组/字段
（例如 `cpu`、`core`、`numa`、`cpu_irq`、`cpu_ipc`）未显式包含 summary 字段时省略 summary 区。汇总 `total_busy_percent`、
`any_busy_min_percent`、`any_busy_max_percent` 跟在 `iowait_percent` 后；
`any_busy_max_percent` 后直接是 `ctx_switches`；CPU `irq` 是最后一个 CPU 非常用字段。
每 CPU IRQ 由 `-s sysstat`/`-s irq`、`-s cpu_irq` 或 `-a`/`--all`/`-s all` 选择；默认、
`-S`、`--with-cpu` 不含。

注册表顺序为插槽、汇总常用/非常用、CPU 常用/非常用；每个对象按 scope 顺序输出所选字段，
身份键在前。原始 PMU 列在基础字段后。顶层 section 顺序不是契约。默认 summary 键为
`freq`、`uncore00`–`uncore03`（发现时）、`busy_percent`、`ipc`（自动 IPC 成功时）、
`power00`–`power05`（发现时）、`temp0`–`temp15`（发现时）、`lpi0`–`lpi7`（发现状态）。
`--with-cpu` 的 CPU 常用键为 `cpu`、`package`、`core`、`node`、`freq`、`min`、`max`、
`governor`、`boost`、`busy_percent`、`ipc`、`lpi0`–`lpi7`。汇总 `idle_percent`、
`iowait_percent`、`total_busy_percent`、`any_busy_min_percent`、`any_busy_max_percent`、
`ctx_switches`、`interrupts`、`soft_interrupts` 与 CPU `lpi*_usage`、`idle_percent`、
`iowait_percent`、`irq` 需要显式选择（或 `-a`/`--all`/`-s all`）；原始 PMU 需要
`-p`/`-I` 或 `-s pmu`。功耗/温度/uncore 键固定，不随运行时 label 改变；CPU 行从不包含
温度、功耗或 uncore。缺失/非有限数值与缺失字符串为 `null`；可用 Boost 为布尔；字符串按
JSON 转义。正常退出时数组闭合；异常终止可能留下不完整文档。

### NDJSON

`-f ndjson` 使用相同区间对象、选择与 schema，每行一个完整对象，无外层数组。字符串保留
JSON 转义，因此值内换行不会拆记录。每个样本刷新；空采集不写记录。绘图加载器按内容识别
数组与 NDJSON（含 `.ndjson`/`.jsonl`）；默认严格校验。`--recover-tail` 仅在末尾记录无
换行且为不完整但其他方面合法的 JSON 对象前缀时丢弃它，并在 stderr 报告；完整但无换行的
最终对象可接受。完整格式错误、重复键、非法常量与更早的损坏仍是错误；JSON 数组与 CSV 拒绝
该选项。刷新不保证掉电持久性。

### CSV

一个表头定义布局。默认输出仅汇总：

| 所选 scope | 身份列 |
|---|---|
| 仅汇总 | `Scope`，值 `SUM` |
| 仅插槽 | `Package` |
| 仅 CPU | `CPU`，真实 Linux ID |
| 混合 | `Scope,CPU,Package`；行顺序 `SUM`、`PKG`、`CPU` |

紧凑数据列使用 JSON 键；混合列加 `summary.`、`package.` 或 `cpu.` 前缀。PMU 列为
`pmu.<event>`，混合时为 `summary.pmu.<event>`/`cpu.pmu.<event>`。缺失/越界单元格为空；
Boost 用 0/1。温度列使用 `temp0`–`temp15`（仅数值）。逗号、引号、CR、LF 遵循 CSV 引号
规则。元数据/身份列之后，基础列按汇总、插槽、CPU 分组，各 scope 内按注册表顺序。默认 CSV
为 `Scope` 加常用 SUM 键；`--with-cpu` 使用混合布局（常用 summary 后常用 CPU，无插槽
字段）；`-a`/`--all`/`-s all` 增加汇总非常用字段（含 busy bounds 与 sysstat）、全部六个
插槽字段和 CPU 非常用基础列（含 CPU IRQ）。显式选择 CPU 行的组在未用 `-S` 时输出混合
summary/CPU 行。原始 PMU 列在基础字段后。功耗/温度/uncore 键固定。scope 与有序列必须与
首个表头匹配；能力导致的布局变化在受影响区间前报错，若布局不变 CPU 成员可变化。字段可能
变化时请重启 CSV 或改用 JSON/NDJSON。

### 输出生命周期

`-o`/`--out` 选择统计文件。周期统计默认写 stdout；命令统计写 stderr，子进程保留原
stdout/stderr。因此命令模式下子进程 stderr 与统计默认共用流；JSON/NDJSON/CSV 请用
`-o FILE`。命令模式要求 `--`，并拒绝显式 `-i`/`-n`、`-D`、`--probe`、`-l`。`-o -` 将
统计或发现元数据写 stdout，而不是创建名为 `-` 的文件；命令模式拒绝它及
`/dev/stdout`、`/dev/fd/1`、`/proc/self/fd/1` 等 stdout 别名，因为子进程 stdout 与统计
会共用流。现有目标仅在初始化、基线采集与 formatter 分配成功后打开。输出渐进式写入；后续
失败保留已写前缀并返回非零。新采集覆盖文件；不支持追加。所有成功操作都要求检查 stdout
刷新。SIGPIPE 按 EPIPE 处理，以便退出前清理资源。

### 信号与部分采集

区间模式优雅停止 INT、TERM、HUP、QUIT。停止请求中断区间 sleep；若采集/输出已在进行，
该区间先完成。随后闭合 JSON 数组并刷新已完成输出。NDJSON 与 CSV 只保留完整已刷新记录；
CSV 可为空。零区间完成时 JSON 为 `[]`。有界与无界采集都以 0 退出。

对于 `-n N`（N > 0），在 N 个区间前被中断会在 stderr 打印信号名与完成数：

```text
armstat: interrupted by SIGTERM after 2 of 5 requested intervals
```

计数可为 0。需要完整有界采集的自动化必须检查该诊断或样本数；`-n 0` 不打印，因为没有请求
有限计数。HUP 保留继承的 SIG_IGN；INT/TERM/QUIT 覆盖继承的忽略。命令模式遵循同样的
inherited-HUP 规则，把 INT/TERM/QUIT 转发给子进程组，并按上文保留子进程状态。

### 结构化诊断

`--diagnostics <format>` 选择 `text`（默认；现有 `Error:`/`Warning:`/info/debug 行）或
`json`；`--diagnostics=json` 与 `--diagnostics json` 等价。该选项只影响 stderr；stdout 仍
是正常输出。JSON 模式下每条诊断是一行，带 `diagnostic_schema_version: 1`：`error`
（`code`、`message`、`next`）、`warning`（`code`、`message`）、`info`/`debug`（`message`；
debug 需要 `-d`）。每次运行以恰好一条 `result` 结束，包含
`diagnostic_schema_version`、`status`（`ok`/`error`/`interrupted`）、`exit_code`、
`mode`（`cli`、`help`、`version`、`list`、`probe`、`dump-raw`、`interval`、`command`、
`bundle`）、`requested_intervals`、`emitted_intervals`、`complete`、`interrupted_by`
（信号名或 `null`）。区间计数在 interval/bundle 采集中填充，其他模式为 `null`（包括
command 模式，但 `exit_code` 保留子进程状态）。`--probe` 为 probe 运行本身发 result；
`--bundle` 中 fork 的 probe sidecar 共享 stderr 但不发第二条 result。最终 result 不能替代
检查退出状态与结构化 stdout。Schema：
[armstat-diagnostics-v1.schema.json](../schemas/armstat-diagnostics-v1.schema.json)。

`--diagnostics=json` 在正常解析前从 argv 预扫描（两种形式，遇到 `--` 停止），因此 CLI
解析错误也是 JSON（`mode:"cli"`）。未知选项报告 `cli.unrecognized_option`，有建议时带
`next`；缺少/多余参数报告 `cli.missing_option_argument`/`cli.unexpected_option_argument`。
文本模式打印简短 `Error:`/`Next:` 行。空选择在参数解析或发现后报告
`runtime.no_output_columns`。预扫描只识别字面量 `json`/`text`；非法格式由正常解析拒绝。
code 按区域命名（`cli.*`、`runtime.*`、`pmu.*`、`bundle.*`、`collector.*`、
`aggregator.*`、`command.*`、`cpu.*`、`output.*`）。

`--require-complete` 仅适用于 interval 模式或带 `-n N`（N > 0）的 `--bundle`；与
command/probe/list/Dump 以及无界 `-n 0` 一起使用会被拒绝
（`cli.require_complete_mode`/`cli.require_complete_unbounded`）。有界采集在 N 个区间前
被中断通常以 0 退出，`status:"interrupted"`、`complete:false`、`interrupted_by` 有值；
带 `--require-complete` 时改为发出 `runtime.incomplete_capture` 并以 1 退出，部分数据与
已完成区间仍有效，bundle manifest 记录不完整状态。无界采集没有有限目标：停止请求以 0
退出，`complete:true` 且 `interrupted_by` 记录信号；不能与 `--require-complete` 同用。

诊断不包裹其他进程的 stderr。命令模式下子进程 stderr 可与 JSON Lines 交错；用 `-o FILE`
避免统计也在 stderr，并只把 armstat 诊断对象视为结构化记录。bundle 中 probe sidecar 继承
诊断格式与 stderr，其诊断在父采集开始前出现。Schema 逐行校验，不能证明 result 存在或
stdout/stderr 已分离。

### 探测与列表契约

`--probe` 与 `--list` 默认写文本，接受 `-f json` 输出单个 JSON 文档，支持 `-o`/`--out`
与 `-o -`。`--list` 是静态元数据，`--probe` 读取当前平台；两者都不改变区间 schema。文本
`--list` 字段行以 `*` 标记常用字段，末尾有 `groups=`；JSON 字段带 `groups` 与权威
`common` 布尔。

**Probe。** 文本以 `armstat probe` 与 `probe_schema_version: 2` 开始；JSON 顶层同版本。
缺失的可选身份/拓扑值打印 `unavailable` 并在 JSON 中为 `null`；缺失的 source/device 键
在文本中省略、JSON 中为 null。身份字段：`armstat_version`、`hostname`、`arch`、
`kernel_release`、`cpu_model`、`cpu_implementer`、`cpu_part`、`midr`、`euid`、
`perf_event_paranoid`。拓扑文本：`online_cpus`、`tracked_cpus`、压缩 `selected_cpus`、
`sockets`、`cores_per_socket`、`cpus_per_core`、`numa_nodes`；JSON 在 `cpu` 下为
`online`、`tracked`、`selected`（真实 ID）、`sockets`、`cores_per_socket`、
`cpus_per_core`、`numa_nodes`。

Idle 发现报告 `idle_backend`、`busy_source_requested`、`busy_source_effective`、
`nohz_full_cpus`、`idle_states`、`idle_state_N_name`；JSON 使用 `idle`（`backend`、
`states`、`names`）、`busy_source`（`requested`、`effective`）与顶层 `nohz_full_cpus`。
`busy_source.effective` 是所选策略名，不证明可读性或回退；`nohz_full_cpus` 只是计数。
名字覆盖最多 16 个状态（回退 `LPI-N`）；可见列仍为 0–7。cpufreq 报告 `cpufreq_cpu`、
`cpufreq_driver`、`cpufreq_cpuinfo_cur_freq`/`cpufreq_scaling_cur_freq`（`yes`/`no`）、
`freq_source`；JSON `cpufreq` 含 `available`、`cpu`、`driver`、`cpuinfo_cur_freq`、
`scaling_cur_freq`、`source`。无所选 CPU 时文本 `unavailable`、JSON `available:false`
且字段 null；否则 `available` 为 true、`cpu` 是第一个所选 CPU（即使文件缺失）。`source`
仅在 `cpuinfo_cur_freq` 存在时为该值，否则 `none`。当前 `Freq` 只读
`cpuinfo_cur_freq`；`scaling_cur_freq` 只表示可用性。

候选发现（JSON 形状也见 [schemas/README.md](../schemas/README.md)）：

- Uncore：JSON `uncore_frequency` 含 `supported`（至少一个暴露 UID 00–03 有发现源；
  `cur_freq` 存在不保证可读）、
  `device`/`mhz`（第一个可用 UID 或 null）、`candidate_count`、`candidates`、`devices`
  （最多 4 个 `{uid, device, mhz}`，按 UID 升序，两位 `uid`，可空 `mhz`）。文本增加
  `uncore_freq_supported`、可选 `uncore_freq_device`/`uncore_freq_mhz`、
  `uncore_freq_candidates`、`uncore_freq_candidate_N`、每 UID 的
  `uncore_device_<i>_uid`/`_device`/`_mhz`（索引 0–3；不可读打印 `unavailable`）。
- 功耗：JSON `package_power` 含 `available`（至少一个表计 `mw` 可读）、`mw`、`source`
  （第一个可读表计，最低索引，不是求和）、`candidate_count`、`candidates`、`meters`
  （最多 6 个 `{index, label, source, mw}`，按槽位顺序，可空 `mw`）。文本增加
  `package_power_mw`、`package_power_source`、`package_power_candidates`、
  `package_power_candidate_N`、每表计 `power_meter_<i>_index`/`_label`/`_source`/`_mw`
  （槽位索引 0–5；不可读打印 `unavailable`）。
- 温度：JSON `temperature` 含 `policy`（始终 `sensors`）、`sensor_count`、
  `per_core_power`、`sensors`（`{slot, label, source, path, value_mc}`；`source` 为
  `thermal_zone` 或 `hwmon`；不可用时 null）。文本增加 `temperature_policy`、
  `temp_sensors`、`per_core_power`、`temp_sensor_<i>_slot`/`_label`/`_source`/`_path`/
  `_value_mc`。`_label` 是汇总表头清理前的发现 label；slot 稠密。
  `temp_sensors`/`sensor_count` 统计存在传感器，不是 slot span。

候选数组最多 16 项；计数报告总发现数。即使存在超过 16 个旧候选，已暴露的 uncore UID
设备也始终包含在候选数组中。`devices` 最多 4 项，`meters` 最多 6 项，传感器
最多 16 项。`uncore_frequency.devices` 与 `package_power.meters` 在 probe schema 2 内是
增量字段，保留字段不变。已移除字段：`memory_bandwidth` 与 `mem_bw_*` 文本键、
`package_power_note`、`temp_cpu_mapping`/`cpu_temp_mapping`、per-sensor `numa_node`、
非 sensors 策略值。

PMU 发现是 open-only。文本报告 `pmu_cycles`、`pmu_probe_cpu`、`pmu_cycles_errno`、
`pmu_requested_events`、`pmu_requested_open`、`pmu_requested_errno`、`pmu_note`；JSON
使用 `pmu`（`no_perf`、`cycles`、`probe_cpu`、`cycles_errno`、`cycles_error`、
`requested_events`、`requested_open`、`requested_errno`、`requested_error`、`note`）。
无显式请求时文本 `none`/`unavailable`、JSON null。`cycles` 检查在第一个所选 CPU 上打开
并关闭一个事件。显式 `-p`/`-I`/PMU-IPC 选择在第一个所选 CPU 上把请求列表作为一组打开；
显式 IPC 合并 cycles/instructions 并在可用时更新 `probe_cpu`。不做调度或 per-CPU 验证，
请在采集中确认。`-P` 跳过 perf 探测并设置 `no_perf: true`、`cycles: false`、probe 字段
null 与 disabled note。`-c` 限制 CPU（关键字需要 topology）、`-B` 设置 Busy/Idle 提示、
`-d` 可用、`-o` 写报告；`-s`/`-H` 不限制发现。`--probe` 与 `-i`、`-n`、`-N`、`-l`、
`-D`、命令模式、非 text/json 格式冲突；`-P` 与显式 PMU/IPC 请求冲突。

**List。** 文本打印组、精确字段（常用带 `*`、稳定 ID、scope、type、unit、label、JSON
key、groups）与 PMU 事件。图例为 `* marks default/common fields (same as JSON "common":
true).`；footer 说明 CPU 行组、`-S`、`-a`/`--all`/`-s all`、显式原始 PMU、`--cpu`
ID/区间或 `core`/`package`、`-s irq` 作为 sysstat 别名、`-s cpu_irq` 仅 CPU IRQ、
`pkg`/`package`。JSON 输出 `list_schema_version: 2`，含 `groups`（`name`、`aliases`、
`description`、`field_group`、`row_group`、`enables_cpu_rows`、`included_in_all`、
`opt_in`）、`fields`（`id`、`scope`、`type`、`unit`、`label`、`json_key`、`json_path`、
`description`、`availability`、`common`、`groups`）、`pmu_events`（`name`、
`description`、`unit`、`json_paths`）与 9 条 `notes`。`json_path` 相对单个区间
（`summary.<json_key>`、`packages[].<json_key>`、`cpus[].<json_key>`；身份为
`packages[].package`、`cpus[].cpu`）。`availability` 为 null 表示无特殊前置条件，不保证
可用；`common` 恰为默认视图字段。`pmu` 的 `included_in_all:false`、`opt_in:true`；
`all` 的 `included_in_all:false`、`enables_cpu_rows:false`；`enables_cpu_rows` 对 `cpu`、
`core`、`numa`、`freq`、`freq-config`、`idle`、`idle-usage`、`pmu`、`sysstat`、`ipc` 为
true。`uncore`、`power`、`temp` 仅汇总（`enables_cpu_rows:false`、`included_in_all:true`、
`opt_in:false`）；`uncore`（别名 `uncore`/`uncore_freq`）选 `uncore00`–`uncore03`
（`groups:["freq","uncore"]`），`power`（别名 `power`）选 `power00`–`power05`，`temp`
（别名 `temp`）选 `temp0`–`temp15`。Notes 覆盖选择/组规则（note 2）、原始 PMU（note 5）、
`included_in_all`/`opt_in`（note 7）、常用默认与完整视图（note 8）。字段/notes 按人读顺序
输出（80 字段/55 常用、15 组、17 PMU 事件、9 notes；精确计数/顺序见[字段选择](#字段选择)）。

`--list` 读取注册表，不初始化采集或探测。测量/视图选项被接受但忽略（不产生空选择错误）；
非法值与无效组合仍失败。`--list` 只接受 text/json，支持 `-o`，与 `--probe`、`-D`、命令
模式、非 text/json 格式冲突。`-c core`/`-c package` 在解析阶段可用。本 CLI 不输出
`list_schema_version: 1`；MCP `armstat_list` 为兼容旧二进制接受 v1 或 v2。静态输出使用
`Temp1`–`Temp16` 与 `power1`–`power6` label；运行时表头使用发现 label。Schema：
[armstat-list-v2.schema.json](../schemas/armstat-list-v2.schema.json)。

### 证据包与自动化采集

`armstat --bundle DIR` 在一个**新**目录中写入一个区间采集加发现、版本与 manifest sidecar。
它仅支持区间模式，与 `-o`、`--probe`、`--list`、`-D`、命令模式冲突。已存在路径（包括空
目录）在采集前被拒绝且永不覆盖。采集默认 NDJSON；显式 `-f text|json|ndjson|csv` 选择
`capture.txt`/`.json`/`.ndjson`/`.csv`。无选择时仅常用 SUM；`--with-cpu` 采集常用 CPU
视图；`-a`/`--all`/`-s all` 采集全部 80 字段加插槽与 CPU 行。`fields.json` 记录 `common`
元数据。

| 文件 | 内容 |
|---|---|
| `capture.{ndjson,json,csv,txt}` | 区间导出；JSON/NDJSON/CSV 使用 `schema_version: 9`，文本无版本字段 |
| `probe.json` | Probe 报告（`probe_schema_version: 2`），采集前生成 |
| `fields.json` | List 元数据（`list_schema_version: 2`），含 `common` 与阅读顺序 |
| `version.txt` | 与 `armstat -v` 相同 |
| `manifest.json` | `manifest_schema_version: 1`；通过 `.tmp` 与 rename 原子写入 |

probe sidecar 在父采集初始化前由 fork 的 armstat probe 子进程采集。子进程继承权限与
CPU/Busy-source/PMU/IPC 选择，运行 open-only probe JSON，写 `probe.json`，不发单独 result；
其诊断按所选格式写 stderr，并出现在父采集之前。probe 仍为 open-only；请在采集中确认调度与
per-CPU 可用性。

manifest 记录 `manifest_schema_version`（1）、`armstat_version`、`mode`（`"bundle"`）、
`status`（`ok`/`error`/`interrupted`）、`exit_code`、`created_at_unix`、`created_at_utc`、
`command`（原 argv）、`capture`（`file`、`format`、`schema_version`——JSON/NDJSON/CSV 为
9、文本为 null——`requested_intervals`、`emitted_intervals`、`complete`、
`interrupted_by`）、`probe`（`file`、`schema_version`、`status`）、`fields`（`file`、
`list_schema_version`、`status`）、`version_file`、`diagnostics`（`"json"`/`"text"`）。
`status` 在有界采集于请求数前收到信号时为 `interrupted`（无论是否 `--require-complete`），
其他非零退出为 `error`，否则 `ok`。`capture.complete` 仅在写入器以 0 退出且达到有界目标
（或无界采集）时为 true；`-n 0` 下停止请求以 0 退出并记录 `complete:true` 与
`interrupted_by`，不能与 `--require-complete` 同用。

生命周期：目录以 0755 创建；父目录必须存在且可写。probe/`fields.json`/`version.txt` 失败
属于采集前失败：armstat 删除已创建文件与新目录并以 1 退出。sidecar 存在后，初始化或采集
失败保留目录并写 `status:"error"`、进程 `exit_code`、`capture.complete:false` 的 manifest；
采集文件可能缺失、为空或为有效前缀。带 `--require-complete` 时，被中断的有界采集发出
`runtime.incomplete_capture`、以 1 退出并记录 `status:"interrupted"`、`exit_code:1`、
`capture.complete:false`；不带时同样中断以 0 退出并记录相同的 interrupted/partial manifest
字段。manifest 写/rename 失败以 1 退出；采集前或 manifest 步骤失败可能没有 `manifest.json`。
采集写文件而非 stdout；stdout 保持为空，诊断写 stderr。不支持追加或覆盖模式。

仍支持手动 sidecar，且不嵌入区间导出：

```bash
armstat --probe -f json -o probe.json
armstat --list -f json -o fields.json
armstat -v > armstat-version.txt
armstat --with-cpu -f ndjson -o capture.ndjson -i 1 -n 300
```

单独采集时使用相同权限与显式 PMU/IPC 选择；将 sidecar 放在采集旁并记录命令行/选择。自动化
请用有界 `-n N`、`-o FILE` 与 JSON/NDJSON。Manifest schema：
[armstat-manifest-v1.schema.json](../schemas/armstat-manifest-v1.schema.json)。

### JSON Schema 与生成

[schemas/](../schemas/README.md) 包含 Draft 2020-12 schema；文件名与每个 schema 强制上表
的契约版本。List 与 interval schema 由实时 `--list -f json` v2 元数据生成，字段注册表、
JSON 路径、scope、type、common 标志与顺序共享单一来源。Probe、diagnostics 与 manifest
schema 是 [scripts/generate_schemas.py](../scripts/generate_schemas.py) 中的静态模板；
生成器只用标准库，校验示例需要可选 `jsonschema`。
[schemas/README.md](../schemas/README.md) 是详细校验指南；不要在此复制。

interval schema 校验单个区间对象，不是数组：校验每个 JSON 数组元素或每个非空 NDJSON 行。
CSV、文本、raw 快照与文本诊断不在这些 schema 内。schema 使用
`additionalProperties: false`；增加字段/section 需要重新生成（不兼容时提升契约版本）。
它们校验结构、版本、身份与可空性，不校验指标算术、跨字段公式、候选计数、时间戳一致性或
平台行为。list schema 要求每字段有布尔 `common`，不硬编码字段 ID、计数或 common 值；
字段或阅读顺序变化时必须重新生成 interval schema。当前契约：interval v9、list v2、
probe v2、diagnostics v1、manifest v1。MemBW 移除删除 interval v9 的 `summary.mem_bw`
与 probe v2 的 `memory_bandwidth`；uncore/功耗/温度变化在既有版本内重新生成 interval v9
与 probe v2。严格 schema 拒绝携带已移除属性的旧导出，新 probe JSON 无法通过仍要求
`memory_bandwidth` 的旧副本。JSON 对象成员顺序不是语义契约，但生成的 interval 属性遵循
注册表顺序。Diagnostics 逐行独立校验；采集前失败的 bundle 可能没有 manifest，存在
manifest 时其 `status`/`capture.complete` 是写入器记录的结果。用 `make schemas` 生成，
`make schema-check`（也属于 `make test`）校验。生成器接受 `--armstat PATH`、
`--list-json FILE`（互斥）、`--out-dir DIR`、`--check`；默认 `./armstat` 与
`<repo>/schemas`。安装后 schema 与 README 位于 `PREFIX/share/armstat/schemas`。

### MCP 适配器

`armstat-mcp`（来自 [scripts/armstat_mcp.py](../scripts/armstat_mcp.py)）是本地、仅标准库
的 MCP stdio 适配器，在 stdin/stdout 上使用换行分隔的 JSON-RPC 2.0；日志与 `--verbose`
写 stderr，stdout 只承载协议消息。不启动 daemon，不监听网络。

调用 `armstat-mcp [--armstat PATH] [--verbose] [--version] [--self-test]`。armstat 可执行
文件按 `--armstat`、`ARMSTAT_BIN`、`PATH` 顺序解析；缺失/不可执行返回结构化工具错误。
`--self-test` 运行 hermetic mock 协议/工具检查，并在设置 `--armstat`/`ARMSTAT_BIN` 时也
测试真实二进制。所有工具接受 `timeout_seconds` 0.1–90000。服务器协商 MCP 协议版本
`2025-06-18`（最新）、`2025-03-26`、`2024-11-05`，声明 `tools.listChanged:false`，支持
`initialize`、`ping`、`tools/list`、`tools/call`（及 `notifications/initialized`）。拒绝
JSON-RPC batch；parse、invalid request、unknown method、invalid params、internal errors 使用
标准码（`-32700`、`-32600`、`-32601`、`-32602`、`-32603`）。

| 工具 | 参数 | 行为与限制 |
|---|---|---|
| `armstat_list` | `timeout_seconds`（默认 30） | 运行 `armstat --list -f json`；仅静态元数据。接受 list v1 或 v2；v2 含 `common` 与人读顺序元数据。`structuredContent` 是 list 文档。 |
| `armstat_probe` | 可选 `cpu`、`busy_source`、`pmu_events`、`ipc`、`no_perf`、`timeout_seconds`（默认 60） | 带选择参数运行 `armstat --probe -f json --diagnostics=json`。旧 armstat 拒绝 `--diagnostics` 时回退并报告 `diagnostics_fallback:true` 与文本诊断。Open-only；返回 `kind`、`probe`、`diagnostics`、`result`、命令元数据与耗时。 |
| `armstat_capture` | 必填 `iterations` 1–3600；`interval` 0.000001–86400（默认 1.0）；`iterations * interval <= 86400`；`format` 为 `json`/`ndjson`/`csv`；可选 `show`、`hide`、`cpu`、`pmu_events`、`ipc`、`no_perf`、`busy_source`、`timeout_seconds` | 强制 JSON 诊断、`--require-complete`、有界 `-n`、`-o` 到临时文件；默认超时 `min(90000, max(10, duration + 10))`。返回 `records`、`raw`、`diagnostics`、`result`、区间计数、命令元数据与耗时。不完整/超时/不可解析/失败返回 `isError:true` 与结构化详情（`incomplete_capture`、`armstat_timeout`、`invalid_output`、`armstat_failed`、`unsupported_option`）。 |
| `armstat_bundle` | 必填 `iterations` 1–3600 与新 `directory`；与 capture 相同的选择/区间/格式选项，`format` 默认 `ndjson`；`timeout_seconds` 同上 | 运行 `armstat --bundle DIR ... --diagnostics=json --require-complete`。拒绝已存在路径。返回 `kind`、解析后的 `manifest`、`manifest_path`、相对 `files`/`file_details`、诊断、result、计数与耗时。错误包括 `bundle_unsupported`、`bundle_missing`、`bundle_empty`、`bundle_unreadable`、`manifest_missing`、`manifest_invalid`、`incomplete_capture`、`armstat_timeout`。超时/失败可能留下部分 bundle 目录，重试前删除。 |

工具成功结果包含 `content`（一个序列化同一对象的文本块）、`structuredContent`（对象）与
`isError:false`；`armstat_list` 直接返回元数据文档，其他工具包含 `kind`。失败使用
`isError:true` 与结构化 `{kind, error:{code, message, hint?, details?}, ...}`，可用时带
command、exit、diagnostics、result 与部分输出。语义参数错误用 `invalid_arguments`；二进制
失败用 `armstat_not_found`、`armstat_not_executable` 或 `armstat_spawn_error`；协议问题用
JSON-RPC 错误。MCP capture/bundle 遵循 CLI 选择规则。无选择参数时仅采集常用 SUM；通过
`show` 组/字段（如 `show:"cpu"` 或 `show:"all"`）、`hide`、`pmu_events`、`ipc` 改变选择。
MCP 没有 `--with-cpu` 与 `-S`；组合 `show` 组/字段，或用精确汇总字段 ID / `hide:"cpu"` 获得
仅汇总采集。`show` 转发到 `-s`，因此 CPU 行组会包含 CPU 行。`pmu_events` 同时命名
`cycles` 和 `instructions` 且选择了 IPC 字段时同样返回 IPC；其他列表不隐含 IPC，除非请求
`ipc`。适配器没有 command-mode 工具，不自行实现遥测，真实 probe/capture 数据需要 ARM64
Linux 源：非 ARM 主机上 `armstat_list` 可用，probe/capture 返回结构化错误。详见
[schemas/README.md](../schemas/README.md) 与上文探测/列表契约。

## 范围边界

armstat 是面向 ARM64 Linux 服务器的区间采样器，报告 Linux sysfs/procfs/hwmon/perf 数据源，
不替代 cpupower、lm-sensors 或 perf；它不是 daemon、远程采集器、时序数据库或 Web 仪表盘，
也不提供 per-core 功耗或温度。绘图工具离线处理已保存采集。证据包是普通文件；
`--probe`/`--list` 是时间点发现 sidecar，不是嵌入的采集元数据。Open-only PMU 结果、静态
list 元数据与 schema 校验不能证明调度、per-CPU 可用性或硬件行为；请在采集与目标服务器上
确认。`armstat-mcp` 是同一 CLI 契约上的本地 stdio 适配器。VM/容器运行与主机结构检查只
验证契约和可移植性。`-c core`/`-c package` 需要可读的 Linux sysfs CPU topology；仅解析
成功不证明 topology 可访问。`TotlBusy%`/`AnyBusyMin%`/`AnyBusyMax%` 是基于有效所选 CPU
`Busy%` 的软件估计；ARM64 没有 Intel `MSR_PKG_ANY_CORE_C0_RES` 的通用等价物，无法给出精确
`Any%C0`。每 CPU IRQ 依赖可读的 `/proc/interrupts` 表头包含所选 CPU 列且至少有一行完整
per-CPU 计数；它不同于全局 `/proc/stat` 计数器。

## 导出画图

绘图是可选离线分析层：`armstat` 采集/导出，`armstat-plot` 将一份或多份已保存导出转换为
时间序列图、分布图、热力图、排名图或静态 HTML 报告；不采集实时数据，也不是仪表盘、报告
平台或字段浏览器。需要 Python 3 与 matplotlib，例如：

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install matplotlib
armstat -S -f json -o summary.json -i 1 -n 60
armstat --with-cpu -f csv -o cpus.csv -i 1 -n 60
armstat-plot summary summary.json --preset freq
armstat-plot summary summary.json --y power00 --y2 temp0
armstat-plot cpu cpus.csv --preset busy --top 8
```

统一入口是 `armstat-plot`，子命令为 `summary`（SUM scope 导出）、`cpu`（CPU scope 导出）、
`report`（静态 HTML 报告）。输入为 JSON 数组、NDJSON 或当前 CSV；内容识别与字段投影遵循
上面的导出契约。`--recover-tail` 丢弃末尾一个截断的 NDJSON 记录并在 stderr 报告；JSON 与
CSV 拒绝该选项。`-l/--list`（`--list-fields` 别名）与 `--list-cpus` 接受单个输入并打印可用
数值字段或 CPU。长选项不区分大小写且 `-`/`_` 等价；短选项区分大小写；
`-o/--out/--output` 写图，`-f/--format` 选 `png`/`svg`/`pdf`，`-?` 打印帮助。preset 名与
choice 值不区分大小写。

### 基础层：单输入、默认 overview 或显式选择

没有 `--preset`/`--y` 时，summary 画可用默认 overview 字段：`freq`、可用数值
`uncore00`–`uncore03`、可用数值 `power00`–`power05`、可用数值 `temp0`–`temp15`、`ipc`、
`busy_percent`（`Summary Overview`）；CPU 画可用 `freq`、`busy_percent`、`ipc`
（`CPU Overview`）。可用 uncore UID 按 UID 顺序并入 Freq panel；若 `freq` 不可用但 UID
有数值，panel 包含可用 UID。可用功耗槽位按槽位顺序并入 Power panel，温度槽位按槽位顺序并入
Temp panel。缺失 overview 字段跳过并在 stderr 告警；缺失 uncore UID 不告警，缺失 Power
panel 告警 `Power`，缺失 Temp panel 告警 `Temp`。若没有任何 overview 字段有数值，错误指向
`--preset` 或 `--y`。显式 summary 图不会静默截断大型序列；CPU 图遵循下方自动 top 规则。

汇总 preset：

| Preset | 字段 | 采集 |
|---|---|---|
| `freq` | `freq` 加按 UID 顺序的可用数值 `uncore00`–`uncore03` | cpufreq 存在时默认常用 `-S`；UID 有数值时加入 |
| `power` | 按槽位顺序的所有可用数值 `power00`–`power05`；标题 `Power` | 存在功耗表计时默认常用 `-S`；至少一个数值槽位 |
| `temp` | 按槽位顺序的已导出数值 `temp0`–`temp15` | 存在温度传感器时默认常用 `-S` |
| `busy` | `busy_percent` | 默认常用 `-S` |
| `ipc` | `ipc` | PMU 事件，例如 `-S -s ipc` 或 `-p cycles,instructions` |
| `throttle` | 按顺序：可用 `freq` + `uncore00`–`uncore03`（Freq panel）、可用数值 `power00`–`power05`（Power panel）、可用数值 `temp0`–`temp15`（Temp panel）、`ipc`、`busy_percent` | 默认常用 `-S` 加 IPC；仅单输入 |

CPU preset：`freq`、`busy`（常用 CPU 行）、`ipc`（PMU 事件）、`hotspot`
（`busy_percent`、`freq`；默认按 max Busy% 取前 8，除非给出 `-c`/`--top`/`--group-by`；
仅单输入）。

`freq` preset 要求 `freq`，并按 UID 顺序追加数值 `uncore00`–`uncore03`；扩展为多个 UID
panel 时仍保持标题 `Freq`。规范 uncore 字段为 `uncore00`–`uncore03`（label
`Uncore00`–`Uncore03`，MHz，不区分大小写）。旧名称 `uncore`、`uncorefreq`、`uncoremhz`、
`uncore_freq` 解析到 `uncore00`；仍含字面量 `uncore_freq` 的 JSON 可用
`--y uncore_freq` 选择（label `UncoreFreq`），但 `freq` preset 不加入它。CPU 图把 uncore
视为仅汇总。

规范功耗字段为 `power00`–`power05`（仅汇总，mW，不区分大小写；label `Power1`–`Power6`，
字面量旧 `power` 为 `Power`）。旧名称 `power`、`power_mw`、`power(mw)` 在存在时解析到
`power00`。`power` preset 要求至少一个数值槽位并追加所有可用数值槽位；overview/throttle
把相同槽位并入 Power panel，全部无数值时告警 `Power` 并跳过，不逐个告警缺失槽位。对比要求
解析后的字段完全一致；功耗槽位集合不同会以 `resolves to different fields` 失败。
`energy`/`joules` 不是可识别名称；字面量旧 JSON `power` 可用 `--y power` 选择，但
preset/overview/throttle 不加入它，`power_mw`/`power(mw)` 不会回退到它。旧 CSV `power`
列规范化到 `power00`。

规范温度字段为 `temp0`–`temp15`（仅汇总，°C，不区分大小写；label `Temp1`–`Temp16`，
字面量旧 `temp` 为 `Temp`）。`temp` preset 追加所有可用数值槽位并保持标题 `Temp`；
overview/throttle 使用相同槽位。加载器保留 `vdie0`–`vdie3`、`vdie0(c)`–`vdie3(c)`、
`temp_vdie0`–`temp_vdie3` 作为 `temp0`–`temp3` 的别名；旧 CSV 温度表头规范化到
`temp0`–`temp3`。CPU 图把温度视为仅汇总并提示 `armstat-plot summary --preset temp`。
内存带宽不是规范绘图字段，也没有 preset 或别名：`MemBW`/`MiB/s` label 与 `membw`/`mem`
别名已移除，preset/overview/throttle 忽略旧 `mem_bw`。仍带 `mem_bw` 列的旧导出可用
`--y mem_bw` 显式选择；新导出不再包含它。

`--y FIELD`/`--y1 FIELD` 选第一个 panel；`--y2` 到 `--y10` 最多再加九个（共十个）。每个
字段是独立共享 x 轴的 panel，绝不是第二 y 轴。1–5 个 panel 单列；6–10 个使用 5×2 网格
（y1–y5 左，y6–y10 右，十个正好每边五个）。preset 不能与 `--y`/`--y1`..`--y10` 同用。

标题：`Summary Overview`（默认）、`Throttle`（throttle）、单字段 label（`Freq`）、
`Freq vs Temp1`（两个）、`Summary: Freq, Power1, Temp1`（三个及以上）；对比追加
` — comparison`。CPU 标题：`CPU Overview`、`CPU Freq`、`CPU Busy% vs Freq`、
`CPU: Freq, Busy%, IPC`；分组追加 ` by core`/` by node`；对比追加 ` — comparison`。CPU
标题记录生效的 top 选择（如 `CPU Overview (top 8 of 10 CPUs by max Busy%)` 或
`CPU Freq (top 8 of 10 CPUs by avg Freq)`）；hotspot 标题记录所选数量与规则。`--title`
覆盖。

已移除汇总 preset `power-temp`、`idle-lpi`、`busy-bounds`、`sysstat` 与 CPU preset
`idle`、`iowait`、`irq`。请用显式字段，例如 `--y power00 --y2 temp0`、
`--y busy_percent --y2 idle_percent`、`--y lpi0`、`--y idle_percent`、
`--y iowait_percent`、`--y irq`、`--y ctx_switches --y2 interrupts` 或
`--y total_busy_percent --y2 any_busy_min_percent`。缺失已知字段的采集提示仍指向所需
`-S`/`-s`/`-p` 选项。

### 图表类型

`--chart` 选择渲染方式。默认 `line` 画上方描述的分层时间序列 panel。非折线图仅支持单输入，
拒绝非 1 的 `--smooth`，并在自动生成文件名后追加 `__<chart>`；显式 `-o` 路径保持不变。
`--stats`、`--last`、`--sample-range`、`--start-time`/`--end-time`、`-c/--cpu`、`--top`、
`--group-by`/`--aggregate`、`--raw-labels`、`-f png|svg|pdf` 仍按下文规则生效。

Summary 图表：

- `box` 在每个解析后的 panel 中为每个字段画箱线图（中位数、四分位距、1.5×IQR 须线、离群点
  为圆点）。panel 分组与 1–5 / 6–10 布局同折线图，因此同单位字段（例如温度或功耗槽位）共用
  panel。标题追加 `— distribution` 或 `— distributions`。
- `hist` 将每个 panel 的字段叠加为共用 bin 边界的直方图，按最大字段样本数使用 8–60 个 bin。
  标题追加 `— histogram` 或 `— histograms`。叠加直方图在每个 panel 只有一个字段时最清晰；
  槽位较多（例如全部温度传感器）时 `box` 通常更易读。

CPU 图表：

- `heatmap` 为单个字段画 CPU（或组）× 时间热力图。默认 overview 与 `--preset hotspot` 使用
  Busy%，Busy% 不可用时用 CPU 覆盖最广的 overview 字段；显式 preset 必须解析为一个字段，
  `--y`/`--y2` 也只能给一个。与 line/bar/box 不同，热力图不应用自动 top-8 规则：除非用
  `-c`/`--top`/`--group-by` 收窄，否则显示所有所选 CPU/组。超过 720 个样本的采集每行最多
  聚合为 720 个时间桶；缺失数据画为灰色。色条标明字段与单位。标题追加 `— heatmap`。
- `bar` 为单个字段画所选 CPU/组的水平排名：条形长度为平均值，须线跨所选样本的 min–max，
  行按平均值降序排列。当前排名值仍负责选择 top N（hotspot 与默认 overview 默认 max）。
  自动 top-8 规则仍生效，标题记录 top 选择并追加 `— ranking`（用 max/last 选 top 时追加
  `— average ranking`）。`--group-by` 把每组聚合为一条。未给 preset/字段时，
  `heatmap`/`bar` 选 Busy%（或主 overview 字段），并接受 `--preset hotspot` 作为 Busy%。
- `box` 为每个解析后的字段 panel 画逐 CPU/组分布；支持多字段（例如 `--preset hotspot` 得到
  Busy% 与 Freq 两个 panel），遵循自动 top-8 规则，支持 `--group-by`，标题追加
  `— distribution` 或 `— distributions`。箱体按主字段平均值降序排列。

`--rank-by avg|max|last` 按下文规则选择 top-N 的排名值，不改变 bar/box 的显示顺序。

### CPU 选择与上限

`-c/--cpu` 接受升序 ID/区间（`0-3`、`0..3`、`0,1,4-7`）。单输入时，独立且不区分大小写的
`core`/`package` 从导出 topology 选择每组第一个 CPU，类似 `armstat -c`；这是代表选择，
不是聚合。反转区间、空项、区间内混合分隔符、大于 1023 的 ID、关键字与 ID 混合都被拒绝。
导出中缺失的请求 ID 跳过并告警；对比拒绝关键字。

`--top N` 是可见主选项：在 `-c` 与分组后选择 N 个 CPU/组。`--rank-by avg|max|last` 选择
排名值（默认 `avg`；hotspot 与默认 CPU overview 为 `max`），通常需要 `--top`，但也可调整
自动 top-8 选择。`--group-by node|core` 聚合每组所有 CPU；`--aggregate avg|max|min` 默认
`avg` 且需要 `--group-by`。`--group-by` 与 `--top` 仅单输入。

没有 `-c`、`--top` 或 `--group-by` 时，任何超过 8 个 CPU 的折线/柱状/箱线 CPU 图自动选
top 8：默认 overview 与 hotspot 按主字段 max 排名（overview 在所选 CPU 都有 Busy% 时优先
Busy%，否则选 CPU 覆盖最广的可用 overview 字段，并列按字段顺序）；其他图按 avg（或
`--rank-by`）。标题记录规则。`-c`、`--top`、`--group-by` 可覆盖；显式选择/分组可超过 8。
热力图是例外：除非 `--top` 或 `-c` 收窄，否则显示所有所选 CPU/组。折线图估计线数超过 24
（实体 × 字段，或对比时 × 输入）时告警；这是警告，不是限制。

### 时间窗口

`--sample-range START:END` 先应用（从 1 开始，闭区间）。然后 `--start-time`/`--end-time`
按闭区间墙钟边界过滤（ISO 8601 带 offset 或 naive 本地时间，或 Unix 秒）。整秒结束边界
包含整个秒；ISO 仅日期结束覆盖整个本地日历日（含 DST）；小数结束边界是精确时刻；
`--start-time` 始终精确。`--last N` 只保留每个输入所选窗口的最后 N 个样本。
加载器在流式读取时只保留这 N 个样本。

### 渲染与标签

标题使用人类可读 label；`--raw-labels` 恢复原始 ID（高级）。轴 label 带单位（`Freq (MHz)`、
`Busy%`、`Temp1 (degC)`）。单序列 panel 不显示图例。1–5 个 panel 的 Summary 折线图在每个
多序列 panel 右侧单独放紧凑图例（≤6 条单列，>6 条两列），并加宽图幅以保持绘图区尺寸；同一
图中的单序列 panel 该侧留空。6–10 panel 网格、单 panel 超过 16 条序列以及 CPU/分组多 panel
图仍共用一个图例。CPU/分组共享图例每个实体只列一次；panel ylabel 标识字段。每个字段族有自己的 y 轴 label；
panel 共享 x；没有左右轴提示或图内注记。Summary panel 先使用 10 个深色，第 11–20 个字段
使用对应浅色，因此 16 个温度槽位颜色互不相同。告警写 stderr。

1–5 个 panel 单列；6–10 个使用 5 行 × 2 列网格（y1–y5 左，y6–y10 右），未用右轴隐藏。
有限点不超过 20 的序列加圆点标记；更大的序列降采样并保留极值与缺失边界。单样本/零跨度轴
显式给出范围（时间 ±1 s、样本 ±0.5）；对比范围覆盖每个输入。跨度不超过 5 s 使用带秒的
完整日期时间；不超过 10 min 使用 `HH:MM:SS`；更长使用自适应格式。`--smooth N` 做滚动
平均；`-f/--format png|svg|pdf`、`-o/--out/--output`、`--output-dir`、`--title` 控制输出。

### 拓展层

**对比。** 多输入启用对比模式。解析后的字段或 preset 必须完全一致；没有
`--common-fields` 调和，也没有图内跳过字段注记。汇总输入某字段无任何数值时告警并跳过该行；
所有输入都无请求字段数据时报错。CPU 对比对每个输入应用 `-c` 并叠加交集；缺失请求 ID 按输入
报告，清单不同告警哪些 CPU 不在某些输入中。公共 CPU 在任一输入都无请求字段数据时报告并
跳过。`--label` 为每个输入设置一个图例 label（默认文件名 stem，重复编号）。对比需要显式
`--preset` 或 `--y`/`--y1`..`--y10`；默认 overview 仅单输入。

对比默认 elapsed 对齐（每个输入首样本起的秒数，`elapsed time (s)`；样本索引轴为
`elapsed samples`）。`--align wall` 使用绝对时间并归一化到第一个输入时区。对比最多 4 输入
× 8 公共 CPU；更大集合报错并给出收窄建议。估计线数超过 24 告警。`--group-by`、`--top`、
非默认 `--rank-by`、`hotspot`、`throttle` 仅单输入。对比配合 `--stats` 输出各输入统计，
不做跨输入排名。

**统计（`--stats`）。** 汇总图在 stdout 打印 `stats:` 头（样本数与窗口），随后每字段一行：
`n`、min、avg、max、p95（nearest-rank）与首次峰值时刻/值。CPU 图按主字段用 `--rank-by`
（或 hotspot 的 `max`、默认 overview 的 max Busy%）对所选 CPU/组排名，输出每实体
min/avg/max/p95/peak；未显示实体列为 `Not shown`，其他绘制字段随后给副表。分组排名 label
在非默认时包含聚合依据（`avg of max aggregates`）。统计在 `wrote <path>` 前打印。

**问题预设。** `--preset throttle`（汇总、单输入）使用汇总 overview 的字段与顺序：可用
`freq` + `uncore00`–`uncore03`（Freq panel）、可用数值 `power00`–`power05`（Power
panel）、可用数值 `temp0`–`temp15`（Temp panel）、`ipc`、`busy_percent`；缺失字段告警后
跳过（缺少 Power panel 时告警 `Power`），标题 `Throttle`。`--preset hotspot`（CPU、单输入）
画 Busy%+Freq panel，未给 `-c`/`--top`/`--group-by` 时按 max Busy% 取前 8；标题记录数量/规则（如
`CPU Hotspot (top 8 of 10 CPUs by max)`）。`--stats` 对 hotspot 按 max 排名并列出未显示
CPU。

**高级原始标签。** `--raw-labels` 在图例、轴与基于字段的标题中恢复原始字段 ID 与冒号风格
label，面向机器处理流程。

### HTML 报告

`armstat-plot report` 从已保存导出或证据包生成静态、自包含的 HTML 报告：

```bash
armstat -S -f json -o summary.json -i 1 -n 60
armstat --with-cpu -f json -o cpus.json -i 1 -n 60
armstat-plot report summary.json cpus.json -o report.html

armstat --bundle evidence --with-cpu -f ndjson -i 1 -n 300
armstat-plot report evidence/ -o report.html
```

报告是单个 HTML 文件，内联 CSS 并嵌入 SVG 图；不启动服务器、不加载外部脚本/样式、不访问
网络。它复用 summary/CPU 加载器与图表渲染器，不采集实时数据。

**输入与选项。** `INPUT...` 可以是一个 summary 导出、一个 CPU 导出、一个合并导出或一个
证据包目录；可同时传一个 summary 和一个 CPU 导出，多个同类导出被拒绝（不支持对比报告）。
bundle 含 `manifest.json`，采集文件来自 `manifest.capture.file`（必须是 bundle 内相对的
普通 json/ndjson/csv 文件；拒绝绝对路径、`..` 越界、越界符号链接、目录/设备与文本采集）。
存在时读取 `probe.json`、`version.txt`（报告不使用 `fields.json`），无 manifest 时回退
查找采集文件并报告受限元数据；`probe_schema_version` 非 2 的 probe 会被拒绝。
`--probe-json FILE` 提供/覆盖 probe。`-o/--out/--output` 设置输出（默认
`<input>__report.html` 或 `<bundle>__report.html`，即使输入为 `.` 也解析到 bundle 旁）；
输出不得覆盖输入、采集、manifest、probe 或 version 源，并采用原子写入；`--title`（默认
`armstat-plot report`）、`-c/--cpu`、
`--last`、`--sample-range`、`--start-time`/`--end-time`、`--recover-tail`、`--smooth`
控制过滤与平滑；长选项不区分大小写且 `-`/`_` 等价。

同一输入的样本必须带一致的 summary/CPU scope；逐样本混合 scope 会被拒绝，而不是静默丢弃
某个 section。某 section 的导出没有默认 overview 字段时跳过并告警；两个 section 都没有
overview 数据时报告以专属错误失败（报告没有 `--preset`/`--y` 字段选择选项）。

合并的 JSON/NDJSON/CSV 输入只解析一次，同时构建 summary 与 CPU 两个 section。

**内容。** 页头显示输入、窗口、样本数、schema、armstat 版本，以及 probe/bundle 的主机名、
CPU 型号、内核、拓扑与 CPU 清单。Summary 区包含指标卡片（Uncore、每个功耗表计、Temp
汇总最大值）、Summary Overview 图（uncore 与 Freq、功耗与 Power、温度与 Temp 共用
panel）和统计表（样本数、min/avg/max/p95、峰值时刻/值，覆盖每个 overview 字段、uncore
UID、功耗字段与温度槽位），以及同一 overview panel 的 Summary 分布箱线图。CPU 区包含指标
卡片、CPU Overview 图、主 overview 字段（有 Busy% 时优先）的 CPU 热力图和逐 CPU 表
（身份及 `busy_percent`/`freq`/`ipc` 的 avg/max 与 Busy% 峰值）；无 `-c` 且超过 8 个 CPU
时折线图显示主 overview 字段 max 前 8，热力图和表使用所有有数据 CPU，表按主字段 max 排序；
图表字段限制为图表 CPU 有数据的字段。所选采集较宽时热力图在显示时按时间桶平均。
告警列出跳过的字段/CPU、图表字段跳过、section 跳过、不完整/中断采集与 `--recover-tail`；
溯源区列出输入（含 bundle 的 manifest/probe/version 旁文件）、选项、manifest、probe
（含 uncore 设备、功耗表计、温度 label 与 busy-source 数据）与版本。

图表在渲染时降采样；统计表使用所选窗口内全部样本。报告暂不包含拓扑图、对比/Delta 区或
交互控件。

## 构建与验证

C 构建要求编译器支持 128 位整数（`__SIZEOF_INT128__`；64 位目标上的 GCC/Clang），
用于 128 位字段掩码。

| 命令 | 用途 |
|---|---|
| `make`、`make clean` | 发布构建 / 清理所选输出 |
| `make test` | 回归、CLI、导出、加载器、流式、MCP 自测、schema 检查、可选渲染、构建/安装检查 |
| `make debug`、`make debug-test` | ASan/UBSan 构建 / 完整 sanitizer 套件 |
| `make analyze` | GCC path-sensitive 分析或 Clang analyzer |
| `make target-test` | ARM64 Linux 运行时与能力检查 |
| `make schemas`、`make schema-check` | 重新生成 schema / 校验与 `--list -f json` 一致 |

```bash
make O=/tmp/armstat-build
/tmp/armstat-build/armstat --version
make CROSS_COMPILE=aarch64-linux-gnu-
ARMSTAT_REQUIRE_PLOT_RENDER=1 make test
```

可独立构建，也可在 Linux `tools/power/armstat` 下构建；`O` 隔离输出，配置指纹包含编译器/
目标、flags 与 `VERSION`。发布构建启用 stack protector、PIE、RELRO 与 immediate binding。
`make test` 还运行 `scripts/armstat_mcp.py --self-test` 与
`scripts/generate_schemas.py --check`；schema 校验示例需要可选 `jsonschema`。源码树可能含
被忽略的构建输出（根 `armstat`、编译后的 `tests/test_*`、`.armstat-*`）；优先
`make O=...` 或 `make clean`。

### 主机验证矩阵

ARM64 Linux 上运行 `make test` 与 `make target-test`；非 ARM 主机使用
`make O=/tmp/armstat-build test`（目标机验收、NDJSON 运行时与真实 MCP 数据跳过/不可用；
渲染需要 matplotlib；终端测试需要 PTY）。受限 sandbox 需要可写 `O=...` 与临时目录。真实
PMU、idle、功耗与温度行为需要目标硬件。

### ARM64 目标机验收

在每个 Kunpeng 部署型号上检查 `--probe` 并在部署权限下运行。Busy/Idle 一致性是必需的；
每个声称支持的型号都需要频率。仅在平台承诺时启用其他能力要求：

```bash
./armstat --probe
ARMSTAT_REQUIRE_FREQ=1 make target-test
ARMSTAT_REQUIRE_FREQ=1 ARMSTAT_REQUIRE_PMU=1 \
ARMSTAT_SOAK_ITERATIONS=1000 ARMSTAT_SOAK_INTERVAL=1 make target-test
```

| 要求标志 | 检查能力 |
|---|---|
| `ARMSTAT_REQUIRE_FREQ` | 汇总频率为正，且每个所选 CPU 至少一个正样本 |
| `ARMSTAT_REQUIRE_PMU` | Cycles、instructions 与 IPC |
| `ARMSTAT_REQUIRE_CPUIDLE` | 可见状态名映射、汇总驻留、至少一个有效 CPU-scope `lpi0_usage` 样本、绘图加载 |
| `ARMSTAT_REQUIRE_POWER`、`ARMSTAT_REQUIRE_TEMP` | Probe `package_power.available` 为 true 且至少一个 `meters[].mw` 为正 / 存在温度传感器 |
| `ARMSTAT_REQUIRE_UNCORE` | Probe `uncore_frequency.supported` 为 true、`devices` 非空且至少一个 device `mhz` 为正 |

`ARMSTAT_REQUIRE_MEMBW` 随 MemBW 移除；设置它不起作用。

目标测试还检查选项/输出失败、probe 文本/JSON schema 2（身份、拓扑、idle 名、cpufreq、
候选、uncore devices、功耗 meters、sensors、PMU、无 `memory_bandwidth`）、raw-dump 行、
`temp0`–`temp15` ID/键与移除的 `temp_vdie*`、无 `cpu.temp`/`cpu_temp_c`、requested-event/
no-perf probe、list 文本/JSON 元数据（`common`、组角色、顺序）、`--help`、声明式选择/
`-H`、完整视图、`--with-cpu`、`-H all`、选项别名、`-c` 区间/关键字、`-s ipc`/`-s sysstat`、
uncore/功耗/温度组、probe devices/meters 与要求标志、80 字段注册表与 busy-bound/CPU-IRQ
语义、移除的 MemBW 项、字段顺序、`groups=`、`-o -`、`-H all` 下 probe、格式/时间戳/缺失值、
资源、信号关闭/部分采集、`--diagnostics=json`、`--require-complete`，以及完整 bundle。
资源监视与 soak 为可选项，仅在 `ARMSTAT_SOAK_ITERATIONS > 0` 时运行（默认 0；CI 设为
1000）。Soak 检查 Busy/Idle 与所需能力的有效样本比例（默认至少 95%）；summary soak 使用 `-S -a`
（全部汇总字段）。可调 `ARMSTAT_MIN_VALID_PERCENT`、`ARMSTAT_MAX_RSS_KIB`、
`ARMSTAT_MAX_OPEN_FDS`、`ARMSTAT_MAX_DIAGNOSTIC_LINES`。summary soak 独立于观测使用量计算
FD 上限：

```text
max(256, inherited FDs + 64 + 2 * representable present CPUs
         + existing per-CPU cpuinfo_cur_freq paths
         + existing per-CPU state0..7/time paths
         + exposed uncore UID cur_freq paths
         + exposed power meter power1_average paths)
```

事件对为每 CPU 预留两个 perf 描述符；共享 cpufreq policy 需每 CPU 一个当前频率描述符；
summary LPI 保留 `time` 描述符而不需要 `usage`。额外 64 个槽位覆盖 procfs、温度传感器
（最多 16）与临时读取；暴露的 uncore UID `cur_freq` 路径（最多 4 个）与功耗表计
`power1_average` 路径（最多 6 个）计入上限。`target_resources.py` 还单独预算
`/proc/interrupts` 与保守的 `/proc/schedstat` 预留（proc count 3；默认 procstat soak
不打开 schedstat）。源发现在 soak 期间及拒绝超预算前刷新；显式
`ARMSTAT_MAX_OPEN_FDS` 优先，上限不裁剪到启动时 soft `RLIMIT_NOFILE`。

`/proc/stat` 打开并预热一秒后，监控器在扣除预期源缓存、perf、stdio 与继承描述符后检查 FD；
未计入描述符不得超过 64 槽位预留。一秒窗口最小值忽略临时读取，至少三个完整窗口评估增长；
源清单变化重启观察并给予至少一秒或两个采样区间的过渡。监控器观察到的短采集不检查增长，
但仍检查峰值 RSS 与 FD 使用；在任何观察前退出的采集会使 soak 失败。发布验收需要主机测试、
分析、sanitizer 测试、真实绘图、能力强制目标测试、检查
导出样本以及物理服务器持续运行；VM/容器结果只证明可移植性与契约。

## 安装

```bash
sudo make install
make DESTDIR=/tmp/armstat-stage PREFIX=/usr install
make DESTDIR=/tmp/armstat-stage PREFIX=/usr uninstall
```

默认 `PREFIX` 为 `/usr`。安装将采集器、`armstat-plot` 与 `armstat-mcp` 放入 `bin`；共享
绘图模块与 `schemas/`（schema 及其 README）放入 `share/armstat`；man 放入
`share/man/man8`；README/参考文档对、`VERSION` 与未修改的 `COPYING` 放入
`share/doc/armstat`。
