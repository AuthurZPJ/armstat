# 03 利用率、系统计数器与每 CPU IRQ 数据源审计

- 仓库：`/Volumes/LinuxDev/armstat`，HEAD `b86e849`；工作树另有 15 个既有修改（含文档/绘图），行号基于 2027-01-01 审计时的工作树。
- 范围：summary `busy_percent`/`idle_percent`/`iowait_percent`/`total_busy_percent`/`any_busy_min_percent`/`any_busy_max_percent`；package `pkg_busy_percent`/`pkg_idle_percent`/`pkg_iowait_percent`；CPU `cpu_busy_percent`/`cpu_idle_percent`/`cpu_iowait_percent`；系统计数器 `ctx_switches`/`interrupts`/`soft_interrupts`/`cpu_irq`。
- 方法：只读精读 `sysstat.c`、`idle_backend.c`、`aggregator.c`、`sample_cache.c`、`collector.c`、`formatter_values.c`、`columns.c`、`probe.c`、`armstat.c`、相关测试与文档；对照 Linux v6.6 / v7.3 内核源码与文档。未修改任何生产代码或现有文档。
- 判定：A 合适；B 有条件合适（需文档/实现改进）；C 不合适/需替换或收窄；D 缺失/无法通用。无字段判 D；本范围无 P0。

## 0. 摘要

1. **主源选择基本正确**：默认 Busy/Idle 来自每 CPU `/proc/stat` 的 `idle+iowait`，`Busy%=100-Idle%`；`iowait` 因此不计入 Busy，`guest`/`guest_nice` 已包含在 `user`/`nice` 中（armstat 不读取它们，不会重复计数），`steal` 通过补集计入 Busy。源是标准 procfs ABI，ARM64/Kunpeng 始终可用，`USER_HZ` 由 `sysconf(_SC_CLK_TCK)` 取得（Linux 上为 100）。
2. **最大语义缺口是文档**：`steal`、`guest`、`iowait` 的不可靠性、`nohz_full` 下的内核 idle 记账偏差、超区间 delta 的 clamp 行为均未在 README/REFERENCE/man 中说明；`AnyBusyMin/Max` 的“strict bounds”措辞不准确，且标签容易被误读为时间维度的最小/最大值。
3. **`nohz_full` 相关代码实际只影响 `--probe`**：`nohz_full` mask 被解析后丢弃，只保留计数；`AUTO` 恒选 `procstat`。这在 `nohz_full` 下是合理的（`schedstat` runtime 在长跑任务上更差），但文档只写“包括 nohz_full”，未说明已知偏差和选择理由。
4. **clamp 会静默掩盖超区间 delta**：`idle`/`iowait` 的 jiffy delta 超过 `delta_us` 时被夹到 100%，结果是 Idle%=100、Busy%=0，而不是不可用；文档却写成“无法安全换算为 µs 时不可用”，实现与文档不一致。
5. **`IOWait%` 是可靠性和不变量的薄弱点**：内核文档明确说 iowait“不可靠且可能减小”；armstat 对回退做不可用处理，但 `iowait` 与 `idle` 独立校验、独立 clamp、独立分母，summary/package 可能出现 `IOWait% > Idle%`，与“IOWait 是 Idle 子集”的文档表述冲突（`schedstat` 模式已声明不保证子集）。
6. **`TotlBusy%`/`AnyBusy*` 数学定义正确**：`max_i Busy_i <= P(any busy) <= min(100, Σ_i Busy_i)`；但它们是非严格、可能很松的界，不是硬件 C0，也不等价于 turbostat 的 `Totl%C0`/`Any%C0`。
7. **全局计数器口径正确且文档基本说清**：`CtxSw`/`IRQs`/`SoftIRQs` 是 `/proc/stat` 全局 delta，不受 `-c` 影响；`cpu_irq` 是 `/proc/interrupts` 每 CPU 列求和，与 summary `IRQs` 不同测量、不保证相等。`--list` 与 man 的说明不完整。
8. **`/proc/interrupts` 解析器防御性较好**（表头校验、稀疏 CPU ID、ERR/MIS 跳过、不完整行跳过、溢出拒绝、回退/热插拔重建基线），但会静默跳过不完整行，包含 IPI/timer，per-IRQ 计数是 32 位，新出现/消失的 IRQ 行与热插拔中途读取是边界风险；测试未覆盖真实 ARM64 行构成与这些边界。

## 1. 逐字段结论

### 1.1 summary

| 字段 | 实际来源与计算 | 单位/区间 | ABI / ARM64 | 判定 | 关键限制 |
|---|---|---|---|---|---|
| `busy_percent` | 每 CPU `/proc/stat` `cpuN` 的 `idle+iowait`；每 CPU `100-idle%`；summary=`100-mean(valid idle%)`（`sysstat.c:155-195,242-319`；`aggregator.c:251-276`） | %，区间均值；有效所选 CPU 等权平均 | procfs 文档化；ARM64 始终可用；`USER_HZ=100` | **B** | `steal` 计入 Busy；VM 上可能显著误导；`nohz_full`/短区间/分母变化；裸机 1s 可视为 A |
| `idle_percent` | 同上；armstat 的 Idle 包含 `iowait`（`sysstat.c:190-194`；`aggregator.c:251-259,275`） | %，区间均值 | 同上 | **B** | 与内核 `idle` 字段不同（内核 `idle` 不含 iowait）；内核 iowait/NO_HZ 记账偏差；clamp |
| `iowait_percent` | 每 CPU `cpuN` 的 `iowait` delta；summary=`mean(valid iowait%)`（`sysstat.c:186-194`；`aggregator.c:236-267,301-302`） | %，区间均值；独立有效分母 | procfs 文档化；内核文档称其“不可靠” | **B（接近 C）** | 可能回退/前跳；summary/package 可超过 Idle%；分母独立；schedstat 模式不保证子集 |
| `total_busy_percent` | `Σ Busy%` over valid selected CPUs（`aggregator.c:285-299`） | %，范围 `0..N*100`，N=有效 CPU 数 | 纯软件派生 | **A** | 定义正确；非硬件 C0；仅近似 turbostat `Totl%C0`；只含有效 CPU |
| `any_busy_min_percent` | `max(valid CPU Busy%)`（`aggregator.c:285-299`） | %，下界 | 纯软件派生 | **B** | 名称/“strict”易误读；仅 valid 子集；schedstat 模式下不是时间占比界 |
| `any_busy_max_percent` | `min(100, total_busy_percent)`（`aggregator.c:297-299`） | %，上界 | 纯软件派生 | **B** | 同上；界可能很松；不是硬件 `Any%C0` |

### 1.2 package 与 CPU

