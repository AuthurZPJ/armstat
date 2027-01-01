# 04 PMU / IPC 数据源审查

- 审查对象：`armstat` 的 summary `ipc`、CPU `cpu_ipc`、自动 IPC（`cycles,instructions`）、原始 PMU（`-p`/`-I`/`-s pmu`/`-s ipc`）及 17 个内置事件。
- 方法：只读精读 `src/platform/pmu.c`、`src/core/aggregator.c`、`src/core/sample_cache.c`、`src/core/collector.c`、`src/app/armstat_cli.c`、`src/app/probe.c`、`src/output/*`、`docs/REFERENCE*.md`、`README*.md`、`man/armstat.8`、`tests/`；同时对照 Linux `arm_pmuv3`/`arm_pmu`/`perf_event_open` 源码与 Kunpeng 920 公开事件表。
- 限制：当前主机为 macOS/arm64，**没有 ARM64 Linux 运行时**；以下结论来自代码、Linux 源码与公开目标资料，不替代目标机 `make target-test`/`perf` 实测。未修改任何生产代码或文档。

结论口径：**A** 标准源且语义匹配；**B** 有条件合适（可用，但有 ARM64/语义/可用性/限制，需文档或实现改进）；**C** 当前不合适，需替换或收窄语义；**D** 数据源缺失/无法通用。

## 摘要

1. **未发现 P0**：`perf_event_open` 参数、group leader/ioctl、`read_format`、64 字节 `PERF_ATTR_SIZE_VER0` 布局、11 个 raw 事件号、`time_enabled/time_running` 缩放与 interval delta 累计/IPC 公式均经核对是正确的，未发现会导致默认指标明显错值或错误聚合的缺陷。
2. **“系统 IPC”是 B，不是无条件 A**：它实际是**所选 CPU 的 cycles 加权聚合 IPC**（`Σinstructions/Σcycles`），不是全机 wall-clock IPC；计数包含 kernel（以及 ARM64 上适用的 EL2），`CPU_CYCLES` 在 WFI/WFE/变频下的行为是实现定义的，KVM/容器/大小核场景也没有在文档中说明。
3. **generic 事件映射正确但语义需要收窄**：`cache-references`/`cache-misses` 在 ARM64 是 L1D 访问/refill，不是 LLC miss；`branches` 在 ARM64 随内核版本/PMCEID 映射为 `BR_RETIRED` 或 `PC_WRITE_RETIRED`，后者只统计 taken branch；元数据未说明这些差异。
4. **raw 事件最大的问题不是事件号，而是可用性无法被 armstat 识别**：Linux `arm_pmu` 对 `PERF_TYPE_RAW` **绕过 PMCEID 检查**，所以 `--probe -p` 的 `requested_open=yes` 不代表事件已实现；Kunpeng 920 公开事件表有 `BR_RETIRED`/`MEM_ACCESS`/L1I/L1D/L2D，但未列 `LD_RETIRED`/`ST_RETIRED`、`PC_WRITE_RETIRED`、`L3D_CACHE`。不支持的 raw 事件仍会“成功”打开并可能以 0/未定义计数显示为有效。
5. **raw 输入范围与 ARM PMUv3 ABI 不一致**：armstat 接受最多 64 位 `0x...`（`pmu.c:321-337`，测试还断言 `0xffffffffffffffff` 可用），但 ARMv8 事件字段只有 16 位，内核会静默 mask 掉高位；`-p 0x10011` 实际是 0x11。
6. **自动 IPC 与显式 IPC 的可用性不同**：任何所选 CPU 打开失败都会让自动 IPC 关闭并隐藏列，且只在 `-d` 下报告；显式 `-s ipc`/`-I` 保留不可用列并告警。`--probe` 默认只测首个所选 CPU 的 `cycles`，不测 `instructions` 或其它 CPU。
7. **文档/测试总体一致且 PMU 章节相当详尽**，但缺少 ARM64 generic 映射表、`CPU_CYCLES`/KVM/容器/大小核说明；测试主要覆盖选择、诊断与算术，缺少真实 PMU 数值、multiplexing、短读/回退和异构 CPU 覆盖。

严重度计数：**P0 = 0；P1 = 6；P2 = 7**。

## 1. 逐字段/事件结论

### 1.1 字段与采集模式

| 项目 | 结论 | 证据 | 关键风险与建议 |
|---|---|---|---|
| summary `ipc` | **B** | `src/output/columns.c:230-233`；`src/core/aggregator.c:388-428`；`docs/REFERENCE.md:304-306` | 标准 `CPU_CYCLES`/`INST_RETIRED` 聚合比，但口径是“所选 CPU 的 cycles 加权聚合”，包含 kernel/EL2，`CPU_CYCLES` 受 WFI/频率实现影响；文档未说明。建议补定义、范围与限制，必要时在标签/文档写“selected-CPU aggregate IPC”。 |
| CPU `cpu_ipc` | **B** | `src/core/aggregator.c:430-469`；`src/output/formatter_values.c:106-115`；`src/output/columns.c:322-325` | 每 CPU 的 `instructions/cycles` 正确；仅当该 CPU 两个事件有效且 cycles>0 时可用；cycles 事件/计数语义同上。建议在 `--list` availability 中写清“该 CPU 的 cycles/instructions 均有效”。 |
| 自动 IPC | **B** | `src/app/armstat_cli.c:2351-2436,2460-2509`；`src/platform/pmu.c:771-853`；`docs/REFERENCE.md:239-244,298-302` | 使用 `cycles,instructions`；**任一 CPU 组打开失败即关闭全部并隐藏 IPC**，仅 `-d` 报告；自动启动失败后不重试。建议保留不可用列/至少告警一次，或按 CPU 打开以支持部分可用；`--probe` 应测 baseline pair。 |
| `-I` / `-s ipc` | **B** | `src/app/armstat_cli.c:2396-2430,2478-2505`；`src/output/columns.c:397-398`；`docs/REFERENCE.md:252-274` | 显式请求会补 `cycles,instructions` 并保留不可用列，诊断始终开启；`-s ipc` 不显示 raw 列。行为与文档一致。注意显式 `-p cycles` 不会自动补 `instructions`（除非 `-I`/显式 IPC），而 `-p 0x11,instructions` 因非字面名不算 IPC。 |
| `-p` / `-s pmu` raw | **B** | `src/platform/pmu.c:237-291,309-338,771-853`；`README.md:563-564`；`tests/test_runtime_smoke.c:497-556` | 事件号/描述基本正确，但 raw 可用性、16 位 config、异构 CPU 和 probe 问题见 P1-1/P1-3；`-p` 列表上限 16，group 可能超过 PMU 计数器。建议按目标 PMU 能力校验内置 raw 事件，不要以 open 成功作为可用性证明。 |
| `--probe` PMU | **B** | `src/app/probe.c:382-439,631-646`；`src/app/probe.c:152-155,570`；`docs/REFERENCE.md:968-984,1299-1307` | 文档明确 open-only、首个所选 CPU、不验证调度/每 CPU；但 `pmu_cycles=yes` 不保证 `instructions` 或自动 IPC，raw 事件 open 更不能证明实现。建议增加 pair/每 CPU/raw 支持信息，或把 note 写得更直接。 |
| `--list` PMU 元数据 | **B** | `src/app/armstat_cli.c:480-482,636-657`；`src/platform/pmu.c:237-291` | 17 个事件、`count/interval`、JSON 路径与 `--list` 一致；`branches`/`cache-*`/`l3d-*` 的描述未反映 ARM64 映射/可用性；文本 `--list` 只打印名字，语义需 `-f json`。建议补映射表与别名。 |

