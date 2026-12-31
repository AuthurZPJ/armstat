<!-- SPDX-License-Identifier: GPL-2.0 -->
# armstat 综合参考

<p align="center">
  <a href="../README.zh-CN.md">README</a> | <a href="REFERENCE.md">English</a>
</p>

本文集中说明实现、指标公式、集成和验证。[README](../README.zh-CN.md) 负责日常
使用，安装后可用 `man armstat` 查询命令选项。

## 仓库布局

| 目录 | 职责 |
|---|---|
| `src/app/` | 命令行与进程生命周期 |
| `src/core/` | 采集、聚合、CPU 清单、采样时刻管理 |
| `src/platform/` | Linux/ARM 数据源后端 |
| `src/output/` | 字段注册、独立记录、序列化 |
| `scripts/` | 导出加载器与绘图 |
| `tests/` | 回归测试与 ARM64 目标机验收 |
| `man/`、`docs/` | 安装后的手册与参考 |

头文件是对应实现旁的内部接口，项目不提供公开 C 库 API。

## 运行架构

```text
采集 sys_snapshot -> 计算 interval_stats -> 构造 interval_record -> 序列化
```

| 模块 | 负责的工作 |
|---|---|
| `app/armstat_cli.c`、`app/armstat.c` | 参数、启动、采样循环、信号、输出收尾与清理 |
| `app/command.c` | 命令进程组、启动门、终端访问、信号转发与等待状态 |
| `core/collector.c` | 编排原始快照，提供共享读取接口 |
| `core/sample_cache.c` | 复用缓冲区、缓存读取、慢速刷新 |
| `core/aggregator.c` | 区间增量、有效性、CPU/插槽聚合、提交下一轮基线 |
| `output/columns.c` | 字段描述与可见性 |
| `output/formatter_record.c`、`formatter_values.c` | 保存记录自身的数据，提供按类型读取字段的接口 |
| `output/formatter_text.c`、`formatter_json.c`、`formatter_csv.c` | 序列化；机器输出共用辅助函数在 `formatter_machine.c` |

采集阶段读取原始样本，聚合阶段计算区间增量、百分比和速率。序列化器使用一份独立记录，
不持有指向可变快照数据的指针。
原始诊断在一次快照后直接使用 `output/formatter_raw.c`，不经过区间聚合或显示
字段筛选。

首份快照建立基线。后续采样时刻锚定单调时钟，采集与输出耗时从下一次等待中
扣除；错过整个周期时跳过该时刻，不突发追赶。公式始终使用实测 `interval_delta_us`。
`-d` 在 stderr 报告每个输出区间的采集、聚合、输出耗时及跳过的采样时点数；
输出耗时包括记录构造、序列化和刷新。输出仍同步执行，读取阻塞会延长实测区间。

命令模式（`armstat [选项] -- command [参数...]`）先完成初始化，再在放行子进程
执行前建立新基线。等待并回收命令后，结束快照形成一个区间，包含少量采集、启动
和等待开销。命令独立成进程组；INT/TERM/QUIT 转发给该组，继承的 SIGHUP
忽略状态会在 armstat 与命令两侧保留（`nohup` 风格），否则 HUP 也会转发；
前台终端访问及 shell 停止/继续行为保留。初始化期间收到停止请求时，命令不会
启动，并报告中断信号。
初始化失败时不执行命令。CPU 热插拔重置窗口、采集失败或输出失败返回 1，不声称
得到有效样本。测量和输出成功时保留命令状态，包括非零退出：找不到命令为 127，
其他 exec 失败为 126，信号终止为 128 加信号编号。统计仍覆盖所选 CPU/平台，
不代表仅该进程的工作量。

区间模式自行处理 INT、TERM、HUP 和 QUIT。信号处理器在采集器初始化前安装，
因此基线准备期间到达的停止请求仍能完整收尾。即使非交互后台任务继承了
SIG_IGN，INT、TERM 和 QUIT 也会被安装；继承的 HUP 忽略状态会保留，供
`nohup` 风格运行使用。部分采集语义见“输出生命周期”。

### CPU 身份

`cpu_id` 是内核路径和输出中的真实 Linux 编号；`tracked_idx` 是所选在线 CPU
集合中的连续下标。`cpu_inventory.c` 管理存在、在线与所选 CPU 清单，内部使用
`for_each_tracked_cpu` 遍历。`--cpu` 过滤采集和由 CPU 数据计算的汇总值；全局
计数器与平台传感器保留自身范围。编译表示范围为 ID `0..1023`，更大的清单会报告截断。
CPU ID、采集下标查询及筛选集合查询都是常数时间操作。只有能输出插槽行时才
计算插槽聚合。

热插拔检查读取紧凑的 online 掩码，仅在变化或读取失败后扫描目录，并用两次观察
消除短暂变化。重建会重置 CPU 相关缓存、拓扑、PMU 与聚合状态。重建样本作为
新基线，完成后重新采集时钟，避免重建耗时计入下一测量窗口。

### 三层采样

| 层次 | 数据 |
|---|---|
| 启动/重建 | CPU 成员、拓扑、传感器、空闲状态名称、PMU 元数据 |
| 慢速刷新 | 频率上下限、governor、boost、cpuidle disable 标志 |
| 每区间 | 所选频率、Busy/Idle、LPI、功耗、温度、带宽与 PMU 输入 |