| 字段 | 实际来源与计算 | 单位/区间 | ABI / ARM64 | 判定 | 关键限制 |
|---|---|---|---|---|---|
| `pkg_busy_percent` | 包内 valid CPU 的 `idle%` 等权平均，再 `100-idle`（`aggregator.c:568-611`） | %，区间均值 | 由 `/proc/stat` + 拓扑派生 | **B** | 非时间加权；分母随 valid CPU 变化；`steal` 同 summary；`pkg_cpu_count` 是 tracked 数 |
| `pkg_idle_percent` | 包内 valid CPU 的 `idle%` 平均（同上） | % | 同上 | **B** | 同上；包内 iowait 分母独立 |
| `pkg_iowait_percent` | 包内 valid CPU 的 `iowait%` 平均（`aggregator.c:591-594,609-610`） | % | 同上 | **B** | 内核 iowait 不可靠；与包 idle/busy 分母可能不同；可超过 `pkg_idle_percent` |
| `cpu_busy_percent` | 每 CPU `100-idle%`（`aggregator.c:251-259`） | % | `/proc/stat`；ARM64 可用 | **B** | `steal` 计入；短区间量化；clamp；`iowait` 排除 |
| `cpu_idle_percent` | 每 CPU `(idle+iowait) delta / delta_us * 100`（同上） | % | 同上 | **B** | 同上；NO_HZ/VM 记账偏差 |
| `cpu_iowait_percent` | 每 CPU `iowait delta / delta_us * 100`（`aggregator.c:236-267`） | % | 同上 | **B（接近 C）** | 内核明确称 iowait 不可靠；独立有效/clamp；schedstat 模式可超过 Idle% |

### 1.3 系统计数器与每 CPU IRQ

| 字段 | 实际来源与计算 | 单位/区间 | ABI / ARM64 | 判定 | 关键限制 |
|---|---|---|---|---|---|
| `ctx_switches` | `/proc/stat` `ctxt` 首字段 delta（`sysstat.c:283-288,337-340`；`aggregator.c:355-359`） | count/interval；全局 | procfs 标准；ARM64 可用 | **A** | 不受 `-c` 影响；非每秒速率；与其他计数器共用读取窗口；单字段缺失/回退→不可用 |
| `interrupts` | `/proc/stat` `intr` 首字段（总数）delta（`sysstat.c:289-294,342-345`；`aggregator.c:360-362`） | count/interval；全局 | 同上 | **A** | 含 possible CPU、x86 上含未编号 arch 中断；与 `cpu_irq` 不同口径；`-c` 不影响 |
| `soft_interrupts` | `/proc/stat` `softirq` 首字段（总数）delta（`sysstat.c:295-301,347-351`；`aggregator.c:363-366`） | count/interval；全局 | 同上 | **A** | 非每秒速率；全局；单字段缺失/回退→不可用 |
| `cpu_irq` | `/proc/interrupts` 表头每 CPU 列，在完整 per-CPU 行上求和，delta（`sysstat.c:472-704`；`aggregator.c:305-331`） | count/interval；每 CPU | procfs 接口，非正式稳定 ABI；ARM64 通常可用（依赖 CONFIG_GENERIC_IRQ_SHOW） | **B** | 含 IPI/timer；跳过 ERR/MIS/不完整行；per-IRQ 32 位；新行/热插拔中途/`>1024` CPU 边界；与 summary `IRQs` 不保证相等 |

> 另有 `--busy-source schedstat` 模式（非独立字段）：用 `/proc/schedstat` 第 7 字段 runtime ns 推导 Busy/Idle。仅适合诊断，不应作为主 Busy 源（见 P1-2、P2-3）。

## 2. 详细发现（按严重度）

### P0（未发现）

逐项核对未发现会导致常见场景下明显错误数值或错误聚合的 P0：

- 每 CPU 与 summary/package 的 `Busy%+Idle%=100` 成立；`idle` 被 clamp 到 `[0,100]`，`Busy%` 不会为负（`aggregator.c:228-259,275-276,603-610`）。
- `total_busy_percent` 是 valid per-CPU Busy% 之和，`any_busy_min=max`、`any_busy_max=min(100,total)`，三者满足 `min<=max`、`total>=min`（`aggregator.c:285-299`；测试 `test_core_logic.c:529-610`）。
- `/proc/stat` 解析只取 `cpuN` 行（跳过首行 `cpu ` 聚合），`idle_jiffies=idle+iowait`，未重复加 iowait；`guest`/`guest_nice` 不参与求和，故不会重复计数。
- 读取失败/回退/计数器非单调时有明确的不可用与重建基线路径（见 P1-4、P2-2）。

### P1-1 `steal`/`guest` 语义未文档化；虚拟化目标上 Busy% 可能误导

**证据**

- 解析器只读取 `user nice system idle [iowait]`，其余 `irq softirq steal guest guest_nice` 全部忽略；`idle_jiffies = idle + iowait`（`src/platform/sysstat.c:155-195`）。
- `Busy%=100-Idle%`（`src/core/aggregator.c:251-259,275-276`），所以 **Busy 是“非 idle 且非 iowait”的补集**：包含 `user+nice+system+irq+softirq+steal`，以及已经计入 `user`/`nice` 的 `guest`/`guest_nice`。
- 内核 `account_guest_time()` 把 guest 时间同时加到 `CPUTIME_USER`（或 `NICE`）和 `CPUTIME_GUEST`（Linux v6.6 `kernel/sched/cputime.c:143-160`），因此 armstat 不读 guest 字段不会重复计数，也不会漏计。
- `steal` 是虚拟化下“可运行但未被宿主机调度”的时间。turbostat 的 `Busy%` 来自 `100.0 * mperf / tsc`（C0 活跃比例；v6.6 `tools/power/x86/turbostat/turbostat.c`），不含 steal；armstat 的 Busy 含 steal。README/man/REFERENCE 中没有 “steal” 或 “guest” 的语义说明（grep 无匹配）。
- 内核版本差异：`CONFIG_NO_HZ_COMMON=y` 且 v7.2 之前，NO_HZ dyntick idle 记账会把空闲期间的 steal 计入 idle 而未扣除（v7.2 提交 `cf6444c3` 的提交说明）；v7.2 的 `6199f999` 才把已计入的 idle steal 延后扣除。因此在老内核的 VM 上，steal 在“空闲时”被算进 idle、在“运行时”被算进 busy，口径不一致；新内核上 steal 全部通过补集计入 Busy。

**判定与建议**：裸机 Kunpeng（steal=0）无影响；Kunpeng 虚机/云主机上 Busy% 表示“未空闲”，不是“正在执行”，与 turbostat C0 不可直接比较。建议：在 REFERENCE/README/man/`--list` 明确 Busy 的字段构成与 steal/guest 处理；若目标包含 VM，增加 `Steal%` 或 `--busy-source`/选项将 steal 从 Busy 中排除，或至少在文档中警告；不要只写“Busy=100-Idle”而省略补集含义。

### P1-2 `nohz_full`：AUTO 恒选 procstat；nohz mask 只进 probe；已知 idle 偏差未说明

**代码事实**

- `should_use_schedstat()` 的 `AUTO` 分支无条件返回 0（`src/platform/idle_backend.c:58-74`）；`get_busy_source_effective_name()` 对 `AUTO` 返回 `"procstat"`（`:102-114`）。`--busy-source auto` 实际是 procstat 的别名。
- `refresh_nohz_full_mask()` 解析 `/sys/devices/system/cpu/nohz_full` 到局部 `nohz_full_mask`，之后只保留 `nohz_full_count`（`:26-56,121-126`）；mask 不参与任何源选择。唯一消费者是 `probe.c:179-194,583-585` 的 `nohz_full_cpus`。
- 文档只写“Auto/procstat 对所有所选 CPU 使用 `/proc/stat`，包括 `nohz_full`”（`docs/REFERENCE.md:169`；`README.md:285-300`；`man/armstat.8:535-548`），没有说明为什么、也没有说明偏差。

