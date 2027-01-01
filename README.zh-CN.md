# armstat

<p align="center">
  <a href="README.md">English</a> | <b>简体中文</b>
</p>

`armstat` 是面向 ARM64 Linux 服务器的监控工具，风格接近 `turbostat`。
它观察 CPU 频率、Busy/Idle、空闲状态、功耗、温度、PMU 计数和 IPC，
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
./armstat --with-cpu -i 1 -n 5
./armstat -a -i 1 -n 5
./armstat -S -f json -o summary.json -i 1 -n 5
sudo make install
```

`--probe` 列出可用数据源；`--probe -f json` 以 JSON 对象输出 schema 2 报告。
`--list -f json` 输出 list v2 元数据（列组、字段、JSON 路径、可用性、PMU 事件、
notes）；`--bundle DIR` 输出完整证据目录。默认视图（无参数或 `-S`）输出常用
SUM 列；`--with-cpu` 增加常用 CPU 列与行；`-a`/`--all`（与 `-s all` 相同）
选择全部 80 个注册字段并输出插槽行与 CPU 行；原始 PMU 仍通过
`-p`/`-I` 或 `-s pmu` 显式选择。PMU/IPC 通常需要
root 或宽松的 `/proc/sys/kernel/perf_event_paranoid` 设置。可选指标是否可用，
取决于服务器提供的接口及发现的传感器 label。

安装后可使用 `armstat`、`armstat-plot`（子命令 `summary`、`cpu`、`report`）、
`armstat-mcp`、`PREFIX/share/armstat/schemas` 下的 JSON Schema 以及 `man armstat`；绘图需 Python 3
与 matplotlib，采集器与 MCP 适配器不依赖第三方 Python 包。构建、安装、探测/列表与
输出契约见[综合参考](docs/REFERENCE.zh-CN.md)。

## 如何读输出

常用列就是默认输出，不需要额外参数或后缀。人读顺序固定：

- **SUM 常用列**：`Freq`、`Uncore00`...`Uncore03`、`Busy%`、`IPC`、
  `power1`...`power6`（已发现的功耗表计槽位；有 `power1_label` 时文本表头使用该
  label，JSON/CSV key 为 `power00`...`power05`，最多 6 个）、`temp1`...`temp16`
  （已发现的温度传感器 label；文本表头优先使用已发现 label，缺省回退
  `temp1`...`temp16`，JSON/CSV key 为 `temp0`...`temp15`，最多 16 个）、
  `LPI-0`...`LPI-N`（已发现的 cpuidle 状态，最多 8 个）。
- **CPU 常用列**（在 `CPU` 行标识之后）：`Pkg`、`Core`、`Node`、`Freq`、
  `Min`、`Max`、`Governor`、`Boost`、`Busy%`、`IPC`、`LPI-0`...`LPI-N`。

`IPC`、`Uncore00`...`Uncore03`、功耗表计槽位、温度槽位与 LPI 状态仅在可用且已
发现时出现；未发现的 uncore UID、功耗表计槽位或温度槽位隐藏。内置视图为：

| 模式 | 每个采样区间的行与列 |
|---|---|
| 默认 | 一行 `SUM`，静态 37 个常用 SUM 字段；运行时只显示已发现来源（约 21 + 已发现温度传感器数；无温度传感器时回到 21 个基础列） |
| `-S`、`--summary` | 仅汇总；默认等于常用 SUM 视图 |
| `--with-cpu` | 无显式 `-s`：37 个常用 SUM 字段加 18 个常用 CPU 字段/行，无插槽行；有显式 `-s`：所选字段加 18 个常用 CPU 字段/行（不加常用 SUM），插槽行按所选字段输出 |
| `-s cpu` | 仅 CPU 常用快捷：18 个常用 CPU 字段/行，不带 SUM |
| `-a`、`--all`、`-s all` | 完整视图：全部 80 个注册字段，加插槽行与 CPU 行；原始 PMU 仍需显式选择 |
| `-s ...` | 声明的列组/字段并集；不自动加入常用默认列；`-H` 最后减法 |
| `-S -a`、`-S --all`、`-S -s all` | 仅汇总的完整视图：全部 45 个汇总字段（37 常用 + 8 非常用），无 CPU/插槽行 |

`Uncore00`–`Uncore03` 是仅汇总的当前频率点采样（MHz），对应 ACPI `HISI04F1`
devfreq UID 00–03（`/sys/class/devfreq/HISI04F1:00`–`:03/cur_freq`）。名称包含
`uncore`、`interconnect`、`fabric`、`noc`、`cci`、`ccn` 或 `cmn` 的旧式 devfreq
设备会回退填充剩余 UID 槽位；最多 4 个 UID 字段，更多匹配设备只出现在 `--probe`
候选中。`freq` 组包含全部 UID 字段；仅汇总的 `uncore` 组（别名 `uncore_freq`）
选择全部 4 个 UID，`-s uncore00` 精确选择一个，`-H uncore` 隐藏全部 4 个。
`uncore_freq` 不再是字段 ID。

`power00`–`power05` 是仅汇总的每表计功耗字段（mW），对应 `name` 为
`power_meter` 且暴露 `power1_average` 的 `/sys/class/hwmon/hwmon*` 设备
（`hwmonX/` 直接路径或 v6.15 之前的 `hwmonX/device/` 路径）。候选按 hwmon 数字
序号排序并填入槽位 0–5；更多候选只出现在 `--probe` 候选中。文本表头优先使用
hwmon `power1_label`，否则按槽位回退 `power1`...`power6`（清理并截断到 31 字节，
重复 label 追加 `#2` 风格后缀）；JSON/CSV key 固定为 `power00`–`power05`。
`power` 组选择全部功耗字段且仍为仅汇总组；`-s power00` 精确选择一个，
`-H power` 隐藏全部功耗字段。不提供 Energy（焦耳），因此没有 `energy` 字段或
列组：`-J`/`--joules` 与 `-H energy` 均不再接受。

选择是**声明式且与顺序无关**的。所有 `-s`/`--show` token 合并为一个并集；
重复 `-s` 可任意排列并合并。`-H`/`--hide` 永远在最终选择上做减法，无论出现在
何处；没有首个 `-s` 重置、没有隐藏恢复、没有依赖顺序的 `-H all` 技巧。后出现
的 `-a` 不会重新启用已被 `-H` 隐藏的字段。`-H all` 清空全部字段与原始 PMU 列，
因此正常采样会在启动/解析阶段以 `runtime.no_output_columns` 失败（结构上为空的
选择在参数解析阶段立即报错；只有发现后才可能为空的选择，例如无传感器平台的
`-s temp` 或没有功耗表计的 `-s power`/`-s power00`，在发现后由同一启动检查报错）。
`--list`、`--probe` 与 `-D` 忽略视图选择，不受该空选择错误影响。只选单一指标时
请显式命名，例如 `-S -s power00`、
`-S -s ipc` 或 `-S -s pmu -p cycles`。

`-a` 与 `--all` 和 `-s all` 是同一个完整视图：全部 80 个注册字段，
加插槽行与 CPU 行。原始 PMU 计数不属于完整视图；用 `-p`/`-I` 或显式 `-s pmu`
请求（`-s pmu` 在未给 `-p` 自定义列表时默认 `cycles,instructions`）。
`-a`/`--all`/`-s all` 可用 `-H` 缩小，例如 `-a -H uncore` 或 `-a -H cpu`。
`--with-cpu` 是常用 CPU 视图，不是完整视图；`-a` 不再是 `--with-cpu` 的别名，
而 `--all` 有效（`--export` 与 `-O` 仍被拒绝）。

MemBW 已移除：`-s membw`、`-s mem`、`-s mem_bw`、`-H membw` 与 `-s all,membw`
都是未知项，完整视图也不再包含内存带宽字段。MemBW 依赖非主线、厂商 BSP 专有的
`/sys/class/memory/mem*/mem_bytes_read` 接口（只读，且不适用于多实例 `unique`）；
armstat 未实现主线 DDRC/CMN PMU 替代方案。

