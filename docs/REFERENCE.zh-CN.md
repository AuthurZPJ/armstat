<!-- SPDX-License-Identifier: GPL-2.0 -->
# armstat 综合参考

<p align="center">
  <a href="../README.zh-CN.md">README</a> | <a href="REFERENCE.md">English</a>
</p>

本文集中说明实现、指标公式、集成和验证。[README](../README.zh-CN.md) 负责日常
使用，安装后可用 `man armstat` 查询命令选项。机器可读契约包括列表元数据 v2、
诊断 JSON Lines v1、带 manifest v1 的证据包，以及 [schemas/](../schemas/README.md)
中的 JSON Schema；可选 stdio 适配器为 `armstat-mcp`。

## 仓库布局与运行架构

| 目录 | 职责 |
|---|---|
| `src/app/` | 命令行、启动、采样循环、信号、输出生命周期与命令进程组 |
| `src/core/` | 快照采集、缓存、区间聚合、CPU 清单与采样时刻 |
| `src/platform/` | Linux/ARM procfs、sysfs、hwmon、cpufreq/cpuidle、功耗与 PMU 后端 |
| `src/output/` | 字段注册、独立区间记录、文本/JSON/CSV/NDJSON 序列化 |
| `scripts/` | 导出加载器、绘图辅助、MCP 适配器（`armstat_mcp.py`）与 Schema 生成器（`generate_schemas.py`） |
| `schemas/` | 机器输出 JSON Schema 与验证指南 |
| `tests/` | 回归测试与 ARM64 目标机验收 |

头文件是对应实现旁的内部接口，项目不提供公开 C 库 API。数据流为
`collect sys_snapshot -> calculate interval_stats -> build interval_record ->
serialize`：采集读取原始样本，聚合计算区间增量、百分比和速率，序列化器使用
自包含记录，不持有可变快照指针。原始诊断在一次快照后直接使用
`output/formatter_raw.c`，绕过聚合与显示字段选择。

首份快照建立基线。后续采样时刻锚定单调时钟，采集/输出耗时从下一次等待中扣除，
错过整个周期时跳过，公式始终使用实测 `interval_delta_us`。`-d` 在 stderr
报告每个输出区间的采集、聚合、输出耗时（含记录构造和刷新）及跳过的采样时点；
输出同步执行，读取阻塞会延长实测区间。

命令模式先完成初始化，再在放行子进程执行前建立新基线，等待并回收后由一个结束
快照形成一个区间，包含采集、启动与等待开销。命令独立成进程组；INT/TERM/QUIT
转发给该组，双方继承的 SIGHUP 忽略状态会保留（`nohup` 风格），否则 HUP 也
转发；前台终端访问及 shell 停止/继续行为保留。初始化期间收到停止请求时命令
不会启动，并报告中断信号。初始化失败时不执行命令。CPU 热插拔重置窗口、采集
失败或输出失败返回 1，不声称得到有效样本。测量和输出成功时保留命令状态，包括
非零退出：找不到命令 127、其他 exec 失败 126、信号终止 128 加信号编号；统计
仍覆盖所选 CPU/平台，不代表仅该进程。区间模式自行处理 INT、TERM、HUP 和 QUIT，
处理器在采集器初始化前安装，因此基线准备期间的停止请求也能完整收尾；即使
非交互后台任务继承 SIG_IGN，INT/TERM/QUIT 仍会安装，继承的 HUP 忽略状态保留。
部分采集语义见“输出生命周期”。

### 归属与改动地图

扩展功能时使用对应的元数据表；help、list、选择解析和 probe 输出由这些表派生，
不要增加平行的名称列表。

| 面 | 所属文件 |
|---|---|
| 启动、采样循环、结果与证据包生命周期 | `src/app/armstat.c`（分阶段初始化与 `run_loop` helper、诊断模式/结果输出、证据包编排与 probe 子进程）；共享区间计时也在同文件 |
| CLI 选项、帮助、列组与列表元数据 | `src/app/armstat_cli.c`（`long_options`、`column_groups[]`、解析/校验、help、诊断预扫描、list v2 JSON/text）；选项摘要见 `man/armstat.8` |
| 字段注册与取值 | `src/output/columns.c`（`all_fields[]`、描述、可用性、JSON 路径）、`src/output/formatter_values.c`（getter）、`src/output/formatter_record.c`（记录组装） |
| 结构化诊断 | `src/core/diagnostics.c`、`src/core/diagnostics.h`（text/JSON Lines 事件与 result）；选项/预扫描在 `armstat_cli.c`，结果在 `armstat.c` |
| 证据包与 manifest | `src/app/evidence.c`、`src/app/evidence.h`（目录/侧车/manifest）；证据包流程与 probe fork 在 `armstat.c`；manifest schema 在 `schemas/` |
| Probe 报告 | `src/app/probe.h`（报告结构体）、`src/app/probe.c`（采集器与 `probe_fields[]`）；文本与 JSON 共用字段表；probe schema 在 `schemas/` |
| JSON Schema 与生成器 | `schemas/`（五个 schema 与 `README.md`）、`scripts/generate_schemas.py`；`make schemas` / `make schema-check` |
| MCP 适配器 | `scripts/armstat_mcp.py`，安装为 `armstat-mcp`；基于 list/probe/capture/bundle 的 stdio JSON-RPC 工具 |
| 序列化与 schema | `src/output/formatter_{text,json,csv,raw}.c`、`formatter_machine.c`、`formatter_section.c`；契约版本在 `scripts/plot_core.py`，加载器在 `scripts/armstat_loader.py`；schema 在 `schemas/` |
| 采样与平台 | `src/core/`（collector、sample cache、aggregator、CPU 清单、采样时刻）；`src/platform/`（PMU、cpufreq、cpuidle、功耗、sysstat、拓扑、sysfs） |
| 导出加载与绘图 | `scripts/armstat_loader.py`、`plot_core.py`、`plot_validation.py`、`plot_cli.py`、`plot_render.py`；入口 `plot_sum.py`/`plot_cpu.py`；`plot_utils.py` 为兼容门面 |
| 验证 | `tests/`、`Makefile`、`.github/workflows/ci.yml` |

源码树的 `AGENTS.md` 将常见改动类型映射到所属元数据表与主要检查。

### CPU 身份

`cpu_id` 是内核路径和输出中的真实 Linux 编号；`tracked_idx` 是所选在线集合中的
连续下标。`cpu_inventory.c` 管理存在、在线与所选 CPU 清单，内部使用
`for_each_tracked_cpu` 遍历。ID、采集下标和筛选集合查询都是常数时间操作；只有
能输出插槽行时才计算插槽聚合。`--cpu` 过滤采集和由 CPU 数据计算的汇总值；全局
计数器与平台传感器保留自身范围。编译表示范围为 ID `0..1023`，更大的清单会报告
截断。热插拔检查读取紧凑的 online 掩码，仅在变化或读取失败后扫描目录，并用
两次观察消除短暂变化。重建会重置 CPU 相关缓存、拓扑、PMU 与聚合状态；重建样本
作为新基线，完成后重新采集时钟，避免重建耗时计入下一测量窗口。

### 三层采样

| 层次 | 数据 |
|---|---|
| 启动/重建 | CPU 成员、拓扑、传感器、空闲状态名称、PMU 元数据 |
| 慢速刷新 | 频率上下限、governor、boost、cpuidle disable 标志 |
| 每区间 | 所选频率、Busy/Idle、LPI、功耗、温度与 PMU 输入 |

慢速数据先全量刷新，之后在快速快照完成后按滚动 CPU 游标刷新。按
`所选 CPU 数 / 5秒` 累积刷新额度，短区间可以不刷新。确认共享同一 cpufreq
policy 目录的 CPU 共用 Min/Max/Governor 读取与缓存；当前频率仍逐 CPU 读取。
每轮重新核对 policy 身份，也能发现 CPU 集合未变时的目录替换。
频率配置与 cpuidle disable 刷新共用实测耗时预算：区间的 1%，限制在
50 us–2 ms；根据单元成本估计避免启动预计无法完成的工作，未用额度保留到后续
样本；单次后端读取无法中断，可能超出预算；五秒是轮询目标，不保证刷新时限。
配置读取失败会使相关值失效；超过 `max(2 × 目标轮询周期, 2 × 采样区间)` 未成功
刷新的缓存也变为不可用。刷新发生在快速快照之后，更新或失败通常在下一样本
可见；复制快照时检查年龄。`-d` 报告刷新后的单元数、实际耗时与预算、最近完整
轮询时长、最大配置年龄和过期/不可用 CPU 数；运行中修改 disable 标志随游标
推进生效。

读取按字段和输出层级选择。只有 Busy/Idle/IOWait 或系统计数器需要时，才在该
区间解析一次 `/proc/stat`；仅选择 LPI 不需要它。cpuidle 只读选中的状态和计数器
（驻留不需要 usage，usage 也不需要 time）；没有 LPI 需求时不初始化 cpuidle，
也不发出其可用性告警；`--probe` 的能力发现不受 `-s`/`-H` 限制。
cpufreq/cpuidle 的 FD 缓存与 procstat 流缓存减少重复打开和解析；频率采集区分
当前 CPU 频率、各 uncore UID 和各配置字段。计数器 FD 预算扣除已打开的 PMU/继承描述符，并
预留 64 个运行时槽位；超出缓存预算的计数器使用临时描述符。缺失或无权限的计数器
路径按 250 ms 到 5 s 退避重试，CPU 重建时清空退避；schedstat 失败时每轮只尝试
一次。不能输出的 CPU/插槽层级不构造记录。采样前会尝试降低自身 nice 值，失败
不影响继续运行。

## 指标来源与计算

`armstat --list` 是精确字段 ID、层级、类型、单位、标签和 JSON key 的查询入口。
下表中 `Δ` 表示相邻有效样本的差值，`T_us` 是实测微秒时长，`T_s = T_us / 1000000`。