**已知偏差（内核侧）**

- v7.2 之前（包括绝大多数现网 Kunpeng 发行版内核 4.19/5.10/6.6）在 `CONFIG_NO_HZ_COMMON=y` 时，在线 CPU 的 `/proc/stat` idle/iowait 来自 NO_HZ dyntick 记账（v6.6 `fs/proc/stat.c:31-56` 的 `get_idle_time`/`get_iowait_time`，调用 `get_cpu_idle_time_us()`/`get_cpu_iowait_time_us()`）。v7.2 统一记账提交 `cf6444c3` 明确列出旧实现的缺陷：空闲 steal 计入 idle 但不扣除；`CONFIG_IRQ_TIME_ACCOUNTING=n` 时空闲期间的中断时间成为记账盲区；idle 进入/退出边界有盲区；在线/离线两套记账可能使全局 idle 回退。
- `get_cpu_idle_time_us()`/`get_cpu_iowait_time_us()` 的注释明确说 iowait 任务计数可被远端无同步更新，连续两次读取可能看到回退值（v6.6 `kernel/time/tick-sched.c`；内核 `Documentation/filesystems/proc.rst` 也写 “iowait is not reliable”）。
- `nohz_full` CPU 运行任务时 tick 停止，`user`/`system` 等 vtime 记账可能延后；因此用 `user+system+...` 推 Busy 会更差，而用 `idle` 补集是相对稳妥的选择。`schedstat` 在 `nohz_full` 上尤其不适合：长跑隔离任务不发生上下文切换，runtime 不结算，Busy% 会接近 0。
- v7.2+（仓库文档链接的 `bd5f485` 属于 v7.3 开发窗口）改为统一 kcpustat/vtime 记账，移除了 `/proc/stat` 的 `get_idle_time` 特例（提交 `127b2eb4`）；但 2026-09 LKML 有用户报告 v7.2.5 `/proc/stat` idle 超过 wall clock（约 103%），导致 `100-rate(idle)` 变负。armstat 的 clamp 会把这种超计夹成 Idle%=100、Busy%=0，而不是报错。

**判定与建议**：`auto` 恒选 procstat 是合理且应保留的；`nohz_full` 相关代码“解析了 mask 但不生效”，只提供 probe 计数，这不是与文档矛盾（文档确实说所有 CPU 用 procstat），但属于**策略代码名存实亡 + 已知偏差未声明**。建议：REFERENCE 增加 “NO_HZ/nohz_full 记账” 小节，说明 Busy 是“非 idle”补集、上述内核偏差、armstat 的 clamp 和不可用策略；`--probe` 报告 nohz_full CPU 列表（或至少说明只统计数量）；在 `--busy-source schedstat` 文档中明确 nohz_full 下不要使用。

### P1-3 `IOWait%` 源不可靠；独立有效/clamp 可破坏“Idle 子集”声明

**证据**

- 内核 `Documentation/filesystems/proc.rst:1489-1500` 明确列出 iowait 三个问题（任务等待 I/O 时 CPU 可能运行其他任务；多核上任务不属于任何 CPU，per-CPU iowait 难以计算；字段值可能减小），并总结 “iowait is not reliable by reading from /proc/stat”。
- armstat 对 `iowait` 单独检查单调性：`raw_iowait >= prev_iowait` 才计算，否则该 CPU 本区间 IOWait% 不可用；`idle` 总和单独检查（`aggregator.c:220-249`）。两者可独立有效：可能出现 `idle+iowait` 未回退（Idle/Busy 有效）但 `iowait` 因归属翻转而回退（IOWait 不可用），或反过来。
- `iowait_delta_us` 只 clamp 到 `delta_us`，不 clamp 到 `idle_delta_us`（`aggregator.c:243-247`）；summary 的 `avg_iowait_percent` 用独立分母 `valid_iowait_cpus`（`:301-302`），package 用独立 `iowait_count`（`:591-594,609-610`）。因此 summary/package 的 `IOWait% > Idle%` 可出现：某 CPU 的 idle 无效但 iowait 有效，而 Idle/Busy 分母不含它、IOWait 分母含它；此时 IOWait 仍可用而 Idle/Busy 可能不可用。单 CPU 在 procstat 模式下若两者都有效，`idle+iowait >= iowait` 的构造通常保证 `IOWait% <= Idle%`，但 armstat 没有显式强制该不变量，且 schedstat 模式已明确不保证子集（`docs/REFERENCE.md:171-173`）。
- 文档写 “IOWait% is an explanatory subset rather than a third bucket”（`README.md:289-292`）、“Procstat Idle includes iowait, so IOWait is already excluded from Busy”（`docs/REFERENCE.md:169-171`）。Busy 确实只用 idle 总和，但“IOWait 是 Idle 子集”的数值不变量没有强制。`schedstat` 模式文档已声明不保证子集（`:171-173`）。

**判定与建议**：`iowait` 作为“解释性、非常用”指标可以保留，但判定应为 **B（接近 C）**；若要求每 CPU I/O 等待可解释，建议降为 C，收窄为系统级/诊断性指标。实现上至少做其一：把 `iowait_delta_us` 以 `idle_delta_us` 为上界（或 `iowait_delta > idle_delta` 时置 IOWait 不可用）；summary/package 的 IOWait 只在对应 CPU 的 idle 有效时参与；在文档中引用内核“不可靠”声明，说明回退/前跳处理及 `IOWait%` 不是严格子集的原因。

### P1-4 超区间 delta 被静默 clamp；文档却写成“不可用”

**证据**

- 每 CPU `idle_delta_us > delta_us` 时被置为 `delta_us`（`src/core/aggregator.c:228-232`）；`iowait_delta_us > delta_us` 同样被置为 `delta_us`（`:243-247`）。`schedstat` runtime 超过 wall 也 clamp 到 `delta_us`（`:209-218`）。
- 真正“不可用”的只有 `jiffies_delta_to_us()` 溢出（`delta_jiffies > ULLONG_MAX/1e6`）或 `hz<=0`（`:64-72`；测试 `tests/test_core_logic.c:417-441`）。文档却写 “a jiffy delta that cannot safely convert to µs is unavailable”（`docs/REFERENCE.md:193-194`；中文 `:171-172`），把“溢出不可用”与“超区间 clamp”混为一谈；README/man 只提 `USER_HZ` 量化，未提 clamp。
- 影响：当内核 idle 记账超计（如 v7.2 的 idle>wall 报告、旧内核 NO_HZ 的 idle steal/IRQ 记账盲区）或短区间下 1 tick 被计成 2 tick 时，clamp 把超计变成 **Idle%=100、Busy%=0**，用户看到的是“完全空闲”而不是“数据异常/不可用”。`iowait` 同理可能被夹成 100%。
- 短区间量化：Linux `USER_HZ=100`（`get_kernel_hz()` 用 `sysconf(_SC_CLK_TCK)`，正确；`sysstat.c:717-732`），即 10ms 粒度；1s 区间 1 tick 误差≈1 个百分点，100ms≈10 个百分点，<10ms 时 0/1 tick 直接变成 0%/100%。CLI 允许 `-i` 小到 1µs（`armstat_cli.c:780-797`），只在 README 建议“约 1 秒”，没有运行时警告。
- 测试只覆盖 `jiffies` 溢出不可用与 schedstat runtime clamp（`tests/test_core_logic.c:303,417-441`），没有覆盖 procstat `idle/iowait` 超区间 clamp。