慢速数据先全量刷新，之后在快速快照完成后按滚动 CPU 游标刷新。按
`所选 CPU 数 / 5秒` 累积刷新额度，短区间可以不刷新。确认共享同一 cpufreq
policy 目录的 CPU 共用 Min/Max/Governor 读取与缓存；当前频率仍逐 CPU 读取。
每轮重新核对 policy 身份，也能发现 CPU 集合未变时的目录替换。
频率配置与 cpuidle disable 刷新共用实测耗时预算：区间的 1%，限制在
50 us–2 ms。根据单元成本估计避免启动预计无法完成的工作，未用额度保留到后续
样本。单次后端读取无法中断，可能超出预算；五秒是轮询目标，不保证刷新时限。

配置读取失败会使相关值失效；超过 `max(2 × 目标轮询周期, 2 × 采样区间)`
未成功刷新的缓存也变为不可用。刷新发生在快速快照之后，更新或读取失败通常在
下一样本可见；复制快照时检查年龄。`-d` 描述刷新后的缓存，报告单元数、实际耗时
与预算、最近完整轮询时长、最大配置年龄和过期/不可用 CPU 数。运行中修改
disable 标志随游标推进生效。

读取按字段和输出层级选择。只有 Busy/Idle/IOWait 或系统计数器需要时，才在该
区间解析一次 `/proc/stat`；仅选择 LPI 不需要它。cpuidle 只读选中的状态和计数器：
驻留统计不需要 usage，usage 也不需要 time。没有 LPI 需求时不初始化 cpuidle，
也不发出其可用性告警；`--probe` 的能力发现不受 `-s`/`-H` 限制。
cpufreq/cpuidle 的 FD 缓存与 procstat 流缓存减少重复打开和解析。频率采集区分当前
频率、uncore 和各配置字段。计数器 FD 预算扣除已打开的 PMU/继承描述符，并预留
64 个运行时槽位；超出缓存预算的计数器使用临时描述符。缺失或无权限的计数器路径
按 250 ms 到 5 s 退避重试，CPU 重建时清空退避；schedstat 失败时每轮也只尝试一次。
不能输出的 CPU/插槽层级也不构造记录。采样前会尝试
降低自身 nice 值，失败不影响继续运行。

## 指标来源与计算

`armstat --list` 是精确字段 ID、层级、类型、单位、标签和 JSON key 的查询入口。
下表中 `Δ` 表示相邻有效样本的差值，`T_us` 是实测微秒时长，`T_s = T_us / 1000000`。

| 字段 | 来源 | 计算/单位 |
|---|---|---|
| `CPU`、`Pkg`、`Core`、`Node` | CPU 清单与 Linux 拓扑 | 真实编号；CPU 行按编号排序 |
| `Freq` | CPU `cpufreq/cpuinfo_cur_freq` | kHz / 1000 → MHz；当前采样值 |
| `Min`、`Max` | `scaling_min_freq`、`scaling_max_freq` | kHz / 1000 → MHz；配置上下限 |
| `Governor`、`Boost` | `scaling_governor`、每 CPU 或全局 `cpufreq/boost` | 缓存字符串/布尔值 |
| `UncoreFreq` | 唯一匹配的 `/sys/class/devfreq/<device>/cur_freq` | Hz / 1000000 → MHz；仅汇总 |
| `Idle%`（procstat） | 每 CPU `/proc/stat` idle + iowait | 将 `Δ` 从 USER_HZ tick 换成微秒，再 `/ T_us * 100` |
| `IOWait%` | 每 CPU `/proc/stat` iowait | 将 `Δ` 换成微秒，再 `/ T_us * 100` |
| `Busy%` | 利用率策略 | `100 - Idle%`；schedstat 使用运行时间 `Δ / elapsed_ns * 100` |
| `LPI-N`、`LPI-N_usage` | CPU `cpuidle/stateN/time`、`usage` | `Δtime_us / T_us * 100`；`Δusage / T_s` |
| `Power` | 唯一 `power_meter/power1_average` 传感器 | 两端功耗采样值的平均，mW；汇总字段 |
| `Energy` | 由功耗推导 | `Power_mW * T_s / 1000` → 区间 J |
| `temp_vdie0` ... `temp_vdie3`、CPU `Temp` | 下述温度策略 | 槽位 0–3；毫摄氏度 / 1000 → °C；仅 legacy 模式含 CPU `Temp` |
| `MemBW` | 唯一 `/sys/class/memory/mem*/mem_bytes_read` | `Δbytes / T_s / 1024²` → MiB/s |
| `CtxSw`、`IRQs`、`SoftIRQs` | `/proc/stat` ctxt、intr、softirq | `Δ` → count/interval |
| PMU、`IPC` | 每 CPU perf 事件组 | 缩放后的区间计数；`instructions / cycles` |

SUM/插槽频率是当前有效 CPU 样本的平均，不是区间平均或忙碌频率。Energy 用
两端平均估算采样信号的区间能量，不是硬件能量计数器或累计值。系统和 PMU
计数不是每秒速率；显示精度也不代表传感器精度。