### 1.2 generic 事件

| 事件 | 结论 | ARM64 映射/语义 | 证据 | 风险与建议 |
|---|---|---|---|---|
| `cycles` | **B** | `PERF_TYPE_HARDWARE/0` → `CPU_CYCLES` 0x11；标准周期计数。 | `src/platform/pmu.c:43-48,239-241`；Linux `drivers/perf/arm_pmuv3.c:46-55` | 映射正确；`CPU_CYCLES` 在 WFI/WFE/频率变化下的行为依实现（Linux `arm_pmuv3.c` 对 PMCCNTR 的注释明确说 IMPLEMENTATION SPECIFIC）；PMCEID 不支持时 open 失败。建议在文档/元数据说明它是 core cycles，不是 ref-cycles。 |
| `instructions` | **A** | `PERF_COUNT_HW_INSTRUCTIONS` → `INST_RETIRED` 0x08；退休指令数。 | `src/platform/pmu.c:242-244`；Linux `arm_pmuv3.c:46-55` | 映射与语义正确；可用性仍由 PMCEID 决定，PMCEID 不支持时 generic open 失败。作为 IPC 分子是标准源。 |
| `cache-references` | **B** | `PERF_COUNT_HW_CACHE_REFERENCES` → `L1D_CACHE` 0x04（L1D 访问，不是所有 cache 层级）。 | `src/platform/pmu.c:245-247`；Linux `arm_pmuv3.c:46-55` | 描述“Cache accesses”过宽；与 raw `l1d-cache` 是同一底层事件。建议改为“L1D cache accesses (ARM64 mapping)”，并提示不要与 `l1d-cache` 重复计数。 |
| `cache-misses` | **B** | `PERF_COUNT_HW_CACHE_MISSES` → `L1D_CACHE_REFILL` 0x03（L1D refill，不是 LLC miss）。 | `src/platform/pmu.c:248-250`；Linux `arm_pmuv3.c:46-55` | 用户常把 `cache-misses` 理解为 LLC miss；在 Kunpeng 上 L3 是 uncore。建议描述写“L1D cache refills”，文档明确 LLC/L3 需 uncore PMU，armstat 不采集。 |
| `branches` | **C** | `PERF_COUNT_HW_BRANCH_INSTRUCTIONS` → 内核动态映射：≤6.5 固定 `PC_WRITE_RETIRED` 0x0C；6.6–6.11 优先 PC_WRITE、回退 `BR_RETIRED` 0x21；6.12+ 优先 BR_RETIRED、回退 PC_WRITE；二者都无则 `ENOENT`。PC_WRITE 只统计 taken branches。 | `src/platform/pmu.c:251-253`；Linux `v6.1 arch/arm64/kernel/perf_event.c`、`v6.6/v6.11/v6.12 drivers/perf/arm_pmuv3.c`；LKML BR_RETIRED patch；libpfm4 Kunpeng 表 | 典型 Kunpeng 920 公开表有 `BR_RETIRED`、无 `PC_WRITE_RETIRED`：老内核（如 5.10）上 `branches` 很可能直接不可用；6.6+ 才回退/优先 BR_RETIRED（all branches）。当前描述“Branch instructions retired”未收窄，且无 `branch-instructions` 别名。建议改描述、补 raw `br-retired`/`pc-write-retired`、接受 `branch-instructions` 并规范化重复。 |
| `branch-misses` | **B** | `PERF_COUNT_HW_BRANCH_MISSES` → `BR_MIS_PRED` 0x10；误预测分支指令数。 | `src/platform/pmu.c:254-256`；Linux `arm_pmuv3.c:46-55` | 语义正确；可用性由 PMCEID 决定。建议与 `branches` 一起说明分母/映射差异，避免用户把 `branch-misses/branches` 当成跨内核可比的固定比值。 |

### 1.3 raw 事件

| 事件/号 | 结论 | 语义核对 | 证据 | 风险与建议 |
|---|---|---|---|---|
| `mem-access` 0x13 | **B** | `MEM_ACCESS`：load/store 引起的内存访问操作数（sum of RD/WR），不是字节。 | `src/platform/pmu.c:258-260`；ARM PMUv3 0x13；Linux `include/linux/perf/arm_pmuv3.h` | 事件号与“operations”描述正确；可用性依 PMCEID。Kunpeng 公开表包含 `MEM_ACCESS`。建议明确“not bytes”，并注意 raw open 不验证支持。 |
| `mem-read` 0x06 | **B**（语义 A） | `LD_RETIRED`：退休 load 指令数；**不是字节**。 | `src/platform/pmu.c:261-263`；`README.md:564-565`；`docs/REFERENCE.zh-CN.md:259-260` | 描述已明确“not bytes”，语义正确；但 Kunpeng 920 公开表未列 `LD_RETIRED`，raw open 仍可能成功并显示 0/未定义值。建议目标验证；必要时改名为 `ld-retired` 或加别名。 |
| `mem-write` 0x07 | **B**（语义 A） | `ST_RETIRED`：退休 store 指令数；**不是字节**。 | `src/platform/pmu.c:264-266`；`README.md:564-565` | 同上；公开 Kunpeng 表未列 `ST_RETIRED`。建议目标验证并加 `st-retired` 别名/说明。 |
| `l1d-cache-refill` 0x03 | **B** | `L1D_CACHE_REFILL`：L1D refill（按 cache line 计），与 generic `cache-misses` 同源。 | `src/platform/pmu.c:267-269`；Linux `arm_pmuv3.c:46-55` | 事件号/描述正确；Kunpeng 公开表包含。raw 可用性/探测问题同 P1-1。 |
| `l1d-cache` 0x04 | **B** | `L1D_CACHE`：L1D 访问，与 generic `cache-references` 同源。 | `src/platform/pmu.c:270-272` | 正确；注意与 `cache-references` 不要重复选择。 |
| `l1i-cache-refill` 0x01 | **B** | `L1I_CACHE_REFILL`：L1I refill。 | `src/platform/pmu.c:273-275` | 正确；Kunpeng 公开表包含；可用性依 PMCEID。 |
| `l1i-cache` 0x14 | **B** | `L1I_CACHE`：L1I 访问。 | `src/platform/pmu.c:276-278` | 正确；可用性依 PMCEID。 |
| `l2d-cache-refill` 0x17 | **B** | `L2D_CACHE_REFILL`：L2D refill。 | `src/platform/pmu.c:279-281` | 正确；Kunpeng 公开表包含；可用性依 PMCEID。 |
| `l2d-cache` 0x16 | **B** | `L2D_CACHE`：L2D 访问。 | `src/platform/pmu.c:282-284` | 正确；可用性依 PMCEID。 |
| `l3d-cache-refill` 0x2A | **C** | `L3D_CACHE_REFILL`：L3 unified cache refill（PMCEID1 bit 10）。 | `src/platform/pmu.c:285-287`；Linux `arm_pmuv3.h`；hip08 `uncore-l3c.json`；libpfm4 Kunpeng 表 | 事件号正确，但属可选 common event；Kunpeng 920 公开表无 L3D，L3 事件在 uncore-l3c。raw open 仍成功，可能得到 0/未定义值。建议按目标 PMCEID/sysfs 验证，或从“可用内置 raw”中移除/标注仅 uncore 可测。 |
| `l3d-cache` 0x2B | **C** | `L3D_CACHE`：L3 unified cache 访问（PMCEID1 bit 11）。 | `src/platform/pmu.c:288-290`；同上 | 同上；且“L3”在部分系统不是最后一级 cache，名称本身也需谨慎。 |