**建议**：区分“超区间（clamp）”与“溢出（不可用）”，在 diagnostics 中记录 clamp 次数/CPU；文档明确写出 clamp 行为及 0/100 边界；对 `interval < 100ms`（或 `< 10 * USER_HZ` 周期）给出一次运行时提示；补充短区间与超区间测试；若希望更保守，超区间时直接置不可用而不是夹到 100%。

### P2-1 `AnyBusyMin/Max` 数学正确但“strict bounds”措辞不准确、命名易误读

**数学核对**：设每 CPU 忙碌指示 `b_i(t)∈{0,1}`，`p_i=(1/T)∫b_i`，`P_any=(1/T)∫max_i b_i`。则
`max_i p_i ≤ P_any ≤ min(1, Σ_i p_i)`：左边因 `{CPU i busy}⊆{any busy}`；右边因 `max_i b_i ≤ Σ_i b_i` 且 `P_any≤1`。代码 `any_busy_min=max(p_i)`、`any_busy_max=min(100,Σp_i)`（`aggregator.c:285-299`）与定义一致。N=1 时两边相等；两个 CPU 各 50% 时界为 `[50,100]`（可同时忙→50，可交替→100），界可以很松。

**问题**：这些是**非严格（≤）且可能不紧的保证界**，不是“strict bounds”；README/REFERENCE/man 均写 “strict bounds”（`README.md:259`；`docs/REFERENCE.md:180`；`man/armstat.8:544`）。更关键的是：

- 标签 `AnyBusyMin%` 实际取的是**跨 CPU 的最大 Busy%**（下界），`AnyBusyMax%` 取的是**和的上限**，容易被读成“时间上的最小/最大”或“跨 CPU 的最小/最大”，语义反直觉。
- 界只对“有效所选 CPU 的真实时间占比”成立；`schedstat` 模式下 per-CPU Busy% 是 clamp 后的任务 runtime 比例，不是 `p_i`，因此“真实至少一个 CPU 忙的时间占比位于两界之间”的表述不成立（`schedstat` 的 `Idle%` 也不是真实 idle）。
- 界只覆盖 valid CPU；若无效 CPU 才是唯一忙碌者，下界会低于“所有所选 CPU 中至少一个忙”的真实下界；文档已限定 “valid selected CPU”，但标签本身不体现。

**建议**：把 “strict bounds” 改为 “guaranteed/valid lower and upper bounds (may be loose)”；考虑标签改为 `AnyBusyLo%`/`AnyBusyHi%` 或至少在 help/`--list` 写“lower/upper bound, not temporal min/max”；明确 schedstat 模式下不适用；说明与 turbostat `Any%C0`（`MSR_PKG_ANY_CORE_C0_RES`）不是同一测量。`TotlBusy%` 的求和定义正确，但同样只是软件近似 `Totl%C0`（turbostat 来自 `MSR_PKG_WEIGHTED_CORE_C0_RES`）。

### P2-2 均值分母随 valid CPU 变化；package 分母与 `pkg_cpu_count` 不一致

- summary：`avg_idle=Σidle/valid_idle_cpus`、`busy=100-avg_idle`（`aggregator.c:270-276`）；bounds 用 `valid_busy_cpus`；`avg_iowait=Σiowait/valid_iowait_cpus`（`:301-302`）。CPU 无效时被排除而不是按 0/100 处理，分母 N 逐区间可能变化，summary Busy% 不是固定 CPU 集上的平均；当前没有诊断提示“本区间只有 N-1 个 CPU 有效”。
- package：`package->cpu_count` 统计所有 tracked CPU（`:582`），但 `idle_count`/`iowait_count` 只统计 valid 的（`:587-594`）；`pkg_cpu_count` 输出 tracked 数（`formatter_values.c:225`；`columns.c:214-216`），而包均值分母是 valid 数。文档 `--list` 对包字段写 “valid tracked CPU samples”，对 `pkg_cpu_count` 写 “tracked CPUs”，技术上一致，但用户拿 `TotlBusy%`/包均值除以 `CPUs` 会不匹配。
- `iowait` 的独立分母还会导致 summary/package 的 IOWait 与 Idle 不同基准（见 P1-3）。
- 文档只在 bounds 段落明确 “only CPUs with valid Busy% contribute”（`docs/REFERENCE.md:180-182`），summary/package 均值分母变化没有单独说明；`--list` 描述提了 valid，但入口不显眼。

**建议**：在 REFERENCE/README 明确 summary/package 均值仅对 valid CPU 求平均、分母可变，并说明 `pkg_cpu_count` 是 tracked 数；考虑在 `--diagnostics=json` 输出每区间 valid CPU 计数/缺失原因；IOWait 均值与 Idle 均值使用同一 valid 集（或明确独立）。

### P2-3 schedstat 版本/可用性/回退元数据不一致

- 代码接受版本 10–17（`sysstat.c:121-122,428-431`），但 `sysstat_parse_schedstat_cpu_line()` 要求 **恰好 9 个数值字段**、runtime 取 `fields[6]`（`:197-229`）。v15–17 的 CPU 行确实是 9 字段，第 7 字段是 “sum of all time spent running by tasks on this processor (in ns)”（Linux v6.6 `kernel/sched/stats.c`；`Documentation/scheduler/sched-stats.rst`），**v15–17 解析正确**。但 v14 的 CPU 行是 12 字段（`yld_both_empty yld_act_empty yld_exp_empty yld_count sched_switch sched_count sched_goidle ttwu_count ttwu_local cpu_time run_delay pcount`；Linux v2.6.24 `kernel/sched_stats.h`），runtime 是第 10 字段；解析器会因多字段拒绝整行，最终所有 CPU 回退 procstat。v10–12 更早布局未逐一验证，但当前解析器只验证 9 字段，不能据此声称支持 10–14。文档却写 “accepts versions 10–17, requires nine CPU fields, uses field 7”（`docs/REFERENCE.md:189-193`），自相矛盾。
- `/proc/schedstat` 仅 `CONFIG_SCHEDSTATS=y` 时存在（v6.6 `kernel/sched/build_utility.c:76-78` 的 `#ifdef CONFIG_SCHEDSTATS`）；缺失或版本不支持时，代码静默回退 procstat（`aggregator.c:199-234`）。`probe.c:190-192` 的 `busy_source_effective` 仍返回 `"schedstat"`（`idle_backend.c:102-114`），它反映的是“策略”而非“实际数据源”，没有回退诊断。启动时只提示 schedstat 结算语义（`armstat.c:286-299`），不提示回退。
- schedstat 只覆盖任务 runtime：空闲时处理的中断/软中断不计入（`rq_cpu_time` 只累计任务运行；v6.6 `kernel/sched/stats.c`）；长跑未切换任务不结算；`nohz_full` 上尤其差。多 CPU 部分行缺失时会出现同一 summary 内混合 schedstat 与 procstat 的 per-CPU 值（文档“按 CPU 回退”属实）。任务切换时一次结算可能覆盖多个采样区间的 runtime，该区间 `runtime_delta > delta_us`，被 clamp 成 100% Busy（`aggregator.c:209-218`）；文档只写“结算延迟”，未说明补记区间的 clamp/100% 行为。