汇总温度字段使用稳定 ID `temp_vdie0`–`temp_vdie3` 与 JSON/CSV key
`temp0`–`temp3`；运行时文本表头使用下文所述的传感器 label。稳定 ID 与机器 key
不随传感器 label 变化。

### Busy/Idle 与 LPI

Auto/procstat 对所有所选 CPU 使用 `/proc/stat`，包括 `nohz_full` CPU。
有效利用率在 0–100 之间，满足 `Idle% + Busy% = 100`。Procstat 的 Idle 包含
iowait，因此它已从 Busy 中排除。Schedstat 从任务运行时间推导 Idle；此模式下
IOWait 仍是独立 procstat 观察值，不保证是该 Idle 的子集。

显式 schedstat 用于诊断：运行时间在任务切换时结算，仍在执行的时间可能遗漏。
读取器接受版本 10–17，要求 CPU 行含九个字段，以第七字段作为运行时间；不支持
或不合法的记录按 CPU 回退到 procstat。`task-clock` 是同一路径的别名。
短 procstat 区间受 USER_HZ 精度影响；jiffy 增量无法安全换算为微秒时显示不可用。
内核记账路径见
[`sched_info_depart()` / `sched_info_switch()`](https://github.com/torvalds/linux/blob/bd5f485f3f026225b86573e559af0b7254ef4184/kernel/sched/stats.h)。

LPI 是各状态独立的 sysfs 统计，不分配残差、不截断到 100%，默认无 `IdleGap`
字段，其和不必等于 Idle。列只暴露状态 0–7，更深状态不折叠到其他状态；
`--probe` 报告所有已发现状态的 `idle_state_N_name`（最多 16 个），JSON 放在
`idle.names`。

时间在状态退出时结算，长时间空闲可能在退出前显示 0、退出后超过 100%。软件
驻留统计不能证明硬件深度。状态/计数器缺失、禁用、读取失败或回退时独立显示
不可用。SUM 的每个 LPI 状态要求所有所选 CPU 都有有效值，再计算平均；缺失
CPU 不按零处理。

### PMU

PMU 采集与原始计数列显示分开控制。默认、`-S`、`-a`、`-s all` 和 `-s cpu`
快捷视图用 `cycles,instructions` 尝试提供 IPC，不增加原始计数列或 CPU 行。
所选 N 个 CPU 需要 2N 个 perf FD。任一 CPU 组启动失败时，关闭全部自动计数器
并隐藏 IPC，仅 `-d` 输出诊断。`-H ipc` 关闭自动采集，其他白名单只有选择
IPC 才采集它。
`-P`/`--no-perf` 禁止 PMU 初始化及 `--probe` 的 perf 探测；无论选项顺序，
与显式 PMU/IPC 请求组合都报参数错误。Busy/Idle 来源规则保持不变。

显式 `-I`、`-p` 或 IPC 字段/列组请求保留诊断与不可用列。`-I` 显示原始计数
及 IPC，单独选择 IPC 不显示原始计数。自定义 `-p` 列表抑制自动 IPC；明确
请求 IPC 时再补入 cycles/instructions。自动启动成功后，后续无效读取仍保留
不可用 IPC 列，PMU 有效性变化本身不改变 CSV 列。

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

功耗和内存带宽要求恰好一个匹配来源；零个或多个候选都保持不可用。`--probe`
报告路径、候选数和歧义。Uncore devfreq 也要求唯一匹配来源。

温度发现由 `ARMSTAT_TEMP_POLICY` 控制。默认 `sensors`（`auto` 为别名），不依赖
NUMA 拓扑。它按数字顺序扫描 `/sys/class/thermal/thermal_zoneN/temp`，label 取
去空白后的 `type`，缺失回退 `thermal_zoneN`；再按数字顺序扫描
`/sys/class/hwmon/hwmonN/tempM_input`，label 为 `<chip>/<sensor>`，其中 `<chip>`
取 hwmon `name`（缺失回退 `hwmonN`），`<sensor>` 取 `tempM_label`（缺失回退
`tempM`）。最多 16 个已发现传感器按该顺序填充槽位 0–15；重复 label 依次追加
`#2`、`#3`。
负温度保留。默认发现不把传感器分配给 CPU，因此 `temp_cpu_mapping` 为 false，
CPU 行 `Temp` 隐藏。

`ARMSTAT_TEMP_POLICY=thermal-zone-index` 是 legacy 兼容模式：仅考虑存在
`/sys/devices/system/node/nodeN` 的 `thermal_zoneN/temp`，将槽位与 `numa_node`
设为 N，并忽略 hwmon 传感器。label 取 `type`，缺失回退 `TempN`。NUMA 节点稀疏时
槽位保持稀疏。发现至少一个传感器时 `temp_cpu_mapping` 为 true，CPU `Temp` 使用
所选 CPU 的 NUMA 节点读数。

`none` 与 `disabled` 关闭温度发现；`disabled` 报告策略 `none`。未知值导致启动
失败，错误文案列出 `sensors`、`auto`、`thermal-zone-index`、`none` 与
`disabled`。汇总字段 `temp_vdie0`–`temp_vdie3`（JSON/CSV `temp0`–`temp3`）映射
槽位 0–3；默认密集模式下为前四个已发现传感器，legacy 稀疏模式只显示该范围内
存在的槽位。文本表头使用槽位传感器 label：ASCII 控制字符、空格与制表符替换为
`_`，截断到 31 字节，缺省回退 `TempN`；清理截断后仍重名的表头再追加 `#2`、
`#3`；机器 key 保持不变。汇总可用性按槽位
mask 判断：缺失槽位隐藏，读取失败独立显示不可用。不提供逐核功耗/温度或专门的
核心聚合行。

不可用的区间输入在聚合和输出中继续保持不可用。读取失败只影响依赖字段；
累计来源恢复时重建基线，避免跨缺失窗口求差或输出伪零。有效零保持为数据。

## 输出契约

JSON/NDJSON/CSV 与随附绘图加载器使用 **schema 第 9 版**。第 8 版 LPI 是补齐后的值，
不能按独立状态统计解释或与第 9 版混用。`--list` 来自序列化器共用的字段注册表；
`--list -f json` 输出 `list_schema_version: 1`。独立的探测契约为
`probe_schema_version: 2`；`--probe` 默认输出文本，`-f json` 输出一个 JSON 对象。
PMU 探测只做 open-only 检查，详见下文探测与列表契约。

### 字段选择

默认输出 SUM，`-a` 增加 CPU 动态指标和 Pkg/Core/Node 拓扑，省略插槽聚合行、
频率配置与 LPI usage。`-s all` 补入这些列组。这些内置视图包含可用 IPC；
原始 PMU 计数始终需要显式请求。
`MemBW` 需要显式 `-s membw`（或 `mem`）、`-s mem_bw`，可与其他选择组合，如
`-s all,membw`。默认、`-S`、`-a` 和 `-s all` 均不会自动启用它。
`freq` 选择当前频率/UncoreFreq，`freq-config` 选择 Min/Max/Governor/Boost，
`idle` 选择驻留与 Busy/Idle/IOWait，`idle-usage` 选择每 CPU 状态进入速率。
`temp` 选择汇总温度槽位；稳定 ID `temp_vdie0`–`temp_vdie3`（JSON 别名
`temp0`–`temp3`）是可靠的选择方式。运行时文本表头使用已发现传感器 label，
JSON/CSV key 仍为 `temp0`–`temp3`。`--list` 是静态元数据，报告默认 `TempN`
label。默认 `sensors` 模式隐藏 CPU `Temp`；legacy `thermal-zone-index` 保留它。

列组不区分大小写，优先于精确稳定 ID；稳定 ID 又优先于文本/JSON 别名。
重名别名选择字段但不展开行层级。稳定 CPU 字段 ID 及
cpu/core/numa/freq-config/idle-usage 列组启用 CPU 行，插槽字段 ID 与 pkg/package
启用插槽行。仅属 CPU 的 `Min`、`Governor`、`lpi0_usage` 等别名也启用 CPU 行。
单独 `-s cpu` 提供常用 CPU 动态指标且不带 SUM，保留显式隐藏请求；组合选择
按请求的字段与层级输出。独立 PMU/IPC/能量请求保留所需 SUM 输出。CPU 过滤后
展开 CPU 行仍保留所选 CPU 的 SUM；`-s cpu` 快捷视图保持仅 CPU，插槽行按选择
输出。全局计数器和平台传感器保留自身范围。首个 `-s` 替换之前的视图：
`-a -s cpu` 使用 CPU 快捷视图，`-s cpu -a` 使用扩展动态视图。
重复 `-s` 扩展白名单，包括 `-s all` 的完整选择，不会恢复被 `-H` 隐藏的无关
列组，包括此前显式请求的 PMU、IPC 或能量字段；显式再选被隐藏的列组或字段可
恢复。未知字段在启动时报错并提示 `armstat --list`。若初始化后所选视图只剩 CPU
行标识而没有数据列，启动报错，并给出指向 `--list`、`--probe` 以及 `-S`/汇总
字段的 Next 提示。已显示列的采样值不可用时，选择本身仍有效。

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

文本输出到可取得有效高度和宽度的终端时，默认自动重复表头。仅 SUM 视图跨区间
累计屏幕行预算；其他视图在每个区间的各段起始打印表头，较长的 CPU/package 表在区间内
继续重印。每个区间读取终端尺寸以跟随窗口变化；按所选字段、PMU、行标识及仅
SUM 视图的时间列宽估算换行，并预留两行屏幕空间。若放不下一个表头加一条数据，
停止区间内及 SUM 滚动重印，仍保留启动、布局变化和各段起始的表头。
这只控制表头位置，不裁列、分页或重绘屏幕。显式 `-N N` 覆盖此策略：正数每 N
个样本重复，`-N 0` 仅在启动和布局变化
时打印。管道、重定向及无法取得有效尺寸的终端默认采用后者；`--quiet-all` 始终省略区间表头。

`-D`/`--Dump` 使用独立诊断文本格式，不睡眠，只收集一次后端可用的 proc/sysfs
来源，忽略视图/字段选择；`-c` 仍限定 CPU。正文包含累计 procstat/schedstat、
cpuidle 计数、CPU 配置、内存读取字节和当前传感器，并标明单位。
Dump 无需切换来源即可读取 schedstat，并包含最多 16 个 cpuidle 状态，超出常规
八列 LPI 的显示范围。不计算区间增量、速率、百分比或能量，也不打开 perf 事件。
其传感器段打印 `temperature_policy` 与 `temp_cpu_mapping`，随后从槽位 0 到槽位
跨度减一逐行输出 `Slot`/`Label`/`Temperature[mC]`/`Source`；`Source` 为传感器
路径，缺失或不可读值打印 `-`。没有温度传感器时打印 `temperature[mC]: -`。
quiet 选项不隐藏诊断正文，`-N` 无效。
Dump 与显式 `-i`/`-n`、命令、`--probe`、`-l`、非文本格式和显式 PMU/IPC
请求冲突；单次区间采样改用 `-n 1`。

### JSON

顶层数组每区间一个对象，含元数据及所选的 `summary`、`packages`、`cpus` 层级。
插槽使用 `package` 标识，CPU 使用真实 Linux `cpu` 编号。默认与 `-S` 仅输出汇总，
`-a` 增加 CPU 层级，`-s all` 还增加插槽层级。显式选择决定层级：`-s pkg`（或
`package`）和 `pkg_freq_mhz` 等精确字段按需输出插槽行。CPU 的 package 拓扑仍可
用于身份识别与绘图分组。
汇总温度字段无论运行时文本 label 如何都使用 key `temp0`–`temp3`；CPU `temp`
仅在 legacy 映射模式下出现。

缺失数字/字符串与非有限值为 `null`，可用 Boost 为布尔值，字符串按 JSON 转义。
正常退出时闭合数组；异常终止可能留下不完整文档。

### NDJSON

`-f ndjson` 使用与 JSON 相同的区间对象和 schema，每行一个完整对象，不带外层
数组。字符串继续按 JSON 转义，值中的换行不会拆开记录。每个样本写完刷新输出，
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
`temp0`–`temp3` 与 `temp` key。逗号、双引号、CR、LF 按 CSV
规则转义；使用标准解析器，并按身份筛选行。

输出层级和有序列须与首次表头一致。能力变化改变布局时，在写入该区间前返回
错误；CPU 成员变化且布局不变时可继续。字段可能变化时，重新采集 CSV 或使用
JSON/NDJSON。

### 输出生命周期

`-o`/`--out` 指定统计文件。周期统计默认输出到 stdout，命令统计默认输出到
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

### 探测与列表契约

`--probe` 与 `--list` 是发现命令。两者默认输出文本，`-f json` 输出单个 JSON
文档，并支持 `-o`/`--out`。`--list` 是静态元数据，`--probe` 读取当前平台；
两者都不改变区间导出 schema。
两者都支持 `-o -` 写到 stdout。`--list` 文本的字段行末尾带 `groups=` 列，
列出逗号分隔的列组名（无列组时为 `-`）；JSON 字段携带同名的 `groups` 数组。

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

- `uncore_freq_supported`、可选 `uncore_freq_device`、`uncore_freq_mhz`、
  `uncore_freq_candidates` 与 `uncore_freq_candidate_N`；JSON
  `uncore_frequency` 含 `supported`、`device`、`mhz`、`candidate_count`、
  `candidates`。
- `package_power_mw`（缺失为 `unavailable`；JSON 为 `available: false` 且
  `mw: null`）、可选 `package_power_source`、`package_power_candidates`、
  `package_power_candidate_N`，以及候选多于一个时的 `package_power_note`；JSON
  `package_power` 含 `available`、`mw`、`source`、`candidate_count`、`candidates`。
- `mem_bw_supported`、可选 `mem_bw_source`、`mem_bw_candidates`、
  `mem_bw_candidate_N`，以及候选多于一个时的 `mem_bw_note`；JSON
  `memory_bandwidth` 含 `supported`、`source`、`candidate_count`、`candidates`。

温度发现报告 `temperature_policy`、`temp_cpu_mapping`（`yes`/`no`）、
`temp_sensors`（存在的传感器数）、`per_core_power`（`yes`/`no`），并按槽位升序
为每个存在传感器输出一组 `temp_sensor_<i>_slot`、`_label`、`_source`、`_path`、
`_value_mc`（整数或 `unavailable`），仅 legacy 模式额外含 `_numa_node`。
`_label` 是汇总表头清理前的已发现 label。索引 `i` 是枚举序号；legacy 模式下
`_slot` 可能稀疏。JSON `temperature` 含
`policy`、`cpu_temp_mapping`（布尔值）、`sensor_count`、`per_core_power`
（布尔值）与 `sensors` 数组（每项
`{slot, label, source, path, value_mc, numa_node}`）；`value_mc` 与
`numa_node` 在不可用/不适用时为 null。`source` 为 `thermal_zone` 或 `hwmon`；
`policy` 为 `sensors`、`thermal-zone-index` 或 `none`（`auto` 报告 `sensors`，
`disabled` 报告 `none`）。`temp_sensors`/`sensor_count` 统计存在的传感器数，
不是槽位跨度；默认槽位连续，legacy 槽位沿用 NUMA ID。

候选数组最多 16 项，计数报告发现到的总数；温度传感器列表也最多 16 项。文本在
功耗或内存带宽候选多于一个时给出歧义说明；JSON 提供计数与候选列表。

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
所选 CPU，`-B` 设置 Busy/Idle 提示，`-d` 可接受，`-o` 写入报告。`-s`/`-H` 不
限制发现范围（显式 PMU/IPC 请求仍可能触发 requested events
探测）。`--probe` 不能与 `-i`、`-n`、`-N`、`-J`、`-l`/`--list`、`-D`、命令
模式或非 text/json 格式组合；`-P` 与显式 PMU/IPC 请求冲突。平台发现成功后才
打开输出。

`--list` 文本打印内置列组、精确字段（稳定 ID、层级、类型、单位、文本标签、
JSON key 和 `groups=` 列组）和 PMU 事件。JSON 输出 `list_schema_version: 1`、`groups`（名称与
别名）、`fields`（每项含 `id`、`scope`、`type`、`unit` 或 null、`label`、
`json_key`、`groups`）以及 `pmu_events`。它读取字段注册表，不初始化采集，也不
探测平台。测量/视图选项可接受但不改变列表；非法值或非法组合仍会报错。`--list`
只接受 text/json 格式并支持 `-o`，不能与 `--probe`、`-D`、命令模式或非
text/json 格式组合。
由于 `--list` 是静态元数据，其温度 label 为默认 `TempN`；运行时文本表头使用
已发现传感器 label。

### 证据包与自动化采集

可移植的证据包将发现元数据与采集放在一起：

```bash
armstat --probe -f json -o probe.json
armstat --list -f json -o fields.json
armstat -v > armstat-version.txt
armstat -a -f ndjson -o capture.ndjson -i 1 -n 300
```

发现与采集应使用相同权限。`probe.json`（`probe_schema_version: 2`）记录身份、
拓扑、候选来源、cpufreq 可用性、温度策略与传感器列表，以及 open-only PMU
结果；`fields.json`
（`list_schema_version: 1`）记录静态字段注册表。它们都是侧车文件：区间采集仍为
`schema_version=9`，随附绘图加载器只读取采集。探测不能证明调度或每 CPU PMU
可用性，需由采集确认。若采集请求了事件，请对 `--probe` 使用相同的显式 PMU/IPC
选择（`-p`、`-I` 或 `-s ipc`），让侧车记录 requested group 的 open 结果。
自动化采集使用有界的 `-n N`、`-o FILE` 以及 JSON/NDJSON；`-n 0` 为无限。
命令模式下使用机器格式时应配合 `-o`，避免子进程 stderr 与统计混流。
探测与列表文件描述某一时刻的状态，采集不会内嵌它们，因此应与采集一起保存，
并记录所用命令行或字段选择。有界采集被信号中断时仍以 0 退出，但会在 stderr
报告已完成数量；需要确认完整性时应检查该诊断或样本数。

### CLI 迁移

规范选项为 `-n`/`--num_iterations`、`-N`/`--header_iterations`、
`-S`/`--Summary`、`-J`/`--Joules`、`-o`/`--out` 和 `-D`/`--Dump`。
长选项区分大小写，旧拼写与 `-O` 不再接受。探测只用 `--probe`，`-P` 现禁用
perf；`--probe` 与 `--list` 支持 text 和 JSON。`-q` 保留文本表格，原来无装饰
的文本输出改用 `--quiet-all`。

CLI 采用部分 turbostat 惯例，保留原生视图、格式和一秒区间。`Freq` 是 sysfs
瞬时采样，不是 Avg_MHz/Bzy_MHz；默认 Busy 来自软件 procstat 记账，不是硬件
C0。LPI 列与 Idle% 独立。功耗为 mW，`-J` 在旁边增加估算的区间焦耳数。README
提供简短迁移表。

## 范围边界

armstat 是面向 ARM64 Linux 服务器的区间采样工具。它报告 Linux
sysfs/procfs/hwmon/perf 数据源，不替代 cpupower（频率与 governor 策略管理）、
lm-sensors（完整传感器发现与配置）或 perf（任意事件跟踪与调用栈）。它不是
守护进程、远程采集器、时序数据库或 Web 仪表盘，也不提供逐核功耗或逐核温度。
绘图辅助工具只离线处理已保存的采集，不进行远程采集，也不增加交互式监控。

证据包是保存在采集旁边的普通文件。`--probe` 与 `--list` 是某一时刻的发现
侧车，不是内嵌的采集元数据；区间导出 schema 仍为 9。PMU 探测只做 open-only
检查，列表是静态元数据，两者都不能证明调度、每 CPU 可用性或硬件行为。这些
必须在采集样本和目标服务器上确认。虚拟机/容器运行与主机结构检查只验证契约
与可移植性。

## 导出画图

绘图需要 Python 3 与 matplotlib，例如在激活的环境中使用：

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install matplotlib
armstat -S -a -f json -o summary.json -i 1 -n 60
armstat -S -a -f ndjson -o summary.ndjson -i 1
armstat -a -f csv -o cpus.csv -i 1 -n 60
armstat-plot-summary summary.json --y power --y2 temp0
armstat-plot-cpu cpus.csv --preset busy --top 8
armstat-plot-summary before.json after.json --preset freq \
  --label before --label after
armstat-plot-cpu before.csv after.csv --y busy --cpu-filter 0-3 \
  --start-time 2026-03-28T10:40:00+08:00 \
  --end-time 2026-03-28T10:45:00+08:00
```

源码入口为 `python3 scripts/plot_sum.py`、`python3 scripts/plot_cpu.py`。两者
接受一个或多个输入，也接受包含所需层级的混合 JSON/NDJSON/CSV。使用各自的
`--help` 和输入的 `--list-fields`。

| 选项 | 用途 |
|---|---|
| 位置参数 `INPUT...` | 单个采集为普通绘图；多个采集叠加对比 |
| `--label LABEL` | 每个输入重复一次；缺省为文件 stem，重复名称自动编号 |
| `--preset`，或 `--y` / `--y2` | 选择预设或字段，两种方式不混用 |
| `--sample-range START:END` | 从 1 开始的样本窗口；只保留所选窗口 |
| `--start-time TIME`、`--end-time TIME` | 闭区间墙钟窗口；ISO 8601（带偏移或本地 naive 时间）或 Unix 秒 |
| `--recover-tail` | 仅 NDJSON：丢弃并报告末尾一条不完整记录 |
| `--smooth N` | N 个样本的滑动平均，当前样本缺失仍保留空缺 |
| `--cpu-filter`、`--top`、`--group-by node/core` | 限制 CPU 曲线或分组 |
| `--aggregate avg/max/min`、`--rank-by avg/max/last` | CPU 分组聚合与前 N 项排名 |
| `--output`、`--output-dir`、`--format png/svg/pdf` | 输出位置和图片格式 |

### 多采集对比与墙钟时间窗

多个位置参数输入用于对比采集。`--label` 可为每个输入重复提供一次；省略时
label 取文件 stem。重复名称（包括显式重复）自动编号；空 label 或 label 数量与
输入数不符会报错。

汇总对比在每个输入上解析预设或 `--y`/`--y2`，并要求解析出的字段一致。若可选的
`uncore_freq` 或 `mem_bw` 只存在于一个采集，`freq`、`sysstat` 等预设可能在输入间
解析出不同字段，此时会报错并建议使用匹配的导出或显式字段。
CPU 对比先对每个输入应用 `--cpu-filter`，再叠加所选 CPU ID 的交集；交集为空
会报错。所有输入都没有主字段数据的公共 CPU 会报告并跳过；某个输入缺少主字段
或副字段曲线时也会报告并跳过，且每个请求字段至少要保留一条曲线。
多输入拒绝 `--group-by` 与 `--top`，因为分组和排名按单个采集计算；分组对比请
分别绘图，或用 `--cpu-filter` 缩小对比范围。`--list-fields` 与 `--list-cpus`
只接受单个输入。

对比图例使用 `label:field`（汇总）和 `label:cpuN:field`（CPU）。单输入未提供
`--label` 时保留原有图例（`field`、`cpuN:field` 或分组标签），并始终保留原有
自动输出名（`stem__...`）。对比输出名以 `compare__` 开头，包含 label、CPU 选择
（CPU 图）和指标，写在首个输入旁或 `--output-dir` 下；显式 `-o`/`--output`
覆盖自动命名。

`--start-time` 与 `--end-time` 在加载器层按真实样本时间戳过滤 JSON、NDJSON 与
CSV 的保留样本。任一边界可省略；两者构成闭区间。接受带偏移的 ISO 8601、按绘图
进程本地时区解释的 naive ISO 8601，或 Unix 秒。跨主机对比建议显式携带偏移。
边界按纳秒精度比较，依次取 `timestamp_ns`、`timestamp`、`timestamp_iso`。边界
是精确时刻，因此整秒结束边界不会包含该秒内更晚的样本；需要包含时请提供小数秒。
`--sample-range` 先按各输入自己的从 1 开始样本编号生效，再应用时间窗。所选样本
缺失或无法解析时间戳、结果为空、起点晚于终点都会报错；缺少时间戳的样本不会
悄悄改用样本编号参与过滤。时间窗过滤保留缺失值空缺，并基于保留样本重新计算
可用数值字段。

对比时，真实时间轴按绝对时间对齐并归一到首个输入的时区；混用真实时间轴和样本
编号轴会报错。若所有输入都退化为样本编号轴，则按样本编号叠加。单输入保留原有
退化与时间轴时区行为。

按 core 分组使用 `(package, core)`，避免不同插槽同编号合并。平均排名是可见
样本的算术平均，不按时长加权。没有主字段数据的对象报告后跳过；只缺副字段
时仅跳过该副曲线。
三种格式都完整扫描以校验输入，JSON/NDJSON 逐样本解码；加载器只保留所选窗口、CPU
筛选和请求字段。`--top` 在保留的 CPU 曲线中排名，不减少加载的 CPU 数。
滑动平均的工作量随样本数线性增长。平滑后，大曲线以每条约 4000 个渲染点为目标，
保留每桶首尾、峰谷及全部缺失区间边界；空缺较多时可以超过目标点数。排名和
聚合仍使用全部所选样本。

加载器拒绝不支持或非整数 schema、重复 JSON key/CPU ID、不合法层级、非标准
数字常量、不连续区间、重复 CSV 列和行宽不符。超出浮点范围的数字变为空缺；
缺失数据与平滑不会用旧样本替代。

只有所选时间戳全部有效且递增时才使用真实时间，否则整条轴改用样本编号。
保留导出时区，窗口内偏移变化时转为 UTC。Python 3.10 也支持九位小数与 `+0800`
等紧凑偏移，原始时间戳元数据仍保留。

字段与坐标轴标明标准单位；同单位的长标签使用 `Value (unit)`，图例保留字段名。
图例空间按渲染结果测量，汇总调色板覆盖全部十条 idle/LPI 曲线。无界面渲染先
写入目标旁的临时文件，成功后原子替换；保留旧文件权限，新文件使用 `0666 & ~umask`。
目录或渲染失败给出简洁错误，并保留已有输出。

## 构建与验证

| 命令 | 用途 |
|---|---|
| `make`、`make clean` | 发布构建/清理所选输出目录 |
| `make test` | C、CLI、导出、加载、流式处理，可选渲染和构建安装检查 |
| `make debug`、`make debug-test` | ASan/UBSan 构建/完整检查 |
| `make analyze` | GCC 路径敏感分析或 Clang 分析器 |
| `make target-test` | ARM64 Linux 运行与能力检查 |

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
实际产物。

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
| `ARMSTAT_REQUIRE_POWER`、`ARMSTAT_REQUIRE_TEMP` | 功耗/温度 |
| `ARMSTAT_REQUIRE_MEMBW`、`ARMSTAT_REQUIRE_UNCORE` | 内存带宽/uncore 频率 |

目标测试还检查选项、输出失败、probe 文本 schema 2、JSON probe 结构（身份、
拓扑、空闲状态名、cpufreq、候选来源与 PMU）、温度策略与传感器列表（文本
`temperature_policy: sensors`、`temp_sensors`，JSON `temperature.policy: sensors`
且 `temperature.sensors` 槽位唯一、默认模式 `cpu_temp_mapping: false`、
`numa_node` 为 null）、raw dump 的
温度段（仅存在传感器时输出 `Slot Label` 表）、legacy `thermal-zone-index`
探测策略/槽位/`numa_node` 一致性（target 运行时检查固定默认 `sensors` 模式）、
默认 `-a` CSV 不含 `cpu.temp`、`-p`/`-I`/`-s ipc` 的
requested events 探测、`-P` 的 JSON 探测、list JSON（`list_schema_version: 1`、
groups、fields 与 PMU events）、文本 `--list` 的 `groups=` 行、区间/list/probe
的 `-o -` 输出且不创建 `-` 文件、
`-H all` 下的探测发现独立性、文本、JSON/CSV、时间戳、缺失值与资源用量。
INT/TERM/HUP/QUIT 在 `-n 0` 下的优雅停止、`-n N` 有界部分捕获（JSON/NDJSON/
CSV 输出合法、样本少于 N、stderr 完成数量与样本数一致）、继承 SIGHUP 忽略状态
的保留，以及继承 INT/TERM/QUIT 忽略状态被覆盖后的停止行为也在检查范围内。
稳定性采样检查 Busy/Idle 和所有强制能力的有效样本比例，默认至少 95%。
可调整 `ARMSTAT_MIN_VALID_PERCENT`、`ARMSTAT_MAX_RSS_KIB`、`ARMSTAT_MAX_OPEN_FDS`
和 `ARMSTAT_MAX_DIAGNOSTIC_LINES`。汇总稳定性采样按独立的源库存计算 FD 上限：

```text
max(256, 继承 FD 数 + 64 + 2 × 可表示的 present CPU 数
         + 已存在的各 CPU cpuinfo_cur_freq 路径数
         + 已存在的各 CPU state0..7/time 路径数)
```

即使 perf 当前不可用，也为每个 CPU 预留两个事件 FD。共享 cpufreq policy 的当前
频率仍按每 CPU 一个 FD 计算；汇总 LPI 只缓存 `time`，不缓存 `usage`。额外 64
个位置覆盖 procfs、温度传感器（最多 16 个）、功耗、uncore、带宽和临时读取。
资源库存按 `ARMSTAT_TEMP_POLICY` 统计温度传感器：默认 `sensors` 按
`thermal_zoneN/temp`、再 `hwmon tempM_input` 的顺序最多计 16 个；legacy
`thermal-zone-index` 只计存在匹配 `nodeN` 的 zone；`none`/`disabled` 不计。
这些描述符由 64 个预留位置覆盖，不加入自动上限公式。测试期间定期刷新源库存，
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
与契约，不能证明物理 PMU、空闲、功耗、温度或带宽行为。

## 安装

```bash
sudo make install
make DESTDIR=/tmp/armstat-stage PREFIX=/usr install
make DESTDIR=/tmp/armstat-stage PREFIX=/usr uninstall
```

`PREFIX` 默认为 `/usr`。采集器和两个绘图命令位于 `bin`，共享绘图模块位于
`share/armstat`，man 手册位于 `share/man/man8`，中英文 README/参考、`VERSION`
和原样 `COPYING` 位于 `share/doc/armstat`。

## 文档维护

行为更新按以下顺序同步：

```text
代码 -> README.md -> README.zh-CN.md -> man/armstat.8
     -> docs/REFERENCE.md -> docs/REFERENCE.zh-CN.md -> tests
```

README 保存用法，本文保存完整公式/契约，man 手册保存参数，AGENTS.md 保存
维护规则。优先更新已有文档，精简时保留有意义的限制与失败语义。