## 2. 关键机制核对

### 2.1 `perf_event_open` 参数、ABI 与权限

- **per-CPU 系统级采集正确**：`perf_event_open(&local_attr, -1, cpu_id, group_fd, 0)`（`pmu.c:157-215`），`pid=-1` + 真实 `cpu_id`（`get_cpu_id_by_tracked_idx`）对应 per-CPU 系统级事件；不是 task 事件。`__NR_perf_event_open` 在 aarch64 为 241（`pmu.c:90-97`）。
- **group 语义正确**：leader `group_fd=-1` 且 `disabled=1`；成员以 leader fd 加入；`PERF_EVENT_IOC_RESET|ENABLE` 均带 `PERF_IOC_FLAG_GROUP`（`pmu.c:543-570,823-847`）。`read_format=GROUP|TOTAL_TIME_ENABLED|TOTAL_TIME_RUNNING`（`pmu.c:565-567`）与 `struct perf_group_read_data` 的 `nr,time_enabled,time_running,values[]` 顺序与 Linux `perf_read_group`/`__perf_read_group_add` 一致；组内成员共享同一组时间。
- **`PERF_ATTR_SIZE_VER0` 布局正确**：本地 64 字节结构字段偏移与 UAPI 一致（type/size/config/sample_period/sample_type/read_format/flags/wakeup_events/bp_type/config1）；`disabled` bit0、`exclude_kernel` bit5、`exclude_hv` bit6 定义正确（`pmu.c:58-75`）。未发现 ABI/结构布局错误。局限：无 `_Static_assert(sizeof/offsetof)`；`flags` 手写位域假设小端；`E2BIG` 重试分支在 `size=VER0` 时实际不可达（见 P2-2）。
- **exclude_kernel/exclude_hv**：代码定义了宏但**没有设置**，默认全 0，因此计数包含 kernel（ARM64 上还按过滤规则包含 EL2）；注释（`pmu.c:559-567`）说明这是有意的 system-observation 口径，但文档没有说明。对“系统 IPC”合理，但不是 user-only IPC，也不等同于 guest-only。
- **权限**：`pid=-1,cpu>=0` 走 `perf_allow_cpu()`：`perf_event_paranoid > 0` 且无 `perfmon_capable()`（CAP_PERFMON 或 CAP_SYS_ADMIN）即 `EACCES`（Linux `kernel/events/core.c`）。因此非 root 需要 `perf_event_paranoid <= 0`，或 root/CAP_PERFMON（旧内核 CAP_SYS_ADMIN）。README/`--help` 只写“root or permissive perf_event_paranoid”；probe 会报告 `perf_event_paranoid` 和 `euid`（`probe.c:152-155,570`），但文档未给数值阈值和容器 user namespace 限制。
- **RLIMIT_NOFILE**：`prepare_pmu_fd_budget()` 需要 `tracked × event_count`，目标 soft limit 为 required+64，在 hard limit 内尝试 `setrlimit`；预算不足只在 `pmu_diagnostics` 开启时告警（`pmu.c:736-769`）。sample_cache 也会把已打开 PMU fd 计入 `sysfs_counter_fd_budget`（`sample_cache.c:102-133`）。基本正确；自动 IPC 时预算不足可能静默失败（all-or-nothing），且 `test_pmu_raises_soft_fd_limit...` 只验证 rlimit 提升，不验证真实 fd 打开（`tests/test_core_logic.c:1149-1189`）。
- **错误分类**：`EACCES/EPERM`、`EMFILE/ENFILE`、`ENODEV/ENOENT`、`EINVAL/EOPNOTSUPP`、`ENOSYS` 映射到提示（`armstat_cli.c:2438-2458`），与文档一致。注意 Linux ARM64 raw 事件在 `EINVAL` 之外可能根本不报错（见 P1-1）。

### 2.2 generic → ARM64 PMUv3 映射

Linux `drivers/perf/arm_pmuv3.c` 的 `armv8_pmuv3_perf_map` 给出：`CPU_CYCLES=0x11`、`INST_RETIRED=0x08`、`L1D_CACHE=0x04`、`L1D_CACHE_REFILL=0x03`、`BR_MIS_PRED=0x10`；≤6.5 的表还把 `branch-instructions` 直接映射到 `PC_WRITE_RETIRED(0x0C)`，v6.6+ 改为由 `__armv8_pmuv3_map_event_id()` 在 `PC_WRITE_RETIRED(0x0C)`/`BR_RETIRED(0x21)` 间动态选择。armstat 的 `PERF_COUNT_HW_*` 常量与这些 config 一致（`pmu.c:43-48`），因此：

- **generic 不支持时会被内核拒绝**：`__armv8_pmuv3_map_event()` 对 common event 查 PMCEID；若未实现，回退 `armpmu_map_event(..., extra_event_map=NULL, ...)`，对 `PERF_TYPE_HARDWARE` 返回 `-ENOENT`。这与 raw 不同。
- **ARMv8.0/Kunpeng 可用性**：所有 PMUv3 事件都是“可选/由 PMCEID 报告”，不是保证存在。Kunpeng 920 公开表（libpfm4，基于 hip08）列出 `BR_RETIRED`、`MEM_ACCESS`、`CPU_CYCLES`、`INST_RETIRED`、`BR_MIS_PRED`、L1I/L1D/L2D 等；未列 `PC_WRITE_RETIRED`、`LD_RETIRED`、`ST_RETIRED`、`L3D_CACHE*`。`l3d` 在 hip08 的 Linux perf 事件表中属于 `uncore-l3c` PMU。目标机应以 `perf list`/PMCEID/实际采集复核。
- **`branches` 与 `branch-instructions`**：perf 的规范名是 `branch-instructions`，`branches` 是别名；armstat 只接受 `branches`。在 Kunpeng 920 + 老内核上，`branches` 可能直接 `ENOENT`；在只实现 PC_WRITE 的核上，老内核统计的是 taken branches；6.6+ 在 PC_WRITE 不支持时可回退 `BR_RETIRED`，6.12+ 才优先 all-branch 的 `BR_RETIRED`。当前 `--list` 描述与 `--help` 均未说明，见 P1-2。
- **命名混淆**：generic `cache-references`/`cache-misses` 与 raw `l1d-cache`/`l1d-cache-refill` 在 ARM64 是同一底层事件；generic `branches` 与 raw `0x0C`/`0x21` 不是固定对应；raw `mem-read`/`mem-write` 对应 perf sysfs 的 `ld_retired`/`st_retired`。建议在文档中给出映射表。

### 2.3 group read、缩放与聚合