**建议**：把版本门槛收窄为 15–17，或按版本解析 v10–14 的 12 字段布局；在 `--probe` 中增加 `/proc/schedstat` 可用性/版本/实际生效源，或让 `busy_source_effective` 反映回退；启动/诊断报告回退；文档补充 `CONFIG_SCHEDSTATS` 依赖、IRQ-on-idle 不计入、恢复 clamp、混合源语义；测试 v14 12 字段被拒绝/回退。

### P2-4 全局计数器与 `-c`、summary `IRQs` 与 `cpu_irq` 的差异说明不完整

- 全局计数器确实不受 `-c` 影响：读取走全局缓存（`sysstat.c:321-351`），与 tracked CPU 无关；`aggregator.c:355-367` 只按 `sysstat_valid` 与回退判断。REFERENCE `:87,521` 和 README `:356` 明确“global counters retain their own scope”，**说清了**；但 `--list` 的 `ctx_switches`/`interrupts`/`soft_interrupts` 描述只说 “delta of /proc/stat ...”（`columns.c:280-287`），man 只对 summary `IRQs` 说明 global（`man/armstat.8:573-576`），`CtxSw`/`SoftIRQs` 未明说。建议补“global, unaffected by `-c`；count/interval, not per-second”。
- `interrupts` 是 `/proc/stat intr` 首字段：内核文档说明首列是全部中断总数，包含未编号的架构特定中断（x86）；armstat 只取首数（`sysstat.c:289-294`）。ARM64 未定义 `arch_irq_stat_cpu`，因此主要是所有 IRQ descriptor 的 `kstat_irqs` 总和（含 possible CPU）。`cpu_irq` 只汇总 `/proc/interrupts` 表头中在线 CPU 的可见完整行（含 IPI/timer），跳过 ERR/MIS/不完整行。两者在**范围（全局/possible CPU vs 在线 CPU/可见行）**、**行集合（隐藏/未编号 IRQ）**、**读取时刻（先读 `/proc/stat`，再读 `/proc/interrupts`；`sample_cache.c:700-733`）**、**`-c` 过滤**上都不同，所以“不保证相等”不仅是边界抖动；文档 `:212-232` 只说“不同测量、不保证相等”，建议把上述原因写清，并说明对 ARM64 而言 IPI/timer 会进入 `cpu_irq`。
- 回退：全局计数器逐字段检查 `current>=prev`，非单调则该字段不可用、基线更新到当前值（`aggregator.c:355-367`）；per-CPU IRQ 则要求前后都 valid，回退/无效后还需一个额外基线区间（`:305-331`；测试 `test_core_logic.c:716-785`）。两者行为不同，文档只笼统说“非单调不可用”。

### P2-5 `/proc/interrupts` 解析器的边界与可观测性

**做得好的地方**

- 表头严格校验 `CPU<digits>`、拒绝重复/越界/非 CPU token（`sysstat.c:472-521`）；按真实 CPU ID 映射，支持稀疏 ID（测试 `CPU0 CPU2`，`test_core_logic.c:613-713`）。
- 行解析要求表头列数全部为完整十进制计数；不完整/非数字行返回 1 并跳过；`ERR:`/`MIS:` 显式跳过（`:546-553`）；`strtoull` 溢出、行和溢出拒绝整个流（`:564-567,626-629`）；无表头/无完整行/`ferror` 返回失败（`:637-638`）；`getline` 动态缓冲不受行宽限制。
- 读取失败只影响 per-CPU IRQ，不清空 summary sysstat（`sample_cache.c:709-725`）；无效/回退/hotplug 时重建基线（`aggregator.c:305-331`；`collector.c:261-286`）。

**风险/边界**

- **静默跳过**：不完整行（例如热插拔中途行变短、内核格式变化、某行缺列）被跳过且无计数/诊断，`cpu_irq` 会偏低但看起来正常；文档只说跳过，不提示“可能是下界”。
- **重复计数**：正常 ARM64 下每一行是不同 IRQ descriptor，按 CPU 列求和不会跨行重复；重复风险主要来自 ERR/MIS 若未被跳过（代码已跳过）、重复表头（代码拒绝）或把同一硬件事件拆成多行（内核决定，armstat 无法识别）。
- **包含 IPI/timer**：`cpu_irq` 汇总所有完整行，包括 IPI0..7、arch_timer 等；如果用户将其理解为外部设备中断会误读。`ERR/MIS` 跳过是合理的（传统上它们是全局错误/漏计，不是每 CPU 服务计数）；v7.2 起 x86 在发生错误时会把 ERR/MIS 以常规每 CPU 行打印（提交 `d6b70b16`），armstat 仍按标签跳过，因此 x86 的 `cpu_irq` 不包含这两类错误中断计数（是否应与 summary intr 对齐取决于语义；ARM64 无此两行）。
- **32 位 per-IRQ 计数**：内核 `show_interrupts()` 用 `%10u` 打印每个 IRQ 的每 CPU 计数（v6.6 `kernel/irq/proc.c`），单个 IRQ 的每 CPU 计数会在 2^32 回绕。armstat 对行和做 64 位累加，通常回绕会使总和下降→该 CPU 不可用；若同一区间有多个行回绕/新增行抵消，可能漏检。`cpu_irq` 是“所有 IRQ 行之和”，任一行的回绕都会影响整 CPU，不能按单个 IRQ 解释。
- **新行/消失行**：新 IRQ descriptor 出现且带非零历史计数时，行和会正向跳变（不会被判为回退），造成一次尖峰；IRQ 行消失/设备卸载会使行和下降→不可用。文档只提“计数器重置后不可用”。
- **热插拔中途读取**：表头与行分别用 `for_each_online_cpu` 生成；若读取期间 CPU 上线/下线，行可能比表头多/少列：多列时多余列被忽略（通常安全），少列时整行被跳过（低估）。下一采样 inventory 重建会重置基线，但当前区间可能显示偏低值。未检测这种不一致。
- **`>1024` CPU**：表头出现 `CPU1024` 即整个文件被拒（`:501-502`），所有 CPU 的 `cpu_irq` 不可用；受 `MAX_CPUS=1024` 限制（AGENTS 已声明）。
- **架构格式**：`/proc/interrupts` 不是正式稳定 ABI；非 ARM64 架构的 arch-specific 行（无冒号、非每 CPU 列、额外表头）会导致跳过或整体拒绝。ARM64 目标可接受，但“其他 ARM64 系统”之外不作保证。

**建议**：在 diagnostics 中统计“因不完整/ERR/MIS 跳过的行数”“因溢出/解析失败整文件拒绝”“回绕/新行尖峰”；文档明确 IPI/timer 计入、ERR/MIS 排除、32 位计数、跳过即可能低估；测试补充部分行跳过、32 位回绕、新行出现、热插拔列变化、`>1024` 拒绝。

### P2-6 `--probe` / `--list` 元数据缺口

