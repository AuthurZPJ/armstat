# armstat

<p align="center">
  <a href="README.md">English</a> | <b>简体中文</b>
</p>

`armstat` 是面向 ARM64 Linux 服务器的监控工具，风格接近 `turbostat`。
它观察 CPU 频率、Busy/Idle、空闲状态、功耗与能量、温度、PMU 计数和 IPC，
通过 Linux 的 `sysfs`、`procfs`、`hwmon` 与 `perf_event_open()` 采集数据，
输出带时间戳的文本、JSON、NDJSON 或 CSV，并提供绘图工具、JSON Schema、
结构化诊断、一键证据包以及可选的 MCP stdio 适配器。

首发目标平台为 **华为鲲鹏**。其他 ARM64 系统也可能提供兼容的基础指标。
每个鲲鹏型号在部署前都需要通过[目标机验收](docs/REFERENCE.zh-CN.md#arm64-目标机验收)；
容器测试不能单独证明硬件支持。

## 快速开始

在 ARM64 Linux 上使用 C 编译器和 `make` 构建，运行时需挂载 `/proc` 与 `/sys`：

```bash
make
./armstat --probe
./armstat -i 1 -n 5
./armstat -a -i 1 -n 5
./armstat -S -f json -o summary.json -i 1 -n 5
sudo make install
```

`--probe` 列出可用数据源；`--probe -f json` 以 JSON 对象输出 schema 2 报告。
`--list -f json` 输出 list v2 元数据（列组、字段、JSON 路径、可用性、PMU 事件、
notes）；`--bundle DIR` 输出完整证据目录。默认视图（无参数或 `-S`）输出常用
SUM 列；`-a`/`--with-cpu` 增加常用 CPU 列与行；`-s all` 选择完整基础视图。
PMU/IPC 通常需要
root 或宽松的 `/proc/sys/kernel/perf_event_paranoid` 设置。可选指标是否可用，
取决于服务器提供的接口及发现的传感器 label。

安装后可使用 `armstat`、`armstat-plot-summary`、`armstat-plot-cpu`、
`armstat-mcp`、`PREFIX/share/armstat/schemas` 下的 JSON Schema 以及
`man armstat`；绘图需 Python 3 与 matplotlib，采集器与 MCP 适配器不依赖第三方
Python 包。构建、安装、探测/列表与输出契约见[综合参考](docs/REFERENCE.zh-CN.md)。

## 如何读输出

常用列就是默认输出，不需要额外参数或后缀。人读顺序固定：

- **SUM 常用列**：`Freq`、`UncoreFreq`、`Busy%`、`IPC`、`Power`、
  `Temp0`...`Temp3`（已发现的传感器槽位）、`LPI-0`...`LPI-N`（已发现的
  cpuidle 状态，最多 8 个）。
- **CPU 常用列**（在 `CPU` 行标识之后）：`Pkg`、`Core`、`Node`、`Freq`、
  `Min`、`Max`、`Governor`、`Boost`、`Busy%`、`IPC`、`LPI-0`...`LPI-N`。

`IPC`、`UncoreFreq`、温度槽位与 LPI 状态仅在可用且已发现时出现。内置视图为：

| 模式 | 每个采样区间的行与列 |
|---|---|
| 默认或 `-S` | 一行 `SUM`，仅常用 SUM 列 |
| `-a`、`--with-cpu` | 常用 SUM 加每 CPU 常用行；无插槽行 |
| `-s cpu` | 仅 CPU 常用列与行，不带 SUM |
| `-s all` | 完整基础视图：插槽行，以及常用与非常用基础列 |
| 显式 `-s` | 仅请求的列组或字段；不自动加入常用默认列 |

选择 CPU 行的列组（`cpu`、`core`、`numa`、`freq`、`freq-config`、`idle`、
`idle-usage`、`pmu`、`sysstat`、`ipc`）会加入 CPU 行；`-S` 抑制 CPU/插槽行并
只保留汇总字段。`irq` 别名选择 `sysstat` 组。`cpu` 是仅 CPU 常用快捷（因此
`-S -s cpu` 没有汇总字段并启动报错）。`freq`、`idle`、`pmu`、`sysstat`、`ipc`
是这里需要特别说明的可启用 CPU 行的组：`-s freq` 输出 SUM 与 CPU 频率行；
`-s idle` 输出 SUM 与 CPU Busy/Idle/IOWait/LPI，以及汇总
`TotlBusy%`/`AnyBusyMin%`/`AnyBusyMax%` 边界；`-s ipc` 输出 SUM 与 CPU IPC
（使用 cycles/instructions 对，不带原始 PMU 列）；`-s pmu` 输出 SUM 与 CPU
原始 PMU；`-s sysstat`/`-s irq` 输出汇总 CtxSw/IRQs/SoftIRQs 与 CPU IRQ 行。
`power`、`temp`、`membw`、`energy` 仍仅输出汇总。`-s freq,idle` 因此会包含
CPU 行；可靠的窄汇总表使用 `-S -s freq`（通常小于 80 列，即使含 UncoreFreq）
或 `-S -s summary_freq_mhz,busy_percent`。`-S -s freq,idle` 也仅汇总，但会加入
三个忙碌边界列和每个已发现 LPI 状态的一列，因此只在 LPI 状态较少的平台上较窄。

汇总空闲边界与 CPU IRQ 都是非常用字段。`-s idle` 包含汇总
`TotlBusy%`/`AnyBusyMin%`/`AnyBusyMax%` 与 CPU Busy/Idle/IOWait/LPI 行；
`-S -s idle` 只保留汇总表。`-s sysstat`/`-s irq` 输出汇总
CtxSw/IRQs/SoftIRQs 与 CPU `IRQ` 行；`-S -s sysstat` 只输出汇总字段。精确的
CPU IRQ 字段用 `-s cpu_irq`（带 CPU 行）；`-s IRQ` 因组别名优先于标签而选择
`sysstat` 组。`-s all` 同时包含新的汇总字段与 CPU IRQ；默认和 `-a`/`--with-cpu`
不包含。

非常用列不在默认视图中，需显式选择：

- **SUM 非常用列**：`Idle%`、`IOWait%`、`TotlBusy%`、`AnyBusyMin%`、
  `AnyBusyMax%`、`Energy`（`-J` 也会加入常用视图）、`MemBW`、`CtxSw`、`IRQs`、
  `SoftIRQs`。
- **CPU 非常用列**：`LPI-0_usage`...`LPI-N_usage`、`Idle%`、`IOWait%`、`IRQ`
  （`cpu_irq`）。
- **插槽**：全部 6 个插槽层级字段（`Pkg`、`Freq`、`Busy%`、`Idle%`、`IOWait%`、
  `CPUs`）都是非常用列；用 `-s pkg`、`-s package`、精确插槽字段或 `-s all`
  请求插槽行。

`-S` 只输出汇总层级字段：`-S -a`（或 `-S --with-cpu`）仍输出常用 SUM 视图；
`-S -s freq`、`-S -s idle`、`-S -s ipc`、`-S -s sysstat`、`-S -s all` 只输出
各自的汇总字段，不带 CPU 或插槽行。若在 `-S` 下选择后没有任何汇总字段（例如 `-S -s cpu`、
`-S -s pkg`），会触发正常启动校验失败。

`-s all` 仍是完整基础视图（名称未改）：包含插槽行与全部非 opt-in 字段（含
非常用基础列、新的忙碌边界与 CPU IRQ），但绝不包含 `MemBW` 或原始 PMU 计数；
需要时用 `-s all,membw`、
`-s membw`（或 `mem`）、`-s mem_bw` 以及 `-p`/`-I` 请求。`-a` 的长选项是
`--with-cpu`；`--all` 不再接受，因此只有 `-s all` 表示完整基础选择。`-J` 把
`Energy` 加入常用视图：`-J`、`-J -a`、`-a -J` 与 `-s cpu -J` 都包含它，
`-H all -J` 只留下 `Energy`。

`-p` 追加请求的原始 PMU 计数；自定义列表同时包含字面名 `cycles` 与
`instructions` 时也会为所选视图计算 IPC，而 `-p cycles` 这类单项列表不会
（见 [PMU](docs/REFERENCE.zh-CN.md#pmu)）。`-I` 追加原始 cycles/instructions
与 IPC。没有显式 `-s` 时，`-p` 与 `-I` 保留常用 SUM 列，并在输出 CPU 行时包含
常用 CPU 列。`-P` 从常用视图隐藏 IPC，并与显式 PMU/IPC 请求冲突。

`-H` 从当前视图隐藏指定的列组或字段。顺序会影响结果：`-a -H all`、
`-J -H all`、`-s cpu -H all` 不选择任何字段，会触发正常启动校验
（`runtime.no_output_columns`），单独 `-H all` 也是如此。`-H all -a` 清除隐藏并
恢复常用视图；`-H all -J` 只剩 `Energy`；`-H all -I` 只剩 IPC 及其原始 PMU；
`-H all -p cycles` 只剩请求的原始 PMU。类似地，后出现的 `-a` 会清除此前的
`-H`（因此 `-a -H freq` 隐藏 Freq，而 `-H freq -a` 会重新显示它）；后出现的显式
`-s` 会恢复被隐藏的列组或字段。

常用字段在 `--list -f json` 中标记为 `common: true`；列组元数据还包含
`enables_cpu_rows`，第 2 条 note 说明列组到行的规则。完整注册表顺序与视图矩阵见
[字段选择契约](docs/REFERENCE.zh-CN.md#字段选择)。

周期采样的第一条结果在一个完整区间之后输出。`-n 1` 测量一个区间后退出，
`-n 0` 持续运行到收到中断。默认区间为一秒，接受 `0.000001`–`31536000` 秒。比率公式使用
实测窗口，它可能与请求的区间时长不同。

只输出 `SUM` 时，文本每个区间输出一行带时间的数据；其他视图按区间分块，
标明时间与实测时长。文本时间保留日期和时区，小数精简为毫秒。
表头带单位，例如选中该非常用字段时 `CtxSw[/int]` 表示本区间内的计数。
`-q` 只隐藏启动说明；
`--quiet-all` 还省略表头、时间和区间标记。能取得有效尺寸的交互式终端默认按
屏幕高度自动重复表头；
`-N N` 改为每 N 个样本重复，`-N 0` 关闭自动重复。重定向、管道或无法取得有效
尺寸的终端，默认只在启动和布局变化时打印表头，也可用 `-N N` 指定重复间隔。

**窄终端：** 默认列不会缩减。8 个已发现 LPI 状态时，默认 SUM 表约 163 列，
`-a`/`-s cpu` 约 185 列；已发现温度槽位可能进一步加宽。可靠的窄配方是
`-S -s freq`（通常小于 80 列，即使含 UncoreFreq）和
`-S -s summary_freq_mhz,busy_percent`。`-S -s freq,idle` 在平台 LPI 状态较少时
更实用；它会加入三个汇总忙碌边界列以及每个已发现 LPI 状态的一列，8 个状态时
会明显更宽。交互式 TTY
文本启用自动表头且表宽超过终端列数时，armstat 会向 stderr 输出一次提示
（`--diagnostics=json` 下为 `info` JSON 行），主建议为 `-S -s freq` 或
`-s`/`-H`；help 也提到 LPI 状态较少时可用 `-S -s freq,idle`。管道/重定向、
显式 `-N`、`--quiet-all` 不提示。`-S -s ...`、精确 ID 或 `-H` 可进一步减宽。

`SUM` 中的字段按各自规则汇总：

| 字段类别 | 含义 |
|---|---|
| 频率、Busy/Idle | 所选 CPU 有效值的平均 |
| LPI 状态 | 所选 CPU 对应状态的平均，要求每个 CPU 的值都有效 |
| PMU | 所选 CPU 的区间计数之和，要求所有 CPU 事件组都有效 |
| 系统计数器 | 全局区间计数 |
| 功耗、温度、内存带宽 | 平台数据源，各自保留传感器覆盖范围；汇总温度使用槽位 0–3 |

插槽（package）行在默认视图和 `-a` 中隐藏；使用 `-s pkg`（或 `package`）、
`-s pkg_freq_mhz` 等精确字段或 `-s all` 按需显示。全部插槽层级字段都是非常用列。
插槽行按物理 package ID 汇总所选 CPU。CPU 行使用真实 Linux CPU 编号，按编号
排序；package 拓扑仍可用于 CPU 身份识别与绘图分组。
完整文本格式、表头和行层级规则见[输出契约](docs/REFERENCE.zh-CN.md#输出契约)。

### 主要指标

| 字段 | 单位 | 选择方式 | 解读 |
|---|---|---|---|
| `Freq`、`UncoreFreq` | MHz | SUM 常用；CPU `Freq` 常用 | 当前频率采样；UncoreFreq 仅汇总 |
| `Min`、`Max`、`Governor`、`Boost` | MHz、文本、bool | CPU 常用 | 配置上下限、governor 与 boost |
| `Busy%`、`IPC` | %、instructions/cycle | 常用 | 利用率；IPC 为指令数除以周期数 |
| `Idle%`、`IOWait%` | % | 非常用：`-s idle` 或 `-s all`（仅汇总用 `-S`） | 区间利用率与 I/O 等待记账 |
| `TotlBusy%` | % | 非常用：`-s idle` 或 `-s all`（仅汇总用 `-S`） | 有效所选 CPU 的 `Busy%` 之和，范围 0..N*100（N 为有效所选 CPU 数）；turbostat `Totl%C0` 的软件近似 |
| `AnyBusyMin%`、`AnyBusyMax%` | % | 非常用：`-s idle` 或 `-s all` | 至少一个有效所选 CPU 忙碌的严格上下界：`max(有效所选 CPU Busy%)` 与 `min(100, TotlBusy%)`；ARM64 无精确 `Any%C0` 等价 |
| `LPI-N` | % | 已发现时为常用 | 状态 N 的 cpuidle 时间增量除以区间时长 |
| `LPI-N_usage` | /s | 非常用：`-s idle-usage` 或 `-s all` | 每 CPU 状态进入次数的区间增量/秒 |
| `Power` | mW | 常用 | package 传感器功耗 |
| `Energy` | J | 非常用；`-J` 加入常用视图 | 与功耗并列的区间能量估算 |
| `Temp0` ... `Temp3` | °C | 已发现时为常用 | 汇总传感器槽位 0–3 |
| `MemBW` | MiB/s | 显式启用：`-s membw`/`-s mem_bw` | 平台内存读取字节计数器的速率 |
| `CtxSw`、`IRQs`、`SoftIRQs`（汇总） | count/interval | 非常用：`-s sysstat` 或 `-s all` | 来自 `/proc/stat` 的汇总区间计数，不是每秒速率 |
| `IRQ`（每 CPU） | count/interval | 非常用：`-s sysstat`/`-s irq`、`-s cpu_irq` 或 `-s all` | 每 CPU `/proc/interrupts` 的区间增量；不同于汇总 `IRQs` |
| 原始 PMU | count/interval | 显式 `-p` 或 `-I` | 选中事件的区间增量；不在 `-s all` 中 |

`TotlBusy%` 是有效所选 CPU 的 `Busy%` 之和（0..N*100，N 为有效所选 CPU 数）。
`AnyBusyMin%` 是有效所选 CPU `Busy%` 的最大值，`AnyBusyMax%` 是
`min(100, TotlBusy%)`。至少一个有效所选 CPU 忙碌的时间占比位于这两个严格边界
之间。只有 `Busy%` 有效的 CPU 参与，没有任何有效 CPU 时三个字段都不可用。这些是由每 CPU `Busy%` 推导的软件估算，
不是硬件 C0。ARM64 没有 turbostat `Any%C0` 所用 Intel 包级
`MSR_PKG_ANY_CORE_C0_RES` 的通用等价物，因此 armstat 报告上下界，而不是伪造
单一精确 Any 值。

每 CPU `IRQ`（`cpu_irq`）不同于汇总 `IRQs`：它把该 CPU 的
`/proc/interrupts` 列在各中断行上求和并报告区间增量。汇总 `IRQs` 仍是全局
`/proc/stat` `intr` 增量，两者不保证相等。若 `/proc/interrupts` 不可读、缺少
所选 CPU 的列，或没有完整的每 CPU 计数行，受影响 CPU 的每 CPU IRQ 不可用；
启动和其他字段不受影响。

`Freq` 是瞬时采样值；`SUM` 和插槽行也只是当前 CPU 样本的平均，不是区间平均
频率或忙碌时的有效频率。显示小数位不代表传感器精度。完整的
[来源与公式](docs/REFERENCE.zh-CN.md#指标来源与计算)集中在综合参考中。

`Temp0`–`Temp3` 是汇总槽位 0–3（稳定 ID `temp_vdie0`–`temp_vdie3`）。运行时
文本表头使用已发现传感器的 label（清理并截断到 31 字节，缺省回退 `TempN`），
JSON/CSV key 仍为 `temp0`–`temp3`。温度只出现在汇总传感器槽位中，armstat
不提供逐 CPU 或逐核温度。详见
[传感器发现与缺失数据](docs/REFERENCE.zh-CN.md#传感器映射与缺失数据)。

### Busy/Idle 与 LPI

默认的 `--busy-source auto` 对所有 CPU 使用 `/proc/stat`，包括 `nohz_full`。
`Busy%` 是常用列，而 `Idle%`、`IOWait%`、`TotlBusy%`、`AnyBusyMin%`、
`AnyBusyMax%` 是非常用列（用 `-s idle` 或 `-s all` 选择；仅汇总时用
`-S -s idle`）。该路径把 iowait 计入 `Idle%`，因此
`Busy% = 100 - Idle%`，`IOWait%`
是补充拆分而不是第三个分桶；短区间受 `USER_HZ` 精度影响，建议约一秒区间。
`--busy-source schedstat` 用于诊断，不能使用时按 CPU 回退 procstat；运行时间
在上下文切换时结算，仍执行的时间可能遗漏，`task-clock` 是兼容别名。详见
[Busy/Idle 与 LPI](docs/REFERENCE.zh-CN.md#busyidle-与-lpi)。

每个 LPI 状态报告自己的 sysfs 区间统计，独立于 `Idle%` 和其他列；隐藏状态不
重新分配时间，默认无 `IdleGap` 列。cpuidle 在状态退出时结算，长时间空闲可能在
前几个窗口显示 0、退出后超过 100%，这些值会保留，软件记账不能证明硬件深度。
列只暴露状态 0–7；`--probe` 可命名最多 16 个已发现状态。不可用状态独立处理，
累计计数器恢复后需重建基线。文本/JSON/CSV 分别用 `-`、`null`、空单元格；没有
cpuidle 时 LPI 隐藏且 Busy/Idle 可用。初始化后若只剩 CPU 行标识而无数据列，
启动报错。


## 常用命令

```bash
armstat -n 1                           # 测量一个完整区间（常用 SUM）
armstat -D                              # 立即读取原始 proc/sysfs 快照
armstat -q -- sleep 2                    # 围绕命令执行测量一个区间
armstat --with-cpu -i 1 -n 10          # 常用 SUM 与 CPU 列/行（-a 别名）
armstat --with-cpu -c 0,1,4-7          # 所选 CPU 的常用 CPU 视图
armstat -s cpu                         # CPU 常用列/行，不带 SUM
armstat -s cpu,freq,idle                # 指定指标的 SUM 与 CPU 行
armstat -s freq,idle                    # SUM + CPU 频率/利用率/LPI 行
armstat -s idle                         # SUM 忙碌边界 + CPU Busy/Idle/IOWait/LPI
armstat -S -s idle                      # 汇总 Busy/Idle/IOWait + Totl/Any 边界
armstat -s sysstat                      # 汇总 CtxSw/IRQs/SoftIRQs + CPU IRQ 行
armstat -S -s sysstat                   # 仅汇总 CtxSw/IRQs/SoftIRQs
armstat -s cpu_irq                      # 仅每 CPU IRQ（CPU 行）
armstat -S -s freq                      # 窄汇总
armstat -S -s summary_freq_mhz,busy_percent  # 最小窄汇总
armstat -S -s freq,idle                 # 汇总；忙碌边界与 LPI 会增加列
armstat -s freq-config                 # CPU 频率上下限、governor、boost
armstat -s idle-usage                  # 每 CPU 空闲状态进入次数/秒
armstat -s all                         # 含插槽行的完整基础视图
armstat -s all,membw                   # 额外请求内存读取带宽
armstat -s pkg_freq_mhz                 # 仅插槽频率
armstat -s power,temp                   # 功耗与温度
armstat -s temp                         # 汇总温度槽位
armstat -H temp                         # 隐藏温度
armstat -H ipc                          # 不自动采集 IPC
armstat -P                             # 禁用 perf PMU 采集
armstat -s ipc                          # SUM 与 CPU IPC，明确报告采集问题
armstat -p cycles,instructions          # 原始计数 + 所选视图 IPC
armstat -I                             # 追加原始周期/指令与 IPC
armstat -J                             # 为常用视图追加 Energy
armstat -H all -J                      # 仅汇总 Energy
```

`--cpu` 过滤采样，包括 PMU 资源和由 CPU 数据计算的汇总值；平台传感器和全局
计数器仍保留各自范围。默认汇总基于所选 CPU，输出常用 CPU 行后仍保留，例如
`-a -c 0-3`（或 `--with-cpu -c 0-3`）；插槽行继续按显式选择输出。`-s cpu` 仍
仅输出 CPU 行；只需过滤后的汇总时使用 `-S --cpu ...`。

`freq`、`idle`、`pmu`、`sysstat`、`ipc` 选择时会加入 CPU 行（除非 `-S`）。
`freq` 选择当前频率/UncoreFreq，`freq-config` 选择 Min/Max/Governor/Boost，
`idle` 选择 LPI 驻留、Busy/Idle/IOWait 与汇总 Totl/Any 忙碌边界，`idle-usage`
选择每 CPU 状态进入速率，`sysstat` 选择汇总 CtxSw/IRQs/SoftIRQs 与每 CPU
`IRQ` 行；`power`、`temp`、`membw`、`energy` 仍仅输出汇总。没有显式 `-s` 时，
`-a`/`--with-cpu` 使用 CPU 常用列（包括 Min/Max/Governor/Boost 与
Pkg/Core/Node），省略插槽行、Idle%/IOWait%、忙碌边界、sysstat/CPU IRQ 与 LPI
usage；`-s all` 才补入这些基础列组。慢配置刷新按耗时预算共享 cpufreq 读取，失败/过期值不可用，
`-d` 报告刷新耗时、轮询时长与数据年龄。`MemBW` 通过 `-s membw`（或 `mem`）或
`-s mem_bw` 显式启用，可单独或组合；默认、`-S`、`-a`、`-s all` 均不启用。

列组名不区分大小写，优先于稳定 ID/别名；重名别名不展开行层级；选择 CPU 行的
列组（`cpu`、`core`、`numa`、`freq`、`freq-config`、`idle`、`idle-usage`、
`pmu`、`sysstat`、`ipc`）会加入 CPU 行，`-S` 抑制 CPU/插槽行并只保留汇总字段。显式
`-s` 取代常用默认；重复 `-s` 扩展白名单，后续 `-a`（或 `--with-cpu`）保持
既有动态扩展语义（例如 `-s mem_bw -a` 保留 `mem_bw` 并加入动态列，而不是切换
到常用 `-a` 视图）。`-a -s cpu` 使用 CPU 快捷视图；`-s cpu -a` 保持扩展动态
视图。`-s`/`-H` 的白名单、并集、显式恢复、行层级、`-H` 排除及启动错误规则见
[字段选择契约](docs/REFERENCE.zh-CN.md#字段选择)。单独 `-s cpu` 提供 CPU 常用
列且不带 SUM；独立 `-p`、`-I`、`-J` 保留所需汇总列。

`armstat --list` 列出字段 ID、层级、单位、文本标签、JSON key、列组、common
标记、`enables_cpu_rows` 组元数据和 PMU 名称；文本每行带 `groups=` 列，footer
说明列组到行的规则及 `-s all` 例外；完整元数据用 `-f json`。`--list -f json`
以 `list_schema_version: 2` 输出列组对象（角色、`enables_cpu_rows` 与 opt-in
策略）、字段元数据（`json_path`、`description`、`availability`、`common`、
`groups`）、PMU 事件描述/单位/JSON 路径以及 9 条 `notes`（含常用视图与组行
规则）。注册表当前有 62 个字段（35 个常用）：插槽 6、汇总 27（17 常用 +
10 非常用）、CPU 29（18 常用 + 11 非常用）；另有 16 个列组、17 个内置 PMU
事件与 9 条 notes。选择 CPU 行的列组（`cpu`、`core`、`numa`、`freq`、
`freq-config`、`idle`、`idle-usage`、`pmu`、`sysstat`、`ipc`）的
`enables_cpu_rows` 为 true；`power`、`temp`、`membw`、`energy`、`package`、
`all` 为 false。字段按 package、summary、CPU 顺序输出，每个层级内常用列在
非常用列之前。P1 字段是 interval v9 的增量属性：interval schema 在不提升版本
的情况下重新生成，list schema 仍为 v2。脚本中优先使用稳定字段 ID；`--help` 列出完整选项并概括常用视图、组行规则（含
`sysstat`/`irq` 与 CPU IRQ）、非常用忙碌边界与 CPU IRQ、`-s all` 例外、`-p`
成对 IPC 行为、旧 `--all` 迁移与窄终端配方（`-S -s freq`，或 LPI 状态较少时的
`-S -s freq,idle`，或 `-s`/`-H`）。完整 v2 元数据契约见
[探测与列表契约](docs/REFERENCE.zh-CN.md#探测与列表契约)。

### 命令模式与原始快照

`armstat [选项] -- command [参数...]` 围绕命令执行测量一个区间，包含采集、启动
和等待开销。统计覆盖所选 CPU 与平台来源，不限于命令的进程，默认写到 stderr，
命令保留 stdout 和 stderr；使用 `-f json`、`ndjson` 或 `csv` 时应配合
`-o FILE`，否则统计与子进程 stderr 混流。显式 `-i`、`-n`、`-D`、`--probe`
或 `-l` 不能与命令模式组合。

初始化失败（包括初始化期间收到停止请求）时不执行命令并报告中断；命令失败时
仍输出统计，并返回命令退出码：找不到 127，其他 exec 失败 126，信号终止 128
加信号编号；监控或输出失败返回 1。INT、TERM、QUIT 转发给命令进程组；HUP 仅在
双方均未继承 SIG_IGN 时转发（例如 `nohup` 下保留忽略）。前台终端访问和 shell
作业控制保留。命令模式拒绝 `-o -` 以及解析到 stdout 的路径（`/dev/stdout`、
`/dev/fd/1`、`/proc/self/fd/1`）；省略 `-o`（统计到 stderr）或使用 `-o FILE`。

`-D`/`--Dump` 不等待区间，立即输出带单位的累计计数器和当前传感器诊断文本，
不计算增量或利用率。`-c` 限定 CPU，视图/字段选择不限制快照；其温度段打印
`temperature_policy`，存在传感器时输出 `Slot Label Temperature[mC] Source`
表。它不能与命令、显式 `-i`/`-n`、`--probe`、`-l`、非文本格式或显式 PMU/IPC
请求组合；`-q` 和 `-N` 不改变诊断正文。详见
[输出契约](docs/REFERENCE.zh-CN.md#输出契约)。


### 无人值守采集与信号

区间模式优雅处理 INT、TERM、HUP 和 QUIT。即使非交互后台 shell 忽略这些信号，
INT、TERM、QUIT 仍会停止采集；继承的 HUP 忽略状态会保留，供 `nohup` 风格运行
使用。停止请求打断等待；若采集或输出已开始，先完成当前区间，再刷新已完成输出
并闭合 JSON 数组。NDJSON 与 CSV 只保留完整刷新记录（CSV 可为空）。无界采集
（`-n 0`）停止后以 0 退出；有界采集（`-n N`）在 N 个区间前被中断时也以 0 退出，
写入已完成样本并在 stderr 报告：

```text
armstat: interrupted by SIGTERM after 2 of 5 requested intervals
```

计数可以为 0（此时 JSON 为 `[]`）；要求有界采集完整结束的脚本应检查该诊断或
样本数。`-o -` 把统计或
发现元数据写到 stdout；命令模式拒绝它及 stdout 别名。详见
[信号与部分采集](docs/REFERENCE.zh-CN.md#信号与部分采集)。


### 从 turbostat 迁移

规范选项为 `-a`/`--with-cpu`、`-n`/`--num_iterations`、
`-N`/`--header_iterations`、`-S`/`--Summary`、`-J`/`--Joules`、`-o`/`--out`
和 `-D`/`--Dump`。长选项区分大小写，旧拼写、旧 `--all`（改用
`-a`/`--with-cpu`，或完整基础视图 `-s all`）和 `-O` 不再接受。
`-P`/`--no-perf` 禁用 PMU 采集及 `--probe` 的 perf 探测，与显式 PMU/IPC 请求
冲突；探测只用 `--probe`。Busy/Idle 来源选择规则保持不变。

armstat 保留自己的列组、格式和默认一秒区间，并非完全兼容的替代品。`-s all`
仍是完整基础选择（插槽行与全部非 opt-in 字段；MemBW 与 raw PMU 仍为 opt-in）。
`freq`、`idle`、`pmu`、`sysstat`、`ipc` 组选择 CPU 行，除非使用 `-S`；窄
汇总表使用 `-S -s freq`，`-p cycles,instructions` 会同时计算 IPC（单独的
`-p cycles` 不会）。相近字段应按以下口径解读：

| turbostat 概念 | armstat 含义 |
|---|---|
| `Avg_MHz` / `Bzy_MHz` | `Freq` 是当前 sysfs 采样值，不是区间平均或忙时频率 |
| 硬件 C0 `Busy%` | 默认 `Busy%` 来自软件 `/proc/stat` 记账 |
| `Totl%C0` | `TotlBusy%` 对有效所选 CPU 的 `Busy%` 求和；软件近似，不是包级 MSR |
| `Any%C0` | ARM64 无 Intel 包级 `MSR_PKG_ANY_CORE_C0_RES` 的通用等价物；armstat 报告严格 `AnyBusyMin%`/`AnyBusyMax%` 边界，不是精确硬件 Any |
| `IRQ` | 汇总 `IRQs` 是全局 `/proc/stat` `intr` 增量；每 CPU `IRQ`（`cpu_irq`）对 `/proc/interrupts` 每 CPU 列求和，是不同测量 |
| 空闲驻留 | `LPI-N` 是独立 cpuidle 区间统计，合计无需等于 `Idle%` |
| 功率 W / 能量 J | `Power` 使用 mW；`-J` 在功耗旁增加估算的区间 `Energy[J]` |

### PMU

```bash
armstat -p cycles,instructions   # 原始 cycles/instructions + IPC
armstat -p cycles                # 仅原始 cycles（无 IPC）
armstat -p cache-misses,branches
armstat -p 0x11
```

常用默认视图（无参数、`-S`、`-a`、`-s all` 和 `-s cpu`）尝试用
`cycles,instructions` 提供 IPC；自动 IPC 不增加原始计数列或 CPU 行（所选 N 个
CPU 需要 2N 个 perf 描述符）。任一 CPU 事件组初始化失败时隐藏自动 IPC 并关闭
计数器；除 `-d` 外不报诊断。`-H ipc` 关闭自动采集并隐藏 IPC 列；其他 `-s`
白名单仅明确选择 IPC 时采集。`-P` 禁用 perf 采集并与显式 PMU/IPC 请求冲突。
每 CPU `IRQ` 不是 PMU 事件：它来自 `/proc/interrupts`，不使用 perf 描述符。

`-p` 选择原始事件并把原始 PMU 列追加到所选视图。自定义列表同时包含字面名
`cycles` 与 `instructions`（逗号分隔，逗号两侧允许空格）时，还会为所选汇总和
CPU 范围显示 IPC；请求的原始 cycles/instructions 列照常显示，不追加额外事件
也不启动自动 PMU 探测。因此 `-p cycles,instructions` 同时显示原始计数与 IPC。
缺少其中之一（`-p cycles`、
`-p instructions` 或 `-p 0x11,instructions`）不计算 IPC；需要时加 `-I` 或显式
选择 IPC，由它补齐缺失基线事件。`-I` 追加原始 cycles/instructions 与 IPC。
没有显式 `-s` 时，`-p` 与 `-I` 保留常用 SUM 列并包含常用 CPU 行（除非 `-S`
抑制 CPU 行），因此 `-p cycles` 显示原始 cycles 加常用 SUM/CPU 列但不含 IPC，
而 `-p cycles,instructions` 还含 IPC。`-s ipc` 选择 SUM 与 CPU IPC（不带原始
计数）；`-s cpu_ipc` 选择 CPU IPC。`-H all` 下只保留显式请求字段：
`-H all -J` 仅 Energy、`-H all -I` 仅 IPC 与原始 PMU、`-H all -p cycles` 仅
原始 cycles。自定义 `-p` 列表的 PMU 初始化失败时仍按显式 `-p` 诊断，所选
原始/IPC 列保留为不可用；之后无效读取同样将 IPC 保留为 `-`、`null` 或空
单元格，维持 CSV 布局。

原始事件要求 `0x`/`0X` 后跟不超过 64 位的十六进制数；未知/重复名称和超过 16
个事件的列表被拒绝，已知事件打不开仍显示不可用。`mem-read`/`mem-write` 统计
退休加载/存储次数而非字节；可选事件依赖具体 CPU。事件组打开成功但从不被调度
（请求超过 PMU 实现或被其他 perf 用户阻塞）时，armstat 在同一条件的连续两个
未调度区间后告警，每个 episode 一次；全 CPU 与部分 CPU 诊断独立。显式请求即使
无 `-d` 也告警；自动 IPC 仅在 `-d` 下告警；基线读取不参与分类。显式失败给出
可能原因（perf 权限、描述符上限、CPU/事件不可用、事件不支持）；自动 IPC 仅在
`-d` 下报告。完整语义见 [PMU 参考](docs/REFERENCE.zh-CN.md#pmu)。

## 导出与绘图

```bash
armstat -S -f json -o summary.json -i 1 -n 60
armstat -S -f ndjson -o summary.ndjson -i 1
armstat -a -f csv -o cpus.csv -i 1 -n 60
armstat-plot-summary summary.json --preset freq
armstat-plot-cpu cpus.csv --preset busy --top 8
armstat-plot-cpu cpus.csv --group-by node --y busy
armstat-plot-summary before.json after.json --preset freq \
  --label before --label after
armstat-plot-cpu before.csv after.csv --y busy --cpu-filter 0-3 \
  --start-time 2026-03-28T10:40:00+08:00 \
  --end-time 2026-03-28T10:45:00+08:00
```

`-o`/`--out` 把统计写入文件。JSON 是区间对象数组；NDJSON 每行一个完整对象并
刷新，适合长期采集/实时读取；CSV 按作用域输出汇总、插槽、CPU 或混合行。三者
都含 `schema_version=9`、区间编号、实测时长和时间戳；绘图加载器只接受第 9 版。
`-o -` 写到 stdout，命令模式会拒绝它和 stdout 别名。默认 JSON 仅 `summary`，
按注册表顺序输出常用 SUM 字段（`freq`、`uncore_freq`、`busy_percent`、`ipc`、
`power`、`temp0`...`temp3`、`lpi0`...`lpi7`，按可用性出现）；默认 CSV 为
`Scope=SUM` 并使用相同字段。`-a` 增加含常用 CPU 字段的 `cpus`；插槽行需显式
选择或 `-s all`。默认 JSON/CSV 不含 `idle_percent`、`iowait_percent`、
`total_busy_percent`、`any_busy_min_percent`、`any_busy_max_percent`、`energy`、
`ctx_switches`、`interrupts`、`soft_interrupts`、`mem_bw`、CPU 的
`lpi*_usage`、CPU `idle_percent`/`iowait_percent` 以及 CPU `irq`；这些需显式
选择（`-J` 加入 Energy，`-s idle` 加入忙碌边界，`-s sysstat` 加入汇总计数与
CPU IRQ）。

CSV 要求固定列布局：能力变化改变列时，在写入该区间前停止并返回非零；请重启
CSV 或改用 JSON/NDJSON。已有输出只在初始化与基线采集成功后打开，后续失败保留
已写前缀；新采集覆盖目标文件。

绘图加载器按内容识别 JSON 数组和 NDJSON。`--recover-tail` 丢弃一条末尾无换行
的不完整记录并在 stderr 报告（JSON/CSV 拒绝该选项）；完整坏记录和更早损坏仍
报错。`--sample-range START:END` 限制保留样本；`--cpu-filter` 同时限制 CPU
序列。对单个输入可用 `--list-fields`（CPU 图还可用 `--list-cpus`）查看可用
曲线。多个输入叠加对比；`--label` 每个输入一次（缺省为文件 stem，重名自动
编号）。`--start-time`/`--end-time` 在 `--sample-range` 之后按闭区间墙钟窗口
过滤（ISO 8601 带偏移或本地 naive 时间，或 Unix 秒）；汇总对比要求解析出的
字段或预设一致，CPU 对比叠加 `--cpu-filter` 后 CPU 交集。`--group-by`/`--top`
仅支持单输入；对比文件名以 `compare__` 开头，单输入未给 `--label` 时保留原有
输出名和图例。大图保留峰谷和缺失边界；排名/平滑使用全部所选样本。绘图预设
按导出中实际存在的字段解析：`freq`、`power`、`temp`、`power-temp` 在相应来源
存在时可直接使用默认常用导出；汇总 `idle-lpi` 需要 `Idle%` 与已导出的 LPI
状态字段，汇总 `sysstat` 需要 `CtxSw`/`IRQs`/`SoftIRQs`，因此应使用
`-s idle`、`-s sysstat`（或
`-s all`；若 `sysstat` 图需要 MemBW 则用 `-s all,membw`）采集。新增的每 CPU
IRQ 与忙碌边界字段不改变绘图预设：汇总 `sysstat` 预设仍使用汇总
CtxSw/IRQs/SoftIRQs（导出含 MemBW 时一并使用），不要求 CPU IRQ。CPU 的
`idle`/`iowait` 预设需要 CPU 的 idle 字段，例如 `-s cpu,idle` 或 `-s all`；
`freq`、`busy`、`ipc` 可直接使用 `-a` 常用 CPU 行。`--list-fields` 可查看导出
实际包含的字段。详见
[导出画图](docs/REFERENCE.zh-CN.md#导出画图)与
[多采集对比与墙钟时间窗](docs/REFERENCE.zh-CN.md#多采集对比与墙钟时间窗)。
源码入口为 `scripts/plot_sum.py`、`scripts/plot_cpu.py`。

### 证据包与自动化采集

机器可读契约及验证方式见 [schemas/README.md](schemas/README.md)：五个 Draft
2020-12 schema 位于 [schemas/](schemas/)，覆盖 list v2、interval v9、probe v2、
diagnostics v1 与证据包 manifest v1；安装后在
`PREFIX/share/armstat/schemas`。`make schemas` 从 `--list -f json` 重新生成，
`make schema-check`（`make test` 也会运行）校验已签入文件。

`armstat --list -f json` 是静态元数据（list v2）：`groups` 对象含
`name`/`aliases`/`description`/`field_group`/`row_group`/`enables_cpu_rows`/
`included_in_all`/`opt_in`；`fields` 含 `id`/`scope`/`type`/`unit`/`label`/
`json_key`/`json_path`/`description`/`availability`/`common`/`groups`；
`pmu_events` 含 `name`/`description`/`unit`/`json_paths`；`notes` 汇总选择、
可用性、PMU/CSV 路径、常用视图规则和 schema 约定。字段按 package、summary、
CPU 顺序输出，每个层级内常用列在非常用列之前。`--list` 不探测平台；实时能力
用 `--probe`。

结构化诊断与完整性检查：

```bash
armstat --diagnostics=json --require-complete -S -f json \
  -o capture.json -i 1 -n 5
```

`--diagnostics=json`（或 `--diagnostics json`）向 stderr 写 JSON Lines：
`diagnostic_schema_version: 1`，包括 `error`（`code`、`message`、`next`）、
`warning`（`code`、`message`）、`info`/`debug`（仅 `message`，debug 需 `-d`）
以及最终 `result`（`status`、`exit_code`、`mode`、区间计数、`complete`、
`interrupted_by`）。stdout 仍是正常数据流；`--help`、`--version` 与 `--list`
也输出 result，CLI 解析错误经预扫描在 JSON 模式下仍输出 JSON。启用
`--require-complete` 时，有界区间采集或 bundle 在 `-n N` 前被中断会输出
`runtime.incomplete_capture` 并以 1 退出（默认以 0 退出），部分样本仍有效。
命令模式子进程 stderr 不被包装，可能与 JSON Lines 交错；请使用 `-o FILE`。
详见[结构化诊断](docs/REFERENCE.zh-CN.md#结构化诊断)。

一键证据包：

```bash
armstat --bundle evidence -a -f ndjson -i 1 -n 300
```

`--bundle DIR` 写入新目录（拒绝已存在目录且绝不覆盖），包含采集文件（默认
`capture.ndjson`，显式 `-f` 可选 `capture.json`/`capture.csv`/`capture.txt`）、
`probe.json`（probe schema 2）、`fields.json`（list schema 2）、`version.txt`
与 `manifest.json`（manifest schema 1）。它仅用于区间采集，与 `-o`、`--probe`、
`--list`、`-D` 及命令模式冲突。probe 侧车由 fork 的 armstat probe 子进程按相同
权限及 CPU/Busy 来源/PMU/IPC 选择生成；它是 open-only 的，调度与每 CPU 可用性
需在采集中确认。probe/fields/version 失败会移除新建目录；之后的初始化或采集
失败保留目录并写入 error/interrupted manifest。采集遵循与其他区间输出相同的
视图规则：没有选择时仅含常用 SUM 列；需要 CPU 或非常用数据时加 `-a`、`-s ...`
或 `-s all`，`fields.json` 含每个字段的 `common` 标记与全部 62 个注册表条目。
`-s all` bundle 包含汇总忙碌边界与 CPU IRQ；`-s idle` 与 `-s sysstat` 可按需
选择采集。`--require-complete`
适用于有界 bundle（`-n N`）；`-n 0` 仍可用于无界采集。manifest 字段与生命周期见
[证据包](docs/REFERENCE.zh-CN.md#证据包与自动化采集)。

仍支持在分开的运行中手工收集侧车，并使用相同权限及显式 PMU/IPC 选择：

```bash
armstat --probe -f json -o probe.json      # probe_schema_version 2
armstat --list -f json -o fields.json      # list_schema_version 2
armstat -v > armstat-version.txt
armstat -a -f ndjson -o capture.ndjson -i 1 -n 300
```

probe/list 只描述某一时刻，不内嵌于采集；请与采集同放，不要把探测当作调度或
每 CPU 可用的证明。

MCP 适配器（`armstat-mcp`，由 `scripts/armstat_mcp.py` 安装）在 stdio 上使用按行
分隔的 JSON-RPC 2.0，提供 `armstat_list`、`armstat_probe`、`armstat_capture`
与 `armstat_bundle`。可执行文件按 `--armstat`、`ARMSTAT_BIN`、`PATH` 顺序解析；
`armstat-mcp --self-test` 运行基于 mock 的密封自检。capture 与 bundle 工具要求
有界 `iterations`（1–3600），强制 `--diagnostics=json`、`--require-complete`，
并执行超时限制；失败返回结构化错误（`isError: true`）而非伪数据。
`armstat_bundle` 要求新目录。capture 与 bundle 调用遵循相同选择规则：没有
选择参数时仅采集常用 SUM 列；传 `show` 列组或字段（例如 `show: "cpu"` 取 CPU
常用行，`show: "all"` 取完整基础视图）、`hide`、`pmu_events` 或 `ipc` 可改变
选择。`armstat_list` 返回带 `common` 标记、`enables_cpu_rows` 组元数据与人读
顺序字段元数据的 v2 注册表。`armstat_capture` 或 `armstat_bundle` 的
`pmu_events` 同时包含 `cycles` 与 `instructions` 时同样返回 IPC；其他自定义
列表除非请求 `ipc`，不会自动包含 IPC。它仅本地使用，不提供 command 模式工具；在
非 ARM 主机上 `armstat_list` 仍可用，probe/capture 返回结构化错误。客户端配置
示例：

```json
{"mcpServers":{"armstat":{"command":"armstat-mcp","args":["--armstat","/usr/bin/armstat"]}}}
```

工具参数、限制与错误码见 [MCP 适配器](docs/REFERENCE.zh-CN.md#mcp-适配器)。

自动化边界：有界采集在 `-n` 前中断默认以 0 退出并保留有效部分数据（需要失败时
用 `--require-complete`）；`-n 0` 没有有限目标；命令模式子进程 stderr 不属于
诊断流；bundle 的 probe 是 open-only 的 fork 子进程；MCP 超时/失败可能留下不完整
bundle 目录，重试前应移除。离线对比采集可向绘图脚本传多个输入，配合 `--label`
与可选 `--start-time`/`--end-time`。

## 平台限制与排查

### 范围边界

armstat 是面向 ARM64 Linux 服务器的区间采样工具。它报告 Linux
sysfs/procfs/hwmon/perf 数据源，不替代 cpupower（频率与 governor 策略管理）、
lm-sensors（完整传感器发现与配置）或 perf（任意事件跟踪与调用栈）。它不是
守护进程、远程采集器、时序数据库或 Web 仪表盘，也不提供逐核功耗或温度。
虚拟机/容器运行和主机结构测试只验证契约与可移植性；每个目标型号仍需确认
实际遥测结果。详见[范围边界](docs/REFERENCE.zh-CN.md#范围边界)。

功耗要求恰好一个 `power_meter/power1_average` 数据源，内存带宽要求恰好一个
`mem_bytes_read` 数据源；歧义时指标不可用并由 `--probe` 报告。Uncore devfreq
同样要求唯一来源。

温度发现始终使用带 label 的传感器，不依赖 NUMA：按数字顺序扫描
`thermal_zoneN/temp`、再扫描 `hwmonN/tempM_input`，填充槽位 0–15；重复 label
追加 `#2`、`#3`。槽位 0–3 对应汇总 `temp_vdie0`–`temp_vdie3` / JSON
`temp0`–`temp3`；文本表头使用已发现 label（清理、截断到 31 字节、回退
`TempN`、重名追加后缀）。缺失槽位隐藏；CPU 行不含温度；负温度保留；不提供
逐核功耗/温度。原 `ARMSTAT_TEMP_POLICY` 覆盖及 legacy 模式/策略已移除，设置它
不再改变发现。详见
[传感器映射与缺失数据](docs/REFERENCE.zh-CN.md#传感器映射与缺失数据)。

编译表示范围不含 1023 以上 CPU ID；工具会告警并采样可表示的在线 CPU。没有
专门的核心聚合行。CPU 热插拔会重建相关状态，并在重新建立基线后恢复输出。
每 CPU `IRQ` 依赖 `/proc/interrupts`：若该文件不可读、缺少所选 CPU 的列，或没有
完整的每 CPU 计数行，只有受影响 CPU 的每 CPU IRQ 不可用；汇总 `IRQs`
（`/proc/stat`）与其他字段不受影响。

数据缺失或异常时，先检查：

```bash
armstat --probe
armstat --list
armstat -d -i 1 -n 2
```

`--probe` 报告平台身份、拓扑、候选来源、温度策略与传感器、cpufreq 可用性、
Busy/Idle 策略、空闲状态名与 open-only PMU 结果。文本以 `armstat probe` 和
`probe_schema_version: 2` 开头；`-f json` 输出含身份/拓扑标量（含
`nohz_full_cpus`）及 CPU、idle、busy-source、cpufreq、uncore、power、
temperature、memory-bandwidth、PMU 对象的 JSON。它只在首个所选 CPU 上检查
`cycles` 和显式请求事件组，不验证调度或每 CPU 可用性；当前 `Freq` 只读
`cpuinfo_cur_freq`，`scaling_cur_freq` 仅报告可用性。`--list` 以文本或 list v2
JSON（`list_schema_version: 2`）报告静态注册表。发现独立于 `-s`/`-H`（显式
PMU/IPC 请求仍可能增加 requested events 探测）。

`--probe` 不能与 `-i`、`-n`、`-N`、`-J`、`-l`、`-D`、命令模式或非 text/json
格式组合；`-P` 跳过 perf 探测但与显式 PMU/IPC 请求冲突。`-c`、`-B`、`-d`、
`-o` 仍可用。`--list` 接受 text/json 与 `-o`，忽略测量/视图选项，并与
`--probe` 和非 text/json 格式冲突。完整字段表、schema 移除说明与错误规则见
[探测与列表契约](docs/REFERENCE.zh-CN.md#探测与列表契约)。

## 开发与文档

```bash
make test
make debug-test
make analyze
make target-test    # ARM64 Linux 运行检查
```

目标机验收覆盖 probe/list v2 常用元数据与字段顺序、组 `enables_cpu_rows` 与
footer 元数据、`--help` 文案、`--with-cpu` 接受与 `--all` 拒绝、默认与
`-a` 常用字段集、`-s ipc` 等组行选择（CPU IPC 行、无原始 PMU 列）、
`-s sysstat` 的汇总计数与 CPU IRQ、62 字段注册表与忙碌边界/CPU IRQ 语义、
温度传感器、raw dump 行、requested events 探测、输出/元数据中不含
`cpu.temp`/`cpu_temp_c`、`-o -`、信号、有界部分采集、信号忽略状态、结构化
诊断与 result、`--require-complete`、完整证据包与 manifest 及资源预算；见
[ARM64 目标机验收](docs/REFERENCE.zh-CN.md#arm64-目标机验收)。

非 ARM 主机可用隔离构建运行 host 检查
（`make O=/tmp/armstat-build test`），其中也会运行 MCP 自检与 schema 检查；
目标机验收、NDJSON runtime 与真实 MCP probe/capture/bundle 数据需要 ARM64
Linux，绘图与终端检查（含窄终端宽度提示测试）依赖 matplotlib 与可用 PTY。见
[构建与验证](docs/REFERENCE.zh-CN.md#构建与验证)。

- [综合参考](docs/REFERENCE.zh-CN.md)：架构、公式、导出、绘图、诊断、证据包、
  JSON Schema、MCP、构建、安装与目标机验收。
- [schemas/README.md](schemas/README.md)：Schema 验证示例与限制。
- `man armstat`；源码目录 `AGENTS.md` 提供维护规则。

项目采用 GPL-2.0 许可证，完整文本见 [COPYING](COPYING)。