选择 CPU 行的列组（`cpu`、`core`、`numa`、`freq`、`freq-config`、`idle`、
`idle-usage`、`pmu`、`sysstat`、`ipc`）会加入 CPU 行；`-S` 抑制 CPU/插槽行并
只保留汇总字段。`cpu` 是仅 CPU 常用快捷，因此 `-S -s cpu`、`-S -s cpu_irq`、
`-S -s pkg` 没有汇总字段并启动报错。各可启用 CPU 行的组：`-s freq` 输出 SUM
与 CPU 频率行；`-s idle` 输出 SUM 与 CPU Busy/Idle/IOWait/LPI，以及汇总
`TotlBusy%`/`AnyBusyMin%`/`AnyBusyMax%` 边界；`-s ipc` 输出 SUM 与 CPU IPC
（使用 cycles/instructions 对，不带原始 PMU 列）；`-s pmu` 输出 SUM 与 CPU
原始 PMU；`-s sysstat`/`-s irq` 输出汇总 CtxSw/IRQs/SoftIRQs 与 CPU IRQ 行。
`power`、`temp`、`uncore` 是仅汇总列组。`-s freq` 选择当前
频率与全部 `Uncore00`–`Uncore03` UID 字段；`uncore` 组（别名 `uncore_freq`）
选择这 4 个 UID 字段，`-s uncore00` 精确选择一个。`-s freq,idle` 因此会包含 CPU
行；可靠的窄汇总表使用 `-S -s summary_freq_mhz,busy_percent`（平台没有或只有
少量 uncore UID 列时也可用 `-S -s freq`，3–4 个 UID 时可能超过 80 列）。
`-S -s freq,idle` 也仅汇总，但会加入三个忙碌边界列和每个已发现 LPI 状态的一列，
因此只在 LPI 状态较少的平台上较窄。

`--with-cpu` 在无显式 `-s` 时把 18 个常用 CPU 字段/行加到常用 SUM 视图，无插槽
行；有显式 `-s` 时只把这些常用 CPU 字段/行加到所选字段，不加入常用 SUM 字段，
插槽行按所选字段输出。
因此 `-S --with-cpu` 等于常用 SUM 视图，`-S -s freq --with-cpu` 仅汇总 `Freq`。
`-s cpu --with-cpu` 与 `-s cpu` 相同，仍是仅 CPU 快捷。

`-H` 可隐藏列组或精确字段，且始终生效。`-H cpu` 移除 CPU 行和全部 CPU 层级字段
（汇总与插槽行可保留）；`-H pkg` 移除插槽行、全部插槽层级字段和 CPU 的 `Pkg`
字段；`-H pmu` 隐藏原始 PMU 列但保留 IPC 字段；`-H ipc` 隐藏 IPC 字段但保留原始
PMU 列；`-H uncore` 隐藏 `Uncore00`–`Uncore03`；
`-H power` 隐藏全部功耗表计字段；`-H freq` 隐藏 `Freq` 与全部 4 个 UID 字段；
`-H all` 清空全部字段与原始 PMU 列，
使正常采样启动失败。例如 `-a -H freq` 与 `-H freq -a` 都隐藏 Freq 与 uncore
UID 字段；`-a -H uncore` 保留 `Freq` 但隐藏全部 4 个 UID 字段；`-a -H power`
保留 `Freq` 但隐藏全部功耗表计字段；`-a -H cpu` 保留汇总与插槽行，但没有 CPU
行和 CPU 字段。

`-p` 追加请求的原始 PMU 计数；同时含字面
`cycles` 与 `instructions` 的自定义列表在 IPC 字段被选中时（例如默认常用视图）
也会计算 IPC，同时保留请求的原始列且不追加额外事件。单项或非字面列表（如
`-p cycles`）不计算 IPC。`-I` 加入汇总与 CPU IPC 字段及原始 cycles/instructions，
并补齐缺失的基线事件。`-s ipc` 只选汇总与 CPU IPC，不带原始计数；`-s pmu` 只选
原始 PMU，不带 IPC 字段；`-H pmu` 与 `-H ipc` 可分别隐藏二者。没有显式 `-s` 时，
`-p` 与 `-I` 保留常用 SUM 列并包含常用 CPU 行（除非 `-S`、`-H cpu` 或
`-H all` 抑制行，或 `-H pmu` 隐藏原始 PMU 触发条件）；有显式 `-s` 时，它们把
请求的 PMU/IPC 列加到该选择。`-P` 禁用 perf 采集，并与显式 PMU/IPC 请求（`-I`、`-p`、
`-s ipc`/`-s pmu` 或 IPC 字段，即使被 `-H` 隐藏）冲突；与
`-a`/`--all`/`-s all`/`--with-cpu` 兼容，此时 IPC 不可用且不采集原始 PMU。
`-D` 忽略视图选择，可与 `-a`/`--all`/`-s all`/`-P`/`-H all` 共存，与显式
PMU/IPC 请求冲突。

汇总空闲边界与 CPU IRQ 都是非常用字段。`-s idle` 包含汇总
`TotlBusy%`/`AnyBusyMin%`/`AnyBusyMax%` 与 CPU Busy/Idle/IOWait/LPI 行；
`-S -s idle` 只保留汇总表。`-s sysstat`/`-s irq` 输出汇总 CtxSw/IRQs/SoftIRQs
与 CPU `IRQ` 行；`-S -s sysstat` 只输出汇总字段。精确的 CPU IRQ 字段用
`-s cpu_irq`（带 CPU 行）；`-s IRQ` 因组别名优先于标签而选择 `sysstat` 组。
`-a`/`--all`/`-s all` 包含汇总字段与 CPU IRQ；默认、`-S` 与 `--with-cpu` 不包含。

非常用列不在默认视图中，需显式选择：

- **SUM 非常用列**：`Idle%`、`IOWait%`、`TotlBusy%`、`AnyBusyMin%`、
  `AnyBusyMax%`、`CtxSw`、`IRQs`、`SoftIRQs`。
- **CPU 非常用列**：`LPI-0_usage`...`LPI-N_usage`、`Idle%`、`IOWait%`、`IRQ`
  （`cpu_irq`）。
- **插槽**：全部 6 个插槽层级字段（`Pkg`、`Freq`、`Busy%`、`Idle%`、`IOWait%`、
  `CPUs`）都是非常用列；用 `-s pkg`、`-s package`、精确插槽字段或
  `-a`/`--all`/`-s all` 请求插槽行。

`-S` 只输出汇总层级字段并抑制 CPU/插槽行。单独 `-S` 是常用 SUM 视图；
`-S -a`、`-S --all`、`-S -s all` 输出全部 45 个汇总字段（37 常用 + 8 非常用）。
`-S -s freq`、`-S -s idle`、`-S -s ipc`、`-S -s sysstat`、`-S -s all` 只输出各自
汇总字段。在 `-S` 下没有任何汇总字段的选择（例如 `-S -s cpu`、`-S -s cpu_irq`、
`-S -s pkg`）会启动校验失败。只有平台发现后才可能为空的选择（例如无传感器的
`-S -s temp`，缺少 uncore 来源的 `-s uncore`，或没有功耗表计的 `-s power`/
`-s power00`）也会在发现后由启动校验以
`runtime.no_output_columns` 报错。

常用字段在 `--list -f json` 中标记为 `common: true`；列组元数据还包含
`enables_cpu_rows`、`included_in_all`、`opt_in`，第 2 条 note 说明声明式选择与
列组到行规则。完整注册表顺序与视图矩阵见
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

**窄终端：** 默认列不会缩减。8 个已发现 LPI 状态且传感器全部发现时，默认 SUM
表非常宽；每个已发现温度传感器增加一列（最多 16 列）、每个已发现功耗表计增加
一列（最多 6 列）、每个暴露的 uncore UID 增加一列（最多 4 列）。
`--with-cpu` 与 `-s cpu` 的 CPU 行同样较宽，`-a`/`--all`/`-s all`（全部 80 个
字段加插槽行）则明显更宽。可靠的窄配方是 `-S -s summary_freq_mhz,busy_percent`
（平台没有或只有少量 uncore UID 列时也可用 `-S -s freq`，3–4 个 UID 时可能超过
80 列）。`-S -s freq,idle` 在平台
LPI 状态较少时更实用；它会加入三个汇总忙碌边界列以及每个已发现 LPI 状态的一
列，8 个状态时会明显更宽。交互式 TTY 文本启用自动表头且表宽超过终端列数时，
armstat 会向 stderr 输出一次提示（`--diagnostics=json` 下为 `info` JSON 行），
主建议为 `-S -s summary_freq_mhz,busy_percent`（或平台没有/只有少量 uncore
UID 列时的 `-S -s freq`）或 `-s`/`-H` 减列；help 也重复这一建议。
管道/重定向、显式 `-N`、`--quiet-all` 不提示。`-S -s ...`、
精确 ID 或 `-H` 可进一步减宽。

`SUM` 中的字段按各自规则汇总：

| 字段类别 | 含义 |
|---|---|
| 频率、Busy/Idle | 所选 CPU 有效值的平均 |
| LPI 状态 | 所选 CPU 对应状态的平均，要求每个 CPU 的值都有效 |
| PMU | 所选 CPU 的区间计数之和，要求所有 CPU 事件组都有效 |
| 系统计数器 | 全局区间计数 |
| 功耗表计、温度 | 平台数据源，各自保留传感器覆盖范围；每个功耗表计独立，汇总温度使用最多 16 个已发现传感器槽位 |