- `probe.c:179-194,583-585`：`idle_backend` 是 “busy:procstat/schedstat + cpuidle(LPI)” 之类的固定描述；`busy_source_requested`/`effective` 是策略名；`nohz_full_cpus` 是计数。**probe 不读取 `/proc/stat`、`/proc/schedstat`、`/proc/interrupts`，不报告可读性、`USER_HZ`、schedstat 版本、IRQ 表头 CPU 列表或解析失败**。因此 `effective=procstat` 也不证明 `/proc/stat` 可读；`effective=schedstat` 可能实际全量回退 procstat。建议增加 `proc_stat_readable`、`proc_stat_user_hz`、`schedstat_available`/`version`、`proc_interrupts_readable`/`cpus`、`busy_source_fallback_cpus` 等发现字段，或至少把 `effective` 定义为“策略生效”并在文档中说明。
- `nohz_full_cpus` 只给数量，不给 CPU 列表/是否实际运行；文档 `:915-918` 说“顶层 nohz_full_cpus”，与实现/测试一致（`test_probe_output.c:90-96`；target test `:653-655` 只断言 int）。
- `--list` 字段描述：`busy_percent`/`cpu_busy_percent`/`pkg_busy_percent` 未提 steal；`ctx_switches`/`interrupts`/`soft_interrupts` 未提 global/不受 `-c`；`cpu_irq` 未提 IPI/timer/ERR/MIS/32 位；`iowait` 未提内核不可靠；`energy_joules` 的 availability 写“zero-length interval 不可用”（`columns.c:274`），与 `power_interval.c` 在 `delta_us==0` 时给 0.0/当前功率的行为不一致（见 P2-8，虽然当前不输出）。
- `--help` 把 `-B` 称为 “Busy/Idle source hint”，但 `auto` 实际恒为 procstat；建议明确“auto = procstat（当前策略）”。

### P2-7 采样时间戳在读取前捕获；实际 procfs 读取时刻有前缀偏移

- `collect_snapshot()` 先 `capture_collector_time()` 并计算 `delta_us`（`collector.c:249-254`），之后才执行 `collect_per_interval_data()`（`:315`）。在该函数内，先读频率（`:860`）、cpuidle/LPI（`:861`）、功耗/温度（`:863`），然后才在 `collect_system_counter_snapshot()` 中读 `/proc/stat`（`sample_cache.c:702`）和 `/proc/interrupts`（`:714-717`），最后读 PMU（`:865`）。
- 设时间戳窗口为 `T=t_{n+1}-t_n`，procstat 实际读取窗口为 `R_{n+1}-R_n = T + P_{n+1}-P_n`（P 为读取前缀耗时）。P 随 cpufreq/cpuidle/温度读取耗时波动时，分子（idle jiffies delta）与分母（T）覆盖的物理窗口不一致；P 变大时 idle delta 可能超过 T，触发 clamp 成 100% idle/0% busy；P 变小时 idle 被低估、busy 偏高。1s 区间下通常只有毫秒级误差，短区间/大 CPU 数/慢 sysfs 时可观。
- 所有计数器（PMU、sysstat、IRQ）共享同一时间戳与 `delta_us`，并非只影响利用率；但利用率对 10ms 量化和 clamp 最敏感。

**建议**：至少在文档说明“时间戳是采集开始，procfs 读取在其后”；更稳妥的是在 `/proc/stat` 读取前后取单调时钟，用其实际窗口计算 idle/iowait（其他计数器同理或统一在读取后取时间戳）；若保持统一窗口，则把 P 的波动纳入诊断，并避免把超区间直接夹成 100%。

### P2-8 补充核查：`delta_us==0` 与 power/membw 的 0.0

**主循环**：`armstat.c:706-720` 在 `interval_delta_us==0` 时调用 `consume_sampling_gap()` 并 `continue`，不调用 `calculate_interval_stats()`（`calculate` 在 `:724`）；`consume_sampling_gap()` 内部会以 delta=0 调一次 `calculate_interval_stats()` 以推进基线，但 `stats` 被丢弃（`:546-565`）。启动基线 `armstat.c:383`、命令基线 `:785` 同样丢弃 stats；命令完成路径在 `:809-812` 拒绝 `delta_us==0`。因此**正常输出路径不会把 delta=0 的 stats 记录发出**。

**函数行为**（需修正 lead 描述中的细节）：

- `membw.c:198-202`：`!mem_bw_initialized || delta_us==0` 时重置 `prev_mem_read`，并令 `interval_mem_bw = delta_us==0 ? 0.0 : NAN` → **delta=0 时确实是 0.0**。
- `power_interval.c:74-86`：`!energy_initialized || delta_us==0` 时，若 `delta_us==0 && !power_gap`，`interval_avg_power_mw = current_power`（**当前读数，不是 0.0**）、`interval_energy_joules = 0.0`；若 `power_gap`（读取失败后）则为 NAN。**energy 在 delta=0 时是 0.0；avg power 不是 0.0**。测试明确把这种基线行为写死：`tests/test_core_logic.c:796-798`（power delta=0 → avg=100000、energy≈0）、`:819-820`（membw delta=0 → 0.0）。
- 因此当前是**“调用方保证不输出 + 平台函数用 0.0/当前读数表示基线”**的分工；用户看不到假零。风险在于：`calculate_interval_stats()` 是公开 API，任何未来新增 emitter 或测试若直接输出 delta=0 的 stats，`mem_bw`/`energy` 会以 0.0 出现；`--list` 对 Energy 明说“zero-length interval 不可用”（`columns.c:274`），与 helper 行为不一致。Membw 的 `--list` 描述没有零长度声明。

**判定**：不算当前输出的假零 bug；算**潜在的 API/文档一致性风险（P2）**。建议：在 `calculate_interval_stats()` 层对 delta=0 的 `stats->mem_bw`/`energy_joules`（以及 `avg_power_mw`）统一置 NAN，仅保留内部基线重置；或保持现状但在 `power.h`（含 membw 接口声明）与 REFERENCE 明确“delta=0 仅作基线，0.0 不应输出”，并加测试断言 delta=0 的 record 不会发出。

### P2-9 测试能证明什么、不能证明什么

**fixture/单元测试能证明**

- 解析器形状与算术：`idle+iowait` 求和（`test_core_logic.c:436-458`）、schedstat v15–17 九字段/第 7 字段（`:479-509`）、ERR/MIS/不完整行/溢出（`:613-713`）、稀疏 CPU ID 与回退/基线（`:716-785`）、bounds（`:529-610`）、jiffies 溢出不可用（`:417-441`）。
- 需求驱动读取与失败恢复：AUTO 不读 schedstat、schedstat 模式失败后每周期一次重试（`test_sample_collection.c:289-313,344-360`）；AUTO 恒用 procstat（`test_runtime_smoke.c:1051-1085`）；schedstat 无效回退 procstat（`:1087-1122`）。
- 元数据：labels/units/order/描述子串（`test_column_selection.c:259-340`）；probe 序列化（`test_probe_output.c:90-96`）。

**不能证明**

- 内核真实 ABI/语义：`USER_HZ=100` 的量化、NO_HZ/nohz_full idle 记账、VM steal、iowait 回退/前跳、真实 `/proc/schedstat` 版本与 `CONFIG_SCHEDSTATS` 可用性、真实 `/proc/interrupts` 行构成（IPI/timer/ERR/MIS/热插拔/32 位回绕）。fixture 只是自造行。
- 边界行为：procstat idle/iowait 超区间 clamp 无测试；`IOWait% > Idle%`/独立分母无测试；schedstat v10–14 12 字段无测试；部分行被跳过、新 IRQ 行、32 位回绕、热插拔中途读取、`>1024` CPU 无测试；`delta_us==0` 的 record 不输出无测试；probe 源可用性无测试。
- 目标测试 `test_target_arm64.sh:1100-1148,1266-1270` 证明真实 ARM64 上 `/proc/stat`/`/proc/interrupts` 可读、Busy+Idle≈100、bounds 关系、summary sysstat 存在、`/proc/interrupts` 可读时 `cpu_irq` 非空；但**没有独立真值对照**，也不覆盖 nohz_full、VM/steal、schedstat、热插拔、短区间或 iowait 子集。