- **缩放公式正确**：`scale_pmu_value(raw, enabled, running)` 检查 `running != 0 && running <= enabled`；`running==enabled` 直接返回 raw；否则 `((u128)raw * enabled + running/2) / running`，使用 128 位乘法、四舍五入到最近、除后检查 `>UINT64_MAX`（`pmu.c:676-698`）。`raw*enabled` 最大约 `(2^64-1)^2`，加 `running/2` 不会溢出 128 位；舍入为 half-up，对偶数/奇数 running 均正确。
- **用增量时间而不是累计时间**：`enabled_delta`/`running_delta` 来自相邻两次 group read 的累计时间差（`pmu.c:969-988`）；group 内所有 sibling 共享同一组时间，因此用 delta 比例缩放该区间增量是正确的（比用累计比例更能处理区间内复用率变化）。IPC 分子分母同乘一个比例，理论上缩放因子抵消。
- **累计 scaled totals + aggregator 取 delta 自洽**：`pmu_scaled_totals` 保存每 CPU 每事件的累计“已缩放区间增量”；`read_all_pmu_counters()` 返回该累计值，aggregator 用 `prev_pmu_per_cpu` 做差得到本区间值（`pmu.c:898-1057`；`aggregator.c:430-469`）。正常路径下 `current_total - prev_total` 正好等于本区间 scaled delta。已核对以下路径不会双计或错计：
  - 基线读取：`pmu_has_baseline=0` 时只设置 baseline，`valid=0`；aggregator 的 prev 被更新为当前累计值（通常 0）。
  - 短读/`nr` 不匹配/read 失败：清 `pmu_has_baseline`，本区间 invalid；totals 保留；aggregator prev 更新为保留的累计值，下一有效区间只差出新值。
  - `time_enabled`/`time_running` 回退：重设 baseline，本区间 invalid；totals 保留；aggregator prev 同步，下一有效区间只计新增量。
  - raw 计数回退（counter reset/wrap）：整组重设 baseline，本区间 invalid；totals 保留；下一区间只计新增量。
  - 缩放/累计溢出：`pmu_accumulate_interval_counts()` 将整组 totals 清零并返回 -1（`pmu.c:700-724`）；read 返回 0 且 valid=0；aggregator prev 变为 0；下一有效区间从新 epoch 开始。
  - 未调度（enabled 增、running 不增）：invalid，baseline 更新；部分 CPU 未调度时其他 CPU 仍 valid；summary 因 `pmu_valid` 要求全部所选 CPU 而 invalid（`sample_cache.c:792-830`）。
  - CPU hotplug：`rebuild_hotplug_dependent_state()` 先 `realloc_sample_cache`，再 `rebuild_pmu_events()` 清 PMU totals，再 `reset_aggregator()` 清 prev（`collector.c:156-199`），两边同步。
  - command 模式：`command_baseline()` 先 `reset_aggregator()`，随后立即 `calculate_interval_stats()` 以当前快照重建 prev（`armstat.c:768-786`）；PMU totals 未清但 prev 被重同步，因此命令窗口不包含启动到 launch 的计数。
- **结论**：设计在现有 reset 路径下自洽，没有发现数值/聚合 P0。但它是“两个独立累计状态 + 差值”的脆弱结构：未来若新增只清一边的 reset 路径，会立即产生巨大 delta。建议加注释/单测覆盖所有 reset 组合，或改为由 aggregator 直接消费 pmu.c 的“区间 scaled delta”。
- **文档措辞小问题**：`docs/REFERENCE.md:282-284` 把“invalid time deltas / scaling overflow / cumulative overflow”统称为“start a new epoch”。对 time 回退/counter reset，实际只重设 baseline，**不清空累计 totals**；可观察结果相同，但“new epoch”不精确。短读、回退、counter reset 也没有诊断，只有 unscheduled 有两级告警。
- **summary 与 per-CPU valid 口径**：`sample_cache` 要求所有 tracked CPU valid 才让 `summary.pmu_valid=1`；per-CPU 仍各自 valid。这是保守但合理的：summary 是全体所选 CPU 的聚合，缺一个 CPU 不应发布部分和；per-CPU 仍可显示有效 CPU 的值。文档 `docs/REFERENCE.md:304-306` 与 `docs/REFERENCE.zh-CN.md:254-256` 一致。自动 IPC 在启动失败时直接隐藏，而显式 `-s ipc` 保留列但不可用；这是可用性差异，不是聚合错误。

### 2.4 IPC 公式、自动与显式行为

- **summary IPC**：`stats->ipc = (double)sum(instructions_delta) / sum(cycles_delta)`，要求 `pmu_valid` 且 cycles>0（`aggregator.c:424-427`）。这是 cycles 加权的聚合 IPC；等价于各 CPU IPC 按 cycles 加权，不是算术平均。
- **per-CPU IPC**：`instructions_delta/cycles_delta`，仅该 CPU valid 且 cycles>0（`aggregator.c:458-467`）。cycles=0 时保持 `NAN`，formatter 输出不可用；instructions=0 且 cycles>0 时输出 0.0（语义上“有周期但无退休指令”，是否合理取决于 CPU_CYCLES 在 idle/WFI 的行为）。
- **同窗口/同缩放**：同一 group 的 cycles/instructions 共享同一组 `time_enabled/time_running` 和同一读取窗口；缩放因子相同，IPC 比值不受缩放影响；聚合时每个 CPU 各自缩放后相加，分子分母仍是同一区间。逐事件四舍五入仅引入 ±0.5 计数级误差，对 IPC 影响可忽略。
- **不支持/部分有效**：generic 事件在打开阶段是 all-or-nothing；若某些 CPU 不支持，自动 IPC 隐藏、显式 IPC 全部不可用（不是“该 CPU 不可用、其它 CPU 可用”）。运行期若仅部分 CPU 未调度，per-CPU 有效 CPU 仍有值，summary invalid。raw 事件不受 PMCEID 拒绝，可能“可见且看似有效”但实际为 0/未定义，见 P1-1。
- **自动 vs 显式**：自动（默认/`-S`/`--with-cpu`/`-a`/`-s all`/`-s cpu`）只在 `want_ipc && !explicit_ipc && !is_pmu_enabled()` 时启用（`armstat_cli.c:2378-2394`）；显式 `-s ipc`/`-I`/IPC 字段会关闭 auto、补 baseline、保留诊断。自动失败隐藏列且仅 `-d` 报告；显式失败告警并保留不可用列。`-p cycles,instructions` 在默认视图算 IPC（因为字面 pair 且 IPC 字段已选），但 `-p 0x11,instructions` 不算（`armstat_cli.c:2326-2349,2365-2377`）；`-I` 可补缺失基线。以上行为与 README/REFERENCE 一致，但**自动 IPC 的静默消失会影响数据源可用性**：用户无法从默认输出区分“不支持/权限不足/未请求”，脚本列布局也会随 PMU 可用性变化；需要稳定列时应用显式 `-s ipc`。

### 2.5 数据源是否足以支撑“系统 IPC”