| 字段 | 来源 | 计算/单位 |
|---|---|---|
| `CPU`、`Pkg`、`Core`、`Node` | CPU 清单与 Linux 拓扑 | 真实编号；CPU 行按编号排序 |
| `Freq` | CPU `cpufreq/cpuinfo_cur_freq` | kHz / 1000 → MHz；当前采样值 |
| `Min`、`Max` | `scaling_min_freq`、`scaling_max_freq` | kHz / 1000 → MHz；配置上下限 |
| `Governor`、`Boost` | `scaling_governor`、每 CPU 或全局 `cpufreq/boost` | 缓存字符串/布尔值 |
| `Uncore00`–`Uncore03` | 按 ACPI UID 匹配 `/sys/class/devfreq/HISI04F1:00`–`:03/cur_freq`；旧式关键词 devfreq 填充剩余 UID 槽位 | Hz / 1000000 → MHz；仅汇总；当前点采样；最多 4 个 UID 槽位 |
| `Idle%`（procstat） | 每 CPU `/proc/stat` idle + iowait | 将 `Δ` 从 USER_HZ tick 换成微秒，再 `/ T_us * 100`；超出区间的增量会被截断到区间；schedstat 从任务运行时间推导 Idle |
| `IOWait%` | 每 CPU `/proc/stat` iowait | 将 `Δ` 换成微秒，再 `/ T_us * 100`；超出区间会截断；内核 iowait 不可靠且可能回退；有效集合/分母独立于 Idle/Busy |
| `Busy%` | 利用率策略 | `100 - Idle%`；procstat Busy 是非空闲补集（含 steal 及已计入 user/nice 的 guest，排除 idle/iowait）；schedstat 使用截断后的运行时间 `Δ / elapsed_ns * 100` |
| `TotlBusy%` | 有效所选 CPU 的 `Busy%` | 有效所选 CPU 的 `Busy%` 之和 → 0..N*100（N 为有效所选 CPU 数）；仅汇总；turbostat `Totl%C0` 的软件近似，不是硬件 C0 |
| `AnyBusyMin%`、`AnyBusyMax%` | 有效所选 CPU 的 `Busy%` | procstat 模式下至少一个有效所选 CPU 忙碌的保证上下界（可能很松）：`max(有效所选 CPU Busy%)` 与 `min(100, TotlBusy%)`；仅汇总；不是时间最小/最大值，schedstat 模式下不适用 |
| `LPI-N`、`LPI-N_usage` | CPU `cpuidle/stateN/time`、`usage` | `Δtime_us / T_us * 100`；`Δusage / T_s` |
| `power00`–`power05`（`power1`–`power6` 或已发现的 `power1_label`） | 最多 6 个暴露 `power1_average`（`hwmonX/` 或 `hwmonX/device/`）的 `power_meter` hwmon 设备，按 hwmon 数字序号排序 | 每表计两端功耗采样值的平均，mW；仅汇总；更多候选只进 probe |
| `temp0` ... `temp15` | 下述温度发现 | 汇总槽位 0–15；毫摄氏度 / 1000 → °C |
| `CtxSw`、`IRQs`、`SoftIRQs` | `/proc/stat` ctxt、intr、softirq（汇总层级） | `Δ` → count/interval；全局计数器 |
| `IRQ`（`cpu_irq`） | 每 CPU `/proc/interrupts` 列 | 对该 CPU 的每 CPU 列在各中断行求和；`Δ` → count/interval；见[每 CPU IRQ](#每-cpu-irq) |
| PMU、`IPC` | 每 CPU perf 事件组 | 缩放后的区间计数；`instructions / cycles` |

SUM/插槽频率是当前有效 CPU 样本的平均，不是区间平均或忙碌频率。每个功耗
表计各自报告端点平均功耗（mW）；它是采样的硬件平均值，不是累计能量计数器，
armstat 也不推导区间焦耳。系统和 PMU 计数不是每秒速率；显示精度也不代表传感器
精度。

armstat 不报告 MemBW。原 `mem_bw` 字段依赖非主线、厂商 BSP 专有的
`/sys/class/memory/mem*/mem_bytes_read` 接口（只读，且不适用于多实例 `unique`）；
主线 DDRC/CMN PMU 替代方案未实现。`-s membw`、`-s mem`、`-s mem_bw`、`-H membw`
与 `-s all,membw` 都是未知项；区间、probe、raw dump 与绘图输出不再暴露内存带宽。

汇总温度字段是 16 个仅汇总、常用的摄氏度槽位 `temp0`–`temp15`，字段 ID、
JSON key 与 CSV key 均为 `temp0`–`temp15`；静态标签为 `temp1`–`temp16`，运行时
文本表头使用下文所述的已发现传感器 label（缺省回退 `temp1`–`temp16`）。稳定 ID
与机器 key 不随传感器 label 变化。区间 JSON/CSV 只携带数值温度；槽位、label、
来源与路径是 `--probe` 报告的发现元数据（`-D` 的传感器表也显示槽位、label 与
来源路径）。

uncore UID 字段是各设备独立的点采样（`uncore00`–`uncore03`）；不跨 UID 平均，
不由 CPU 频率推导，也不受 `-c` 过滤。

功耗字段是各表计独立的汇总槽位（`power00`–`power05`）。文本表头优先使用已发现
的 hwmon `power1_label`，否则按槽位回退 `power1`–`power6`（清理并截断到 31
字节，重复 label 追加 `#2` 风格后缀）；JSON/CSV key 固定为 `power00`–`power05`。
它们不跨表计平均，也不受 `-c` 过滤。不存在 Energy 字段、`energy` 列组或
`-J`/`--joules` 选项。

### Busy/Idle 与 LPI

**Procstat 记账。** `--busy-source auto` 与 `procstat` 读取每 CPU `/proc/stat`
`cpuN` 的 `user nice system idle iowait` 字段（其余字段不读取）。armstat 令
`idle = idle + iowait`，因此
`Idle% = Δ(idle+iowait) / Δt * 100`、`Busy% = 100 - Idle%`。所以 `Busy%` 是
非空闲补集：包含 `user`、`nice`、`system`、`irq`、`softirq`、`steal`，以及
`guest`/`guest_nice`（guest 时间已计入 `user`/`nice`，不会重复相加），不包含
`idle` 与 `iowait`。在虚拟机上 `steal` 会出现在 `Busy%` 中：Busy% 表示“未空闲”
而非“正在执行”，不能与 turbostat 的硬件 C0 `Busy%` 直接比较。`auto` 当前始终
选择 procstat，包括 `nohz_full` CPU；nohz_full mask 只用于 `--probe` 的
`nohz_full_cpus` 计数，不改变数据源选择。

**有效性与截断、短区间。** 每 CPU 的 idle、iowait 或运行时间增量只在连续读数
单调且有效时使用；否则该分量本区间不可用，下一采样重新建立基线。`USER_HZ`
取自 `sysconf(_SC_CLK_TCK)`（通常为 100，即一个 tick 为 10 ms）。换算后的增量
若超过测量区间，会被截断到区间长度：超区间的 idle 增量可导致
`Idle% = 100`/`Busy% = 0`，超区间的 iowait 增量可导致 `IOWait% = 100`，超区间
的 schedstat 运行时间增量会导致 `Busy% = 100`/`Idle% = 0`。只有换算溢出或
`USER_HZ` 非法才会使换算不可用。`delta_us` 是两次 snapshot 开始时间之差，而
procfs 在采集路径中更晚读取，因此短区间同时受量化和读取偏移影响；稳定值建议
使用约一秒区间。在 NO_HZ/dyntick 记账下，`/proc/stat` 的 idle/iowait 可能偏离
墙钟时间（例如 idle 被多计），截断会把它表现为一个看似完全空闲的区间。

**IOWait%。** `IOWait%` 是独立的每 CPU `/proc/stat` `iowait` 增量。内核文档
明确说明 iowait 不可靠且可能减小；armstat 对 iowait 单调性的检查独立于 idle，
summary/package 的 IOWait 也使用各自的有效 CPU 集合与分母。因此 IOWait 可能在
Idle/Busy 不可用时仍可用，summary/package 的 IOWait 不保证是 Idle 的子集（可以
超过 Idle）。在 procstat 模式下，同一 CPU 的 idle 与 iowait 都有效时，iowait
属于该 CPU 的 idle 记账；schedstat 模式下 IOWait 仍是独立 procstat 观察值，
不保证子集关系。`IOWait%` 是解释性指标，不是第三个时间分桶。

**有效 CPU 分母。** Summary 与 package 的均值只对相应指标有效的 CPU 求平均；
无效 CPU 被排除，而不是按 0 或 100 计入，因此分母可能逐区间变化，也可能小于
tracked CPU 数。Package `CPUs`（`pkg_cpu_count`）是 tracked CPU 数，不是有效
分母；IOWait 的有效集合也可以与 Idle/Busy 不同。

**Busy 边界。** `TotlBusy%`、`AnyBusyMin%` 与 `AnyBusyMax%` 是由有效所选每
CPU `Busy%` 推导的汇总层级软件统计。`TotlBusy%` 对有效所选 CPU 求和（范围
`0..N*100`，N 为有效所选 CPU 数）；`AnyBusyMin%` 是有效所选 CPU `Busy%` 的
最大值；`AnyBusyMax%` 是 `min(100, TotlBusy%)`。对于 procstat 时间占比，至少
一个有效所选 CPU 忙碌的时间占比位于 `AnyBusyMin%` 与 `AnyBusyMax%` 之间：这是
保证下界/上界，可能很松，不是时间维度上的最小值/最大值。schedstat 模式下
`Busy%` 是截断后的任务运行时间比例，这些界不适用作时间占比界。只有 `Busy%`
有效的 CPU 参与；没有任何所选 CPU 有有效值时，三个字段都不可用（`-`、`null`
或空）。它们在软件中近似 turbostat `Totl%C0`。turbostat `Any%C0` 则读取 Intel
包级 MSR `MSR_PKG_ANY_CORE_C0_RES`；ARM64 没有通用等价物，因此 armstat 不伪造
单一精确 Any 值，而是报告上下界。这些字段非常用且仅汇总：默认、`-S` 与
`--with-cpu` 不包含，`-s idle`、`-a`/`--all`/`-s all` 与 `-S -s idle` 按选择包含。

**Schedstat（诊断）。** `--busy-source schedstat`（及其别名 `task-clock`）从
`/proc/schedstat` 第 7 字段的任务运行时间推导每 CPU `Busy%`，并以补集得到
`Idle%`；`IOWait%` 仍是独立的 procstat 观察值。运行时间在任务切换时结算，仍在
执行的时间可能遗漏；空闲时处理的中断/软中断时间不计入，长跑任务或 `nohz_full`
任务尤其容易被低估。运行时间增量大于测量区间时会被截断到区间（100% Busy）。
读取器只在 CPU 行含九个数值字段时接受版本号 10–17；v15–v17 布局已验证，而字段
数不同的旧布局（例如 v14 的 12 字段 CPU 行）会被拒绝并按 CPU 回退到 procstat。
`/proc/schedstat` 依赖 `CONFIG_SCHEDSTATS`；缺失、不支持或非法记录按 CPU 回退到
procstat，因此同一区间可能混用 schedstat 与 procstat CPU。`--probe` 的
`busy_source.effective` 报告所选策略名（schedstat/task-clock 时为 `schedstat`），
并不证明 `/proc/schedstat` 可读或没有发生回退。内核记账路径见
[`sched_info_depart()` / `sched_info_switch()`](https://github.com/torvalds/linux/blob/bd5f485f3f026225b86573e559af0b7254ef4184/kernel/sched/stats.h)。

LPI 是各状态独立的 sysfs 统计，不分配残差、不截断到 100%，默认无 `IdleGap`
字段，其和不必等于 Idle。列只暴露状态 0–7，更深状态不折叠到其他状态；
`--probe` 报告所有已发现状态的 `idle_state_N_name`（最多 16 个），JSON 放在
`idle.names`。

时间在状态退出时结算，长时间空闲可能在退出前显示 0、退出后超过 100%。软件
驻留统计不能证明硬件深度。状态/计数器缺失、禁用、读取失败或回退时独立显示
不可用。SUM 的每个 LPI 状态要求所有所选 CPU 都有有效值，再计算平均；缺失
CPU 不按零处理。

### 每 CPU IRQ

`cpu_irq`（文本 `IRQ`、JSON/CSV `cpus[].irq`、列组 `sysstat`）是该 CPU 在
`/proc/interrupts` 中各中断行的每 CPU 列之和的区间增量。没有完整每 CPU 计数
列的行会被跳过；全局错误/漏计行按大小写不敏感方式跳过：ARM64 打印 `Err:`
（即使只有一列 CPU 计数），x86 打印 `ERR:`/`MIS:`。ARM64 IPI 等完整每 CPU
行会被计入。每 CPU 表头列按真实 CPU ID 匹配。
`/proc/interrupts` 可读、表头包含所选 CPU 的列且至少有一条完整每 CPU 计数行时，
该 CPU 的 IRQ 可用，且在可用时为非 null 值。

每 CPU IRQ 与汇总 `IRQs`（`interrupts`）是不同测量：后者仍是全局 `/proc/stat`
`intr` 增量，本功能不改变它；两者不保证相等。若 `/proc/interrupts` 不可读、
缺少所选 CPU 的列或没有完整每 CPU 计数行，只有受影响 CPU 的每 CPU IRQ 不可用；
启动和其他字段不受影响。非单调计数器增量（例如重置后）也会使该 CPU 本区间的 IRQ
不可用。热插拔会
像其他每 CPU 计数器一样重建 CPU 相关状态并在输出恢复前建立新基线。不可用值在
文本中为 `-`、JSON/NDJSON 中为 `null`、CSV 中为空。

`-s cpu_irq` 选择精确的 CPU IRQ 字段并启用 CPU 行。`-s IRQ` 因组别名优先于标签
而解析为 `sysstat` 组。`-s sysstat`/`-s irq` 选择汇总 CtxSw/IRQs/SoftIRQs 与
CPU IRQ 行；`-S -s sysstat` 只保留汇总字段。默认、`-S` 与 `--with-cpu` 不包含
CPU IRQ；`-a`/`--all`/`-s all` 包含它。

### PMU

每 CPU IRQ（见[每 CPU IRQ](#每-cpu-irq)）独立于 perf 与 PMU 采集。PMU 采集与
原始计数列显示分开控制。常用视图（默认、`-S`、`--with-cpu`、`-a`/`--all`、
`-s all` 和 `-s cpu` 快捷）用 `cycles,instructions` 尝试提供 IPC；自动 IPC 不增加
原始计数列或行层级。所选 N 个 CPU 需要 2N 个 perf FD。任一 CPU 组启动失败时，
关闭全部自动计数器并隐藏 IPC，仅 `-d` 输出诊断。`-H ipc` 隐藏 IPC 字段，并在没有
原始请求时阻止自动 IPC 采集；显式原始请求（`-p`/`-I`/`-s pmu`）仍显示原始列，
而 `-H pmu` 只隐藏原始列并保留已选 IPC 字段。`-P`/`--no-perf` 禁止 PMU 初始化及
`--probe` 的 perf 探测；无论选项顺序，与显式 PMU/IPC 请求组合都报参数错误，但与
`-a`/`--all`/`-s all`/`--with-cpu` 兼容，此时 IPC 不可用且不采集原始 PMU。
Busy/Idle 来源规则保持不变。

显式 `-I`、`-p` 或 IPC 字段/列组请求保留诊断与不可用列。`-p` 在所选基础字段后
追加请求的原始事件列并抑制自动 PMU 探测路径。自定义列表的字面 token 同时含
`cycles` 与 `instructions`（逗号分隔，可选空白）时，在 IPC 字段被选中的视图中
（例如默认常用视图）也为所选汇总与 CPU 范围计算 IPC；不追加事件，自动 PMU 探测
保持关闭。显式 `-s` 未选择 IPC 时，该事件对只增加原始列；加 `-I` 或选择 IPC 字段
才显示 IPC。`-p cycles`、`-p instructions`、`-p 0x11,instructions` 不计算 IPC。
`-I` 补齐缺失基线事件并显示原始 cycles/instructions 与汇总/CPU IPC。`-s ipc`
选择汇总与 CPU IPC 而不带原始计数；`-s pmu` 选择原始 PMU（未给自定义 `-p` 时默认
`cycles,instructions`）而不带 IPC 字段。没有显式 `-s` 时，`-p` 与 `-I` 保留常用
SUM 列并包含常用 CPU 行；有显式 `-s` 时，它们把请求的 PMU/IPC 列加到该选择。
`-H pmu` 可隐藏原始 PMU 并保留 IPC 字段；`-H ipc` 可隐藏 IPC 字段并保留请求的
原始 PMU。`-H all` 清空全部字段与原始 PMU 列，即使与 `-a`、`-s`、`-I` 或
`-p` 组合，也会使正常采样启动以 `runtime.no_output_columns` 失败。自定义 `-p`
列表 PMU 初始化失败时仍按显式 `-p` 诊断，所选原始/IPC 列保留为不可用。自动启动
成功后，后续无效读取仍保留不可用 IPC 列，PMU 有效性变化本身不改变 CSV 列。

每个所选 CPU 打开一个 perf 事件组。区间计数使用精确整数运算计算
`round(Δcount * Δtime_enabled / Δtime_running)`。每个有测区间的分类由时间增量
决定：没有 enabled 时间的不计入测量；enabled 时间推进而 running 时间未推进的为
未调度；running 时间推进的为已调度。基线读取不分类，从下一次读取开始评估。
失败、短读、回退或未调度的读取不可用。时间增量不合法、缩放或每 CPU 累计总量
溢出时，整组失效并重建累计基线，后续有效区间可恢复。

当事件数超过 PMU 实现的可编程计数器，或被其他 perf 用户阻塞时，组可能打开
成功却从不被调度。全 CPU 未调度与部分 CPU 未调度两套诊断相互独立：各自要求连续
两个同类区间，每个未调度 episode 只告警一次；任何不属于该类型的区间都会清零并重新
武装，完全调度区间会同时重新武装两者。强告警覆盖所有有测区间（enabled 时间增量
非零）的 CPU；轻量告警报告未调度与被测 CPU 数，指出这些 CPU 的每 CPU 计数器
不可用，并说明汇总 PMU/IPC 需要所有所选 CPU 有效。受影响区间内相应 PMU 列不可
用；请减少事件数。显式 `-p`、`-I` 或显式 PMU/IPC 选择即使没有 `-d` 也会告警；
自动 IPC 仅在 `-d` 下告警。

显式请求启动失败会分类最后的 errno：`EACCES`/`EPERM`（perf 权限）、
`EMFILE`/`ENFILE`（描述符上限）、`ENODEV`/`ENOENT`（CPU 或事件不可用）、
`EINVAL`/`EOPNOTSUPP`（事件或组不受支持）以及 `ENOSYS`
（`perf_event_open()` 不可用）；自动 IPC 仅在 `-d` 下报告失败。

汇总累加每 CPU 的区间增量，要求全部所选 CPU 有效，并拒绝 64 位区间和溢出。
IPC 要求命名为 `cycles` 和 `instructions` 的有效计数且 cycles 非零；汇总 IPC
使用聚合计数计算。

最多选择 16 个不重复的事件名称。原始配置要求 `0x`/`0X` 后跟不超过 64 位的
十六进制数，不接受符号或空白。`mem-read` 与 `mem-write` 是退休的加载/存储
次数，不是字节数；可选缓存事件依赖具体 CPU。完整列表见 `--list`。被 perf
拒绝的显式事件仍显示为不可用。FD 用量随 CPU/事件数增长；初始化尝试在硬限制
内提高软 `RLIMIT_NOFILE`。显式请求在预算仍不足时告警；自动 IPC 除 debug 模式
外静默回退。

### 传感器映射与缺失数据

功耗发现把最多 6 个 `power_meter` hwmon 设备映射到汇总槽位 `power00`–`power05`。
它按 hwmon 数字序号扫描 `/sys/class/hwmon/hwmon*`，要求 hwmon `name` 为
`power_meter`，并检查 `hwmonX/` 或 `hwmonX/device/`（后者为 v6.15 之前布局）下的
`power1_average`。前 6 个候选填入槽位 0–5；更多候选由 `--probe` 报告但不生成
字段。label 优先取 `power1_label`（新/旧路径），否则按槽位回退 `power1`–
`power6`，重复 label 追加 `#2`、`#3`。每个已发现槽位是仅汇总的 `powerNN` 字段，
在其表计被发现期间存在；瞬时读取失败使值不可用。内存带宽不再被发现或暴露；原
`/sys/class/memory/mem*/mem_bytes_read` 来源已移除。Uncore 频率则使用最多 4 个
UID 槽位：
`/sys/class/devfreq/HISI04F1:00`–`:03` 按 ACPI UID 00–03（`HISI04F1`）匹配；
名称包含 `uncore`、`interconnect`、`fabric`、`noc`、`cci`、`ccn` 或 `cmn` 的
devfreq 设备按名称排序回退填充剩余 UID 槽位。每个已发现 UID 成为一个仅汇总的
`uncoreNN` 字段，在其 UID 来源被发现期间存在；瞬时读取失败使值为不可用。
`--probe` 把所有匹配设备列为
候选，包括 UID 大于 03 的 `HISI04F1` 设备和超出 4 个字段的关键词匹配；这些
额外候选不生成字段。UID 读取属于平台数据源读取，不受 `-c` 过滤。

温度发现始终使用带 label 的传感器，不依赖 NUMA 拓扑。它按数字顺序扫描
`/sys/class/thermal/thermal_zoneN/temp`，label 取
去空白后的 `type`（缺失回退 `thermal_zoneN`）；再按数字 hwmon 与通道顺序扫描
`/sys/class/hwmon/hwmonN/tempM_input`，label 取 `tempM_label`（缺失回退
`tempM`，不再带 `<chip>/` 前缀）。最多 16 个存在传感器按该顺序填充槽位 0–15；
重复 label 依次追加 `#2`、`#3`。`#2` 只去重相同 label，不做跨来源去重：同一
物理传感器可能同时出现在 `thermal_zone` 与 hwmon（例如 SCMI 传感器）中，标签
不同时会占用两个槽位。负温度保留。发现过程不把传感器分配给 CPU；温度只出现在
汇总传感器槽位中，CPU 行不携带温度列。

不存在温度策略覆盖或禁用开关：原 `ARMSTAT_TEMP_POLICY` 设置、
`thermal-zone-index` 模式、`auto` 别名与 `none`/`disabled` 取值均已移除。
汇总字段 `temp0`–`temp15`（字段 ID、JSON 与 CSV key 相同）映射槽位 0–15；
仅汇总的 `temp` 组选择全部 16 个槽位，`-s temp0` 精确选择一个，`-H temp` 隐藏
全部温度字段；原 `temp_vdie0`–`temp_vdie3` 字段 ID 已移除，因此 `-s temp_vdie0`
是未知项。文本表头使用槽位传感器 label：ASCII 控制字符、空格与制表符替换为
`_`，截断到 31 字节，缺省按槽位回退 `temp1`–`temp16`；清理截断后仍重名的表头
再追加 `#2`、`#3`；机器 key 保持不变。汇总可用性按槽位 mask 判断：缺失槽位
隐藏，读取失败独立显示不可用。不提供逐核功耗/温度或专门的核心聚合行。

不可用的区间输入在聚合和输出中继续保持不可用。读取失败只影响依赖字段；
累计来源恢复时重建基线，避免跨缺失窗口求差或输出伪零。有效零保持为数据。

## 输出契约

JSON/NDJSON/CSV 区间导出与随附绘图加载器使用 **schema 第 9 版**。第 8 版 LPI 是
补齐后的值，不能按独立状态统计解释或与第 9 版混用。完整机器可读契约如下：

| 契约 | 版本 | 验证 |
|---|---|---|
| 区间导出对象 | `schema_version: 9` | [armstat-interval-v9.schema.json](../schemas/armstat-interval-v9.schema.json) |
| Probe JSON 报告 | `probe_schema_version: 2` | [armstat-probe-v2.schema.json](../schemas/armstat-probe-v2.schema.json) |
| 列表元数据 | `list_schema_version: 2` | [armstat-list-v2.schema.json](../schemas/armstat-list-v2.schema.json) |
| 结构化诊断 | `diagnostic_schema_version: 1` | [armstat-diagnostics-v1.schema.json](../schemas/armstat-diagnostics-v1.schema.json) |
| 证据包 manifest | `manifest_schema_version: 1` | [armstat-manifest-v1.schema.json](../schemas/armstat-manifest-v1.schema.json) |

`--list` 来自序列化器共用的字段注册表；`--list -f json` 输出列表元数据 v2，
`--probe` 默认输出文本，`-f json` 输出一个 JSON 对象。PMU 探测只做 open-only
检查，详见下文探测与列表契约。JSON Schema 与详细验证指南见
[schemas/](../schemas/README.md)；安装后位于 `PREFIX/share/armstat/schemas`。

### 字段选择

常用列就是默认视图，不需要额外参数或后缀。注册表为每个字段标记 `common`。
人读顺序固定：

- **SUM 常用列**：`summary_freq_mhz`（`Freq`）、`uncore00`–`uncore03`
  （`Uncore00`–`Uncore03`）、`busy_percent`（`Busy%`）、`ipc`（`IPC`）、
  `power00`–`power05`（`power1`–`power6`，或已发现的 `power1_label`；汇总功耗
  表计槽位）、`temp0`–`temp15`（已发现传感器 label，缺省回退 `temp1`–`temp16`；
  汇总传感器槽位）、
  `sum_idle_state0`–`sum_idle_state7`（`LPI-0`–`LPI-7`；已发现 cpuidle 状态，
  最多 8 个）。
- **CPU 常用列**（在 `CPU` 行标识之后）：`package`（`Pkg`）、`core`（`Core`）、
  `numa_node`（`Node`）、`freq_mhz`（`Freq`）、`min_freq_mhz`（`Min`）、
  `max_freq_mhz`（`Max`）、`governor`（`Governor`）、`boost`（`Boost`）、
  `cpu_busy_percent`（`Busy%`）、`cpu_ipc`（`IPC`）、`idle_state0`–`idle_state7`
  （`LPI-0`–`LPI-7`）。

注册表当前有 80 个字段：插槽 6（全部非常用）、汇总 45（37 常用 + 8 非常用）、
CPU 29（18 常用 + 11 非常用）；共 55 个常用字段。常用字段仅在来源存在时出现：
`uncore00`–`uncore03` 各自需要对应 UID 的已发现且可读的 devfreq 来源，
`power00`–`power05` 各自需要已发现的 `power_meter` 传感器，温度槽位需要已发现
传感器，LPI 状态需要已发现 cpuidle 状态，IPC 需要 cycles/instructions 对成功。
未发现的 uncore UID、功耗表计槽位或温度槽位隐藏。`-P` 使 IPC 不可用；`-H` 可
隐藏任意已选字段或列组。

选择是声明式且与顺序无关的。所有 `-s`/`--show` token 合并为一个并集；重复
`-s` 可任意排列并合并。`-H`/`--hide` 永远在最终选择上做减法，无论出现在何处；
没有首个 `-s` 重置、没有后出现的 `-a`/`-s` 恢复已隐藏字段、没有依赖顺序的
`-H all` 恢复。`-a`/`--all` 与 `-s all` 选择全部注册字段，加插槽行
与 CPU 行；`--with-cpu` 增加常用 CPU 字段/行；`-S` 只保留汇总字段并抑制
CPU/插槽行。

| 调用 | SUM | CPU 行 | 插槽行 | 列 |
|---|---|---|---|---|
| 默认 | 常用 SUM（静态 37 个；运行时约 21 + 已发现温度传感器数） | 无 | 无 | 常用 SUM |
| `-S`、`--summary` | 常用 SUM（静态 37 个；运行时约 21 + 已发现温度传感器数） | 无 | 无 | 常用 SUM |
| `--with-cpu`（无显式 `-s`） | 常用 SUM | 常用 CPU | 无 | 37 常用 SUM + 18 常用 CPU |
| `--with-cpu` 带显式 `-s` | 所选汇总字段 | 是 | 随选择 | 所选字段 + 18 常用 CPU；不加常用 SUM；插槽行随所选字段输出 |
| `-s cpu` | 无 | 常用 CPU | 无 | 仅 18 常用 CPU |
| `-a`、`--all`、`-s all` | 全部汇总字段 | 是 | 全部 6 个 | 全部 80 注册字段；原始 PMU 仍显式 |
| `-S -a`、`-S --all`、`-S -s all` | 全部汇总字段 | 无 | 无 | 全部 45 汇总字段（37 常用 + 8 非常用） |
| 显式 `-s ...` | 请求的字段 | 请求的列组/字段 | 请求的字段 | 请求字段并集；不自动加常用默认列 |
| 无显式 `-s` 的 `-p`/`-I` | 常用 SUM + PMU/IPC | 常用 CPU | 无 | 常用 SUM/CPU + 请求的 PMU/IPC |
| 带显式 `-s` 的 `-p`/`-I` | 所选字段 + PMU/IPC | 请求/PMU 行 | 请求的字段 | 所选字段 + 请求的 PMU/IPC |

选择 CPU 行的列组是 `cpu`、`core`、`numa`、`freq`、`freq-config`、`idle`、
`idle-usage`、`pmu`、`sysstat`、`ipc`；选择其中之一会启用 CPU 行，除非 `-S`
抑制行或 `-H` 移除。`cpu` 是仅 CPU 常用快捷（18 个常用 CPU 字段，无 SUM），
因此 `-S -s cpu` 无汇总字段并启动报错。`freq` 选择当前频率与全部
`Uncore00`–`Uncore03` UID 字段；仅汇总的 `uncore` 组（别名 `uncore` 与
`uncore_freq`）选择这 4 个 UID 字段，`-s uncore00` 精确选择一个；
`freq-config` 选择 Min/Max/Governor/Boost；`idle` 选择 LPI 驻留、Busy/Idle/
IOWait 与汇总 Totl/Any 忙碌边界；`idle-usage` 选择每 CPU 状态进入速率；
`sysstat`/`irq` 选择汇总 CtxSw/IRQs/SoftIRQs 与 CPU IRQ 行；`ipc` 使用
cycles/instructions 对选择汇总与 CPU IPC 字段；`pmu` 选择原始 PMU 列（未给
`-p` 自定义列表时默认 `cycles,instructions`）；`core`/`numa` 选择 CPU 身份字段。
`power`、`temp`、`uncore` 是仅汇总列组；`power` 选择全部已发现的
`power00`–`power05` 字段，`temp` 选择全部 16 个 `temp0`–`temp15` 字段（缺失
槽位仍隐藏）。`pkg`/`package` 只选择插槽行；`-s pkg` 无汇总字段时
为仅插槽输出。`uncore_freq` 是列组别名，不是字段 ID。

`--with-cpu` 是仅长选项（无短选项），不是完整视图。无显式 `-s` 时，它把 18 个
常用 CPU 字段与 CPU 行加到常用 SUM 视图，无插槽行。有显式 `-s` 时，它只把这些
常用 CPU 字段/行加到所选字段，不加入常用 SUM 字段，插槽行按所选字段输出。因此 `-S --with-cpu` 等于
常用 SUM 视图，`-S -s freq --with-cpu` 输出汇总 `Freq`，`-s cpu --with-cpu` 与
`-s cpu` 相同。

`-a` 与 `--all` 和 `-s all` 是同一个完整视图：全部 80 个注册字段，
加插槽行与 CPU 行。原始 PMU 计数不属于完整视图；用 `-p`/`-I` 或显式 `-s pmu`。
`-a`/`--all`/`-s all` 可用 `-H` 缩小，例如 `-a -H cpu`、`-a -H pkg` 或
`-a -H uncore`。`-a` 不再是 `--with-cpu` 的别名，而 `--all` 有效；`--export` 与
`-O` 不被接受。

MemBW 已移除：`-s membw`、`-s mem`、`-s mem_bw`、`-H membw` 与 `-s all,membw`
都是未知项（例如 `Error: unknown column group/field 'membw'`），不是兼容别名，
也不会被静默忽略；注册表中不再有内存带宽字段。MemBW 依赖非主线、厂商 BSP 专有的
`/sys/class/memory/mem*/mem_bytes_read` 来源（只读，且不适用于多实例 `unique`），
主线 DDRC/CMN PMU 替代方案未实现。

插槽字段依次为 `pkg_id`（`Pkg`）、`pkg_freq_mhz`、`pkg_busy_percent`、
`pkg_idle_percent`、`pkg_iowait_percent` 和 `pkg_cpu_count`（`CPUs`），全部为
非常用且非默认。通过 `-s pkg`、`-s package`、精确插槽字段或
`-a`/`--all`/`-s all` 请求插槽行；插槽行按物理 package ID 汇总所选 CPU。

`-S` 只输出汇总层级字段并抑制 CPU/插槽行。无显式选择时，`-S` 是常用 SUM 视图。
`-S -a`、`-S --all`、`-S -s all` 输出全部 45 个汇总字段（37 常用 + 8 非常用）。`-S -s freq`、
`-S -s idle`、`-S -s ipc`、`-S -s sysstat`、`-S -s all` 只输出各自汇总字段。
在 `-S` 下没有任何汇总字段的选择（例如 `-S -s cpu`、`-S -s cpu_irq`、
`-S -s pkg`）会启动校验失败。

`-H` 始终做减法。`-H cpu` 移除 CPU 行与全部 CPU 层级字段；汇总与插槽行可保留。
`-H pkg` 移除插槽行、全部插槽层级字段和 CPU 的 `Pkg` 字段。`-H pmu` 隐藏原始
PMU 列但保留已选 IPC 字段。`-H ipc` 隐藏 IPC 字段但保留请求的原始 PMU 列。
`-H uncore` 隐藏 `uncore00`–`uncore03`；`-H power` 隐藏
全部功耗表计字段；`-H freq` 隐藏
`Freq` 与全部 4 个 UID 字段。`-H all` 清空全部字段与原始 PMU 列。`-H` 在
`-s`/`-a`/`--with-cpu`/`-I`/`-p` 之后应用；`-a -H freq` 与 `-H freq -a`
都隐藏 Freq 与 uncore UID 字段，`-a -H uncore` 保留 `Freq` 但隐藏全部 4 个 UID
字段，`-a -H power` 保留 `Freq` 但隐藏全部功耗表计字段，`-a -H cpu` 保留汇总/
插槽行但无 CPU 行与 CPU 字段。`-H all` 与任何
其他选项组合仍不选择任何内容：正常采样以 `runtime.no_output_columns` 失败
（结构上为空的选择在参数解析阶段失败；只有发现后才可能为空的选择，例如无传感器
的 `-s temp`、缺少 uncore 来源的 `-s uncore` 或没有功耗表计的 `-s power`/
`-s power00`，在发现后由同一启动检查报错）。
`--list`、`--probe` 与 `-D` 忽略视图选择，不受空选择错误影响。

`-p` 在所选基础字段后追加请求的原始 PMU
列。同时含字面 `cycles` 与 `instructions`（逗号分隔，可选空白）的自定义列表在
IPC 字段被选中时（例如默认常用视图）也计算 IPC；不追加事件，自动 PMU 探测保持
关闭。显式 `-s` 未包含 IPC 时，该事件对只增加原始列；`-I` 或显式 IPC 选择才加入
IPC。单项或非字面列表（`-p cycles`、`-p instructions`、`-p 0x11,instructions`）
不计算 IPC。`-I` 加入汇总与 CPU IPC 字段以及原始 cycles/instructions，并补齐
缺失基线事件。`-s ipc` 选择汇总与 CPU IPC 而不带原始计数；`-s pmu` 选择原始
PMU 而不带 IPC 字段（未给 `-p` 时默认 `cycles,instructions`）；`-s cpu_ipc` 选择
CPU IPC。没有显式 `-s` 时，`-p` 与 `-I` 保留常用 SUM 列并包含常用 CPU 行（除非
`-S`、`-H cpu` 或 `-H all` 抑制行，或 `-H pmu` 隐藏原始 PMU 触发条件）；有显式
`-s` 时，它们把请求的 PMU/IPC 列加到该选择。`-P` 禁用 perf 采集，并与显式
PMU/IPC 请求（`-I`、`-p`、`-s ipc`/`-s pmu` 或 IPC 字段，即使被隐藏）冲突，但
与 `-a`/`--all`/`-s all`/`--with-cpu` 兼容；此时 IPC 不可用且不采集原始 PMU。
`-D` 忽略视图选择，与 `-a`/`--all`/`-s all`/`-P`/`-H all` 兼容，与显式 PMU/IPC
请求冲突。

列组名不区分大小写，优先于精确稳定 ID，稳定 ID 又优先于文本/JSON 别名。重名
别名选择字段但不展开行层级。选择 CPU 行的列组（`cpu`、`core`、`numa`、`freq`、
`freq-config`、`idle`、`idle-usage`、`pmu`、`sysstat`、`ipc`）会加入 CPU 行；
`-S` 抑制 CPU/插槽行并只保留汇总字段。稳定 CPU 字段 ID 以及 `Min`、`Governor`、
`lpi0_usage` 等 CPU 别名也启用 CPU 行。插槽字段 ID 与 `pkg`/`package` 启用插槽
行。`irq` 别名选择 `sysstat` 组；`-s cpu_irq` 选择精确 CPU IRQ 字段；`-s IRQ`
因组别名优先于标签而解析为 `sysstat`。`uncore` 是仅汇总列组，其 `uncore_freq`
别名选择全部 4 个 UID 字段；`uncore_freq` 不是字段 ID，因此精确字段解析不会
命中它。`power` 是仅汇总列组，选择全部 `power00`–`power05`；`-s power00` 精确
选择一个，`-H power` 隐藏全部。`energy` 既不是列组也不是字段，`-s energy`/
`-H energy` 是未知项，`-J`/`--joules` 是未识别选项。

未知字段在启动时报错并提示 `armstat --list`。若选择没有产生任何数据列或 PMU
列，启动以 `runtime.no_output_columns` 失败，并给出指向 `--list`、`--probe` 与
`-S`/汇总字段的 Next 提示；这包括 `-S` 下仅 CPU 行或仅插槽选择，以及全隐藏
视图。已显示列的采样值不可用时，选择本身仍有效。空选择校验分两层：结构上为空
的选择（例如 `-H all`、`-S -s cpu`、`-S -s cpu_irq`、`-S -s pkg`、
`-s pmu -H pmu`、`-s ipc -H ipc`）在参数解析阶段失败；只有平台发现后字段才可能
消失的选择（例如无传感器平台的 `-s temp` 或 `-S -s temp`，缺少 uncore 来源的
`-s uncore`，或没有功耗表计的 `-s power`/`-s power00`）通过解析，在发现后由同一
启动检查失败。`--list`、`--probe` 与 `-D` 忽略视图选择。

### CPU 过滤

`-c`/`--cpu` 过滤采样资源与 CPU 派生的 `SUM` 值，不只是显示行；平台传感器和
全局计数器仍保留各自范围。它接受真实 CPU ID/区间，例如 `0,1,4-7` 或 `0..3`；
`-` 与 `..` 两种区间写法等价，混用或重复分隔符会被拒绝。它还接受独立关键字
`core` 与 `package`，大小写不敏感、允许前后空白。关键字必须单独使用；与其他
token 混用会报 `cpu.keyword_mixed`（`must be used alone`）。

`core` 按 CPU ID 升序为每个 `(package, core)` 选择第一个在线 CPU，`package`
为每个 package 选择第一个在线 CPU，使用
`/sys/devices/system/cpu/cpuN/topology/core_id` 与 `physical_package_id`。解析
延迟到 inventory 初始化，因此 `-c core` 在解析期被接受（例如 `--list -c core`），
但正常采样需要可读的 Linux 拓扑，否则以 `cpu.keyword_topology` 失败。热插拔
重扫时重新解析代表 CPU 集合。非法区间或 ID 给出带 `Next:` 提示的简短错误（例如
`0..3`、`--probe`）。`--probe` 报告最终所选/跟踪 CPU 与拓扑。汇总覆盖过滤后的
CPU，并在展开 CPU 行时仍保留；`-s cpu` 保持仅 CPU，`-S --cpu ...` 只输出过滤后
的汇总。

### 命令行解析与别名

长选项不区分大小写，且 `-` 与 `_` 等价。因此 `--summary`/`--Summary`、
`--dump`/`--Dump`、
`--num-iterations`/`--num_iterations`、
`--header-iterations`/`--header_iterations`、`--busy-source`/`--busy_source`、
`--pmu-events`/`--pmu_events`、`--no-perf`/`--no_perf`、
`--with-cpu`/`--with_cpu`、`--out`/`--output`、
`--quiet-all`/`--quiet_all`/`--no-headers` 与
`--require-complete`/`--require_complete` 均可用。`--all` 有效；`--export` 与
`-O` 不被接受。短选项区分大小写：`-s` 选择 vs `-S` 汇总、`-p` PMU vs `-P`
禁用 perf、`-d` debug vs `-D` dump、`-a` 为 all；`--with-cpu` 没有短选项。
`-h` 与 `-?` 打印帮助。

未知选项输出简短的两行错误，不再输出整份帮助：`Error: unrecognized option
'--summry'`，有拼写建议时下一行为 `Next: did you mean '--summary'? Run 'armstat
--help' for all options.`，否则为 `Next: run 'armstat --help' for all options.`。
缺少参数或给无参选项多余参数也输出简短错误。`--diagnostics=json` 下对应
`cli.unrecognized_option`、`cli.missing_option_argument` 或
`cli.unexpected_option_argument` 错误记录与最终 result 记录。

`--help` 由简短用途行、`Common tasks` 示例、声明式选择段落、分组的 `Sampling`、
`Views`、`Metrics`、`Output`、`Automation` 与 `Discovery and help` 章节、notes
（含 `--all` 与 `--with-cpu`、`-H all`、窄终端提示、`-s uncore`/`-s uncore_freq`/
`-s uncore00`、`-s power`/`-s power00`、命令/探测/列表/证据包/诊断规则）以及
列组列表（含 `uncore` 及其 `uncore_freq` 别名，以及 `power`）组成。它说明短选项
大小写敏感与长选项拼写变体。`--list` 文本
以行首 `*` 标记常用字段，打印图例 `* marks default/common fields (same as JSON
"common": true).`，footer 说明 `-a`/`--all` 与 `-s all` 选择全部注册字段与插槽行、
原始 PMU 仍需显式（`-p`/`-I` 或 `-s pmu`），并说明 `--cpu` 接受
ID/区间或 `core`/`package`。

### 稳定区间元数据

| 字段 | 含义 |
|---|---|
| `schema_version` | 整数兼容性门槛 |
| `interval` | 从 1 开始的可见样本编号 |
| `duration_us` | 单调时钟实测窗口，微秒 |
| `timestamp` | 样本结束的 Unix 整秒时间 |
| `timestamp_ns` | 同一时刻的纳秒值；优先用于程序时间轴 |
| `timestamp_iso` | 同一结束时刻的本地 RFC 3339 时间，带九位小数 |

Duration 描述测量窗口，三个时间戳表示同一结束时刻。导出速率的分母应使用
实测时长，不使用请求的采样区间。

### 文本

仅 SUM 输出采用连续表格，每个区间一行带时间的数据，适用于默认、`-S` 和只选
汇总字段的 `-s`。其他视图保留区间标记、实测秒数和空行分隔。文本时间保留
日期/时区，含三位小数。表头含单位，标签、选择或宽度变化时重印；行标识宽度
适配稀疏 package ID。`-q`/`--quiet` 只隐藏启动说明；`--quiet-all` 还省略标记、
时间和表头，机器字段 key 不变。

因此默认常用 SUM 表格以 `Timestamp`、`SUM` 为行标识，随后按人读顺序输出所选常用
汇总表头：`Freq[MHz]`、`Uncore00[MHz]`...`Uncore03[MHz]`（各 UID 已发现时）、`Busy%`、`IPC[insn/cyc]`、
已发现功耗 label（`power1`...`power6` 或 hwmon `power1_label`）、已发现温度 label
（缺省按槽位回退 `temp1`–`temp16`）、
`LPI-0`...`LPI-N`。`--with-cpu` 改用区间块：SUM 段
按上述常用顺序，随后 CPU 段的 `CPU` 行标识后依次为 `Pkg`、`Core`、`Node`、
`Freq`、`Min`、`Max`、`Governor`、`Boost`、`Busy%`、`IPC` 与已发现
`LPI-0`...`LPI-N`。`-a`/`--all`/`-s all` 按注册表顺序增加 Pkg 段与其余汇总/CPU
字段，包括 `Idle%`、`IOWait%`、`TotlBusy%`/`AnyBusyMin%`/`AnyBusyMax%`、
`CtxSw`/`IRQs`/`SoftIRQs`、CPU LPI usage/Idle%/IOWait% 与
CPU 列末尾的 `IRQ`。`-p`/`-I` 在所选基础字段后追加原始 PMU 表头。下文
选择与宽度规则适用于所有这些视图。

文本输出到可取得有效高度和宽度的终端时，默认自动重复表头。仅 SUM 视图跨区间
累计屏幕行预算；其他视图在每个区间的各段起始打印表头，较长的 CPU/package 表在区间内
继续重印。每个区间读取终端尺寸以跟随窗口变化；按所选字段、PMU、行标识及仅
SUM 视图的时间列宽估算换行，并预留两行屏幕空间。若放不下一个表头加一条数据，
停止区间内及 SUM 滚动重印，仍保留启动、布局变化和各段起始的表头。
这只控制表头位置，不裁列、分页或重绘屏幕。显式 `-N N` 覆盖此策略：正数每 N
个样本重复，`-N 0` 仅在启动和布局变化
时打印。管道、重定向及无法取得有效尺寸的终端默认采用后者；`--quiet-all` 始终
省略区间表头。

**窄终端。** 默认列不变。8 个已发现 LPI 状态且传感器全部发现时，默认 SUM 表
非常宽；每个已发现温度传感器增加一列（最多 16 列）、每个已发现功耗表计增加一列
（最多 6 列）、每个暴露的 uncore UID 增加一列（最多 4 列）。`--with-cpu` 与
`-s cpu` 的 CPU 行同样较宽，`-a`/`--all`/`-s all`（全部 80 个字段加插槽行）明显更宽。可靠的窄配方为
`-S -s summary_freq_mhz,busy_percent`；`-S -s freq` 仅在平台没有或只有少量
uncore UID 列时保持窄（3–4 个 UID 时可能超过 80 列）。`-S -s freq,idle` 在平台 LPI 状态较少时
更实用；它会加入三个汇总忙碌边界列和每个已发现 LPI 状态的一列，8 个状态时会
明显更宽。交互式 TTY
文本启用自动表头（非管道/重定向、非显式
`-N`、非 `--quiet-all`）且任一输出表宽超过终端列数时，armstat 通过 `diag_info`
向 stderr 输出一次消息，主建议为 `-S -s summary_freq_mhz,busy_percent`（或平台
没有/只有少量 uncore UID 列时的 `-S -s freq`）或 `-s`/`-H` 减列；help 也重复
这一建议。`--diagnostics=json` 下为单个 `info` JSON
行。提示不改变 stdout 或删列，每次运行最多一次。管道、重定向、显式 `-N` 与
`--quiet-all` 不提示。`-S -s ...`、精确字段 ID 或 `-H` 可进一步减宽。`-s freq,idle`
因组行语义并不是仅汇总配方。

`-D`/`--Dump` 使用独立诊断文本格式，不睡眠，只收集一次后端可用的 proc/sysfs
来源，忽略视图/字段选择；`-c` 仍限定 CPU。正文包含累计 procstat/schedstat、
cpuidle 计数、CPU 配置和当前传感器，并标明单位；不再输出 `memory_read[bytes]`
或任何内存带宽行。
Dump 无需切换来源即可读取 schedstat，并包含最多 16 个 cpuidle 状态，超出常规
八列 LPI 的显示范围。不计算区间增量、速率、百分比或推导能量，也不打开 perf 事件。
其传感器段为槽位 0–5 逐行打印 `power_meter_%02d_label`、
`power_meter_%02d_source` 与 `power_meter_%02d[mW]`（hwmon 接口缺失的
label/source 与不可读值为 `-`），随后打印 `Power is normalized from the hwmon source unit to mW.`，
再为 UID 0–3 打印 `uncore_source_%02d`/`uncore_frequency_%02d[Hz]`，然后打印
`temperature_policy`，随后从槽位 0 到槽位
跨度减一逐行输出 `Slot`/`Label`/`Temperature[mC]`/`Source`；label 使用已发现
传感器 label（`thermal_zoneN` 的 `type` 或 `thermal_zoneN` 回退，随后 hwmon
`tempM_label` 或 `tempM` 回退，重名追加 `#2`），`Source` 为传感器路径，缺失或
不可读值打印 `-`。没有温度传感器时打印 `temperature[mC]: -`。
quiet 选项不隐藏诊断正文，`-N` 无效。
Dump 忽略列选择，与 `-a`/`--all`/`-s all`、`-P` 与 `-H all` 兼容；与显式
`-i`/`-n`、命令、`--probe`、`-l`、非文本格式和显式 PMU/IPC 请求（`-p`、`-I`、
`-s pmu`、`-s ipc` 或 IPC 字段）冲突；单次区间采样改用 `-n 1`。

### JSON

顶层数组每区间一个对象，含元数据及所选的 `summary`、`packages`、`cpus` 层级。
插槽使用 `package` 标识，CPU 使用真实 Linux `cpu` 编号。默认与 `-S` 仅输出含常用
SUM 字段的汇总；`--with-cpu` 增加含 18 个常用 CPU 字段的 `cpus`，不含插槽；
`-a`/`--all`/`-s all` 输出全部 80 个注册字段（含 `packages` 与 `cpus` 层级，即插槽行
与 CPU 行）；原始 PMU 列仍需 `-p`/`-I` 或 `-s pmu`。显式选择决定层级：`-s pkg`（或
`package`）和 `pkg_freq_mhz` 等精确字段按需输出插槽行；选择 CPU 行的列组
（`core`、`numa`、`freq`、`freq-config`、`idle`、`idle-usage`、`pmu`、`sysstat`、
`ipc`）除非使用 `-S`，否则同时输出汇总与 CPU 段；因此 `-s freq,idle` 含
CPU 行，而 `-S -s freq,idle` 仅汇总；`-s sysstat` 输出汇总
CtxSw/IRQs/SoftIRQs 与 CPU `irq`。CPU 的 package 拓扑仍可用于身份识别与绘图分组。
汇总温度字段无论运行时文本 label 如何都使用 key `temp0`–`temp15`；区间 JSON/CSV
只携带数值温度，槽位、label、来源与路径看 `--probe`/`-D`。CPU 行不含温度字段。
uncore UID 字段仅汇总（`uncore00`–`uncore03`），功耗表计字段也仅汇总
（`power00`–`power05`）；CPU 行不含这些字段。功耗 key 固定为
`power00`–`power05`，不随运行时 hwmon label 变化。

注册表顺序为先全部插槽层级字段，再汇总常用/非常用，再 CPU 常用/非常用。每个
`summary`、`packages[]` 或 `cpus[]` 对象按该层级的注册表顺序输出所选字段；
身份 key（插槽的 `package`、CPU 的 `cpu`）最先。原始 PMU 列追加在所选基础字段
之后。顶层段顺序不是契约，消费方应按 key 选择段。默认汇总 key 依次为 `freq`、
`uncore00`–`uncore03`（各 UID 来源可用时）、`busy_percent`、`ipc`（自动 IPC 成功时）、
`power00`–`power05`（各表计被发现时）、
`temp0`–`temp15`（各槽位被发现时）、`lpi0`–`lpi7`（已发现状态）。`--with-cpu` 的
常用 CPU key 依次为 `cpu`、`package`、`core`、`node`、`freq`、`min`、`max`、
`governor`、`boost`、`busy_percent`、`ipc`、`lpi0`–`lpi7`（可用时）。汇总
`idle_percent`、`iowait_percent`、`total_busy_percent`、`any_busy_min_percent`、
`any_busy_max_percent`、`ctx_switches`、`interrupts`、`soft_interrupts` 与 CPU
`lpi*_usage`、`idle_percent`、`iowait_percent`、`irq` 需要显式选择（或
`-a`/`--all`/`-s all` 获取完整字段）；原始 PMU 需要 `-p`/`-I` 或 `-s pmu`。功耗表计字段为
常用字段，发现后默认显示；`-s power` 选择全部，`-H power` 隐藏全部。按注册表
顺序，`total_busy_percent`、`any_busy_min_percent`、`any_busy_max_percent` 位于
`iowait_percent` 之后，且 `any_busy_max_percent` 之后紧接 `ctx_switches`；CPU `irq`
位于 CPU 非常用字段末尾的 `iowait_percent` 之后。

缺失数字/字符串与非有限值为 `null`，可用 Boost 为布尔值，字符串按 JSON 转义。
正常退出时闭合数组；异常终止可能留下不完整文档。

### NDJSON

`-f ndjson` 使用与 JSON 相同的区间对象、默认/常用字段选择和 schema，每行一个
完整对象，不带外层数组。字符串继续按 JSON 转义，值中的换行不会拆开记录。每个
样本写完刷新输出，
采集尚未结束时也能读取；空采集不输出记录。

绘图加载器按内容识别数组与 NDJSON，也支持 `.ndjson`、`.jsonl` 文件。默认严格
校验。`--recover-tail` 只允许丢弃末尾没有行结束符、且是合法 JSON 对象前缀的
不完整记录，并在 stderr 报告。完整末条即使没有换行也接受。完整坏对象、重复
key、非法常量及文件中间的损坏仍报错；JSON 数组和 CSV 拒绝该恢复选项。
逐样本刷新不是 `fsync` 保证，断电仍可能丢失已经刷新输出的数据。

### CSV

首次表头定义布局；默认输出使用仅汇总布局：

| 所选层级 | 身份列 |
|---|---|
| 仅汇总 | `Scope`，值为 `SUM` |
| 仅插槽 | `Package` |
| 仅 CPU | `CPU`，真实 Linux 编号 |
| 混合 | `Scope,CPU,Package`；每区间按 `SUM`、`PKG`、`CPU` 排行 |

单层级数据列用 JSON key，混合列添加 `summary.`、`package.`、`cpu.` 前缀。
PMU 列为 `pmu.<event>`，混合时为 `summary.pmu.<event>` / `cpu.pmu.<event>`。
缺失及不属于该行层级的单元格为空，Boost 用 0/1。温度列同样使用
`temp0`–`temp15` 与 `temp` key（仅数值）。逗号、双引号、CR、LF 按 CSV
规则转义；使用标准解析器，并按身份筛选行。

元数据与身份列之后，基础列按汇总、插槽、CPU 分组，各层级内所选字段按注册表
顺序排列。默认 CSV 为 `Scope` 加常用 SUM key（`freq`、可用时的 `uncore00`–`uncore03`、
`busy_percent`、`ipc`、可用时的 `power00`–`power05`、`temp0`–`temp15`
（各已发现槽位）、
`lpi0`–`lpi7`）；`--with-cpu`
使用混合布局，先是常用汇总字段，再是常用 CPU 字段（无插槽字段）；
`-a`/`--all`/`-s all` 增加汇总非常用字段（含忙碌边界与 sysstat）、全部
6 个插槽层级字段与 CPU 非常用基础字段（含 CPU IRQ）。含选择 CPU 行的显式列组
除非使用 `-S`，否则输出混合汇总/CPU 行；因此 `-s freq,idle` 不是仅汇总，而
`-s sysstat` 输出汇总计数器与 CPU IRQ 行。原始 PMU 列追加在所选基础字段之后。
功耗表计字段使用固定 `power00`–`power05` key，发现后出现；`-s power` 选择全部，
`-H power` 隐藏全部。

输出层级和有序列须与首次表头一致。能力变化改变布局时，在写入该区间前返回
错误；CPU 成员变化且布局不变时可继续。字段可能变化时，重新采集 CSV 或使用
JSON/NDJSON。

### 输出生命周期

`-o`/`--out`/`--output` 指定统计文件。周期统计默认输出到 stdout，命令统计默认输出到
stderr，子进程保留原有 stdout/stderr；默认统计会与子进程 stderr 共流，使用
`-f json`/`ndjson`/`csv` 时应配合 `-o FILE`。命令模式要求显式 `--`，拒绝显式
`-i`/`-n`、`-D`、`--probe` 和 `-l`。
`-o -` 将统计或发现元数据写到 stdout，不会创建名为 `-` 的文件；命令模式拒绝
它以及 `/dev/stdout`、`/dev/fd/1`、`/proc/self/fd/1` 等 stdout 别名，因为
子进程 stdout 会与统计共用同一输出流。此时请使用 `-o FILE` 或省略 `-o`。

已有输出目标只在初始化与基线采集成功后打开；区间输出还要求格式化缓冲区分配
成功。启动成功后逐步写入；后续失败保留已写前缀并返回非零状态。新一轮采集覆盖
指定文件，不支持追加会话。所有成功操作，
包括 help/list/probe，
都要求 stdout 刷新检查成功。SIGPIPE 按 EPIPE 处理，使资源清理后再退出。

### 信号与部分采集

区间模式收到 INT、TERM、HUP、QUIT 时会优雅停止。停止请求会打断区间睡眠；若
采集或输出已经开始，则先完成当前区间，随后闭合 JSON 数组并刷新已完成输出。
NDJSON 与 CSV 只保留完整刷新过的记录；若没有完成任何区间，CSV 可以为空。
完成 0 个区间时 JSON 为 `[]`。有界与无界采集的退出码都是 0。

对于 `-n N`（N 大于 0），若在 N 个区间前被中断，还会在 stderr 打印信号名与
已完成数量：

```text
armstat: interrupted by SIGTERM after 2 of 5 requested intervals
```

已完成数量可以为 0。要求有界采集完整结束的自动化脚本必须检查该诊断或输出
样本数；`-n 0` 没有有限目标，因此不会打印该提示。HUP 尊重继承的 SIG_IGN，
所以 `nohup` 风格运行不会因终端挂断而停止；INT、TERM 和 QUIT 会覆盖继承的
忽略状态，使后台任务的显式停止请求仍然有效。命令模式沿用相同的继承 HUP
规则，把 INT、TERM 和 QUIT 转发给子进程组，并按上文保留命令状态。

### 结构化诊断

`--diagnostics <format>` 选择 armstat 自身 stderr 诊断的编码：`text`（默认，
沿用 `Error:`/`Warning:`/info/debug 行格式）或 `json`。`--diagnostics=json` 与
`--diagnostics json` 等价。该选项只影响 stderr 诊断，stdout 仍是正常的文本、
JSON、NDJSON、CSV、列表或探测输出。JSON 模式下，armstat 的每条诊断在 stderr
上输出一个 JSON 对象，带 `diagnostic_schema_version: 1` 与 `level`：

- `level:"error"`：`code`、`message` 和 `next`（修复提示或 `null`）；
- `level:"warning"`：`code` 和 `message`；
- `level:"info"` / `"debug"`：仅 `message`（`debug` 需要 `-d`）。

每次运行最终在 stderr 输出且只输出一个 `level:"result"` 对象，包含
`diagnostic_schema_version`、`status`（`ok`、`error` 或 `interrupted`）、
`exit_code`、`mode`（`cli`、`help`、`version`、`list`、`probe`、`dump-raw`、
`interval`、`command` 或 `bundle`）、`requested_intervals`、
`emitted_intervals`、`complete` 和 `interrupted_by`（信号名或 `null`）。错误以及
help/version/list/probe/dump/command/interval/bundle 模式都会输出 result。
`requested_intervals`、`emitted_intervals` 和 `complete` 在 interval 与 bundle
采集中有值，其余模式为 `null`；当前实现中 command 模式的这些字段也为 `null`，
但 `exit_code` 仍保留子进程退出状态。`--probe` 的 result 对应探测本身；
`--bundle` 中 fork 的 probe 侧车共享 stderr，但不输出第二个 result。最终 result
不能替代退出状态与结构化 stdout 数据；schema 见
[armstat-diagnostics-v1.schema.json](../schemas/armstat-diagnostics-v1.schema.json)。

`--diagnostics=json` 在正常选项解析之前先对 argv 预扫描（`--diagnostics=json`
与 `--diagnostics json` 均可，扫描在 `--` 处停止），因此未知字段或格式错误等
CLI 解析错误也会以 `mode:"cli"` 输出 JSON 诊断。未知选项报告
`cli.unrecognized_option`，带简短消息（`unrecognized option '--summry'`）以及
可用的 `next` 拼写建议；缺少选项参数、给无参选项多余参数分别报告
`cli.missing_option_argument` 与 `cli.unexpected_option_argument`。文本模式输出
同样内容的两行简短 `Error:`/`Next:`，不再打印整份帮助。空选择报告
`runtime.no_output_columns`：结构上为空的选择在参数解析阶段失败，只有发现后才
可能为空的选择在发现后由主启动检查失败。预扫描只识别字面量 `json` 与
`text`；非法格式值由正常解析报错。未启用 JSON 诊断时，文本诊断/警告/错误的
原有文案和退出语义保持不变（部分错误补充了简短的 `Next:` 修复提示）。
`code` 按领域命名（`cli.*`、`runtime.*`、`pmu.*`、
`bundle.*`、`collector.*`、`aggregator.*`、`command.*`、`cpu.*`、`output.*` 等）。

`--require-complete` 加强有界区间采集：只适用于 interval 模式或 `--bundle`
且 `-n N` 的 `N > 0`；用于 command、probe、list、Dump 模式或 `-n 0` 无界采集
会被拒绝（`cli.require_complete_mode` / `cli.require_complete_unbounded`）。
有界采集在 N 个区间前被中断时，默认仍以 0 退出并保留已刷新样本，result 为
`status:"interrupted"`、`complete:false`，并设置 `interrupted_by`；加
`--require-complete` 后改为输出 `runtime.incomplete_capture` 错误并以 1 退出，
部分数据与已完成区间仍有效，证据包 manifest 记录未完成状态。无界采集
（`-n 0`）没有有限目标：停止请求以 0 退出，result 为 `complete:true` 并在
`interrupted_by` 记录信号；不能与 `--require-complete` 组合。

诊断不会包装其他进程的 stderr。命令模式中子进程 stderr 与 JSON Lines 共用
stderr，可能交错；请用 `-o FILE` 避免统计也混入 stderr，并只把 armstat 诊断对象
当作结构化记录。证据包的 probe 侧车由 fork 的 armstat probe 运行产生，继承相同
诊断格式与 stderr；其诊断在父进程采集开始前输出。Schema 逐条校验 JSON Lines
对象，不能证明 result 行存在，也不能证明 stdout/stderr 未混流（见
[schemas/README.md](../schemas/README.md)）。

### 探测与列表契约

`--probe` 与 `--list` 是发现命令。两者默认输出文本，`-f json` 输出单个 JSON
文档，并支持 `-o`/`--out`。`--list` 是静态元数据，`--probe` 读取当前平台；
两者都不改变区间导出 schema。
两者都支持 `-o -` 写到 stdout。`--list` 文本的字段行以 `*` 标记默认/常用字段，
末尾带 `groups=` 列，列出逗号分隔的列组名（无列组时为 `-`）；JSON 字段携带同名
的 `groups` 数组与权威的 `common` 布尔值。文本 `--list` 保持紧凑，并增加提示：
使用 `-f json` 查询字段描述、JSON 路径、可用性、列组角色与 PMU 事件语义。

`--probe` 文本以 `armstat probe` 和 `probe_schema_version: 2` 开头；JSON 顶层
使用同一版本。文本为 `key: value` 行；缺失的可选身份与拓扑值打印
`unavailable`，JSON 中为 `null`；缺失的来源/设备键在文本中省略，JSON 中为
null。平台身份字段为 `armstat_version`、`hostname`、`arch`、`kernel_release`、
`cpu_model`、`cpu_implementer`、`cpu_part`、`midr`、`euid` 和
`perf_event_paranoid`。`cpu_model` 优先取 `/proc/cpuinfo` 的
`Model name`/`Hardware`，否则回退到设备树 model；`midr` 来自 CPU0 的识别 sysfs
节点；`euid` 为数值。

拓扑在文本中报告 `online_cpus`、`tracked_cpus`、压缩区间的 `selected_cpus`、
`sockets`、`cores_per_socket`、`cpus_per_core` 和 `numa_nodes`。JSON 将它们放在
`cpu` 对象中：`online`、`tracked`、`selected`（真实 CPU ID 数组）、`sockets`、
`cores_per_socket`、`cpus_per_core`、`numa_nodes`。`online_cpus` 统计在线 CPU；
`tracked_cpus` 统计 `-c` 后的所选集合，`selected_cpus` 列出该集合。

Idle 与 Busy/Idle 发现报告 `idle_backend`、`busy_source_requested`、
`busy_source_effective`、`nohz_full_cpus`、`idle_states` 以及
`idle_state_N_name`。JSON 使用 `idle`（`backend`、`states`、`names`）、
`busy_source`（`requested`、`effective`）以及顶层 `nohz_full_cpus`。名称覆盖
最多 16 个已发现状态，内核未提供名称时使用 `LPI-N`；可见 LPI 列仍为状态 0–7。
`busy_source.effective` 是所选策略名（auto/procstat 为 `procstat`，
schedstat/task-clock 为 `schedstat`），不证明 `/proc/schedstat` 可读或是否发生
每 CPU 回退。`nohz_full_cpus` 只是从 sysfs 解析出的数量，不改变数据源选择。

cpufreq 发现报告 `cpufreq_cpu`、`cpufreq_driver`、`cpufreq_cpuinfo_cur_freq`
（`yes`/`no`）、`cpufreq_scaling_cur_freq`（`yes`/`no`）和 `freq_source`。
JSON 使用 `cpufreq`：`available`、`cpu`、`driver`、`cpuinfo_cur_freq`、
`scaling_cur_freq`、`source`。没有可用的所选 CPU 时，文本打印
`unavailable`，JSON 为 `available: false` 且字段为 null。否则 `available` 为
true，`cpu` 是首个所选 CPU，即使 cpufreq 文件缺失；此时 `driver` 在 JSON 中可为
null（文本打印 `unavailable`）。仅当 `cpuinfo_cur_freq` 存在时 `source` 为
`cpuinfo_cur_freq`，否则为 `none`。
当前 `Freq` 仍只读取 `cpuinfo_cur_freq`；`scaling_cur_freq` 只报告文件可用性，
不作为回退来源。

候选来源报告计数以及路径或设备名：

- `uncore_freq_supported`、可选 `uncore_freq_device` 与 `uncore_freq_mhz`
  （首个可用 UID，即 UID 最小）、`uncore_freq_candidates`、`uncore_freq_candidate_N`，
  以及每个已发现条目的 `uncore_device_<i>_uid`、`uncore_device_<i>_device`、
  `uncore_device_<i>_mhz`（数组索引 0–3，不保证等于 UID；UID 由 `_uid` 给出，
  例如仅发现 UID 01 时为 `uncore_device_0_uid: 01`；`mhz` 不可读时打印
  `unavailable`）；JSON `uncore_frequency` 含 `supported`（至少一个暴露的
  UID 槽位 00–03 有可读来源时为 true）、`device`（首个可用 UID 或 null）、`mhz`（首个可用 UID 或 null）、
  `candidate_count`、`candidates` 与
  `devices`（最多 4 个 `{uid, device, mhz}` 对象，按 UID 升序，`uid` 为两位
  字符串，`mhz` 可为 null）。
- `package_power_mw`（没有任何可读表计时为 `unavailable`；JSON 仅在至少一个
  meter 的 `mw` 可读时 `available: true`，否则 `mw: null`）、可选
  `package_power_source`（首个可读表计，低索引优先）、`package_power_candidates`、
  `package_power_candidate_N`，以及每个已发现表计的 `power_meter_<i>_index`、
  `_label`、`_source`、`_mw`（`i` 为数组索引 0–count-1，等于槽位索引 0–5；
  `_mw` 不可读时打印 `unavailable`）；JSON `package_power` 含 `available`、`mw`、
  `source`（首个可读表计，低索引优先，不是总和）、`candidate_count`、
  `candidates` 与 `meters`（最多 6 个 `{index, label, source, mw}` 对象，按槽位
  顺序，`index` 为 0–5，`mw` 可为 null）。原 `package_power_note` 歧义说明已移除，
  因为多个表计属于正常情况。

温度发现报告 `temperature_policy`（恒为 `sensors`）、`temp_sensors`
（存在的传感器数）、`per_core_power`（`yes`/`no`），并按槽位升序
为每个存在传感器输出一组 `temp_sensor_<i>_slot`、`_label`、`_source`、`_path`、
`_value_mc`（整数或 `unavailable`）。`_label` 是汇总表头清理前的已发现 label，
遵循上述发现规则：`thermal_zone` 取 `type` 或 `thermal_zoneN` 回退，随后 hwmon
取 `tempM_label` 或 `tempM` 回退（不带 `<chip>/` 前缀），重复追加 `#2`。
索引 `i` 是枚举序号；槽位连续。JSON `temperature` 含 `policy`、`sensor_count`、
`per_core_power`（布尔值）与 `sensors` 数组（每项
`{slot, label, source, path, value_mc}`）；`value_mc` 在不可用时为 null。
`source` 为 `thermal_zone` 或 `hwmon`；`policy` 恒为 `sensors`。
`temp_sensors`/`sensor_count` 统计存在的传感器数，不是槽位跨度。probe schema
仍为 2，但已移除 `temp_cpu_mapping`/`cpu_temp_mapping`、传感器的 `numa_node` 与
非 `sensors` 策略取值，因为带 label 的传感器是唯一发现模式。uncore UID 与功耗
表计改动在 probe schema 2 内为增量：新增 `uncore_frequency.devices` 与
`package_power.meters`，保留 `supported`、`device`、`mhz`、`candidate_count`、
`candidates`、`available`、`mw` 与 `source`。
MemBW 移除也保持在 probe schema 2 内：probe JSON 的 `memory_bandwidth` 对象与
文本键 `mem_bw_supported`、`mem_bw_source`、`mem_bw_candidates`、
`mem_bw_candidate_N`、`mem_bw_note` 均已移除，probe 文本不再输出任何内存带宽段
或键；probe JSON 顶层对象现为 `cpu`、`idle`、`busy_source`、`cpufreq`、
`uncore_frequency`、`package_power`、`temperature`、`pmu`（以及
`probe_schema_version`、身份等顶层标量）。迁移细节见
[JSON Schema 与生成](#json-schema-与生成)。
区间 JSON/CSV 只在 `temp0`–`temp15` 中携带数值温度；槽位、label、来源与路径是
probe 元数据（`-D` 输出槽位、label 与来源路径）。

候选数组最多 16 项，计数报告发现到的总数；`devices` 数组最多 4 项（每个 UID
槽位一项），`candidates` 仍最多 16 项；`meters` 数组最多 6 项（每个功耗槽位
一项）；温度传感器列表也最多 16 项。功耗表计不输出歧义说明，因为多个表计属于
正常情况；内存带宽不再探测或报告。JSON 提供计数与候选列表。

PMU 发现为 open-only。文本报告 `pmu_cycles`（`yes`/`no`）、`pmu_probe_cpu`、
`pmu_cycles_errno`、`pmu_requested_events`、`pmu_requested_open`、
`pmu_requested_errno` 和 `pmu_note`；JSON 使用 `pmu`：`no_perf`、`cycles`、
`probe_cpu`、`cycles_errno`、`cycles_error`、`requested_events`、
`requested_open`、`requested_errno`、`requested_error`、`note`。文本错误字段打印
`none` 或 `errno (strerror)`；JSON 使用数值 errno 与消息字符串，或 null。没有
显式请求时，文本打印 `pmu_requested_events: none` 和
`pmu_requested_open: unavailable`，JSON 为 null；请求事件列表在文本中用逗号
分隔，在 JSON 中为数组。无法探测到 CPU 时 `pmu_probe_cpu` 打印
`unavailable`（JSON 为 null）。`cycles` 检查在首个所选 CPU 上打开一个事件后
关闭。显式 `-p`、`-I` 或显式 PMU/IPC 选择会在首个所选 CPU 上把请求的事件列表
作为一个组打开并报告 `pmu_requested_*`；显式 IPC 还会把 cycles/instructions 对
补入自定义列表；`probe_cpu` 在可用时更新为该探测 CPU。探测不验证调度或每 CPU
可用性，这些需由实际采集确认。`pmu_note` 同时反映 cycles 与请求组的 open
结果，并在 `-P`/`--no-perf` 下保持禁用说明。`-P`/`--no-perf` 跳过 perf 探测，设置
`no_perf: true`、`cycles: false`、探测字段为 null，并给出禁用说明。`-c` 限定
所选 CPU（ID/区间或 `core`/`package`；关键字需要拓扑），`-B` 设置 Busy/Idle
提示，`-d` 可接受，`-o` 写入报告。`-s`/`-H` 不限制发现范围（显式 PMU/IPC 请求
仍可能触发 requested events 探测）。`--probe` 不能与 `-i`、`-n`、`-N`、
`-l`/`--list`、`-D`、命令模式或非 text/json 格式组合；`-P` 与显式 PMU/IPC 请求
冲突。平台发现成功后才打开输出。

`--list` 文本打印内置列组、精确字段（行首 `*` 标记常用字段，稳定 ID、层级、
类型、单位、文本标签、JSON key、列组）和 PMU 事件。图例说明
`* marks default/common fields (same as JSON "common": true).`。footer 说明选择
CPU 行的列组（`cpu`、`core`、`numa`、`freq`、`freq-config`、`idle`、
`idle-usage`、`pmu`、`sysstat`、`ipc`）加入 CPU 行而 `-S` 抑制 CPU/插槽行并只
保留汇总字段；`-a`/`--all` 与 `-s all` 选择全部注册字段与插槽行，
原始 PMU 仍需显式（`-p`/`-I` 或 `-s pmu`）；并说明 `--cpu` 接受真实 CPU ID/区间
（`0,1,4-7` 或 `0..3`）或 `core`/`package` 以每个 core/package 选一个 CPU。
文本还说明 `-s irq` 是 `sysstat` 别名、`-s cpu_irq` 仅选 CPU IRQ 字段，以及
`pkg`/`package` 用于插槽行。内置列组列表包含 `uncore`（别名 `uncore` 与
`uncore_freq`）；`uncore00`–`uncore03` 行显示 `groups=freq,uncore`；`power` 组
（别名 `power`）选择全部 `power00`–`power05` 行。JSON 是
权威元数据视图。JSON 输出
`list_schema_version: 2`：

- `groups`：对象数组，每项含 `name`、`aliases`、`description`、`field_group`
  （字符串或 null）、`row_group`（`cpu`、`package` 或 `none`）、
  `enables_cpu_rows`、`included_in_all` 与 `opt_in`。`cpu` 是仅行快捷
  （`field_group: null`、`row_group: "cpu"`）；`pkg`/`package` 为插槽层级；
  `pmu` 的 `included_in_all: false`、`opt_in: true`；`all` 自身的 `included_in_all` 为
  false 且 `enables_cpu_rows` 为 false。`enables_cpu_rows` 对 `cpu`、`core`、
  `numa`、`freq`、`freq-config`、`idle`、`idle-usage`、`pmu`、`sysstat`、`ipc`
  为 true；选择这些列组会加入 CPU 行，`-S` 抑制 CPU/插槽行并只保留汇总字段。
  `sysstat` 是汇总 sysstat 组，并与其 `irq` 别名一起启用 CPU IRQ 行。
  `uncore` 是仅汇总组（`field_group: "uncore"`、`enables_cpu_rows: false`、
  `included_in_all: true`、`opt_in: false`），别名为 `uncore` 与 `uncore_freq`；
  它选择全部 4 个 `uncore00`–`uncore03` 字段，这些字段的 `groups` 为
  `["freq", "uncore"]`。`power` 是仅汇总组（`field_group: "power"`、
  `enables_cpu_rows: false`、`included_in_all: true`、`opt_in: false`），别名为
  `power`；它选择全部 `power00`–`power05` 字段，这些字段的 `groups` 为
  `["power"]`。`temp` 是仅汇总组（`field_group: "temp"`、`enables_cpu_rows:
  false`、`included_in_all: true`、`opt_in: false`），别名为 `temp`；它选择
  全部 16 个 `temp0`–`temp15` 字段，这些字段的 `groups` 为 `["temp"]`。不存在
  `membw` 组，`mem_bw` 字段也已移除。
- `fields`：对象数组，每项含 `id`、`scope`、`type`、`unit` 或 null、`label`、
  `json_key`、`json_path`、`description`、`availability`、`common`（布尔值）和
  `groups`。`json_path` 相对单个区间对象（`summary.<json_key>`、
  `packages[].<json_key>`、`cpus[].<json_key>`；身份字段为
  `packages[].package` 与 `cpus[].cpu`）。`availability` 为 null 或平台/来源
  前提条件字符串；null 表示无特殊前提，并不保证每个样本都有值。`description`
  是面向工具/agent 的简明英文语义。`common` 仅在字段属于默认常用视图时为 true；
  消费方应使用该标记而不是硬编码当前常用集合。
- `pmu_events`：对象数组，每项含 `name`、`description`、`unit` 与 `json_paths`
  （`summary.pmu.<name>`、`cpus[].pmu.<name>`）。
- `notes`：9 条字符串，说明列组/选择规则、可用性、PMU/CSV 路径、列组角色、
  常用默认视图与 schema 版本提醒。第 2 条说明声明式、顺序无关的选择：重复 `-s`
  token 形成一个并集；`-a`/`--all` 与 `-s all` 选择全部注册字段与插槽行；
  `--with-cpu` 增加常用 CPU 字段/行；`-S` 抑制 CPU/插槽行并只保留汇总
  字段；`-H`/`--hide` 始终做减法（含 `-H all`，其清空输出）；原始 PMU 仍通过
  `-p`/`-I` 或 `-s pmu` 显式选择；选择 CPU 行的列组（`cpu`、`core`、`numa`、
  `freq`、`freq-config`、`idle`、`idle-usage`、`pmu`、`sysstat`、`ipc`）加入
  CPU 行。第 5 条说明原始 PMU 通过 `-p`/`--pmu-events`、`-I`/`--ipc` 或显式
  `-s pmu` 选择。第 7 条说明 `included_in_all`/`opt_in`：`pmu` 仍为 opt-in 且
  原始事件需 `-p`/`-I` 或 `-s pmu`。第 8 条说明常用默认：
  默认/`-S` 输出常用 SUM 字段，`--with-cpu` 增加常用 CPU 字段，
  `-a`/`--all`/`-s all` 包含全部注册字段与插槽行，而原始 PMU 仍通过
  `-p`/`-I` 显式选择。

字段与 notes 按人读顺序输出。当前共 80 个字段（55 个常用）：插槽 6（全部
非常用；`Pkg`、`Freq`、`Busy%`、`Idle%`、`IOWait%`、`CPUs`）、汇总 45（37 个
常用，顺序为 Freq、Uncore00、Uncore01、Uncore02、Uncore03、Busy%、IPC、
power00–power05、temp0–temp15（静态标签 temp1–temp16）、LPI-0–7；随后 8 个
非常用：Idle%、IOWait%、TotlBusy%、AnyBusyMin%、AnyBusyMax%、CtxSw、
IRQs、SoftIRQs）、CPU 29（18 个常用，顺序为 Pkg、Core、Node、Freq、Min、Max、
Governor、Boost、Busy%、IPC、LPI-0–7；随后 11 个非常用：LPI usage 0–7、
Idle%、IOWait%、IRQ）。另有 15 个列组、17 个内置 PMU 事件和 9 条 notes。

它读取字段注册表，不初始化采集，也不探测平台。测量/视图选项可接受但不改变
列表（也不应用空选择错误）；非法值或非法组合仍会报错。`--list` 只接受
text/json 格式、支持 `-o`，不能与 `--probe`、`-D`、命令模式或非 text/json 格式
组合。`-c core`/`-c package` 在解析期被接受，因为关键字解析延迟到 inventory
初始化。本 CLI 不输出
`list_schema_version: 1`；MCP 的 `armstat_list` 工具接受 v1 或 v2，以便兼容
较旧的已安装二进制。由于 `--list` 是静态元数据，其温度 label 为静态 `temp1`–`temp16`，
功耗 label 为默认 `power1`–`power6`；运行时文本表头使用已发现 label。v2 schema 见
[armstat-list-v2.schema.json](../schemas/armstat-list-v2.schema.json)。

### 证据包与自动化采集

`armstat --bundle DIR` 在一个**新建**目录中写入一次区间采集以及发现、版本和
manifest 侧车。`-a`/`--all`/`-s all` 现在采集全部 80 个注册字段，
加插槽行与 CPU 行；`--with-cpu` 采集常用 CPU 视图。若只需较小的常用 CPU 证据包，
使用 `--with-cpu` 而非 `-a`。它仅用于区间采集：与 `-o`、`--probe`、`--list`、
`-D` 及命令模式冲突。已存在的路径（包括空目录）会在采集前被拒绝，绝不覆盖。采集默认
NDJSON；显式 `-f text`、`-f json`、`-f ndjson` 或 `-f csv` 分别选择
`capture.txt`、`capture.json`、`capture.ndjson` 或 `capture.csv`。有界采集用
`-n N`；需要将中断的有界采集视为失败时加 `--require-complete`。采集遵循与其他
区间输出相同的视图规则：没有选择时仅含常用 SUM 列；`--with-cpu` 增加常用 CPU
字段/行；`-s ...` 增加所选列组/字段；`-a`/`--all`/`-s all` 采集全部 80 个注册字段
与插槽/CPU 行；`fields.json` 记录同一字段注册表的 `common` 元数据。

| 文件 | 内容 |
|---|---|
| `capture.{ndjson,json,csv,txt}` | 区间导出：JSON 数组、NDJSON 行、CSV 行或文本。JSON/NDJSON/CSV 使用 `schema_version: 9`；文本没有 schema 版本字段。 |
| `probe.json` | 平台探测报告（`probe_schema_version: 2`），在采集前生成。 |
| `fields.json` | 静态列表元数据（`list_schema_version: 2`），含每个字段的 `common` 标记与人读顺序。 |
| `version.txt` | 与 `armstat -v` 相同的文本。 |
| `manifest.json` | `manifest_schema_version: 1`；通过 `.tmp` 文件与 rename 原子写入。 |

probe 侧车由 fork 的 armstat probe 子进程在父进程采集初始化前生成。子进程继承
调用者的权限及相同的 CPU/Busy 来源/PMU/IPC 选择（`-c`、`-B`、`-p`、`-I`、
`-P` 等），运行 open-only 的 probe JSON（子进程强制覆盖 `-f`/`-o`/`--bundle`/
`--require-complete`）并写入 `probe.json`；它不输出单独的 result 事件。其诊断沿用
所选诊断格式写入 stderr，并出现在父进程采集开始之前。探测仍为 open-only：只在
首个所选 CPU 上检查 `cycles` 与显式请求的事件组，不证明调度或每 CPU 可用性；
这些需在采集中确认。

manifest 记录：`manifest_schema_version`（1）、`armstat_version`、`mode`
（`"bundle"`）、`status`（`ok`/`error`/`interrupted`）、`exit_code`、
`created_at_unix`、`created_at_utc`（UTC 带 `Z`，或 null）、`command`（原始 argv
数组）、`capture`（`file`、`format`、`schema_version`——JSON/NDJSON/CSV 为 9，
text 为 null——`requested_intervals`、`emitted_intervals`、`complete`、
`interrupted_by`）、`probe`（`file: "probe.json"`、`schema_version: 2`、
`status: "ok"`）、`fields`（`file: "fields.json"`、`list_schema_version: 2`、
`status: "ok"`）、`version_file: "version.txt"` 与 `diagnostics`（`"json"` 或
`"text"`）。`status` 在有界采集于请求数量前被信号中断时为 `interrupted`（无论
是否启用 `--require-complete`），其他非零退出为 `error`，否则为 `ok`。
`capture.complete` 仅在写出者以 0 退出且达到有界目标（或无界采集）时为 true；
使用 `-n 0` 时停止请求以 0 退出并记录 `complete: true` 与 `interrupted_by`，
且不能使用 `--require-complete`。

生命周期与失败边界：

- 目录以 0755 模式创建；父目录必须存在且可写。已存在目录由 `bundle.exists`
  拒绝，且不触碰原有内容。
- probe、`fields.json` 或 `version.txt` 失败属于采集前失败：armstat 删除自己
  创建的文件并移除新建目录，然后以 1 退出。
- 侧车写入成功后，初始化或采集失败会保留目录并写入 manifest，记录
  `status: "error"`、进程 `exit_code` 与 `capture.complete: false`；根据失败
  发生时机，capture 文件可能不存在、为空或包含有效前缀。
- 启用 `--require-complete` 时，中断的有界采集输出 `runtime.incomplete_capture`
  错误、以 1 退出，manifest 记录 `status: "interrupted"`、`exit_code: 1` 与
  `capture.complete: false`；未启用时同一次中断以 0 退出，manifest 的
  interrupted/partial 字段相同。
- manifest 写入或 rename 失败以 1 退出。采集前失败或 manifest 步骤失败时可能
  没有 `manifest.json`；请检查目录与退出状态。
- 证据包采集写入 capture 文件而非 stdout；stdout 为空，诊断写到 stderr。目录
  及其文件是普通证据文件；不支持追加或覆盖模式。

仍支持在分开的运行中手工收集侧车，且侧车不会内嵌到区间导出：

```bash
armstat --probe -f json -o probe.json
armstat --list -f json -o fields.json
armstat -v > armstat-version.txt
armstat --with-cpu -f ndjson -o capture.ndjson -i 1 -n 300
```

分别采集 probe 与 capture 时使用相同权限与显式 PMU/IPC 选择（`-p`、`-I` 或
`-s ipc`）；`probe.json`（`probe_schema_version: 2`）、`fields.json`
（`list_schema_version: 2`）与 capture（`schema_version: 9`，或没有该字段的
文本）都是侧车。probe/list 描述某一时刻，不证明调度或每 CPU 可用性；应与采集
同放并记录命令行或字段选择。自动化采集使用有界 `-n N`、`-o FILE` 与
JSON/NDJSON；命令模式机器格式应配合 `-o`。manifest schema 见
[armstat-manifest-v1.schema.json](../schemas/armstat-manifest-v1.schema.json)；
验证示例与限制见 [schemas/README.md](../schemas/README.md)。

### JSON Schema 与生成

[schemas/](../schemas/README.md) 提供机器输出的 Draft 2020-12 JSON Schema。
文件名携带契约版本，各 schema 也强制校验版本常量：

| Schema | 校验对象 | 版本 |
|---|---|---|
| [armstat-list-v2.schema.json](../schemas/armstat-list-v2.schema.json) | `armstat --list -f json` 文档 | `list_schema_version: 2` |
| [armstat-interval-v9.schema.json](../schemas/armstat-interval-v9.schema.json) | 单个区间导出对象 | `schema_version: 9` |
| [armstat-probe-v2.schema.json](../schemas/armstat-probe-v2.schema.json) | `armstat --probe -f json` 文档 | `probe_schema_version: 2` |
| [armstat-diagnostics-v1.schema.json](../schemas/armstat-diagnostics-v1.schema.json) | 单条 stderr 诊断 JSON Lines 对象 | `diagnostic_schema_version: 1` |
| [armstat-manifest-v1.schema.json](../schemas/armstat-manifest-v1.schema.json) | `--bundle DIR` 的 `manifest.json` | `manifest_schema_version: 1` |

[schemas/README.md](../schemas/README.md) 是详细验证指南（示例、形状说明与
限制），不要在用户文档中重复。list 与 interval schema 从实时 `--list -f json`
v2 元数据生成，使字段注册表、JSON 路径、层级、类型、`common` 标记与字段顺序
只有单一来源；probe、诊断与 manifest schema 是
[scripts/generate_schemas.py](../scripts/generate_schemas.py) 中的静态模板。
生成器只依赖 Python 标准库；验证示例使用可选的 `jsonschema` 包。

interval schema 校验的是**单个区间对象**而非 JSON 数组：对 JSON 导出数组的每个
元素或 NDJSON 的每一非空行分别校验；命令模式 JSON 使用同一对象形状。CSV、文本、
raw 快照与文本诊断不在这五个 schema 的覆盖范围内。schema 使用
`additionalProperties: false`；增加字段或层级需要重新生成 schema（不兼容时
提升契约版本）。它们只校验结构、版本、身份与可空性，不校验指标算术、跨字段
公式、候选计数一致性、时间戳一致性或平台行为。list schema 要求每个字段带布尔
`common`，但不硬编码字段 ID、数量或 common 值；新增字段或改变人读顺序时必须重新
生成 interval schema。`common`、字段顺序与默认视图语义仍属于
`list_schema_version: 2`；JSON 对象成员顺序对校验器没有语义，但生成的 interval
属性按注册表人读顺序排列。本次 CLI 重构更新 list v2 元数据描述、组元数据
（`pmu.included_in_all=false`/`opt_in=true`）以及 note 2/5/7/8，仍属于 list v2；
uncore UID 改动新增 `uncore` 列组并把 `uncore_freq` 替换为 `uncore00`–`uncore03`，
功耗改动移除 `energy` 列组与 `power_mw`/`energy_joules` 字段并新增 `power` 列组
与 `power00`–`power05`，温度改动把原 `temp_vdie0`–`temp_vdie3` 字段 ID 替换为
16 个常用 `temp0`–`temp15` 字段并新增仅汇总的 `temp` 组，MemBW 移除同时删去
`membw` 列组与 `mem_bw` 字段，同样属于 list v2。因此
list schema 版本保持 2；`armstat-list-v2.schema.json` 不硬编码字段 ID 或列组名，
因此对新的 `uncore`/`power`/`temp` 组与字段以及移除后的注册表仍然有效，无需结构
变更或版本提升。interval schema
因同一注册表改动重新生成
（`summary.uncore_freq`、`summary.power_mw` 与 `summary.energy_joules` 移除；
`summary.uncore00`–`summary.uncore03` 与 `summary.power00`–`summary.power05` 加入），
并因温度改动再次重新生成（`summary.temp0`–`summary.temp3` 扩展为
`summary.temp0`–`summary.temp15`，新增 `summary.temp4`–`summary.temp15`），
并因 MemBW 移除而删去 `summary.mem_bw`；`schema_version` 保持 9；P1 字段仍是
interval v9 的增量属性
（`summary.total_busy_percent`、`summary.any_busy_min_percent`、
`summary.any_busy_max_percent`、`cpus[].irq`），此前已在不提升版本的情况下重新
生成。probe schema 2 因增量 `uncore_frequency.devices` 与 `package_power.meters`
数组重新生成，也因移除 `memory_bandwidth` 对象再次重新生成（见下方迁移说明），
版本不变。
`--list -f json` 报告 80 字段（55 common）、15 列组、17 个 PMU 事件和
9 条 notes。

MemBW 移除是在既有版本常量内完成的契约变更。list v2 不再包含 `mem_bw` 字段或
`membw` 列组；list schema 不硬编码名称，因此 `list_schema_version` 保持 2，
list schema 在结构上未变。interval v9 不再定义 `summary.mem_bw`；schema 已重新
生成且保持严格，因此含 `summary.mem_bw` 的旧导出无法通过更新后的 schema，而省略
该字段的新导出在旧 v9 副本下仍然结构有效，因为所有汇总字段都是可选的。probe
schema 2 不再定义 `memory_bandwidth`；由于该对象原先为必需项且 schema 严格，
含 `memory_bandwidth` 的旧 probe JSON 无法通过更新后的 schema，新 probe JSON
也无法通过仍要求该字段的旧 schema 副本。消费方必须停止要求 `memory_bandwidth`、
容忍其缺失，并针对更新后的 schema 校验；probe 文本键 `mem_bw_supported`、
`mem_bw_source`、`mem_bw_candidates`、`mem_bw_candidate_N` 与 `mem_bw_note` 已
移除。已移除的 `membw` 列组与 `mem_bw` 字段是未知选择项（`-s membw`、`-s mem`、
`-s mem_bw`、`-H membw` 与 `-s all,membw`）。

诊断 schema 逐条校验，不能证明 result 行存在或
stdout/stderr 未混流。采集前失败的证据包可能没有 manifest；存在 manifest 时，
其中 `status` 与 `capture.complete` 是写出者记录的结果，不是 schema 重新推导的。

生成使用 `make schemas`；校验已签入文件使用 `make schema-check`（`make test`
也会执行）。源码树中的生成器支持 `--armstat PATH`、`--list-json FILE`（互斥
输入）、`--out-dir DIR` 与 `--check`；默认输入 `./armstat`，默认输出 `<repo>/schemas`。
安装后在 `PREFIX/share/armstat/schemas` 提供 schema 与 README。

### MCP 适配器

`armstat-mcp`（由 [scripts/armstat_mcp.py](../scripts/armstat_mcp.py) 安装）是
仅依赖标准库的本地 MCP stdio 适配器。它在 stdin/stdout 上使用按行分隔的
JSON-RPC 2.0；日志与 `--verbose` 写到 stderr，stdout 只包含协议消息。它不启动
守护进程，也不监听网络端口。

调用方式：`armstat-mcp [--armstat PATH] [--verbose] [--version] [--self-test]`。
armstat 可执行文件按 `--armstat`、`ARMSTAT_BIN`、`PATH` 中的 `'armstat'` 顺序
解析；缺失或不可执行会返回结构化工具错误。`--self-test` 运行基于 mock 的
密封协议/工具测试；若设置 `--armstat` 或 `ARMSTAT_BIN`，还会对真实二进制执行
额外检查。四个工具的 `timeout_seconds` 均接受 0.1–90000 秒。服务器可协商 MCP
协议版本 `2025-06-18`（最新）、`2025-03-26` 或
`2024-11-05`，声明 `tools.listChanged: false`，支持 `initialize`、`ping`、
`tools/list`、`tools/call`（及 `notifications/initialized`）。不支持 JSON-RPC
批量请求；解析、非法请求、未知方法、非法参数与内部错误使用标准 JSON-RPC 错误码
（`-32700`、`-32600`、`-32601`、`-32602`、`-32603`）。

| 工具 | 参数 | 行为与限制 |
|---|---|---|
| `armstat_list` | `timeout_seconds`（默认 30，范围 0.1–90000） | 运行 `armstat --list -f json`；仅静态元数据，不探测平台。接受 list v1 或 v2；v2 字段含 `common` 与人读顺序元数据。`structuredContent` 直接是 list 文档。 |
| `armstat_probe` | 可选 `cpu`、`busy_source`（`auto`/`procstat`/`schedstat`/`task-clock`）、`pmu_events`、`ipc`、`no_perf`、`timeout_seconds`（默认 60） | 运行 `armstat --probe -f json --diagnostics=json` 并附带选择参数。若旧版 armstat 拒绝 `--diagnostics`，则去掉该参数重试，返回 `diagnostics_fallback: true` 与文本诊断。open-only 探测；返回 kind `armstat_probe`、`probe`、`diagnostics`、`result`、命令元数据与耗时。 |
| `armstat_capture` | 必填 `iterations` 1–3600；`interval` 0.000001–86400，默认 1.0；`iterations * interval <= 86400`；`format` 为 `json`（默认）、`ndjson` 或 `csv`；可选 `show`、`hide`、`cpu`、`pmu_events`、`ipc`、`no_perf`、`busy_source`、`timeout_seconds` | 强制 `--diagnostics=json`、`--require-complete`、有界 `-n`，并用临时文件接收 `-o`；默认超时为 `min(90000, max(10, duration + 10))` 秒。解析记录并返回 `records`、`raw`、`diagnostics`、`result`、区间计数、命令元数据与耗时。未完成、超时、无法解析或失败时返回 `isError: true` 与结构化错误（`incomplete_capture`、`armstat_timeout`、`invalid_output`、`armstat_failed` 或 `unsupported_option`）。 |
| `armstat_bundle` | 必填 `iterations`（1–3600）与新的 `directory`；其余选择/interval/format 参数同 capture，`format` 默认 `ndjson`；`timeout_seconds` 同上 | 运行 `armstat --bundle DIR ... --diagnostics=json --require-complete`。启动前拒绝已存在路径。返回 kind `armstat_bundle`、解析后的 `manifest`、`manifest_path`、相对 `files`/`file_details`、诊断、result、计数与耗时。错误包括 `bundle_unsupported`（旧版 armstat）、`bundle_missing`、`bundle_empty`、`bundle_unreadable`、`manifest_missing`、`manifest_invalid`、`incomplete_capture` 与 `armstat_timeout`。超时/失败可能留下不完整证据包目录；重试前请移除。 |

成功结果包含 `content`（序列化同一对象的文本块）、`structuredContent`（对象）与
`isError: false`；`armstat_list` 直接返回元数据文档，其余工具包含 `kind`。工具
失败使用 `isError: true` 与结构化 `{kind, error: {code, message, hint?, details?},
...}`（可用时附带 command、exit、diagnostics、result 与部分输出）；参数语义
错误使用 `invalid_arguments`，二进制解析失败使用 `armstat_not_found`、
`armstat_not_executable` 或 `armstat_spawn_error`，协议级问题使用 JSON-RPC 错误。
MCP capture 与 bundle 遵循 CLI 选择规则。没有选择参数时，`armstat_capture` 与
`armstat_bundle` 只采集常用 SUM 视图；传 `show` 列组/字段（例如 `show: "cpu"`
取常用 CPU 行，`show: "all"` 取完整视图，含插槽行）、`hide`、
`pmu_events`、`ipc` 可改变选择。MCP 没有 `--with-cpu` 参数；可用 `show` 列组/
字段构建所需视图。`show` 转发给 `-s`，所以选择 CPU 行的列组（`cpu`、`core`、`numa`、
`freq`、`freq-config`、`idle`、`idle-usage`、`pmu`、`sysstat`、`ipc`）会包含 CPU
行；MCP 没有 `-S` 开关，需要仅汇总采集时应在 `show` 中传精确汇总字段 ID（或
`hide: "cpu"`）。例如 `show: "idle"` 包含汇总忙碌边界与 CPU
Busy/Idle/IOWait/LPI 行，`show: "sysstat"` 包含汇总 CtxSw/IRQs/SoftIRQs 与 CPU
IRQ 行。`show: "uncore"` 或 `show: "uncore_freq"` 选择全部 uncore UID 字段
（仅汇总），`show: "uncore00"` 选择一个，`hide: "uncore"` 隐藏全部 4 个。
`pmu_events` 同时含 `cycles` 与
`instructions` 时同样返回 IPC；其他列表除非请求 `ipc`，不自动包含 IPC。
`armstat_list` 报告含 `enables_cpu_rows`、`included_in_all` 与 `opt_in` 的组
元数据与更新后的 notes；`armstat_bundle` 写出的 `fields.json` 含相同元数据。
MCP capture 写临时输出文件并在解析后清理；MCP bundle 持久
写入指定证据包目录。适配器不提供 command 模式工具，不自行实现遥测；真实
probe/capture 数据需要 ARM64 Linux 数据源：在非 ARM 主机上 `armstat_list` 仍可
使用，probe/capture 返回结构化错误。Schema 验证与底层字段分别见
[schemas/README.md](../schemas/README.md) 与[探测与列表契约](#探测与列表契约)。

## 范围边界

armstat 是面向 ARM64 Linux 服务器的区间采样工具。它报告 Linux sysfs/procfs/
hwmon/perf 数据源，不替代 cpupower（频率与 governor 策略管理）、lm-sensors
（完整传感器发现与配置）或 perf（任意事件跟踪与调用栈）；不是守护进程、远程
采集器、时序数据库或 Web 仪表盘，也不提供逐核功耗或温度。绘图辅助工具只离线
处理已保存的采集。

证据包是普通文件；`--probe`/`--list` 仍是发现侧车，不是内嵌的采集元数据，
区间 schema 仍为 9。open-only PMU 结果、静态列表与 schema 校验都不能证明调度、
每 CPU 可用性或硬件行为，需在采集样本和目标服务器上确认。`armstat-mcp` 是同一
CLI 契约的本地 stdio 适配器，不是远程采集器或守护进程。虚拟机/容器运行和主机
结构检查只验证契约与可移植性。`-c core`/`-c package` 的代表 CPU 选择需要可读的
Linux sysfs CPU 拓扑，并在热插拔时重新解析；仅 `-c core` 解析成功不能证明拓扑
可读。`TotlBusy%` 与 `AnyBusyMin%`/`AnyBusyMax%` 边界是
由有效所选 CPU 的每 CPU `Busy%` 推导的软件估算；ARM64 没有 Intel 包级
`MSR_PKG_ANY_CORE_C0_RES` 的通用等价物，无法给出精确 `Any%C0`。每 CPU IRQ 依赖
可读、表头含所选 CPU 列且至少有一条完整每 CPU 计数行的 `/proc/interrupts`，
并不同于全局 `/proc/stat` 汇总计数；来源缺失或格式异常时只影响受影响 CPU 的
每 CPU IRQ。


## 导出画图

画图是可选的离线分析层：`armstat` 负责采集和导出，辅助脚本把一份或多份已保存导出变成
时间序列图。辅助脚本不采样实时数据，不是监控面板、报告平台或字段浏览器。需要
Python 3 和 matplotlib，例如在已激活的虚拟环境中：

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install matplotlib
armstat -S -f json -o summary.json -i 1 -n 60
armstat --with-cpu -f csv -o cpus.csv -i 1 -n 60
armstat-plot summary summary.json --preset freq
armstat-plot summary summary.json --y power00 --y2 temp0
armstat-plot summary summary.json --y1 freq --y2 power00 --y3 temp0 --y4 ipc --y5 busy_percent
armstat-plot cpu cpus.csv --preset busy --top 8
armstat-plot cpu cpus.csv --preset freq -c 0-3
```

统一入口是 `armstat-plot`，子命令为 `summary`（SUM 作用域）、`cpu`（CPU 作用域）
和 `report`（静态 HTML 报告；见下方 HTML 报告）。输入为 JSON 数组、
NDJSON 或当前 CSV；内容识别和字段投影遵循上面的导出契约。
`--recover-tail` 丢弃一条末尾不完整的 NDJSON 记录并在 stderr 报告；
JSON/CSV 拒绝该选项。`-l/--list`（`--list-fields` 的别名）与 `--list-cpus`
（CPU 图）只接受单个输入，列出可用的有数值字段或 CPU。与 armstat CLI 一致，长选项不区分
大小写且 `-`/`_` 等价；短选项区分大小写；`-o/--out/--output` 指定图像路径，
`-f/--format` 选择 `png`/`svg`/`pdf`，`-?` 打印帮助；preset 名称与选项值不区分
大小写。

### 基础层：单输入、默认 overview 或显式选择

基础层是纯时间序列查看器。未给 `--preset` 或 `--y` 时，汇总默认把可用的 `freq`、
可用的有数值 `uncore00`–`uncore03`、可用的有数值 `power00`–`power05`、可用的
有数值 `temp0`–`temp15`、`ipc`、`busy_percent` 画成独立 panel（`Summary
Overview`）；CPU 默认画可用的
`freq`、`busy_percent`、`ipc`（`CPU Overview`）。可用的 uncore UID 字段按 UID
顺序并入 Freq panel；若 `freq` 不可用但有 UID 数值，panel 包含可用的 UID。可用
的功耗槽位按槽位顺序并入 Power panel，可用温度槽位按槽位顺序并入 Temp panel。
缺失 overview 字段在 stderr 告警后跳过；
缺少 uncore UID 不告警，缺少 Power panel 时告警 `Power`，缺少 Temp panel 时告警
`Temp`。若没有任何 overview
字段有数值，错误会提示使用 `--preset` 或 `--y`。显式绘图不会静默截断大规模 CPU
集合。

汇总预设为 `freq`、`power`、`temp`、`busy`、`ipc`、`throttle`：

| 预设 | 字段 | 采集 |
|---|---|---|
| `freq` | `freq`，按 UID 顺序附可用的有数值 `uncore00`–`uncore03` | 存在 cpufreq 时默认常用 `-S`；uncore UID 有数值时一并包含 |
| `power` | 按槽位顺序取所有可用的有数值 `power00`–`power05`；标题 `Power` | 存在功耗表计时默认常用 `-S`；至少需要一个有数值的功耗槽位 |
| `temp` | 按槽位顺序取已导出的有数值 `temp0`–`temp15` | 存在温度传感器时默认常用 `-S` |
| `busy` | `busy_percent` | 默认常用 `-S` |
| `ipc` | `ipc` | PMU 事件，例如 `-S -s ipc` 或 `-p cycles,instructions` |
| `throttle` | 按顺序取可用的 `freq` + `uncore00`–`uncore03`（Freq panel）、可用的有数值 `power00`–`power05`（Power panel）、可用的有数值 `temp0`–`temp15`、`ipc`、`busy_percent` | 默认常用 `-S` 加 IPC；仅单输入 |

CPU 预设为 `freq`、`busy`、`ipc`、`hotspot`：

| 预设 | 字段 | 采集 |
|---|---|---|
| `freq`、`busy` | `freq`、`busy_percent` | `--with-cpu` 常用 CPU 行 |
| `ipc` | `ipc` | PMU 事件，例如 `-p cycles,instructions --with-cpu`（需 PMU 权限） |
| `hotspot` | `busy_percent`、`freq` | `--with-cpu` 常用 CPU 行；按 max Busy% 取前 8（仅单输入） |

`freq` 预设要求导出中存在 `freq`，并按 UID 顺序追加每个有数值的
`uncore00`–`uncore03`（缺失或非数值的 UID 跳过）；`Preset captures` 帮助段也
说明这一点。即使展开为多个 uncore UID panel，标题仍为 `Freq`；下文的标题规则
适用于显式 `--y` 选择。uncore 规范字段名为 `uncore00`–`uncore03`（标签
`Uncore00`–`Uncore03`，MHz，大小写不敏感）。旧名称 `uncore`、`uncorefreq`、
`uncoremhz`、`uncore_freq` 为兼容旧调用和 CSV 表头解析为 `uncore00`；旧 CSV 的
`uncore_freq` 表头会规范化为 `uncore00`。仍含字面 `uncore_freq` 字段的
JSON/NDJSON 记录可用 `--y uncore_freq` 选择（标签 `UncoreFreq`，MHz），但
`freq` 预设不会自动加入它，旧 JSON 导出上的短别名也不会回退到它。
`--list-fields` 只列出导出中实际存在且有数值的字段。CPU 图把 `uncore*` 字段视为
仅汇总字段，并提示改用 `armstat-plot summary` 与 summary 导出。

功耗规范字段名为 `power00`–`power05`（仅汇总、mW、大小写不敏感）；绘图标签为
`Power1`–`Power6`（六个槽位），旧 JSON 中的字面 `power` 字段标签为 `Power`。
旧名称 `power`、`power_mw`、`power(mw)` 在目标字段存在时为兼容旧调用、CSV 表头
和 JSON 导出解析为 `power00`。`power` 预设要求至少一个功耗槽位有数值，并按槽位
顺序追加所有可用的有数值 `power00`–`power05`（缺失或非数值槽位跳过）；标题仍为
`Power`。汇总
overview 与 `throttle` 把同样的槽位并入 Power panel，全部无数值时告警 `Power`
并跳过该 panel，否则不因个别槽位缺失告警。对比要求解析字段完全一致：两个输入的
可用功耗槽位集合不同会以 `resolves to different fields` 报错，而不是取交集。
仍含字面 `power` 字段的 JSON/NDJSON 记录可用 `--y power` 选择（标签 `Power`，
mW），但 `power` 预设、summary overview 与 `throttle` 不会加入它，
`power_mw`/`power(mw)` 也不会回退到该字段。旧 CSV 的 `power` 列会规范化为
`power00`。`energy`、`joules`、`energy_joules` 不再被识别为绘图字段名或别名。

温度规范字段名为 `temp0`–`temp15`（仅汇总、°C、大小写不敏感）；绘图标签为
`Temp1`–`Temp16`，因此 `--y temp0` 显示 `Temp1`，旧 JSON 中的字面 `temp` 字段
标签为 `Temp`。`temp` 预设按槽位顺序追加所有可用的有数值 `temp0`–`temp15`
（缺失或非数值槽位跳过），标题仍为 `Temp`；summary overview 与 `throttle` 使用
相同的可用槽位。加载器保留旧名称 `vdie0`–`vdie3`、`vdie0(c)`–`vdie3(c)` 与
`temp_vdie0`–`temp_vdie3` 作为 `temp0`–`temp3` 的别名，旧 CSV 温度表头会规范化
为 `temp0`–`temp3`。CPU 图把温度视为仅汇总字段，并提示使用
`armstat-plot summary --preset temp`；缺失或未知温度字段会报告汇总温度或可用的
`temp0`–`temp15` 槽位，而不是 CPU 指标。

原 `mem_bw` 绘图字段、MiB/s 单位与任何别名均已移除：`--y mem_bw` 报告
`Unknown field 'mem_bw'`，旧 CSV 的 `mem_bw` 列不会被规范化或支持（加载器可能
在原始行中保留无法识别的额外列，但 preset、overview 与字段解析会忽略它）。

`--y FIELD`/`--y1 FIELD` 是第一个 panel；`--y2 FIELD` 到 `--y10 FIELD` 最多再加
九个（共十个 panel）。每个字段各占一个共享 x 轴的 panel，不使用左右双轴。1–5 个
panel 单列；6–10 个使用 5 行 × 2 列网格，左列放 `--y1`–`--y5`，右列放
`--y6`–`--y10`（十个 panel 正好左右各五个）。preset 不能与 `--y`/`--y1`..`--y10`
同时使用。

汇总标题：默认 overview 为 `Summary Overview`，throttle 预设为 `Throttle`，一个
panel 为字段标签（`Freq`），两个 panel 为 `Freq vs Temp1`，三个及以上为
`Summary: Freq, Power1, Temp1`；对比追加 ` — comparison`。CPU 标题：默认 overview
为 `CPU Overview`，一个字段为 `CPU Freq`，两个字段为 `CPU Busy% vs Freq`，三个
及以上为 `CPU: Freq, Busy%, IPC`；分组标题追加 ` by core`/` by node`，对比追加
` — comparison`。CPU 标题会记录生效的 top 选择，例如
`CPU Overview (top 8 of 10 CPUs by max Busy%)` 或
`CPU Freq (top 8 of 10 CPUs by avg Freq)`；hotspot 标题记录所选数量和排名规则。
`--title` 可覆盖。

原 `power-temp`、`idle-lpi`、`busy-bounds`、`sysstat` 汇总预设和 `idle`、`iowait`、
`irq` CPU 预设已移除；请改用显式字段，例如 `--y power00 --y2 temp0`、
`--y busy_percent --y2 idle_percent`、`--y lpi0`、`--y idle_percent`、
`--y iowait_percent`、`--y irq`、`--y ctx_switches --y2 interrupts` 或
`--y total_busy_percent --y2 any_busy_min_percent`（需要时继续用
`--y3`..`--y10`）。缺少已知字段时仍会给出 `-S`/`-s`/`-p` 采集提示。

### CPU 选择与上限

`-c/--cpu` 接受升序 CPU ID/区间（`0-3`、`0..3` 或 `0,1,4-7`）。单输入时，单独的
大小写不敏感 `core`/`package` 会按导出拓扑选择每组首个 CPU，语义与 `armstat -c`
一致；这是选代表，不是分组聚合。倒序区间、空项、区间内混用分隔符、大于 1023 的 ID、
关键字与 ID 混用都会被拒绝；导出中不存在的请求 ID 告警后跳过；对比图拒绝关键字。

`--top N` 是主 options 中的可见选项：在 `-c/--cpu` 之后、分组之后选择 N 个 CPU
或分组。`--rank-by avg|max|last` 指定排名值（默认 `avg`，hotspot 预设和默认 CPU
overview 默认 `max`），在 Extensions 中说明；通常配合 `--top`，也可调整自动 top 8
的排名。`--group-by node|core` 对每组内全部 CPU 聚合；`--aggregate avg|max|min`
默认 `avg`，必须配合 `--group-by`。`--group-by` 与 `--top` 仅支持单输入。

未给 `-c/--cpu`、`--top` 或 `--group-by` 时，任何导出超过 8 个 CPU 的 CPU 图都会
自动取前 8 个：默认 overview 与 hotspot 按主字段的 max 排名（overview 优先
Busy%，不可用时回退到首个可用 overview 字段），其他图按 avg（或 `--rank-by`）
排名；标题会记录规则。可用 `-c/--cpu`、`--top N` 或 `--group-by` 覆盖；显式选择
或分组可以超过 8 个。CPU 图在估算线条数超过 24 时在 stderr 告警（实体数 ×
字段数；对比再乘输入数）；这是告警，不是硬上限。

### 时间窗口

先应用 `--sample-range START:END`（一基、闭区间），再按闭区间墙钟边界
`--start-time`/`--end-time` 过滤（ISO 8601 带偏移或本地 naive 时间，或 Unix 秒）。
整秒结束边界（整数 Unix 秒或不含小数秒的 ISO）包含该整秒；仅日期的结束边界覆盖整个
本地日历日（含夏令时切换日）；带小数秒的结束边界保持精确。`--start-time` 始终是
精确时刻。`--sample-range` 与墙钟窗口都支持单输入和对比模式。
`--last N` 随后只保留每个输入所选窗口的最后 N 个样本。

### 渲染与标签

标题简洁并使用人类可读字段标签；`--raw-labels` 恢复原始机器字段 ID（高级）。轴标签
带单位（`Freq (MHz)`、`Busy%`、`Temp1 (degC)`）。单序列 panel 不显示图例；多序列
panel 使用合并的 figure 图例。CPU/分组多 panel 图的图例每个 CPU 或分组只列一次
（颜色标识实体），由各 panel 的 y 轴标签区分字段；panel 共享 x 轴，没有左右轴
提示，也没有图内注记。告警和跳过字段的细节写 stderr。

1–5 个 panel 单列排列；6–10 个使用 5 行 × 2 列网格：左列放 `--y1`–`--y5`，右列
放 `--y6`–`--y10`，未使用的右列坐标轴隐藏。左下角和右列最后一个启用的 panel 显示
x 轴标签与刻度标签；十个 panel 正好左右各五行。

有限点不超过 20 个的曲线加圆点，使短采集可见；点数更多的曲线在渲染时降采样，同时
保留峰谷和缺失区间边界。单样本或零跨度坐标轴设置明确范围（时间 ±1 秒、样本编号
±0.5）；对比范围覆盖所有输入。不超过 5 秒的时间跨度使用带秒的完整日期时间标签
（`YYYY-MM-DD HH:MM:SS`）；不超过 10 分钟使用 `HH:MM:SS`；更长跨度使用自适应
简洁格式。`--smooth N` 做滚动平均；
`-f/--format png|svg|pdf`、`-o/--out/--output`、`--output-dir`、`--title` 控制输出。
`--sample-range`、`--start-time`、`--end-time`、`--last`、`-c/--cpu`、`--top`、
`--group-by`、`--aggregate`、`--rank-by`、`--y`/`--y1`..`--y10`、
`-l/--list`/`--list-fields`、`--list-cpus` 按上述语义提供。

### 拓展层

拓展层必须显式开启，不改变基础单输入路径。

**对比。** 传入多个输入进入对比模式。各输入解析出的字段或预设必须完全一致；不再提供
`--common-fields` 字段和解，也没有图内跳过字段注记。汇总输入缺少某字段数值时告警并
跳过该输入的曲线；若所有输入都没有所请求字段数值则报错。CPU 对比先对每个输入应用
`-c/--cpu`，再叠加交集；缺失的请求 ID 按输入报告；CPU 清单不同时告警哪些 CPU
并非每个输入都有。所有输入都没有所请求字段数值的公共 CPU 会报告并跳过。`--label` 为每个
输入设置一个图例标签（默认文件名主干，重复时自动编号）。对比必须显式给出
`--preset` 或 `--y`/`--y1`..`--y10`；默认 overview 仅支持单输入。

对比默认按相对时间对齐：时间戳转换为各输入首个样本起的秒数（`elapsed time (s)`），
样本编号轴转换为偏移（`elapsed samples`）。`--align wall` 使用绝对时间，并统一到
首个输入的时区。对比最多 4 个输入、8 个公共 CPU；超出会报错并给缩小范围提示。估算
线条数超过 24 时告警。`--group-by`、`--top`、非默认 `--rank-by`、`hotspot` 预设和
`throttle` 预设仅支持单输入。对比配合 `--stats` 时输出各输入自己的统计，不做跨输入
排名。

**统计（`--stats`）。** 汇总图在 stdout 输出 `stats:` 头（样本数、窗口），然后每个
字段一行：`n`、min、avg、max、p95（nearest-rank）、首次峰值时刻/值。CPU 图按主字段
和 `--rank-by`（hotspot 与默认 overview 默认 `max`，默认 overview 的主字段优先
`busy_percent`）对所选 CPU/分组排名，逐个给出 min/avg/max/p95/peak；未显示的实体
列在 `Not shown`，其余所绘字段输出副表。分组排名在聚合方式非默认时标注依据（如
`avg of max aggregates`）。统计在 `wrote <path>` 之前打印。

**问题预设。** `--preset throttle`（汇总、单输入）使用汇总 overview 的字段与顺序：
可用的 `freq`、可用的有数值 `power00`–`power05`（Power panel）、可用的有数值
`temp0`–`temp15`、
`ipc`、`busy_percent`；缺失字段告警后跳过（缺少 Power panel 时告警 `Power`），
标题为 `Throttle`。`--preset hotspot`（CPU、单输入）画 Busy%+Freq 两个
panel，默认按 max Busy% 取前 8 个 CPU，可用 `--top`/`-c/--cpu` 覆盖；标题记录所选
数量和排名规则，例如 `CPU Hotspot (top 8 of 10 CPUs by max)`。`--stats` 对 hotspot
按 max 排名并列出未显示的 CPU。

**高级原始标签。** `--raw-labels` 在图例、轴和基于字段的标题中恢复原始字段 ID 与
冒号风格标签，面向机器处理流程。

### HTML 报告

`armstat-plot report` 从已保存导出或 evidence bundle 生成静态、自包含的 HTML 报告：

```bash
armstat -S -f json -o summary.json -i 1 -n 60
armstat --with-cpu -f json -o cpus.json -i 1 -n 60
armstat-plot report summary.json cpus.json -o report.html

armstat --bundle evidence --with-cpu -f ndjson -i 1 -n 300
armstat-plot report evidence/ -o report.html
```

报告是一个 HTML 文件，内联 CSS 并嵌入 SVG 图；不启动服务器、不加载外部脚本/样式，
也不访问网络。`armstat-plot report` 复用绘图层中的 summary/CPU 加载器和 overview
渲染器，不采集实时数据。

**输入。** `INPUT...` 可以是一个 summary 导出、一个 CPU 导出、一个同时包含两者的
导出，或一个 evidence bundle 目录。可同时传一个 summary 导出和一个 CPU 导出；多个
summary 或多个 CPU 导出会被拒绝，因为暂不支持对比报告。bundle 目录含
`manifest.json` 时，按 `manifest.capture.file` 读取采集文件（`capture.json`、
`capture.ndjson` 或 `capture.csv`；拒绝文本采集）。存在时读取 `probe.json`、
`version.txt` 与 `fields.json`；没有 `manifest.json` 时回退查找
`capture.json`/`capture.ndjson`/`capture.csv` 并报告元数据受限。`--probe-json FILE`
为独立导出提供 probe 元数据，并覆盖 bundle 中的 probe。

**选项。** `-o/--out/--output FILE` 指定输出路径（默认
`<input>__report.html`，或 bundle 旁的 `<bundle>__report.html`）；`--title` 设置
页面标题；`-c/--cpu` 按与 `armstat -c` 相同的 ID/区间及单输入 `core`/`package`
语法选择 CPU 区的 CPU；`--last N`、`--sample-range`、`--start-time`、`--end-time`、
`--recover-tail` 在生成前过滤或恢复输入；`--smooth N` 控制图表的滚动平均。长选项
不区分大小写且 `-`/`_` 等价，`-?` 打印帮助。

**内容。** 页头显示输入、采集窗口、样本数、schema、armstat 版本；有 probe/bundle
时还显示主机名、CPU 型号、内核、拓扑和 CPU 清单。Summary 区包含关键指标卡片
（有 UID 数值时含 Uncore 卡片，每个可用功耗字段各有一张 `Power1 (mW)`...`Power6 (mW)`
卡片）、Summary Overview 图（可用 uncore UID 与 Freq 共用 panel，可用功耗槽位与
Power 共用 panel）和统计表（样本数、min、avg、max、p95、峰值时刻/值，覆盖每个
overview 字段、每个 uncore UID 及每个可用功耗字段）。CPU 区包含指标卡片、CPU Overview 图和逐 CPU 表：CPU/package/core/
node 身份，可用的 `busy_percent`、`freq`、`ipc` 的 avg/max，以及 Busy% 峰值时刻。
未给 `-c/--cpu` 且超过 8 个 CPU 有数据时，CPU 图显示主 overview 字段 max 最高的
前 8 个；表列出所有有该字段数据的所选 CPU，按主字段 max 排序。`-c/--cpu` 选择同时
作用于图和表。告警列出跳过的 overview 字段、跳过的 CPU、bundle 采集不完整/中断，
以及 `--recover-tail` 使用情况。溯源区列出输入、生效选项、bundle manifest 字段、
probe 元数据和版本报告。

图表在渲染时降采样；统计表使用所选窗口内全部样本。报告暂不包含逐 CPU 热力图、
拓扑图、对比/Delta 区或交互控件。

### 不在当前范围

不提供 package 作用域绘图；package 行仍保留在导出中，可能由后续工作处理。更多图形
（超出堆叠 panel 的小多图、热力图、差值图、箱线图）属于后续研究。绘图辅助脚本不新增
实时 Web 面板、实时流、MCP 绘图工具、静态 HTML 报告之外的可配置报告模板，也不提供
每核温度/功耗。

## 构建与验证

| 命令 | 用途 |
|---|---|
| `make`、`make clean` | 发布构建/清理所选输出目录 |
| `make test` | C、CLI、导出、加载、流式处理、MCP 自检、schema 可复现性、可选渲染与构建安装检查 |
| `make debug`、`make debug-test` | ASan/UBSan 构建/完整检查 |
| `make analyze` | GCC 路径敏感分析或 Clang 分析器 |
| `make target-test` | ARM64 Linux 运行与能力检查 |
| `make schemas`、`make schema-check` | 重新生成已签入 JSON Schema / 校验其仍匹配 `--list -f json` |

```bash
make O=/tmp/armstat-build
/tmp/armstat-build/armstat --version
make CROSS_COMPILE=aarch64-linux-gnu-
ARMSTAT_REQUIRE_PLOT_RENDER=1 make test
```

可独立构建，也可放在 Linux `tools/power/armstat` 下。`O` 隔离二进制、对象、
依赖文件和测试。配置指纹包含编译器/目标、参数与 `VERSION`，防止切换构建时
复用旧产物；所选二进制原子发布。Linux 发布构建启用栈保护、PIE、RELRO 与
立即绑定。分析器产物独立，不替换发布二进制。

测试禁止写入 Python 字节码缓存。`make O=... clean` 保留源码缓存，源码目录内
clean 则删除它们。只读源码配合可写 `O` 也能构建和测试；除退出状态外，还应核对
实际产物。`make test` 还会运行 `scripts/armstat_mcp.py --self-test`（基于 mock
的密封测试；仅当设置 `--armstat`/`ARMSTAT_BIN` 时额外检查真实二进制）与
`scripts/generate_schemas.py --check`。Schema 验证示例需要可选的 `jsonschema`
包；采集器和生成器都不依赖它。

源码树中可能残留被忽略的构建产物（根目录 `armstat`、编译后的 `tests/test_*`、
`.armstat-*`）；优先使用 `make O=...`，或先执行 `make clean` 再使用 checkout
中的二进制。

### 主机验证矩阵

| 环境 | 可完成的检查 |
|---|---|
| ARM64 Linux | `make test` 与 `make target-test`；CI 运行带 `-Werror` 的发布测试、分析器、ASan/UBSan、绘图渲染与目标机验收 |
| 非 ARM 主机 | 通过 `make O=/tmp/armstat-build test` 运行 host 契约检查；MCP 自检、schema 检查、list 元数据与 schema 验证示例可用。目标机验收、NDJSON runtime 与真实 MCP probe/capture/bundle 数据跳过或不可用；无 matplotlib 时渲染检查跳过，终端测试（含窄终端宽度提示测试）需要可用 PTY |
| 受限 agent 沙箱 | 使用可写 `O=...` 与可写临时目录运行 MCP capture/bundle 测试；PTY/作业控制测试与窄终端宽度提示测试可能受环境影响，失败时应在正常终端或 ARM64 CI/目标机上复核 |

真实 PMU、空闲、功耗与温度行为仍须在目标硬件上验证，见
[ARM64 目标机验收](#arm64-目标机验收)。

### ARM64 目标机验收

在每个鲲鹏部署型号上先检查 `--probe`，并按部署权限运行。Busy/Idle 一致性是
必检项，声明用于部署的型号还须强制检查频率；其他能力仅在平台承诺提供时启用：

```bash
./armstat --probe
ARMSTAT_REQUIRE_FREQ=1 make target-test
ARMSTAT_REQUIRE_FREQ=1 ARMSTAT_REQUIRE_PMU=1 \
ARMSTAT_SOAK_ITERATIONS=1000 ARMSTAT_SOAK_INTERVAL=1 make target-test
```

| 强制项 | 检查能力 |
|---|---|
| `ARMSTAT_REQUIRE_FREQ` | 汇总频率为正，每个所选 CPU 至少一个正值样本 |
| `ARMSTAT_REQUIRE_PMU` | cycles、instructions 与 IPC |
| `ARMSTAT_REQUIRE_CPUIDLE` | 可见状态名映射、汇总驻留、CPU 层级至少一个有效 `lpi0_usage` 样本、绘图加载 |
| `ARMSTAT_REQUIRE_POWER`、`ARMSTAT_REQUIRE_TEMP` | 功耗/温度：probe `package_power.available` 为 true 且至少一个 `meters[].mw` 为正 / 温度传感器 |
| `ARMSTAT_REQUIRE_UNCORE` | uncore 频率：probe `uncore_frequency.supported` 为 true、`devices` 非空且至少一个 device 的 `mhz` 为正 |

`ARMSTAT_REQUIRE_MEMBW` 已随 MemBW 一并移除，设置它不起作用。

目标测试还检查选项、输出失败、probe 文本 schema 2 与 JSON 结构（身份、拓扑、
空闲状态名、cpufreq、候选来源、uncore 设备、功耗表计、遵循上述 label 规则的温度
传感器与 PMU，且不含 `memory_bandwidth` 段）、raw dump 功耗表计与温度行（不含
`memory_read[bytes]`）、`temp0`–`temp15` 字段 ID/key 及
CLI 中 `temp_vdie0`–`temp_vdie3` 的移除、输出和
字段元数据不含 `cpu.temp`/`cpu_temp_c`、`-p`/`-I`/`-s ipc` requested events
探测、`-P` JSON 探测、list 文本 `*` 常用标记/图例/footer 与 list v2 JSON 的
`common` 元数据、组元数据（`enables_cpu_rows`、`included_in_all`、`opt_in`，含
`sysstat`、`uncore`、`power` 与 `temp`）、字段顺序、重写后的 `--help`、声明式/顺序无关的 `-s` 并集与 `-H`
减法、`-a`/`--all`/`-s all` 完整视图（含插槽行）、已移除的 `membw` 组/`mem_bw`
字段/probe `memory_bandwidth` 段与 `ARMSTAT_REQUIRE_MEMBW`、`--with-cpu` 常用 CPU
行为、`-H all` 空选择失败、长选项大小写/`-`/`_` 变体、短选项大小写敏感、简短
未知选项错误与建议、`-c` 的 `0-3`/`0..3` 区间写法及 `core`/`package` 关键字与
错误、`-s ipc` 的 CPU IPC 行（无原始 PMU 列）、`-s sysstat` 的汇总计数与 CPU IRQ
行、uncore UID 字段、`-s uncore`/`-s uncore_freq` 别名与 probe `devices`、
`-s uncore00`/`-H uncore`/`-H freq` 行为与 `ARMSTAT_REQUIRE_UNCORE`（至少一个可读 UID
频率）、功耗表计字段与 `power` 组元数据、`-s power`/`-s power00`/`-H power`
行为、`temp` 组元数据与 `-s temp`/`-s temp0`/`-H temp` 行为、probe `meters` 与
`ARMSTAT_REQUIRE_POWER`（至少一个正数 meter `mw`）、
80 字段注册表与忙碌边界/CPU IRQ 语义、默认与 `--with-cpu` 常用字段集/顺序、
文本 `groups=`、区间/list/probe 的 `-o -` 且不创建 `-` 文件、`-H all` 下的探测
独立性、文本/JSON/CSV、时间戳、缺失值、资源用量、INT/TERM/HUP/QUIT 在 `-n 0`
下的优雅停止、`-n N` 有界部分捕获（JSON/NDJSON/CSV 输出合法、样本少于 N、stderr
完成数量与样本数一致）、继承 SIGHUP 忽略状态保留，以及继承 INT/TERM/QUIT 忽略
状态被覆盖后的停止行为。
它还检查结构化 `--diagnostics=json` 错误与最终 result、`--require-complete` 的
中断行为，以及完整的 `--bundle` 目录（capture、probe、fields、version 与
manifest）。稳定性采样检查 Busy/Idle 和所有强制能力的有效样本比例，默认至少
95%；汇总稳定性采样使用 `-S -a`，它现在选择全部汇总字段（含 sysstat、
功耗表计与忙碌边界），等价于 `-S -s all`。
可调整 `ARMSTAT_MIN_VALID_PERCENT`、`ARMSTAT_MAX_RSS_KIB`、`ARMSTAT_MAX_OPEN_FDS`
和 `ARMSTAT_MAX_DIAGNOSTIC_LINES`。汇总稳定性采样按独立的源库存计算 FD 上限：

```text
max(256, 继承 FD 数 + 64 + 2 × 可表示的 present CPU 数
         + 已存在的各 CPU cpuinfo_cur_freq 路径数
         + 已存在的各 CPU state0..7/time 路径数
         + 已暴露的 uncore UID cur_freq 路径数
         + 已暴露的功耗表计 power1_average 路径数)
```

即使 perf 当前不可用，也为每个 CPU 预留两个事件 FD。共享 cpufreq policy 的当前
频率仍按每 CPU 一个 FD 计算；汇总 LPI 只缓存 `time`，不缓存 `usage`。额外 64
个位置覆盖 procfs、温度传感器（最多 16 个）和临时读取；已暴露的
uncore UID `cur_freq` 路径计入上限（每个已发现 UID 一个，最多 4 个），每个已暴露
功耗表计的 `power1_average` 路径也计入上限（每个已发现表计一个，最多 6 个）。
资源库存按带 label 传感器的发现顺序统计：先 `thermal_zoneN/temp`、再
`hwmon tempM_input`，最多计 16 个。这些描述符
由 64 个预留位置覆盖，不加入自动上限公式。`target_resources.py` 额外为
`/proc/interrupts` 预留预算（proc 计数 3），不再为内存带宽预算 FD 目标；该新增
不影响自动 FD 上限公式本身（上述 uncore UID 与功耗表计路径已计入公式）。测试期间
定期刷新源库存，
超过自动预算时也会先重新探测，允许热插拔与源恢复；显式
`ARMSTAT_MAX_OPEN_FDS` 始终优先。上限不裁剪至启动时的软 `RLIMIT_NOFILE`，
因为 PMU 初始化可以提高它；采集器已在实际限制较低时
缩减 sysfs 缓存。

监控器在 `/proc/stat` 打开并预热一秒后，扣除预期源缓存、perf、标准输入输出和
继承描述符，检查其余 FD 的持续增长。同一缓存源的重复打开计入额外 FD，其总数
始终不得超过预留的 64 个位置；每秒窗口取最小值以忽略临时读取，至少三个完整
窗口才判断持续增长。源库存变化时
重新开始观察，并为旧缓存保留至少一秒或两个采样区间的过渡期，取两者较长值。
短采样会明确提示尚未检查增长，仍检查观测到的 RSS 和 FD 峰值。

发布验收要求主机测试、静态分析、ASan/UBSan 检查、真实绘图、能力强制目标测试、人工
检视文本/汇总/JSON/CSV，以及物理服务器上的持续运行。VM/容器只能证明可移植性
与契约，不能证明物理 PMU、空闲、功耗或温度行为。

## 安装

```bash
sudo make install
make DESTDIR=/tmp/armstat-stage PREFIX=/usr install
make DESTDIR=/tmp/armstat-stage PREFIX=/usr uninstall
```

`PREFIX` 默认为 `/usr`。采集器、两个绘图命令与 `armstat-mcp` 在 `bin`；
共享绘图模块及 `schemas/`（schema 与其 README）在 `share/armstat`；man 手册在
`share/man/man8`；中英文 README/参考、`VERSION` 和原样 `COPYING` 在
`share/doc/armstat`。