### P2-10 读取失败/回退/热插拔基线核对（整体正确，文档与诊断有缺口）

- **`/proc/stat` 读取失败**：`refresh_proc_stat()` 在 `ferror(fp)` 或 `!saw_data` 时不发布快照（`sysstat.c:304-306`）；`proc_stat_valid` 保持 0；每 CPU `authoritative_procstat_valid` 清零，Idle/Busy/IOWait 不可用，而不是伪造 100% Busy。恢复后的第一个有效样本仍是新基线（`prev` 有效性为 0），下一个区间才恢复计算（`aggregator.c:614-635`；测试 `test_core_logic.c:380-413`）。单 CPU 行解析失败只影响该 CPU，其余 CPU 仍可发布。
- **回退/重置**：`idle+iowait` 或 `iowait` 非单调时该分量不可用；`save_aggregator_baseline()` 总是把当前值写入 `prev`，所以回退后的下一区间即可从新基线恢复（不会累积成多区间跳变）。全局 `ctxt`/`intr`/`softirq` 逐字段检查非单调；`sysstat_valid` 要求三者全部读取成功，任一失败则三者都不可用（`sample_cache.c:703-708`；`aggregator.c:355-367`）。schedstat 的 runtime 回退会走 procstat 回退（若 procstat 有效），而不是直接不可用；基线同时更新到当前 runtime，下一区间从新值起算（读失败导致 validity=0 时，恢复后先走 procstat 回退，再下一区间才回到 schedstat），不会把回退前后的 runtime 跨区间相减。
- **per-CPU IRQ**：要求前后都 `valid` 且 `current>=prev`；无效/回退后还需一个额外基线区间才恢复（`aggregator.c:305-331`；测试 `test_core_logic.c:716-785`）；`/proc/interrupts` 读取失败只影响 per-CPU IRQ，不影响 summary sysstat（`sample_cache.c:709-725`）。
- **热插拔**：采集前检测 inventory 变化；重建 sample cache/拓扑/PMU，`reset_aggregator()` 清空全部基线并重新捕获时钟，重建样本 `delta_us=0` 被主循环跳过，避免混合热插拔前后的计数（`collector.c:261-286`；`armstat.c:712-720`）。这是正确的；文档只概括“重建基线”。
- **缺口**：这些失败/回退/部分有效状态没有运行时诊断（只有 `-`/`null`），用户无法区分“无数据”“计数器回退”“本区间被 clamp”“只有部分 CPU 有效”。建议把每区间 valid CPU 数、回退/失败/跳过/clamp 计数纳入 `--diagnostics=json` 或 `-d`。

## 3. 文档、`--list`/`--probe` 与测试一致性

| 声明/行为 | 实现核对 | 结论 |
|---|---|---|
| auto/procstat 对所有 CPU 用 `/proc/stat`，包括 nohz_full（REFERENCE:169，README:285-300，man:535-548） | `idle_backend.c:58-74,102-114` 恒 procstat；`nohz_full` 只计数 | 行为一致；缺“为什么/已知偏差”说明 |
| Idle% = idle+iowait，Busy=100-Idle；IOWait 是解释性子集（REFERENCE:142-153,169-171，README:289-292） | `sysstat.c:190-194`；`aggregator.c:251-276` | 主公式一致；内核 iowait 不可靠、`IOWait>Idle` 边界未说明 |
| schedstat 接受 10–17，九字段，第 7 字段（REFERENCE:189-193） | v15–17 正确；v14 已证实为 12 字段（runtime 第 10 字段），与 9 字段解析器不兼容；10–12 未验证 | **不一致**；应收窄为 15–17 或按版本解析 |
| “jiffy delta 无法安全换算为 µs 时不可用”（REFERENCE:193-194） | 仅溢出不可用；超区间 clamp 到 `delta_us`（`aggregator.c:228-232,243-247`） | **不一致**；应描述 clamp |
| “strict bounds”（README:259，REFERENCE:180，man:544） | 数学上是非严格、可能很松的保证界；schedstat 下不成立 | **措辞不准确** |
| `CtxSw/IRQs/SoftIRQs` 全局、`-c` 不改变（REFERENCE:87,521；README:356） | 读取全局缓存，`aggregator.c:355-367` | 正确；`--list`/man 说明不完整 |
| summary IRQs 与 cpu_irq 不保证相等（REFERENCE:212-232） | 范围/行集合/读取时刻/过滤均不同 | 正确；原因与 IPI/timer 未展开 |
| probe 报告 `busy_source_effective`、`nohz_full_cpus`（REFERENCE:915-918） | `probe.c:179-194,583-585` | schema 一致；effective 仅策略，未验证源可用性 |
| Energy 零长度不可用（`columns.c:274`） | `power_interval.c:74-86` 给 energy=0.0/avg=当前功率；当前不输出 delta=0 记录 | 当前无用户可见矛盾；helper/API 层不一致 |

**建议**：优先改文档（P1-1/2/3/4、P2-1/2/4），再补实现（iowait 子集约束、clamp/部分有效诊断、schedstat 版本与回退、probe 可用性、IRQ 跳过计数），最后补测试与 `--list` 描述。

## 4. 建议清单

1. **文档（P1）**：Busy 定义写成“100-(idle+iowait)，含 user/nice/system/irq/softirq/steal 与计入 user/nice 的 guest”；增加 VM steal 警告；引用内核 iowait “不可靠”说明；增加 NO_HZ/nohz_full 记账偏差与 clamp 行为；把 “strict bounds” 改为 “guaranteed bounds (may be loose)”，说明命名/valid 子集/schedstat 不适用。
2. **实现（P1）**：`iowait_delta_us` 以 `idle_delta_us` 为上界或超界置不可用；summary/package 的 IOWait 只在 idle 有效时参与；记录 clamp 次数与 valid CPU 数到 diagnostics；`interval < 100ms` 给一次提示。
3. **schedstat（P2）**：版本门槛 15–17 或版本化布局；`--probe`/启动报告实际源与回退；文档补 `CONFIG_SCHEDSTATS`、IRQ-on-idle、恢复 clamp、混合源；测试 v14 拒绝。
4. **IRQ（P2）**：diagnostics 记录跳过行/整文件拒绝/回绕；文档明确 IPI/timer、ERR/MIS、32 位、热插拔中途、`>1024`；测试部分行跳过/回绕/新行。
5. **元数据（P2）**：`--list` 补 global/`-c`、steal、IPI/timer、iowait 不可靠；probe 增加源可读性/USER_HZ/schedstat 版本/IRQ 表头；`nohz_full` 列表或说明仅计数；`energy_joules` 零长度措辞与 helper 对齐。
6. **时间戳（P2）**：在文档说明“时间戳先于 procfs 读取”，或在 `/proc/stat` 读取前后单独取窗口；至少评估前缀读取抖动对短区间的影响。
7. **delta_us==0（P2）**：`calculate_interval_stats()` 对 delta=0 的 `mem_bw`/`energy` 返回 NAN，仅重置内部基线；或在头文件/REFERENCE 明确 0.0 仅基线语义，并加“delta=0 不输出 record”测试。
8. **测试（P2）**：补 procstat 超区间 clamp、短区间量化、`IOWait>Idle` 场景、partial-valid summary/package 分母、schedstat v14、IRQ 部分行/回绕/新行、delta=0 不输出、probe 源可用性。