- **可以支撑**：所选 CPU 集合上的 core PMU 聚合 IPC（`Σinstructions/Σcycles`）以及 per-CPU IPC；对同构 Kunpeng、PMU 可用、无 VM 干扰的场景，这是标准且合适的数据源。
- **不能无条件支撑“全机/墙钟 IPC”**：
  - 默认未过滤时覆盖所有在线 CPU，但 `-c` 只覆盖所选 CPU；summary 不是整机。
  - 计数包含 kernel（以及适用的 EL2）；不是 user-only IPC；`exclude_kernel/hv` 未设置。
  - `CPU_CYCLES` 是 core cycles；WFI/WFE、clock gating、频率变化、不同实现是否继续计数由硬件决定（Linux `arm_pmuv3.c` 明确说明 IMPLEMENTATION SPECIFIC）。因此“idle CPU 的 cycles=0”或“idle 也计数”会显著改变聚合 IPC；这不是 armstat 能修复的，但必须在文档中说明。
  - **KVM/VM**：guest 只能看到 hypervisor 暴露的 PMU；若未暴露，PMU/IPC 不可用；若暴露，计数是 guest scope，不是 host-wide。host 上运行 guest 时，host PMU 是否计入 guest 执行取决于 KVM PMU 虚拟化/上下文切换；armstat 不检测也不说明。
  - **容器**：`perf_event_paranoid` 是 host 全局；容器内 root 通常没有 init user namespace 的 CAP_PERFMON/CAP_SYS_ADMIN，per-CPU 打开会 `EACCES`；seccomp 也可能拦截 `perf_event_open`。文档只写“root or permissive paranoid”。
  - **big.LITTLE/异构**：不同 CPU class 的 PMCEID 可能不同；generic 事件在部分核上不支持会导致整次初始化失败；raw 事件在部分核上可能静默 0/未定义；summary 混合不同微架构的 cycles/instructions，聚合 IPC 的“系统”含义更弱。`--probe` 只测首个所选 CPU。
  - **CPU hotplug**：代码会重建 PMU/sample cache/aggregator，基线重置，逻辑正确；但重建失败后不重试，直到下一次拓扑变化；打开过程中 CPU 下线/竞态会 all-or-nothing 失败。
  - **频率变化**：`instructions/cycles` 对频率变化本身不敏感（除非 CPU_CYCLES 实现受频率/WFI 影响）；但 `cycles` 不是 `ref-cycles`，聚合值不能解释为墙钟时间归一化；文档未区分。
- **结论**：数据源对“目标机所选 CPU 的 core PMU IPC”是 **B**；对“跨 VM/容器/大小核/全机墙钟”应明确标注限制，不能仅凭 `ipc` 字段名当作通用系统 IPC。

## 3. 详细发现（按严重度）

### P0

- **未发现 P0**。已核对默认路径的 `perf_event_open` 参数、group 读取、缩放/累计/聚合、IPC 分子分母与溢出处理；未发现会导致默认指标明显错值或错误聚合的问题。raw 64 位 config 与 raw PMCEID 绕过属于“用户显式选择/可选事件”的风险，列为 P1。

### P1

#### P1-1 raw 事件绕过 PMCEID，`--probe` 无法证明可用；Kunpeng 上部分内置 raw 可能静默无效

- **证据**：
  - armstat 对 raw 事件使用 `PERF_TYPE_RAW`（`pmu.c:257-291`），`resolve_pmu_event` 只校验名字/十六进制（`pmu.c:309-338`）；probe 仅 `open_pmu_fd_for_cpu()`（`pmu.c:572-674`；`probe.c:382-439`）。
  - Linux `armpmu_map_event()` 对 `PERF_TYPE_RAW` 返回 `config & raw_event_mask`；`__armv8_pmuv3_map_event()` 的 PMCEID 检查失败后回退 `armpmu_map_event(..., extra_event_map=NULL, ...)`，而 raw 路径仍返回 config（`drivers/perf/arm_pmu.c:172-199`；`drivers/perf/arm_pmuv3.c:1216-1267`）。generic 路径在 fallback 时因 event_map 为 NULL 而 `-ENOENT`，raw 路径不会。
  - Kunpeng 920 公开事件表（libpfm4，基于 hip08）列出 `BR_RETIRED` 0x21、`MEM_ACCESS` 0x13、L1I/L1D/L2D 等，未列 `LD_RETIRED`/`ST_RETIRED`、`PC_WRITE_RETIRED`、`L3D_CACHE*`；Linux hip08 perf 事件表中 L3 在 `uncore-l3c`，`core-imp-def.json` 的标准事件只列 L1D/L2D。
- **影响**：`--probe -p mem-read`/`-p mem-write`/`-p l3d-cache` 可能给出 `requested_open: yes`，但实际事件未实现；由于 raw open 成功，group 会被调度，`time_running` 推进，armstat 将计数标为 valid，可能显示 0 或未定义值，无任何告警。这是“看起来可用、实际不可用”的数据质量风险，尤其对 Kunpeng 920 的 L3/load-store 事件。
- **建议**：
  1. 对内置 raw 事件，打开前检查 `/sys/bus/event_source/devices/cpu/events/` 中对应事件文件（`l1d_cache`、`ld_retired`、`l3d_cache` 等）或 PMCEID；不支持则拒绝/标记 unavailable，而不是仅依赖 open。
  2. 在 `--probe` 中增加 raw 事件支持信息，并明确 `requested_open` 仅表示“权限+打开成功”，不代表事件实现。
  3. 对 Kunpeng 920，考虑把 L3D 从 core raw 内置列表移除或标注“仅 uncore 可测”；`mem-read`/`mem-write` 需目标实测确认。
  4. 若无法可靠检测，至少在文档/`--list` 描述中说明 raw 事件的 PMCEID 绕过与 0 值风险。

#### P1-2 `branches` 的内核/PMCEID 依赖未说明，典型 Kunpeng 老内核可能不可用；缺少 `branch-instructions` 别名

- **证据**：
  - armstat 名称/描述：`pmu.c:251-253`（“Branch instructions retired”）；解析器只认 catalog 名称（`pmu.c:294-307,399-412`），`find_pmu_baseline_events()` 只匹配字面 `cycles`/`instructions`（`armstat_cli.c:2326-2349`）。
  - Linux 映射：v6.1/v5.15 `armv8_pmuv3_perf_map[PERF_COUNT_HW_BRANCH_INSTRUCTIONS] = PC_WRITE_RETIRED`；v6.6–v6.11 优先 `PC_WRITE_RETIRED`、回退 `BR_RETIRED`；v6.12+ 优先 `BR_RETIRED`、回退 `PC_WRITE_RETIRED`；二者都无则 `ENOENT`（`v6.6/v6.11/v6.12 drivers/perf/arm_pmuv3.c` 的 `__armv8_pmuv3_map_event_id`）。
  - LKML 2022/2024 讨论：`PC_WRITE_RETIRED` 只统计 taken branches，且 N1/多数 PMUv3 实现未实现；`BR_RETIRED` 统计所有 branch。Kunpeng 920 公开表有 `BR_RETIRED`、无 `PC_WRITE_RETIRED`。
- **影响**：Kunpeng 920 + 5.10/6.1 等老内核上，`-p branches`/`-p cache-misses,branches` 很可能打开失败（显式列显示不可用）；`--probe` 默认只测 cycles，发现不了。6.6+ 在 PC_WRITE 不支持时回退 `BR_RETIRED`，6.12+ 才优先 `BR_RETIRED`；只实现 PC_WRITE 的核上，统计值只是 taken branches，和“Branch instructions retired”不一致。perf 用户输入 `branch-instructions` 会得到 unknown event。
- **建议**：更新 `--list`/README/REFERENCE 描述，注明内核版本/PMCEID 依赖与 PC_WRITE 的 taken-branch 语义；增加 raw `br-retired`(0x21)/`pc-write-retired`(0x0C) 供显式选择；接受 `branch-instructions` 作为 `branches` 别名并在重复检测中规范化；在 target-test 中覆盖 `-p branches` 与内核版本。

#### P1-3 raw config 允许 64 位，但 ARM PMUv3 事件字段只有 16 位，高位被内核静默 mask