插槽（package）行在默认视图和 `--with-cpu` 中隐藏；使用 `-s pkg`（或
`package`）、`-s pkg_freq_mhz` 等精确字段或 `-a`/`--all`/`-s all` 按需显示。
全部插槽层级字段都是非常用列。
插槽行按物理 package ID 汇总所选 CPU。CPU 行使用真实 Linux CPU 编号，按编号
排序；package 拓扑仍可用于 CPU 身份识别与绘图分组。
完整文本格式、表头和行层级规则见[输出契约](docs/REFERENCE.zh-CN.md#输出契约)。

### 主要指标

| 字段 | 单位 | 选择方式 | 解读 |
|---|---|---|---|
| `Freq`、`Uncore00`...`Uncore03` | MHz | SUM 常用；CPU `Freq` 常用 | 当前频率点采样；4 个 `UncoreNN` 为仅汇总的 devfreq UID 采样 |
| `Min`、`Max`、`Governor`、`Boost` | MHz、文本、bool | CPU 常用 | 配置上下限、governor 与 boost |
| `Busy%`、`IPC` | %、instructions/cycle | 常用 | Busy% = 100 - Idle%（非空闲补集：含 steal 及已计入 user/nice 的 guest，排除 idle/iowait）；IPC 为指令数除以周期数 |
| `Idle%`、`IOWait%` | % | 非常用：`-s idle` 或 `-s all`（仅汇总用 `-S`） | Procstat Idle 含 iowait；iowait 不可靠，且有效集合可与 Idle/Busy 不同 |
| `TotlBusy%` | % | 非常用：`-s idle` 或 `-s all`（仅汇总用 `-S`） | 有效所选 CPU 的 `Busy%` 之和，范围 0..N*100（N 为有效所选 CPU 数）；turbostat `Totl%C0` 的软件近似，不是硬件 C0 |
| `AnyBusyMin%`、`AnyBusyMax%` | % | 非常用：`-s idle` 或 `-s all` | procstat 模式下至少一个有效所选 CPU 忙碌的保证上下界（可能很松）：`max(有效所选 CPU Busy%)` 与 `min(100, TotlBusy%)`；不是时间最小/最大值，schedstat 模式下不适用 |
| `LPI-N` | % | 已发现时为常用 | 状态 N 的 cpuidle 时间增量除以区间时长 |
| `LPI-N_usage` | /s | 非常用：`-s idle-usage` 或 `-s all` | 每 CPU 状态进入次数的区间增量/秒 |
| `power00`...`power05`（`power1`...`power6` 或已发现的 `power1_label`） | mW | 已发现时为常用；显式选择用 `-s power`/`-s power00` | 每表计端点平均功耗；最多 6 个 `power_meter` 传感器 |
| `temp0`...`temp15`（`temp1`...`temp16` 或已发现 label） | °C | 已发现时为常用；显式选择用 `-s temp`/`-s temp0` | 汇总传感器槽位 0–15 |
| `CtxSw`、`IRQs`、`SoftIRQs`（汇总） | count/interval | 非常用：`-s sysstat` 或 `-s all` | 来自 `/proc/stat` 的汇总区间计数，不是每秒速率 |
| `IRQ`（每 CPU） | count/interval | 非常用：`-s sysstat`/`-s irq`、`-s cpu_irq` 或 `-s all` | 每 CPU `/proc/interrupts` 的区间增量；不同于汇总 `IRQs` |
| 原始 PMU | count/interval | 显式 `-p`、`-I` 或 `-s pmu` | 选中事件的区间增量；不在 `-a`/`--all`/`-s all` 中 |

`TotlBusy%` 是有效所选 CPU 的 `Busy%` 之和（0..N*100，N 为有效所选 CPU 数）。
`AnyBusyMin%` 是有效所选 CPU `Busy%` 的最大值，`AnyBusyMax%` 是
`min(100, TotlBusy%)`。对于 procstat 时间占比，至少一个有效所选 CPU 忙碌的
时间占比位于这两个保证上下界之间；这些界可能很松，不是时间维度上的最小值/
最大值，schedstat 模式下不适用作时间占比界。只有 `Busy%` 有效的 CPU 参与，
没有任何有效 CPU 时三个字段都不可用。这些是由每 CPU `Busy%` 推导的软件估算，
不是硬件 C0。ARM64 没有 turbostat `Any%C0` 所用 Intel 包级
`MSR_PKG_ANY_CORE_C0_RES` 的通用等价物，因此 armstat 报告上下界，而不是伪造
单一精确 Any 值。

每 CPU `IRQ`（`cpu_irq`）不同于汇总 `IRQs`：它把该 CPU 的
`/proc/interrupts` 列在各中断行上求和并报告区间增量。全局错误行（ARM64
`Err:`；x86 `ERR:`/`MIS:`）会被跳过，包括单 CPU 的 ARM64 情形。汇总 `IRQs` 仍是全局
`/proc/stat` `intr` 增量，两者不保证相等。若 `/proc/interrupts` 不可读、缺少
所选 CPU 的列，或没有完整的每 CPU 计数行，受影响 CPU 的每 CPU IRQ 不可用；
启动和其他字段不受影响。

`Freq` 是瞬时采样值；`SUM` 和插槽行也只是当前 CPU 样本的平均，不是区间平均
频率或忙碌时的有效频率。显示小数位不代表传感器精度。完整的
[来源与公式](docs/REFERENCE.zh-CN.md#指标来源与计算)集中在综合参考中。

`temp0`–`temp15` 是汇总槽位 0–15：16 个仅汇总、常用的摄氏度字段，字段 ID、
JSON key 与 CSV key 均为 `temp0`–`temp15`。静态标签为 `temp1`–`temp16`；运行时
文本表头优先使用已发现传感器 label（清理并截断到 31 字节，缺省回退
`temp1`–`temp16`），清理截断后重名再追加 `#2` 风格后缀。仅汇总的 `temp` 组选择
全部 16 个槽位，`-s temp0` 精确选择一个，`-H temp` 隐藏全部温度字段；原
`temp_vdie0`–`temp_vdie3` 字段 ID 已移除，因此 `-s temp_vdie0` 是未知项。
区间 JSON 与 CSV 只在 `temp0`–`temp15` 中携带数值；槽位、label、来源与路径是
发现元数据，由 `--probe` 报告（`-D` 的传感器表也显示槽位、label 与来源路径）。温度只出现在汇总传感器槽位中，
armstat 不提供逐 CPU 或逐核温度。详见
[传感器发现与缺失数据](docs/REFERENCE.zh-CN.md#传感器映射与缺失数据)。

`power00`–`power05` 是汇总槽位 0–5，对应已发现的 `power_meter` hwmon 设备。
运行时文本表头优先使用 hwmon `power1_label`，否则按槽位回退 `power1`...`power6`
（清理、截断到 31 字节、重名追加 `#2` 风格后缀）；JSON/CSV key 仍为
`power00`–`power05`。功耗只出现在汇总槽位中；armstat 不提供逐核功耗、累计
能量或区间焦耳。详见
[传感器发现与缺失数据](docs/REFERENCE.zh-CN.md#传感器映射与缺失数据)。

### Busy/Idle 与 LPI

默认的 `--busy-source auto`（以及显式 `procstat`）对所有所选 CPU 使用
`/proc/stat`，包括 `nohz_full`。Procstat 的 `Idle%` 为
`(idle+iowait)/区间`，`Busy% = 100 - Idle%`；Busy% 是非空闲补集，包含
`user`、`nice`、`system`、`irq`、`softirq`、`steal` 以及已计入 `user`/`nice`
的 guest 时间，排除 idle 与 iowait。虚拟机上 Busy% 表示“未空闲”而非“正在
执行”，不是硬件 C0。内核 iowait 不可靠且可能回退；armstat 独立校验 idle 与
iowait，因此 summary/package 的 IOWait 可能在 Idle/Busy 不可用时仍可用，且不
保证是 Idle 的子集（schedstat 模式也不保证）。超过测量区间的增量会被截断到
区间（可能出现 Idle%=100/Busy%=0 或 IOWait%=100）；只有换算溢出或 USER_HZ
非法才会不可用。短区间受 USER_HZ 量化（通常 10 ms tick）与 procfs 读取偏移
影响，建议约一秒区间。NO_HZ 下 `/proc/stat` 的 idle/iowait 可能偏离墙钟时间；
`nohz_full` 只用于 probe 计数，不改变数据源选择。`--busy-source schedstat` 是
诊断路径：任务运行时间在上下文切换时结算（仍在执行的时间、空闲时的中断/软中断
时间、长跑或 `nohz_full` 任务可能遗漏），运行时间增量会被截断，不支持或不可读
的记录按 CPU 回退到 procstat；`task-clock` 是其别名。

`Busy%` 是常用列，而 `Idle%`、`IOWait%`、`TotlBusy%`、`AnyBusyMin%`、
`AnyBusyMax%` 是非常用列（用 `-s idle` 或 `-s all` 选择；仅汇总时用
`-S -s idle`）。Summary 与 package 的均值只对有效 CPU 求平均，因此分母可能
变化；package `CPUs` 是 tracked 数，不是有效分母。`TotlBusy%` 对有效所选 CPU
的 `Busy%` 求和；`AnyBusyMin%` 是最大值，`AnyBusyMax%` 是
`min(100, TotlBusy%)`。procstat 模式下这些是至少一个 CPU 忙碌时间的保证上下界
（可能很松），不是时间最小/最大值或硬件 Any；schedstat 模式下不适用作时间
占比界。详见 [Busy/Idle 与 LPI](docs/REFERENCE.zh-CN.md#busyidle-与-lpi)。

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
armstat --with-cpu -i 1 -n 10          # 常用 SUM 与常用 CPU 行
armstat --with-cpu -c 0,1,4-7          # 所选 CPU 的常用 CPU 视图
armstat --with-cpu -c 0..3             # 与 0-3 等价的区间写法
armstat --with-cpu -c core             # 每个 core 选一个在线代表 CPU
armstat --with-cpu -c package          # 每个 package 选一个在线代表 CPU
armstat -s cpu                         # CPU 常用列/行，不带 SUM
armstat -s cpu,freq,idle                # 指定指标的 SUM 与 CPU 行
armstat -s freq,idle                    # SUM + CPU 频率/利用率/LPI 行
armstat -s idle                         # SUM 忙碌边界 + CPU Busy/Idle/IOWait/LPI
armstat -S -s idle                      # 汇总 Busy/Idle/IOWait + Totl/Any 边界
armstat -s sysstat                      # 汇总 CtxSw/IRQs/SoftIRQs + CPU IRQ 行
armstat -S -s sysstat                   # 仅汇总 CtxSw/IRQs/SoftIRQs
armstat -s cpu_irq                      # 仅每 CPU IRQ（CPU 行）
armstat -S -s freq                      # 汇总 Freq + Uncore UID 字段
armstat -S -s uncore                    # 汇总 Uncore00..Uncore03（别名：uncore_freq）
armstat -S -s uncore00                  # 单个 uncore UID 字段
armstat -S -s summary_freq_mhz,busy_percent  # 最小窄汇总
armstat -S -s freq,idle                 # 汇总；忙碌边界与 LPI 会增加列
armstat -s freq-config                 # CPU 频率上下限、governor、boost
armstat -s idle-usage                  # 每 CPU 空闲状态进入次数/秒
armstat --all                          # 完整视图：全部 80 字段 + 插槽行
armstat -a -H uncore                   # 完整视图但隐藏 uncore UID 字段
armstat -a -H cpu                      # 完整视图，仅保留汇总与插槽行
armstat -a -H pkg                      # 完整视图，无插槽行/字段
armstat -s pkg_freq_mhz                 # 仅插槽频率
armstat -s power,temp                   # 功耗表计与温度
armstat -s temp                         # 汇总温度槽位
armstat -S -s power                     # 汇总功耗表计（最多 6 个）
armstat -S -s power00                   # 单个功耗表计字段
armstat -H power                        # 隐藏全部功耗表计字段
armstat -H temp                         # 隐藏温度
armstat -H ipc                          # 隐藏 IPC 字段，保留请求的原始 PMU
armstat -H pmu                          # 隐藏原始 PMU，保留已选 IPC 字段
armstat -P                             # 禁用 perf PMU 采集
armstat -s ipc                          # SUM 与 CPU IPC，无原始 PMU 列
armstat -s pmu                          # 原始 PMU（默认 cycles,instructions）
armstat -p cycles,instructions          # 原始计数 + 所选 IPC 字段的 IPC
armstat -p cycles                       # 仅原始 cycles（无 IPC）
armstat -I                             # 加入 IPC 与原始 cycles/instructions
armstat -S -s ipc                       # 仅汇总 IPC
armstat -S -s pmu -p cycles             # 仅汇总原始 cycles
```

`-c`/`--cpu` 过滤采样资源与 CPU 派生的 `SUM` 值，不只是显示行；平台传感器和
全局计数器仍保留各自范围。它接受真实 CPU ID/区间，例如 `0,1,4-7` 或 `0..3`
（两种区间写法等价；混用分隔符会被拒绝），或独立关键字 `core`/`package`
（大小写不敏感、允许前后空白、必须单独使用）。`core` 按 CPU ID 升序为每个
`(package, core)` 选择第一个在线 CPU，`package` 为每个 package 选择第一个在线
CPU，使用 Linux sysfs 拓扑；选择在 inventory 初始化时解析，并在热插拔后重新
解析。`-c core` 在解析期被接受（因此 `--list -c core` 可用），但正常采样需要
可读的 Linux 拓扑，否则以 `cpu.keyword_topology` 失败。关键字与其他 token 混用
会报 `cpu.keyword_mixed`（`must be used alone`）；非法区间/ID 给出带 `Next:`
提示的简短错误。默认汇总基于所选 CPU，输出常用 CPU 行时仍保留（例如
`--with-cpu -c 0-3`）；`-s cpu` 仍仅输出 CPU 行；只需过滤后的汇总时使用
`-S --cpu ...`。完整规则见[字段选择契约](docs/REFERENCE.zh-CN.md#字段选择)。

列组名不区分大小写，优先于精确稳定 ID，稳定 ID 又优先于文本/JSON 别名；重名
别名不展开行层级。含 `enables_cpu_rows` 的列组（`cpu`、`core`、`numa`、`freq`、
`freq-config`、`idle`、`idle-usage`、`pmu`、`sysstat`、`ipc`）在选择时启用 CPU
行；`-S` 抑制 CPU/插槽行并只保留汇总字段。`freq` 选择当前频率与全部
`Uncore00`–`Uncore03` UID 字段；仅汇总的 `uncore` 组（别名 `uncore_freq`）选择
这 4 个 UID 字段，`-s uncore00` 精确选择一个；`freq-config` 选择
Min/Max/Governor/Boost，`idle` 选择 LPI 驻留、
Busy/Idle/IOWait 与汇总 Totl/Any 忙碌边界，`idle-usage` 选择每 CPU 状态进入
速率，`sysstat` 选择汇总 CtxSw/IRQs/SoftIRQs 与每 CPU `IRQ` 行；`power`、
`temp`、`uncore` 是仅汇总列组。`-s all` 包含全部内容（插槽行与 CPU 行）；
`--with-cpu` 只加常用 CPU 字段/行。`-H` 始终做减法，因此 `-a -H freq` 与
`-H freq -a` 都隐藏 Freq 与 uncore UID 字段，`-a -H uncore` 与 `-H uncore -a`
都保留 Freq 但隐藏全部 4 个 UID 字段。慢配置刷新按耗时预算共享 cpufreq 读取，
失败/过期值不可用，`-d` 报告刷新耗时、轮询时长与数据年龄。

`armstat --list` 列出字段 ID、层级、单位、文本标签、JSON key、列组、common
标记、组元数据和 PMU 名称。文本字段行以 `*` 标记常用字段（图例：
`* marks default/common fields (same as JSON "common": true).`），带 `groups=`；
footer 说明 `-a`/`--all` 与 `-s all` 选择全部注册字段与插槽行、原始 PMU 仍需
显式（`-p`/`-I` 或 `-s pmu`），并说明 `--cpu` 接受 ID/区间或
`core`/`package`。`--list -f json` 以 `list_schema_version: 2` 输出列组对象
（`name`、`aliases`、`description`、`field_group`、`row_group`、
`enables_cpu_rows`、`included_in_all`、`opt_in`）、字段元数据（`id`、`scope`、
`type`、`unit`、`label`、`json_key`、`json_path`、`description`、
`availability`、`common`、`groups`）、PMU 事件元数据与 9 条 notes。注册表当前有
80 个字段（55 个常用）：插槽 6（全部非常用）、汇总 45（37 常用 + 8 非常用）、
CPU 29（18 常用 + 11 非常用）；另有 15 个列组、17 个内置 PMU 事件与 9 条 notes。`uncore` 组仅
汇总（`enables_cpu_rows: false`、`included_in_all: true`、`opt_in: false`），
别名为 `uncore` 与 `uncore_freq`；`uncore00`–`uncore03` 的 `groups` 为
`freq,uncore`。`power` 组仅汇总（`enables_cpu_rows: false`、
`included_in_all: true`、`opt_in: false`），别名为 `power`；
`power00`–`power05` 的 `groups` 为 `power`。`pmu` 的 `included_in_all: false`、
`opt_in: true`；`all` 的 `included_in_all: false`、`enables_cpu_rows: false`。
第 2 条 note 说明声明式/并集选择、`-a`/`--all`/`-s all` 选择全部注册字段与插槽行、
`--with-cpu`、`-S`、`-H`（含 `-H all`）及 CPU 行列组；第 5 条说明原始 PMU 通过
`-p`/`-I`/`-s pmu` 选择；第 7 条说明 `included_in_all`/`opt_in`：`pmu` 仍为
opt-in，原始事件需 `-p`/`-I`（或 `-s pmu`）；第 8 条说明常用默认、`-S`、
`--with-cpu` 以及 `-a`/`--all`/`-s all` 包含全部注册字段与插槽行，而原始 PMU
仍显式。字段按 package、summary、CPU 顺序输出，每个层级内常用列在
非常用列之前。`armstat --help` 已重写为简短用途行、`Common tasks` 示例、声明式
选择段落、分组的 `Sampling`/`Views`/`Metrics`/`Output`/`Automation`/`Discovery and help`
章节、notes（含 `--all` 与 `--with-cpu`、`-H all`、窄终端提示、`-s uncore`/
`-s uncore_freq`/`-s uncore00`、`-s power`/`-s power00`、命令/探测/列表/证据包/
诊断规则）以及列组列表（含 `uncore` 及其 `uncore_freq` 别名、`power` 与
`temp`）；
也说明短选项大小写敏感与长选项拼写变体。完整
v2 元数据契约见[探测与列表契约](docs/REFERENCE.zh-CN.md#探测与列表契约)。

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

`-D`/`--dump` 不等待区间，立即输出带单位的累计计数器和当前传感器诊断文本，
不计算增量或利用率。`-c` 限定 CPU，视图/字段选择不限制快照；因此可与
`-a`/`--all`/`-s all`、`-P` 与 `-H all` 共存。其传感器段为槽位 0–5 打印
`power_meter_00_label`、`power_meter_00_source` 与 `power_meter_00[mW]` 等行
（缺失 label/source 与不可读值为 `-`）、hwmon 到 mW 的归一化说明、uncore UID
来源/频率，然后打印温度段：
`temperature_policy`，存在传感器时输出 `Slot Label Temperature[mC] Source`
表；label 使用已发现传感器 label（`thermal_zoneN/temp` 的 `type` 或
`thermal_zoneN` 回退，随后 hwmon `tempM_label` 或 `tempM` 回退，重名追加 `#2`），
表覆盖槽位 0 到槽位数减一。它不能与命令、显式 `-i`/`-n`、`--probe`、`-l`、非文本格式或显式 PMU/IPC
请求（`-p`、`-I`、`-s pmu`、`-s ipc` 或 IPC 字段）组合；`-q` 和 `-N` 不改变
诊断正文。详见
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

规范选项为 `-a`/`--all`（完整视图）、`--with-cpu`（常用 CPU 视图，仅长选项）、
`-n`/`--num-iterations`、`-N`/`--header-iterations`、`-S`/`--summary`、
`-o`/`--out`/`--output` 与 `-D`/`--dump`。长选项不区分大小写，
且 `-` 与 `_` 等价，因此 `--Summary`/`--summary`、`--with-cpu`/`--with_cpu`、
`--num-iterations`/`--num_iterations`、
`--quiet-all`/`--quiet_all`/`--no-headers`、`--out`/`--output` 均可用。短选项
区分大小写：`-s` 选择 vs `-S` 汇总、`-p` PMU vs `-P` 禁用 perf、`-d` debug
vs `-D` dump，`-a` 为 all；`-?` 也打印帮助。`--all` 有效且是完整视图；
`--with-cpu` 是常用 CPU 视图；`--export` 与 `-O` 被拒绝。未知选项输出简短的
两行错误并在可能时给出拼写建议（例如 `Error: unrecognized option '--summry'`
后跟 `Next: did you mean '--summary'? Run 'armstat --help' for all options.`），
不再输出整份帮助；JSON 诊断模式下对应 `cli.unrecognized_option` JSON 错误与
result。`-P`/`--no-perf` 禁用 PMU 采集及 `--probe` 的 perf 探测，与显式
PMU/IPC 请求冲突，但与 `-a`/`--all`/`--with-cpu` 不冲突；探测只用 `--probe`。
Busy/Idle 来源选择规则保持不变。

armstat 保留自己的列组、格式和默认一秒区间，并非完全兼容的替代品。
`-a`/`--all` 与 `-s all` 选择全部 80 个注册字段，加插槽行与 CPU 行；
原始 PMU 仍通过 `-p`/`-I` 或 `-s pmu` 显式选择。`--with-cpu` 只加常用 CPU
字段与行。`freq`、`idle`、`pmu`、`sysstat`、`ipc` 组选择 CPU 行，除非使用
`-S`；窄汇总表使用 `-S -s freq`；在 IPC 字段被选中的视图里，
`-p cycles,instructions` 会同时计算 IPC（单独的 `-p cycles` 不会）。相近字段
应按以下口径解读：

| turbostat 概念 | armstat 含义 |
|---|---|
| `Avg_MHz` / `Bzy_MHz` | `Freq` 是当前 sysfs 采样值，不是区间平均或忙时频率 |
| 硬件 C0 `Busy%` | 默认 `Busy%` 是软件 `/proc/stat` 非空闲补集（排除 `idle+iowait`；包含 steal 与 guest 时间），不是硬件 C0 |
| `Totl%C0` | `TotlBusy%` 对有效所选 CPU 的 `Busy%` 求和；软件近似，不是包级 MSR |
| `Any%C0` | ARM64 无 Intel 包级 `MSR_PKG_ANY_CORE_C0_RES` 的通用等价物；armstat 报告保证但可能很松的 `AnyBusyMin%`/`AnyBusyMax%` 边界（仅 procstat 模式），不是时间最小/最大值或精确硬件 Any |
| `IRQ` | 汇总 `IRQs` 是全局 `/proc/stat` `intr` 增量；每 CPU `IRQ`（`cpu_irq`）对 `/proc/interrupts` 每 CPU 列求和，是不同测量 |
| 空闲驻留 | `LPI-N` 是独立 cpuidle 区间统计，合计无需等于 `Idle%` |
| 功率 W | `power00`–`power05` 以 mW 报告每表计 hwmon 功耗；文本表头使用 `power1_label` 或 `power1`...`power6`；不提供焦耳能量 |

### PMU

```bash
armstat -p cycles,instructions   # 原始 cycles/instructions + IPC
armstat -p cycles                # 仅原始 cycles（无 IPC）
armstat -p cache-misses,branches
armstat -p 0x11
```

常用视图（默认、`-S`、`--with-cpu`、`-a`/`--all`、`-s all` 和 `-s cpu`）尝试用
`cycles,instructions` 提供 IPC；自动 IPC 不增加原始计数列或 CPU 行（所选 N 个
CPU 需要 2N 个 perf 描述符）。任一 CPU 事件组初始化失败时隐藏自动 IPC 并关闭
计数器；除 `-d` 外不报诊断。`-H ipc` 隐藏 IPC 字段，并在没有原始请求时阻止自动
IPC 采集；显式原始请求（`-p`/`-I`/`-s pmu`）仍显示原始列，而 `-H pmu` 只隐藏
这些原始列、保留已选 IPC 字段。`-P` 禁用 perf 采集，与显式 PMU/IPC 请求冲突，
但与 `-a`/`--all`/`--with-cpu` 兼容，此时 IPC 不可用且不采集原始 PMU。每 CPU
`IRQ` 不是 PMU 事件：它来自 `/proc/interrupts`，不使用 perf 描述符。

`-p` 选择原始事件并把原始 PMU 列追加到所选视图。自定义列表同时包含字面名
`cycles` 与 `instructions`（逗号分隔，逗号两侧允许空格）时，在 IPC 字段被选中的
视图中（例如默认常用视图）还会显示 IPC；请求的原始 cycles/instructions 列照常
显示，不追加额外事件也不启动自动 PMU 探测。若显式 `-s` 选择未包含 IPC，该
事件对只增加原始列；加 `-I` 或选择 IPC 字段才会显示 IPC。缺少其中之一
（`-p cycles`、`-p instructions` 或 `-p 0x11,instructions`）不计算 IPC；需要时
加 `-I` 或显式选择 IPC，由它补齐缺失基线事件。`-I` 加入汇总与 CPU IPC 字段以及
原始 cycles/instructions。没有显式 `-s` 时，`-p` 与 `-I` 保留常用 SUM 列并包含
常用 CPU 行（除非 `-S` 抑制 CPU 行），因此 `-p cycles` 显示原始 cycles 加常用
SUM/CPU 列但不含 IPC，而 `-p cycles,instructions` 还含 IPC。`-s ipc` 选择 SUM
与 CPU IPC（不带原始计数）；`-s pmu` 选择原始 PMU（未给自定义 `-p` 时默认
`cycles,instructions`）；`-s cpu_ipc` 选择 CPU IPC。`-H ipc` 隐藏 IPC 字段但保留
请求的原始 PMU；`-H pmu` 隐藏原始 PMU 但保留已选 IPC 字段。`-H all` 清空全部
字段与原始 PMU 列，即使与 `-a`、`-s`、`-I` 或 `-p` 组合，也会使正常采样
启动以 `runtime.no_output_columns` 失败。自定义 `-p` 列表的 PMU 初始化失败时仍
按显式 `-p` 诊断，所选原始/IPC 列保留为不可用；之后无效读取同样将 IPC 保留为
`-`、`null` 或空单元格，维持 CSV 布局。

原始事件要求 `0x`/`0X` 后跟不超过 64 位的十六进制数；未知/重复名称和超过 16
个事件的列表被拒绝，已知事件打不开仍显示不可用。`mem-read`/`mem-write` 统计
退休加载/存储次数而非字节；可选事件依赖具体 CPU。事件组打开成功但从不被调度
（请求超过 PMU 实现或被其他 perf 用户阻塞）时，armstat 在同一条件的连续两个
未调度区间后告警，每个 episode 一次；全 CPU 与部分 CPU 诊断独立。显式请求即使
无 `-d` 也告警；自动 IPC 仅在 `-d` 下告警；基线读取不参与分类。显式失败给出
可能原因（perf 权限、描述符上限、CPU/事件不可用、事件不支持）；自动 IPC 仅在
`-d` 下报告。完整语义见 [PMU 参考](docs/REFERENCE.zh-CN.md#pmu)。

## 导出与绘图

统一入口是 `armstat-plot`，子命令为 `summary`、`cpu`、`report`。

```bash
armstat -S -f json -o summary.json -i 1 -n 60
armstat -S -f ndjson -o summary.ndjson -i 1
armstat --with-cpu -f csv -o cpus.csv -i 1 -n 60
armstat --all -f json -o full.json -i 1 -n 60
armstat-plot summary summary.json
armstat-plot summary summary.json --preset freq
armstat-plot summary summary.json --preset busy
armstat-plot summary summary.json --preset temp
armstat-plot summary summary.json --preset power
armstat-plot summary summary.json --preset ipc
armstat-plot summary summary.json --y power00 --y2 temp0
armstat-plot summary summary.json --y1 freq --y2 power00 --y3 temp0 \
  --y4 ipc --y5 busy_percent
armstat-plot cpu cpus.csv
armstat-plot cpu cpus.csv --preset busy --top 8
armstat-plot cpu cpus.csv --preset freq -c 0-3
armstat-plot cpu cpus.csv --preset ipc --top 8
armstat-plot cpu cpus.csv --group-by node --y busy --top 8
armstat-plot summary summary.json --preset throttle
armstat-plot cpu cpus.csv --preset hotspot
armstat-plot summary summary.json --stats
armstat-plot summary before.json after.json --preset freq \
  --label before --label after
armstat-plot cpu before.csv after.csv --y busy -c 0-3 \
  --label before --label after
```

`-o`/`--out`/`--output` 把统计写入文件。JSON 是区间对象数组；NDJSON 每行一个完整对象并
刷新，适合长期采集/实时读取；CSV 按作用域输出汇总、插槽、CPU 或混合行。三者
都含 `schema_version=9`、区间编号、实测时长和时间戳；绘图加载器只接受第 9 版。
`-o -` 写到 stdout，命令模式会拒绝它和 stdout 别名。默认 JSON 仅 `summary`，
按注册表顺序输出常用 SUM 字段（`freq`、`uncore00`...`uncore03`、`busy_percent`、
`ipc`、`power00`...`power05`、`temp0`...`temp15`、`lpi0`...`lpi7`，按可用性出现）；
每个 `uncoreNN` 仅在其 UID 来源被发现时出现，每个 `powerNN` 仅在其功耗表计被发现
时出现，每个 `tempNN` 仅在其传感器槽位被发现时出现；读取失败的样本为 null。
温度 JSON/CSV 只携带数值；槽位、label、来源与路径看 `--probe`/`-D`。默认 CSV 为
`Scope=SUM` 并使用相同字段。`--with-cpu` 增加含 18 个常用 CPU 字段的 `cpus`，
不含插槽；`-a`/`--all`/`-s all` 增加 `packages` 与 `cpus`，含全部注册字段
与插槽行；原始 PMU 列仍需 `-p`/`-I` 或 `-s pmu`。默认 JSON/CSV 不含
`idle_percent`、`iowait_percent`、`total_busy_percent`、`any_busy_min_percent`、
`any_busy_max_percent`、`ctx_switches`、`interrupts`、
`soft_interrupts`、CPU 的 `lpi*_usage`、CPU `idle_percent`/`iowait_percent` 以及
CPU `irq`；这些需显式选择（`-s idle` 加入忙碌边界，`-s sysstat` 加入汇总计数与
CPU IRQ，`-a`/`--all`/`-s all` 加入全部注册字段）。功耗表计字段为常用
字段，发现后默认显示；`-s power` 选择全部功耗字段，`-H power` 隐藏它们。

CSV 要求固定列布局：能力变化改变列时，在写入该区间前停止并返回非零；请重启
CSV 或改用 JSON/NDJSON。已有输出只在初始化与基线采集成功后打开，后续失败保留
已写前缀；新采集覆盖目标文件。

绘图脚本是离线查看器，只读取已保存的导出，不负责采集，也不替代文本报告。JSON 数组、
NDJSON 和当前 CSV 按内容识别；`--recover-tail` 丢弃一条末尾不完整的 NDJSON 记录并在
stderr 报告。

基础层：单输入、summary 或 CPU 时间序列。
- 未给 `--preset`/`--y` 时，汇总默认绘制可用的 `freq`/`uncore00`–`uncore03`、
  可用的有数值 `power00`–`power05`、可用的有数值 `temp0`–`temp15`、`ipc`、
  `busy_percent` panel
  （`Summary Overview`；uncore UID 字段按 UID 顺序与 Freq 共用 panel，可用功耗
  槽位按槽位顺序与 Power 共用 panel，可用温度槽位按槽位顺序与 Temp 共用
  panel）；CPU 默认绘制可用的 `freq`、`busy_percent`、
  `ipc`（`CPU Overview`）。缺失字段告警后跳过；全部无数值时错误会提示使用
  `--preset`/`--y`。
- 汇总预设：`freq`、`power`、`temp`、`busy`（Busy%）、`ipc`、`throttle`（与汇总
  默认 overview 同字段；仅单输入）；CPU 预设：`freq`、`busy`、`ipc`、`hotspot`
  （Busy%+Freq，按 max Busy% 取前 8；仅单输入）。汇总 `freq` 预设绘制 `freq`
  加按 UID 顺序可用的有数值 `uncore00`–`uncore03`；汇总 overview 与 `throttle`
  也会把这些 UID 字段按 UID 顺序并入 Freq panel（缺少 uncore 不告警）。
  汇总 `power` 预设按槽位顺序绘制所有可用的有数值 `power00`–`power05`（缺失槽位
  跳过；没有任何可用 power 槽位时报错并给出采集提示），标题仍为 `Power`；汇总
  overview 与 `throttle` 把这些槽位并入 Power panel（缺少 power 字段时跳过并给出
  `Power` 告警）。`power`/`power_mw`/`power(mw)` 是旧绘图别名，存在时解析为
  `power00`；显式多表计图使用 `--y power00 --y2 power01`。绘图标签为 `Power1`...`Power6`（六个
  power 槽位）和 `Power`（旧 JSON 中的字面 `power` 字段）；`energy`/`joules` 不再
  识别。仍含字面 `power` 字段的旧 JSON/NDJSON 导出可用 `--y power` 选择，但
  preset 与 overview 不会加入它，`power_mw`/`power(mw)` 也不会回退到它；旧 CSV
  的 `power` 列会规范化为 `power00`。
  汇总 `temp` 预设按槽位顺序绘制所有可用的有数值 `temp0`–`temp15`（缺失或非
  数值槽位跳过），标题仍为 `Temp`；没有任何可用温度槽位时报错并给出采集提示。
  绘图标签为 `Temp1`–`Temp16`（对应 `temp0`–`temp15`；`--y temp0` 显示 `Temp1`），
  旧 JSON 中的字面 `temp` 字段标签为 `Temp`；`temp` 预设、汇总 overview 与
  `throttle` 按槽位顺序使用所有可用的有数值 `temp0`–`temp15`。加载器保留旧
  `vdie0`–`vdie3`、`vdie0(c)`–`vdie3(c)` 与 `temp_vdie0`–`temp_vdie3` 别名，
  解析为 `temp0`–`temp3`；旧 CSV 温度表头会规范化为 `temp0`–`temp3`。
  `uncore`/`uncorefreq`/`uncoremhz`/`uncore_freq` 是
  `uncore00` 的旧绘图别名；显式多 UID 图使用 `--y uncore00 --y2 uncore01`，
  `--y uncore_freq` 仍可选择旧 JSON 导出中的字面兼容字段。`freq` 预设即使
  加入 uncore UID panel，标题仍为 `Freq`。
  原 `mem_bw` 绘图字段、MiB/s 单位与别名均已移除；`--y mem_bw` 报告
  `Unknown field 'mem_bw'`，旧 CSV 的 `mem_bw` 列不被支持。
  `--y`/`--y1` 是第一个 panel，
  `--y2`..`--y10` 最多再加九个（共十个）；每个字段各占一个共享 x 轴的 panel，不使用
  左右双轴。1–5 个 panel 单列，6–10 个双列（左列 y1–y5，右列 y6–y10）。
  `--preset` 不能与 `--y*` 同时使用。
- CPU 选核：`-c/--cpu` 与 `armstat -c` 同一语法（ID/区间，如 `0-3`、`0..3`、
  `0,1,4-7`；单输入可用 `core`/`package`，选择每组首个 CPU，不做聚合）。导出中
  不存在的请求 ID 告警后跳过。未给 `-c/--cpu`、`--top` 或 `--group-by` 且导出
  超过 8 个 CPU 时，CPU 图自动取前 8 个：默认 overview 和 hotspot 按主字段的
  max 排名（overview 优先 Busy%），其他图按 avg（或 `--rank-by`）排名；标题会
  记录规则。可用 `-c/--cpu`、`--top N` 或 `--group-by` 覆盖；显式选择/分组可
  超过 8 个，估算超过 24 条线时告警。
- `--sample-range` 与闭区间 `--start-time`/`--end-time` 过滤样本；整秒结束边界
  包含整秒，仅日期结束边界覆盖本地日历日（含夏令时），小数秒为精确时刻。完整
  语义见[绘图参考](docs/REFERENCE.zh-CN.md#导出画图)；`--last N` 在过滤后只保留
  最后 N 个样本（对比时每个输入分别应用）。
- 图例和轴标签默认人类可读（`Freq`、`Busy%`、`CPU 0 · Busy%`）；单序列 panel
  不显示图例；多序列 panel 共用一个图例，CPU/分组多 panel 图每个 CPU 或分组只
  列一次（由各 panel 的 y 轴标签区分字段）；稀疏曲线加圆点、缺测保持断线。
  `--smooth`、`--title`、`-f/--format png|svg|pdf`、`-o/--out/--output`、
  `--output-dir`、`-l/--list`（`--list-fields` 的别名）、`--list-cpus` 可用。
  与 armstat CLI 一致，长选项不区分大小写且 `-`/`_` 等价；短选项区分大小写，
  `-?` 打印帮助，preset 名称与选项值不区分大小写。

拓展层（可选、显式开启）：
- 多个 INPUT 叠加对比：字段/CPU 必须严格匹配；x 轴默认按各输入相对开始时间
  （`--align wall` 使用绝对时间）；`--label` 为每个输入设一个图例标签；最多
  4 个输入、8 个 CPU。对比必须给出 `--preset` 或 `--y/--y1..--y10`；默认
  overview 仅支持单输入。
- CPU 分组/排名：`--top N`（已在主 options 中显示）配合
  `--rank-by avg|max|last`（默认 `avg`；hotspot 和默认 overview 为 `max`；
  也可调整自动 top 8 的排名），以及 `--group-by node|core` 配合
  `--aggregate avg|max|min`（对每组内全部 CPU 聚合；仅单输入）。
- `--stats` 输出每个所绘字段的 min/avg/max/p95 与峰值时刻；CPU 图额外输出所绘
  CPU/分组的排名（默认 overview 按 max Busy%，否则按首字段）、未显示的实体，以及
  其余字段的副表。
- 汇总 `--preset throttle` 使用汇总 overview 的字段与顺序（`freq`、可用的有数值
  `power00`–`power05`、可用的有数值 `temp0`–`temp15`、`ipc`、`busy_percent`），缺失字段告警后跳过，
  标题为 `Throttle`；CPU
  `--preset hotspot` 保持 Busy%+Freq 两个 panel，按 max 取前 8 个 CPU（可用
  `--top`/`-c/--cpu` 覆盖）。两者都只支持单输入。
- `--raw-labels` 恢复原始机器字段 ID（高级）。
- 被移除的 preset 可用显式配方替代：`power-temp` -> `--y power00 --y2 temp0`；
  `idle-lpi` -> `--y busy_percent --y2 idle_percent` 或显式 LPI 字段；
  `busy-bounds`/`sysstat` 与 CPU `idle`/`iowait`/`irq` -> 显式 `--y`/`--y2`
  （例如 `--y idle_percent`、`--y irq`、`--y ctx_switches --y2 interrupts`）。
  package 行与热力图/差值图/箱线等新图形属于后续研究，不在当前基础功能中。

完整语义见[绘图导出](docs/REFERENCE.zh-CN.md#导出画图)。

### HTML 报告

`armstat-plot report` 从已保存导出或 evidence bundle 生成静态、自包含的 HTML 报告：

```bash
armstat -S -f json -o summary.json -i 1 -n 60
armstat --with-cpu -f json -o cpus.json -i 1 -n 60
armstat-plot report summary.json cpus.json -o report.html

armstat --bundle evidence --with-cpu -f ndjson -i 1 -n 300
armstat-plot report evidence/ -o report.html
```

报告内嵌 Summary Overview / CPU Overview 的 SVG 图、关键指标卡片、统计表、
逐 CPU 统计、告警和溯源信息（bundle 中的 probe/manifest 元数据）。HTML 自包含：
不需要服务器、不加载外部脚本/样式、不访问网络。可传一个 summary 导出加一个 CPU
导出，或一个同时包含两者的导出；暂不支持对比报告。`--last`、`--sample-range`、
`--start-time`/`--end-time`、`-c/--cpu`、`--probe-json` 和 `--smooth` 可用于过滤
或标注报告。完整契约见 [HTML 报告](docs/REFERENCE.zh-CN.md#html-报告)。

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
armstat --bundle evidence --with-cpu -f ndjson -i 1 -n 300
```

`--bundle DIR` 写入新目录（拒绝已存在目录且绝不覆盖），包含采集文件（默认
`capture.ndjson`，显式 `-f` 可选 `capture.json`/`capture.csv`/`capture.txt`）、
`probe.json`（probe schema 2）、`fields.json`（list schema 2）、`version.txt`
与 `manifest.json`（manifest schema 1）。它仅用于区间采集，与 `-o`、`--probe`、
`--list`、`-D` 及命令模式冲突。probe 侧车由 fork 的 armstat probe 子进程按相同
权限及 CPU/Busy 来源/PMU/IPC 选择生成；它是 open-only 的，调度与每 CPU 可用性
需在采集中确认。probe/fields/version 失败会移除新建目录；之后的初始化或采集
失败保留目录并写入 error/interrupted manifest。采集遵循与其他区间输出相同的
视图规则：没有选择时仅含常用 SUM 列；`--with-cpu` 增加常用 CPU 字段/行；
`-s ...` 增加所选列组/字段；`-a`/`--all`/`-s all` 采集全部 80 个注册字段与
插槽/CPU 行。`fields.json` 含每个字段的 `common` 标记与全部 80 个注册表条目。
`-a`/`--all`/`-s all` bundle 包含汇总忙碌边界与 CPU IRQ；`-s idle` 与
`-s sysstat` 可按需选择采集。`--require-complete`
适用于有界 bundle（`-n N`）；`-n 0` 仍可用于无界采集。manifest 字段与生命周期见
[证据包](docs/REFERENCE.zh-CN.md#证据包与自动化采集)。

仍支持在分开的运行中手工收集侧车，并使用相同权限及显式 PMU/IPC 选择：

```bash
armstat --probe -f json -o probe.json      # probe_schema_version 2
armstat --list -f json -o fields.json      # list_schema_version 2
armstat -v > armstat-version.txt
armstat --with-cpu -f ndjson -o capture.ndjson -i 1 -n 300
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
常用行，`show: "all"` 取完整视图，含插槽行）、`hide`、`pmu_events` 或
`ipc` 可改变选择。MCP 没有 `--with-cpu` 参数，可用 `show` 列组/字段构建视图。
`armstat_list` 返回带 `common` 标记、`enables_cpu_rows`/`included_in_all`/`opt_in`
组元数据与人读顺序字段元数据的 v2 注册表。`armstat_capture` 或
`armstat_bundle` 的 `pmu_events` 同时包含 `cycles` 与 `instructions` 时，在 IPC
字段被选中的视图中同样返回 IPC；其他自定义列表除非请求 `ipc`，不会自动包含
IPC。它仅本地使用，不提供 command 模式工具；在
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

功耗发现把最多 6 个 `power_meter` hwmon 设备映射到汇总槽位 `power00`–`power05`：
候选为 `name` 是 `power_meter` 且直接或通过 `device/` 暴露 `power1_average` 的
`/sys/class/hwmon/hwmon*` 设备，按 hwmon 数字序号排序；label 优先取
`power1_label`，否则回退 `power1`...`power6`。更多匹配设备只作为 `--probe` 候选
报告，不生成字段。不报告内存带宽：原非主线 `mem_bytes_read` 来源已移除
（`-s membw`/`-s mem`/`-s mem_bw` 与 `-H membw` 是未知项），且主线 DDRC/CMN PMU
替代方案未实现。Uncore 频率把最多 4 个 devfreq 设备映射到 UID 槽位：
`HISI04F1:00`–`:03` 按 ACPI UID 匹配，旧式关键词匹配设备回退填充剩余槽位；更多
匹配设备只作为 `--probe` 候选报告，不生成字段。

温度发现始终使用带 label 的传感器，不依赖 NUMA。它按数字顺序扫描
`/sys/class/thermal/thermal_zoneN/temp`，label 取去空白后的 `type`（缺失回退
`thermal_zoneN`）；再按数字 hwmon 与通道顺序扫描
`/sys/class/hwmon/hwmonN/tempM_input`，label 取 `tempM_label`（缺失回退
`tempM`，不再带 `<chip>/` 前缀）。最多 16 个存在传感器按该顺序填充汇总槽位
0–15；重复 label 依次追加 `#2`、`#3`。`#2` 只去重相同 label，不做跨来源去重：
同一物理传感器（例如 SCMI 传感器）可能同时出现在 `thermal_zone` 与 hwmon 中，
标签不同时会占用两个槽位。槽位 0–15 对应汇总字段 `temp0`–`temp15`（JSON/CSV
`temp0`–`temp15`）；文本表头使用已发现 label（清理、截断到 31 字节、回退
`temp1`–`temp16`、重名追加后缀）。缺失槽位隐藏；CPU 行不含温度；负温度保留；
不提供逐核功耗/温度。原 `ARMSTAT_TEMP_POLICY` 覆盖及 legacy 模式/策略已移除，
设置它不再改变发现。详见
[传感器映射与缺失数据](docs/REFERENCE.zh-CN.md#传感器映射与缺失数据)。

编译表示范围不含 1023 以上 CPU ID；工具会告警并采样可表示的在线 CPU。没有
专门的核心聚合行。`-c core` 与 `-c package` 使用
`/sys/devices/system/cpu/cpuN/topology/core_id` 与 `physical_package_id`，按
CPU ID 升序为每个 core 或 package 选择一个在线代表 CPU；关键字必须单独使用
（混用其他 token 报 `cpu.keyword_mixed`），解析期接受（因此 `--list -c core`
可用），正常采样需要可读的 Linux 拓扑，否则报 `cpu.keyword_topology`；热插拔后
重新解析。CPU 热插拔会重建相关状态，并在重新建立基线后恢复输出。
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
temperature、PMU 对象的 JSON。probe schema 2 已不再包含 `memory_bandwidth`
段；迁移说明见 [schema 指南](schemas/README.md#probe)。`busy_source.effective`
是所选策略名，不证明数据源可读或是否发生每 CPU 回退；`nohz_full_cpus` 只是计数，
不改变数据源选择。`uncore_frequency` 对象在
`devices[]` 中按 UID 升序列出最多 4 个 UID 槽位（`{uid, device, mhz}`）；
`supported` 在至少发现一个 UID 来源时为 true，同时保留首个可用 UID（UID 最小）的
`device`/`mhz`、`candidate_count` 与 `candidates`。文本为已发现 UID 增加
`uncore_device_<i>_uid`、`_device` 与 `_mhz` 行（`i` 为数组索引，不保证等于
UID；`mhz` 不可读时打印 `unavailable`，JSON 为 `null`）。`package_power` 对象在
`meters[]` 中按槽位顺序列出最多 6 个表计（`{index, label, source, mw}`，`index`
为 0–5；`label` 为 hwmon `power1_label` 或回退 `power1`...`power6`，`mw` 可为
`null`），保留 `available`（至少一个 meter 的 `mw` 可读时为 true）、首个可读表计
（低索引优先，不是总和）的 `mw`/`source`、`candidate_count` 与 `candidates`，
不再输出歧义说明。文本新增 `power_meter_<i>_index`、`power_meter_<i>_label`、
`power_meter_<i>_source` 与 `power_meter_<i>_mw` 行，每个已发现表计一组（`i`
为数组/槽位索引 0–5；`_mw` 不可读时打印 `unavailable`）。`temperature` 对象报告
`policy`（`sensors`）、`sensor_count`、`per_core_power` 与最多 16 项按槽位排序的
`sensors[]`（`{slot, label, source, path, value_mc}`）；label 遵循上述发现规则
（`thermal_zone` 的 `type` 或 `thermal_zoneN` 回退；hwmon `tempM_label` 或
`tempM` 回退，不带 `<chip>/` 前缀），重复追加 `#2`，且为汇总表头清理前的已发现
label。文本打印 `temperature_policy`、`temp_sensors`、`per_core_power` 及
`temp_sensor_<i>_slot`/`_label`/`_source`/`_path`/`_value_mc` 行。它只在首个所选 CPU 上检查
`cycles` 和显式请求事件组，不验证调度或每 CPU 可用性；当前 `Freq` 只读
`cpuinfo_cur_freq`，`scaling_cur_freq` 仅报告可用性。`--list` 以文本（行首 `*`
标记常用字段，并带图例与 footer 说明 `-a`/`--all`/`-s all` 包含插槽行、原始 PMU
仍显式）或 list v2 JSON（`list_schema_version: 2`）报告静态注册表。发现独立于
`-s`/`-H`（显式 PMU/IPC 请求仍可能增加 requested events 探测）。

`--probe` 不能与 `-i`、`-n`、`-N`、`-l`、`-D`、命令模式或非 text/json
格式组合；`-P` 跳过 perf 探测但与显式 PMU/IPC 请求冲突。`-c`、`-B`、`-d`、
`-o` 仍可用。`--list` 接受 text/json 与 `-o`，忽略测量/视图选项，并与
`--probe`、`-D`、命令模式和非 text/json 格式冲突。完整字段表、schema 移除说明与错误规则见
[探测与列表契约](docs/REFERENCE.zh-CN.md#探测与列表契约)。

## 开发与文档

```bash
make test
make debug-test
make analyze
make target-test    # ARM64 Linux 运行检查
```

目标机验收覆盖 probe/list v2 常用元数据与字段顺序、list 文本 `*` 常用标记/图例/
footer 与组元数据（`enables_cpu_rows`、`included_in_all`、`opt_in`）、重写后的
`--help`、声明式/顺序无关的 `-s` 并集与 `-H` 减法、`-a`/`--all`/`-s all` 完整视图
（含插槽行）、已移除的 `membw` 组/`mem_bw` 字段/probe `memory_bandwidth` 段与
`ARMSTAT_REQUIRE_MEMBW`、`--with-cpu` 常用 CPU 行为、`-H all` 空选择失败、长选项
大小写/`-`/`_` 变体、短选项大小写敏感、简短未知选项错误与建议、`-c` 的
`0-3`/`0..3` 区间写法及 `core`/`package` 关键字与错误、`-s ipc` 等组行选择
（CPU IPC 行、无原始 PMU 列）、`-s sysstat` 的汇总计数与 CPU IRQ、80 字段注册表
与忙碌边界/CPU IRQ 语义、uncore UID 字段、`uncore` 组元数据与
`-s uncore`/`-s uncore_freq`/`-s uncore00`/`-H uncore`/`-H freq` 行为、probe `devices`
（含 `ARMSTAT_REQUIRE_UNCORE` 要求至少一个可读 UID 频率）、功耗表计字段与
`power` 组元数据、`-s power`/`-s power00`/`-H power` 行为、probe
`package_power.meters`（含 `ARMSTAT_REQUIRE_POWER` 要求至少一个正数 meter `mw`）、
`temp` 组元数据与 `-s temp`/`-s temp0`/`-H temp` 行为、
温度传感器与 `temp0`–`temp15` 槽位、raw dump 功耗表计与温度行（不含
`memory_read[bytes]`）、requested events 探测、输出/元数据中不含
`cpu.temp`/`cpu_temp_c`、
`-o -`、信号、有界部分采集、信号忽略状态、结构化诊断与 result、
`--require-complete`、完整证据包与 manifest 及
资源预算。汇总稳定性采样使用 `-S -a`，它现在选择全部汇总字段（含 sysstat、
功耗表计与忙碌边界），等价于 `-S -s all`；`target_resources` 额外为
`/proc/interrupts` 预留预算（proc 计数 3），不再为内存带宽预算 FD 目标；自动 FD
上限公式本身已计入暴露的 uncore UID `cur_freq` 路径与功耗表计 `power1_average`
路径（后者最多 6 个）。见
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