## 5. 返回给 lead 的最重要结论（5–8 条）

1. **Busy/Idle 主源合适但语义需写全**：`/proc/stat` `idle+iowait`，标准 ABI、ARM64 始终可用、`USER_HZ=100`；iowait 不计入 Busy；guest 已在 user/nice（不重复计数）；steal 通过补集计入 Busy，VM 上 Busy% 是“非空闲”不是“执行中”，且 pre-v7.2 的 idle steal 记账不一致——文档目前完全没写 steal/guest。
2. **nohz_full**：AUTO 恒选 procstat（合理，schedstat 在长跑 nohz_full 任务上更差）；nohz_full mask 只解析计数给 probe，不参与源选择；已知 dyntick idle 偏差（idle steal、IRQ_TIME_ACCOUNTING=n 盲区、iowait 回退、v7.2+ 的 idle>wall 报告）未文档化，clamp 会把超计变成 Idle=100/Busy=0。
3. **clamp 是静默的**：`idle`/`iowait` delta 超过 `delta_us` 时夹到 100%，不是不可用；文档“jiffy 无法安全换算→不可用”只对应溢出，与实现不符；短区间（<10ms 尤其）会 0/100 跳变，测试未覆盖 procstat clamp。
4. **IOWait% 是薄弱点**：内核明确称 iowait 不可靠且可减小；armstat 回退时置不可用，但独立 valid/clamp/分母可导致 summary/package 的 `IOWait% > Idle%`（单 CPU 在 procstat 下通常仍满足 ≤，但未强制；schedstat 已声明不保证），破坏“解释性子集”声明；建议 enforce 子集或收窄语义。
5. **Busy bounds 数学正确但表述/命名有误导**：`max_i Busy_i ≤ P_any ≤ min(100, Σ Busy_i)` 是**非严格、可能很松**的界；`AnyBusyMin%` 实为 max CPU Busy、`AnyBusyMax%` 实为 sum 上限，易误读为时间 min/max；“strict bounds”应改；schedstat 模式下不成立；不是 turbostat `Any%C0`。
6. **summary/package 分母可变**：只对 valid CPU 求均值，分母逐区间变化且无诊断；`pkg_cpu_count` 是 tracked 数而非 valid 数；summary IOWait 用独立分母；文档只在 bounds 段落明确 valid 语义。
7. **IRQ**：`/proc/interrupts` 解析防御性较好（表头/稀疏 ID/ERR-MIS/不完整行/溢出/回退/hotplug），但 `cpu_irq` 含 IPI/timer、不完整行静默跳过、per-IRQ 计数 32 位、新行尖峰/消失行/热插拔中途/`>1024` CPU 是边界；与 summary `IRQs` 的范围/行集合/读取时刻/`-c` 均不同，文档应展开。
8. **全局计数器口径正确**：`CtxSw`/`IRQs`/`SoftIRQs` 是 `/proc/stat` 全局 delta、不受 `-c` 影响；REFERENCE/README 已说清，`--list` 与 man 需补；`delta_us==0` 时主循环跳过、当前无假零输出，但 `membw=0.0`、`energy=0.0`（avg power=当前读数）与 `--list` “zero-length unavailable” 是潜在 API/文档不一致（P2）。

## 附录：主要内核证据

- `/proc/stat` 字段/单位/iowait 不可靠：Linux v6.6 [`Documentation/filesystems/proc.rst`](https://raw.githubusercontent.com/torvalds/linux/v6.6/Documentation/filesystems/proc.rst)（约 1470–1510 行）。
- guest 计入 user/nice：Linux v6.6 [`kernel/sched/cputime.c`](https://raw.githubusercontent.com/torvalds/linux/v6.6/kernel/sched/cputime.c) `account_guest_time()`。
- NO_HZ idle/iowait 旧记账与回退：Linux v6.6 [`kernel/time/tick-sched.c`](https://raw.githubusercontent.com/torvalds/linux/v6.6/kernel/time/tick-sched.c) `get_cpu_idle_time_us()`/`get_cpu_iowait_time_us()`；v6.6 [`fs/proc/stat.c`](https://raw.githubusercontent.com/torvalds/linux/v6.6/fs/proc/stat.c)。
- v7.2 idle 记账统一及其列出的旧缺陷：Linux [`cf6444c3`](https://github.com/torvalds/linux/commit/cf6444c3e1bb7dd5974441bbd74840e9821d36f9)；idle steal 延后扣除：[`6199f999`](https://github.com/torvalds/linux/commit/6199f9999a9b62b2b84a1bf5b52a9fd0bb8de5af)；`/proc/stat` 移除 `get_idle_time`：[`127b2eb4`](https://github.com/torvalds/linux/commit/127b2eb44f36d5d7059f1af425b5800cb27440f9)。
- v7.2.x idle 超过 wall 的用户报告（2026-09-19）：[LKML](https://lkml.iu.edu/hypermail/linux/kernel/2609.2/10578.html)。
- `/proc/schedstat` v15–17 九字段、第 7 字段为任务运行 ns：Linux v6.6 [`kernel/sched/stats.c`](https://raw.githubusercontent.com/torvalds/linux/v6.6/kernel/sched/stats.c)、[`Documentation/scheduler/sched-stats.rst`](https://raw.githubusercontent.com/torvalds/linux/bd5f485f3f026225b86573e559af0b7254ef4184/Documentation/scheduler/sched-stats.rst)；v14 十二字段：[v2.6.24 `kernel/sched_stats.h`](https://raw.githubusercontent.com/torvalds/linux/v2.6.24/kernel/sched_stats.h)；`CONFIG_SCHEDSTATS` 条件编译：[v6.6 `kernel/sched/build_utility.c`](https://raw.githubusercontent.com/torvalds/linux/v6.6/kernel/sched/build_utility.c)。
- `/proc/interrupts` 每 CPU 计数 `%10u`、表头按在线 CPU：Linux v6.6 [`kernel/irq/proc.c`](https://raw.githubusercontent.com/torvalds/linux/v6.6/kernel/irq/proc.c)；v7.2 x86 ERR/MIS 改为常规每 CPU 行：[`d6b70b16`](https://github.com/torvalds/linux/commit/d6b70b16b4e7035d230ef97ac6927f40e6aefcce)。
- turbostat `Totl%C0`/`Any%C0`/`Busy%` 硬件来源：Linux v6.6 [`tools/power/x86/turbostat/turbostat.c`](https://raw.githubusercontent.com/torvalds/linux/v6.6/tools/power/x86/turbostat/turbostat.c)（`MSR_PKG_WEIGHTED_CORE_C0_RES`、`MSR_PKG_ANY_CORE_C0_RES`、`mperf/tsc`）。