- **证据**：`resolve_pmu_event()` 允许 `0x` 后任意十六进制（`pmu.c:321-337`）；文档明确“0x/0X plus hexadecimal digits within 64 bits”（`README.md:563-564`；`docs/REFERENCE.md:258-259`）；`tests/test_runtime_smoke.c:552-553` 断言 `0xffffffffffffffff` 解析成功。Linux `armpmu_map_event()` 用 `ARMV8_PMU_EVTYPE_EVENT`（`include/linux/perf/arm_pmuv3.h` 的 `GENMASK(15,0)`）mask raw config；`config1` 才是 long/rdpmc/threshold 等字段。
- **影响**：`-p 0x10011` 实际事件是 0x11（CPU_CYCLES）；`-p 0x2a0000` 实际是 0x0000（SW_INCR/未定义）；用户以为指定了扩展位，实际静默换了事件。这是输入验证/ABI 语义错误，而不是可用性问题。
- **建议**：把 raw 事件号限制为 `0x0000–0xFFFF`，对更高值报 `pmu.raw_event_range`（或支持 `0xNNNN:config1` 显式语法）；同步更新 README/REFERENCE、`--help`、测试。可顺带拒绝 standalone CHAIN `0x1E`（内核会 `EINVAL`）。

#### P1-4 自动 IPC all-or-nothing 且静默；`--probe` 只测首个 CPU 的 cycles，可能过于乐观

- **证据**：`open_pmu_counters_for_tracked_cpus()` 任一 CPU/事件打开或 group start 失败即 `clear_pmu_fds()` 并返回 -1（`pmu.c:771-853`）；`initialize_selected_pmu()` 在 `pmu_auto` 时 `close_pmu_events()` + `set_ipc_field_availability(0)`，只有 `-d` 输出 debug（`armstat_cli.c:2481-2488`）；`--probe` 只调用 `probe_pmu_event_detailed("cycles")`，请求组也只在首个 tracked CPU 上打开（`probe.c:400-418`；`pmu.c:593,646`）；`probe.c:420-438` 的 note 主要说明 open-only/first selected CPU。
- **影响**：启动阶段任一 CPU 缺事件、容器权限、VM 未暴露 PMU 或 hotplug 竞态都会让默认视图静默失去 IPC 列；运行期 hotplug 重建失败则保留列但不可用（`ipc_field_availability` 已为 1）。`--probe` 报 `pmu_cycles=yes` 仍可能没有自动 IPC（instructions 不支持或其它 CPU 失败）。用户/自动化难以区分“未启用”和“不可用”；CSV 列集合随 PMU 可用性变化。文档已说明 all-or-nothing 与 open-only（`REFERENCE.md:242-244,978-984`），因此这是可用性设计限制，不是文档矛盾。
- **建议**：优先按 CPU 打开并保留部分有效，或至少在自动失败时保留 IPC 列并告警一次（不必等 `-d`）；`--probe` 增加 `instructions`/baseline pair 与每 CPU 抽样；自动启动失败后允许在 hotplug/权限变化时重试；在文档中建议需要稳定列时用 `-s ipc`/`-I`。

#### P1-5 “系统 IPC”口径与 ARM64/虚拟化限制未文档化

- **证据**：summary 聚合公式与 all-selected valid（`aggregator.c:388-428`；`REFERENCE.md:304-306`）；`pmu.c:559-567` 说明 kernel/hypervisor 包含但未设 exclude；`CPU_CYCLES`/PMCCNTR 的 WFI/WFE 行为在 Linux `arm_pmuv3.c` 中明确为 IMPLEMENTATION SPECIFIC；`-c` 只覆盖所选 CPU（`cpu_inventory.c` 的 tracked 集合，`docs/REFERENCE.md` 的 `-c` 规则）；文档只在 `REFERENCE.md:1546-1548`/`README.md:800-801` 说目标硬件/VM 容器验证，没有说明 IPC 的 scope/加权/空闲语义。
- **影响**：用户可能把 summary IPC 当作全机、墙钟、user-only 指标；在 VM/容器/大小核/idle 比例不同的机器间比较会得到误导性结论。频率变化本身不破坏 `instructions/cycles`，但 `CPU_CYCLES` 的空闲计数/时钟行为会改变聚合值。
- **建议**：在 PMU 章节增加“System IPC 定义”小节：所选 CPU、cycles 加权、包含 kernel/EL2、非 ref-cycles、非墙钟、CPU_CYCLES WFI/频率实现依赖、KVM guest 与 host 区别、容器权限/namespace、大小核混合限制；在字段描述/`--list` availability 中链接该定义。若需要 user-only 或 guest-only，明确当前不支持/需 `perf`。

#### P1-6 generic cache 事件描述过宽；`cache-misses` 不是 LLC miss，且与 raw L1D 事件重复

- **证据**：`pmu.c:245-250` 描述“Cache accesses/misses”；Linux ARM64 映射为 L1D_CACHE/L1D_CACHE_REFILL；raw `l1d-cache`/`l1d-cache-refill` 映射同一事件（`pmu.c:267-272`）；文档只在 raw 名称中体现 L1D（`README.md:516-573` 的 PMU 章节没有 generic 映射表）。
- **影响**：用户选择 `cache-misses` 期待 LLC miss，实际得到 L1D refill；同时选 `cache-misses,l1d-cache-refill` 会重复统计同一事件；在 Kunpeng 上 L3/LLC 需 uncore PMU，armstat 不采集，用户可能误判缓存瓶颈。
- **建议**：把 `--list`/README/REFERENCE 的描述改为“L1D cache accesses/refills (ARM64 mapping of perf cache-references/cache-misses)”，增加 generic↔raw 等价表，提示不要重复计数；明确 LLC/L3 不在 core PMU 范围内。

### P2

#### P2-1 权限/容器/VM 文档不够精确

- `README.md:41-42`、`README.zh-CN.md:36-38`、`man/armstat.8:637-640` 只说“root or permissive perf_event_paranoid”；应写明 per-CPU 需要 `perf_event_paranoid <= 0`（非 root）或 CAP_PERFMON/CAP_SYS_ADMIN，容器内需要 init user namespace 的相应 capability，`perf_event_paranoid` 是 host 全局，seccomp 可能拦截；probe 虽报告 `perf_event_paranoid`/`euid`（`probe.c:152-155,570`），但文档没有把字段和判定联系起来。

#### P2-2 ABI/代码健壮性：E2BIG 重试不可达、未使用宏、无布局断言、端序假设

- `perf_event_open_compat()` 的 E2BIG 重试条件为 `local_attr.size < sizeof(local_attr)`（`pmu.c:191-202`），但初始 `size=64=VER0`；Linux `perf_copy_attr()` 对 `size < VER0` 或 `size > kernel sizeof` 才 `E2BIG` 并回写 kernel sizeof（≥64），因此该分支在当前用法下不可达；注释“older kernels reject unsupported sizes”方向不准确。当前不会导致错误（VER0 在所有支持 perf 的 ARM64 内核都可用），但会误导维护者。
- `PERF_ATTR_FLAG_EXCLUDE_KERNEL`/`EXCLUDE_HV` 定义未使用（`pmu.c:58-60`）；`flags` 位域手写假设小端（aarch64_be 不成立）；无 `_Static_assert` 校验 64 字节/偏移；`__NR_perf_event_open` 非 aarch64 fallback 364 只对 x86_64 正确（`pmu.c:90-97`）。建议加 static assert、移除死宏/死分支或改为按实际 size 重试，并注明 LE/ARM64 范围。

#### P2-3 缩放/回退文档与诊断

- `REFERENCE.md:282-284` 的“start a new epoch”对 time 回退/counter reset 不准确（实际仅重设 baseline，保留累计 totals）；建议改为“reset the per-CPU baseline; cumulative scaled totals may be retained; overflow starts a new epoch”。
- 短读、`nr` 不匹配、counter reset、time 回退均无诊断，只让该 CPU 区间不可用；若持续发生，用户只能看到 `-`。建议在 `-d` 下计数/告警，或至少 probe/capture 诊断中记录 last reset reason。
- `read_all_pmu_counters()` 的返回值在 `sample_cache.c:811-812` 被忽略（只依赖 valid 数组）；当前无功能问题，但未来若 `read_all` 因参数错误提前返回，可能留下旧 valid；建议检查返回值并显式清零。

#### P2-4 hotplug 重建失败不重试与打开竞态

- `rebuild_hotplug_dependent_state()` 在 `rebuild_pmu_events()` 失败时只告警（`collector.c:182-185`），此后 `pmu_cpu_count=0`、`pmu_is_active()=false`，直到下一次拓扑变化才重试；若 hotplug 只是瞬态或权限变化，IPC/PMU 会永久不可用（本次运行内）。`open_pmu_counters_for_tracked_cpus()` 在 inventory 更新与逐个 CPU 打开之间存在竞态，CPU 下线会令整次初始化失败（all-or-nothing）。建议记录失败原因、允许后续 interval 重试或按 CPU 跳过；文档说明热插拔后至少一个区间不可用。

#### P2-5 `--probe` 元数据可增强

- 当前只报告 `cycles` 单事件、`pmu_probe_cpu`（首个 tracked CPU）、`requested_events/open/errno`、note（`probe.c:631-646`）；没有 `instructions`、没有 pair 结果、没有每 CPU 结果、没有 PMU 设备/PMCEID/raw 支持信息。文档准确说明了 open-only/first CPU/no scheduling（`REFERENCE.md:968-984`；`man:875-886`），所以不是文档矛盾，但 `pmu_cycles=yes` 容易被过度解读。建议增加 `instructions` 探测、`cycles,instructions` 组探测、每 CPU 抽样（至少每个 CPU class）、raw 支持/PMCEID 摘要，并更新 probe schema。

#### P2-6 命名/别名与 list 文本

- `branch-instructions` 不被接受（仅 `branches`）；`mem-read`/`mem-write` 对应 perf 的 `ld_retired`/`st_retired`；`cache-references`/`cache-misses` 与 `l1d-cache`/`l1d-cache-refill` 同源；raw 事件名用连字符而 Linux sysfs 用下划线。建议在 `--list` JSON 增加 `perf_alias`/`armv8_event` 字段或在文档给映射表；`--list` 文本只打印名称（`armstat_cli.c:480-482`），可在 footer 提示 `-f json` 查看语义（目前 README/REFERENCE 有提示，但文本本身没有）。
- `branches` 与 `branch-instructions` 的重复检测：若加别名，需要按 canonical event 去重，否则 `-p branches,branch-instructions` 会打开两个相同事件。

#### P2-7 测试与 fixture 覆盖不足

- `tests/test_pmu_diagnostics.c` 通过 `#include "../src/platform/pmu.c"` mock `read/ioctl/syscall`，但 `fixture_syscall()` 忽略 attr/pid/cpu/group/flags（`:389-421`），无法验证 `pid=-1`、`cpu_id`、`group_fd`、`disabled`、`read_format` 等 ABI；`fixture_read()` 永远返回完整组（`:133-153`），没有短读、`nr` 不匹配、counter reset、time 回退、EINTR、group 成员失败路径。
- `tests/test_core_logic.c:967-1147` 覆盖了缩放算术、overflow 恢复、summary/per-CPU 有效性和 IPC 需要 cycles+instructions；但没有覆盖“pmu.c 累计 totals + aggregator delta”跨 invalid/reset 的端到端组合，也没有 raw >16-bit 的拒绝测试（相反 `test_runtime_smoke.c:552-553` 断言 64 位可用）。
- `tests/test_target_arm64.sh` 在目标上验证选择/JSON 形状/无诊断（如 `:980-984`、`:1059-1089`、`:1531-1580`），但 `ARMSTAT_REQUIRE_PMU` 只要求 `--probe` cycles=yes（`:883-885`），不要求 instructions/IPC 数值；没有与 `perf stat` 对照、没有 multiplexing/unscheduled 数值、没有异构 CPU/hotplug/短读/回退测试。host 测试不能证明 ARM64 PMU 行为，target 测试也没有验证计数语义。
- 建议：增加 mock 的短读/回退/reset/time 回归用例；增加 16-bit raw 边界测试；target 上增加 `cycles`/`instructions`/`branches`/L1D 与 `perf stat` 的同窗口对照、multiplexing 下 `time_running<time_enabled` 的缩放检查、`--probe -p` 在目标事件表上的负例（如 L3D）、`-c` 子集与全 CPU 的 IPC 对比。

## 4. 文档、`--list`、`--probe`、测试一致性

| 方面 | 结论 | 证据 |
|---|---|---|
| REFERENCE PMU 规则 | 与实现高度一致：自动 IPC all-or-nothing、显式保留列、缩放公式、unscheduled 两级告警、错误分类、summary 需全 CPU、baseline 不分类；仅“new epoch”措辞不精确，缺 ARM64 映射/CPU_CYCLES/KVM/容器/大小核。 | `docs/REFERENCE.md:236-306`；`docs/REFERENCE.zh-CN.md:204-263` |
| README/man | 选择语义、自动/显式差异、raw 事件限制、`mem-read/write` 非 bytes、open-only probe 与目标验证均准确；权限阈值与映射细节不足。 | `README.md:516-573,41-42`；`README.zh-CN.md:441-486`；`man/armstat.8:628-644,875-886` |
| `--list` JSON | 17 个事件、unit、json_paths 与 catalog 一致；`mem-read` 明确“not bytes”；`branches`/`cache-*`/`l3d-*` 描述需收窄；文本 `--list` 只显示名称。 | `armstat_cli.c:480-482,636-657`；`pmu.c:237-291` |
| `--probe` | 字段/文档一致：open-only、首个所选 CPU、无调度/每 CPU 验证、`-P` 禁用、`perf_event_paranoid`/euid 可查；但只测 cycles，不测 instructions/pair/raw 支持，`requested_open` 对 raw 可能过于乐观。 | `probe.c:382-439,631-646`；`REFERENCE.md:968-984,1299-1307`；`man:875-886` |
| 测试 | host mock 不验证 ABI/read 边界；target 测试主要验证选择/形状，不验证 PMU 数值；无 raw PMCEID/异构/热插拔/短读覆盖。 | `tests/test_pmu_diagnostics.c:108-160,237-569`；`tests/test_core_logic.c:967-1189`；`tests/test_target_arm64.sh:873-885,980-984,1059-1089,1531-1580` |

## 5. 建议清单（按优先级）

**P1（建议优先处理）**

1. **raw 可用性校验**：对内置 raw 事件检查 PMU sysfs/PMCEID（或目标实测白名单），不要以 open 成功作为可用；`--probe` 明确 raw open 不是实现证明；Kunpeng 920 的 L3D/LD/ST 需验证或移除/标注 uncore。
2. **收窄 `branches` 语义并补别名/raw**：描述写清 BR_RETIRED vs PC_WRITE_RETIRED；增加 `br-retired`/`pc-write-retired` raw 名称；接受 `branch-instructions` 并规范化重复；文档写内核版本/PMCEID 依赖。
3. **限制 raw config 到 16 位事件字段**：拒绝 >0xFFFF，或显式支持 config1；同步文档/测试；拒绝 standalone CHAIN 0x1E。
4. **改善自动 IPC 可用性/可观测性**：考虑按 CPU 打开或保留不可用列；自动失败至少告警一次；`--probe` 测 `cycles,instructions` 组和每 CPU class；hotplug 重建失败可重试。
5. **补“系统 IPC”定义**：所选 CPU、cycles 加权、包含 kernel/EL2、CPU_CYCLES WFI/频率实现依赖、VM guest/host、容器权限/namespace、大小核混合；字段/`--list` 链接该定义。
6. **收窄 cache 描述**：`cache-references`/`cache-misses` 明确 L1D accesses/refills；给出 generic↔raw 等价关系与 LLC 不在 core PMU 的说明。

**P2**

7. **权限文档精确化**：`perf_event_paranoid <= 0` 或 CAP_PERFMON/CAP_SYS_ADMIN；容器 init user namespace/seccomp；host-global paranoid。
8. **ABI 健壮性**：删除/修正 E2BIG 死分支、未使用 exclude 宏；加 `_Static_assert` 64 字节布局；注明 LE/ARM64 假设。
9. **文档措辞/诊断**：修正“new epoch”；增加短读/reset/time 回退的 `-d` 诊断；`read_all` 返回值检查。
10. **probe 元数据**：增加 instructions/pair/每 CPU/raw 支持信息；更新 schema/docs/tests。
11. **命名/别名**：在 `--list` JSON 增加 perf 别名/ARMv8 事件号字段；文本 footer 指向 `-f json`；`--list` 文本可加别名。
12. **测试**：mock 覆盖短读/nr 不匹配/reset/time 回退/EINTR；target 上与 `perf stat` 对照、multiplexing、异构、hotplug、raw 负例；`ARMSTAT_REQUIRE_PMU` 增加 instructions/IPC 数值检查。

## 6. 给 lead 的 5–8 条最重要结论

1. **P0 = 0**：`perf_event_open` 参数（`pid=-1,cpu=cpu_id`）、leader disabled + group ioctl、`read_format` 顺序、64 字节 VER0 布局、11 个 raw 事件号、缩放公式、累计 totals + aggregator delta、IPC 公式都正确；未发现默认指标错值/错误聚合。
2. **“系统 IPC”应定为 B**：它是所选 CPU 的 cycles 加权聚合（`ΣI/ΣC`），包含 kernel/EL2；不是全机墙钟、不是 user-only；`CPU_CYCLES` 在 WFI/WFE/变频下依实现；VM/容器/大小核/热插拔限制未写入文档。
3. **raw 事件号与 `mem-read/mem-write` 语义正确**：0x01/0x03/0x04/0x06/0x07/0x13/0x14/0x16/0x17/0x2A/0x2B 都是 ARMv8 PMUv3 架构 common event；`mem-read/write` 是退休 load/store 指令数，不是 bytes；`mem-access` 是操作数；cache 系列是 accesses/refills。问题在可用性/探测，不在事件号。
4. **raw 可用性是最大 P1**：Linux `arm_pmu` 对 `PERF_TYPE_RAW` 绕过 PMCEID；Kunpeng 920 公开表有 `BR_RETIRED`/`MEM_ACCESS`/L1I/L1D/L2D，但未列 `LD_RETIRED`/`ST_RETIRED`、`PC_WRITE_RETIRED`、`L3D_CACHE`（L3 在 uncore）；不支持的 raw 事件可静默 0/未定义却显示 valid，`--probe -p` 也可能报 `requested_open=yes`。
5. **`branches` 是 P1 语义/可用性问题**：它映射 `PERF_COUNT_HW_BRANCH_INSTRUCTIONS`；≤6.5 只映射 PC_WRITE_RETIRED（taken branches），6.6+ 在 PC_WRITE 不支持时回退 BR_RETIRED、6.12+ 才优先 BR_RETIRED，Kunpeng 920 老内核上可能直接 `ENOENT`；缺少 `branch-instructions` 别名，描述未收窄。
6. **raw config 64 位接受但内核只用 16 位**：`-p 0x10011` 实际是 0x11，应限制 0x0000–0xFFFF 或显式支持 config1；当前测试反而断言 64 位可用。
7. **自动 IPC 与 probe 偏乐观**：任一 CPU 打开失败即隐藏自动 IPC 且仅 `-d` 报告；`--probe` 只测首个所选 CPU 的 `cycles`（不测 instructions/其它 CPU/调度）；自动启动失败后不重试。显式 `-s ipc`/`-I` 保留不可用列并告警，是更稳定的数据源用法。
8. **文档/测试**：PMU 规则、缩放、诊断、open-only probe 与目标验证写得准确；缺 generic 映射表、CPU_CYCLES/KVM/容器/大小核、raw PMCEID 绕过；测试缺真实 PMU 数值、multiplexing、短读/回退、异构/热插拔覆盖。建议先修 P1-1/P1-2/P1-3 与 P1-4，再补 P1-5/P1-6 文档与 P2 测试。

## 附：外部核对资料（只读参考）

- Linux ARM64 PMU 映射：`drivers/perf/arm_pmuv3.c`（`armv8_pmuv3_perf_map`、`__armv8_pmuv3_map_event_id`、`__armv8_pmuv3_map_event`）：<https://github.com/torvalds/linux/blob/master/drivers/perf/arm_pmuv3.c>；v6.6/v6.11/v6.12 同名文件；v6.1 的 `arch/arm64/kernel/perf_event.c`：<https://github.com/torvalds/linux/blob/v6.1/arch/arm64/kernel/perf_event.c>。
- Linux ARM PMU raw 映射与 PMCEID 绕过：`drivers/perf/arm_pmu.c`（`armpmu_map_event`/`armpmu_map_raw_event`）：<https://github.com/torvalds/linux/blob/master/drivers/perf/arm_pmu.c>。
- Linux perf 权限、group read 与 attr 拷贝：`kernel/events/core.c`（`perf_allow_cpu`、`perf_read_group`、`perf_copy_attr`）：<https://github.com/torvalds/linux/blob/master/kernel/events/core.c>；事件号定义：`include/linux/perf/arm_pmuv3.h`：<https://github.com/torvalds/linux/blob/master/include/linux/perf/arm_pmuv3.h>。
- Kunpeng 920/hip08 perf 事件表：`tools/perf/pmu-events/arch/arm64/hisilicon/hip08/core-imp-def.json` 与 `uncore-l3c.json`：<https://github.com/torvalds/linux/tree/master/tools/perf/pmu-events/arch/arm64/hisilicon/hip08>。
- libpfm4 Kunpeng 920 事件表（公开事件清单，非 PMCEID 直接读数）：<https://sources.debian.org/src/libpfm4/4.13.0-1/lib/events/arm_hisilicon_kunpeng_events.h/>。
- `PERF_COUNT_HW_BRANCH_INSTRUCTIONS` 动态映射讨论：LKML 2022（<https://lkml.iu.edu/hypermail/linux/kernel/2208.2/01089.html>）与 2024 BR_RETIRED patch（<https://lkml.iu.edu/hypermail/linux/kernel/2409.0/09332.html>）。
