# armstat

<p align="center">
  <a href="README.md">English</a> | <b>简体中文</b>
</p>

`armstat` 是一个类似 `turbostat` 的 ARM64 Linux 服务器监控工具，采集 CPU 频率、
Busy/Idle、idle 状态、功耗、温度、PMU 计数与 IPC，读取 Linux `sysfs`、`procfs`、
`hwmon` 和 `perf_event_open()` 接口，并导出带时间戳的文本、JSON、NDJSON 或 CSV。
项目还提供离线绘图、JSON Schema、结构化诊断、一键证据包和可选的 MCP stdio 适配器。

初始目标平台是 **Huawei Kunpeng**。其他 ARM64 系统可能提供兼容的基础指标；每个
Kunpeng 型号部署前都需要通过[目标机验收](docs/REFERENCE.zh-CN.md#arm64-目标机验收)，
仅靠容器测试不能证明硬件支持。

## 快速开始

在 ARM64 Linux 上使用 C 编译器和 `make` 构建，需要挂载 `/proc` 与 `/sys`：

```bash
make
./armstat --probe
./armstat -i 1 -n 5
./armstat --with-cpu -i 1 -n 5
./armstat -a -i 1 -n 5
./armstat -S -f json -o summary.json -i 1 -n 5
sudo make install
```

`--probe` 显示可用数据源，`--probe -f json` 输出 schema 2 报告；`--list -f json`
输出 list v2 元数据；`--bundle DIR` 写出证据目录。默认视图（`armstat` 或 `-S`）输出
常用 SUM 列；`--with-cpu` 增加常用 CPU 列与 CPU 行；`-a`/`--all`（等价于 `-s all`）
选择全部已注册字段以及插槽和 CPU 行。原始 PMU 列仍需 `-p`/`-I` 或 `-s pmu` 显式请求。
PMU/IPC 通常需要 root 或放宽 `/proc/sys/kernel/perf_event_paranoid`；可选遥测取决于
服务器提供的接口与发现的传感器 label。

安装后提供 `armstat`、`armstat-plot`（子命令 `summary`、`cpu`、`report`）、
`armstat-mcp`、`PREFIX/share/armstat/schemas` 下的 JSON Schema 以及 `man armstat`。
绘图需要 Python 3 与 matplotlib；采集器和 MCP 适配器不依赖第三方 Python 包。完整契约见
[综合参考](docs/REFERENCE.zh-CN.md)。

预编译的 ARM64 Linux 包发布在 [Releases](https://github.com/AuthurZPJ/armstat/releases)
页面：openEuler 24.03 LTS aarch64 RPM（用 `sudo yum install ./armstat-*.rpm` 安装）以及
可重定位的安装 tar.gz。对于 openEuler 24.03 LTS，还可以使用
[GitHub Pages yum 源](https://authurzpj.github.io/armstat/)，添加
`https://authurzpj.github.io/armstat/armstat.repo` 后直接按包名安装：

```bash
sudo curl -fsSL -o /etc/yum.repos.d/armstat.repo \
  https://authurzpj.github.io/armstat/armstat.repo
sudo yum install -y armstat
```

RPM 会自动安装 `python3-matplotlib`；tar.gz 需要目标机已有 Python 3 与 matplotlib 才能
绘图。构建和仓库说明见 [packaging/README.md](packaging/README.md)。

## 如何读输出

默认输出常用列，人读顺序固定：

- **SUM 常用列**：`Freq`、`Uncore00`–`Uncore03`、`Busy%`、`IPC`、功耗槽位
  （`power1`–`power6` 或发现的 label；JSON/CSV 为 `power00`–`power05`）、温度槽位
  （`Temp1`–`Temp16` 或发现的 label；JSON/CSV 为 `temp0`–`temp15`）以及
  `LPI-0`–`LPI-N`（发现的 cpuidle 状态，最多 8 个）。
- **CPU 常用列**（`CPU` 后）：`Pkg`、`Core`、`Node`、`Freq`、`Min`、`Max`、
  `Governor`、`Boost`、`Busy%`、`IPC`、`LPI-0`–`LPI-N`。

`IPC`、uncore UID、功耗表计、温度传感器和 LPI 状态仅在可用且被发现时出现；未发现的槽位
隐藏。

| 模式 | 行与列 |
|---|---|
| 默认、`-S`、`--summary` | 一行 `SUM`，37 个常用 SUM 字段；运行时约为 21 + 发现的温度传感器（无温度时 21 个基础列） |
| `--with-cpu` | 无显式 `-s`：常用 SUM + 18 个常用 CPU 字段/行，无插槽行。有显式 `-s`：所选字段 + 18 个常用 CPU 字段/行（不补常用 SUM）；插槽行跟随选择 |
| `-s cpu` | 仅常用 CPU 列/行（18 个），无 SUM |
| `-a`、`--all`、`-s all` | 全部 80 个字段 + 插槽与 CPU 行；原始 PMU 仍需显式请求 |
| `-s ...` | 声明式并集；不自动加常用默认列；`-H` 做减法 |
| `-S -a`、`-S --all`、`-S -s all` | 仅汇总的完整视图：45 个汇总字段，无 CPU/插槽行 |

`Uncore00`–`Uncore03` 是仅汇总的当前频率点采样（MHz），对应 ACPI `HISI04F1` devfreq
UID 00–03；旧的关键词匹配 devfreq 设备填充剩余 UID 槽位（最多 4 个）。`power00`–
`power05` 是仅汇总的每表计功耗（mW），最多 6 个 `power_meter` hwmon 设备。
`temp0`–`temp15` 是 16 个仅汇总的温度槽位（°C），label 来自发现的 thermal/hwmon
传感器或静态 `Temp1`–`Temp16`），机器键固定。CPU 行不带温度、功耗或 uncore 字段。
发现与 label 规则见[传感器映射与缺失数据](docs/REFERENCE.zh-CN.md#传感器映射与缺失数据)。

`Freq` 是当前点采样，不是区间平均或忙碌频率。`Busy%` 是 procstat 的非空闲补集
（`100 - Idle%`，其中 `Idle = idle + iowait`）；它包含 steal 以及已计入 user/nice
的 guest 时间，因此在 VM 上表示“非空闲”而不是硬件 C0。汇总和插槽均值只对有效 CPU
取平均，分母可能变化。内核 iowait 不可靠且可能下降，armstat 独立校验 idle 和 iowait；
超过测量区间的 delta 会被 clamp。LPI 状态是独立的 cpuidle 统计，其和不等于 `Idle%`。
详见 [Busy/Idle 与 LPI](docs/REFERENCE.zh-CN.md#busyidle-与-lpi)。

非常用字段不在默认视图中：

- **SUM 非常用**：`Idle%`、`IOWait%`、`TotlBusy%`、`AnyBusyMin%`、`AnyBusyMax%`、
  `CtxSw`、`IRQs`、`SoftIRQs`。
- **CPU 非常用**：`LPI-0_usage`–`LPI-N_usage`、`Idle%`、`IOWait%`、`IRQ`（`cpu_irq`）。
- **插槽**：`Pkg`、`Freq`、`Busy%`、`Idle%`、`IOWait%`、`CPUs`；用 `-s pkg`、
  `-s package`、精确插槽字段或 `-a`/`--all`/`-s all` 请求。

`TotlBusy%` 是有效所选 CPU `Busy%` 之和（`0..N*100`）；`AnyBusyMin%` 是有效所选
CPU 的最大 `Busy%`，`AnyBusyMax%` 是 `min(100, TotlBusy%)`。在 procstat 模式下，
它们是对“至少一个所选 CPU 忙碌”的保证性（可能偏松）上下界，不是时间维度的最小/最大值，
也不是硬件 Any，且在 schedstat 模式下不作为时间界。每 CPU `IRQ` 是该 CPU 在
`/proc/interrupts` 中对应列的区间 delta（跳过全局错误行）；汇总 `IRQs` 是全局
`/proc/stat` 的 `intr` delta，两者不保证相等。详见
[每 CPU IRQ](docs/REFERENCE.zh-CN.md#每-cpu-irq)。

`-S` 抑制 CPU/插槽行。`-s freq`、`-s idle`、`-s ipc`、`-s pmu`、`-s sysstat`
也会选择 CPU 行；要仅汇总请用 `-S -s ...`。在 `-S` 下没有任何数据列的选择（如
`-S -s cpu` 或 `-S -s pkg`）会在启动时报错。只有发现阶段才可能变空的选择（如无传感器
时的 `-S -s temp`）会在发现后以 `runtime.no_output_columns` 失败。`--list`、`--probe`
和 `-D` 忽略视图选择。

**窄终端：** 默认列不会自动减少。存在 8 个 LPI 状态和最多传感器时，默认 SUM 表很宽。
可靠的窄配方是 `-S -s summary_freq_mhz,busy_percent`；`-S -s freq` 只在 uncore UID
列很少或没有时才窄。交互式 TTY 文本在表格超过终端宽度时会打印一次性提示；管道、重定向、
显式 `-N` 和 `--quiet-all` 不提示。详见[文本](docs/REFERENCE.zh-CN.md#文本)。

## 常用命令

```bash
armstat -n 1                           # 一个完整区间（常用 SUM）
armstat -D                             # 立即输出一次原始 proc/sysfs 快照
armstat -q -- sleep 2                  # 围绕命令采集一个区间
armstat --with-cpu -i 1 -n 10          # 常用 SUM + 常用 CPU 行
armstat --with-cpu -c 0,1,4-7          # 指定 CPU
armstat --with-cpu -c core             # 每个 core 选一个代表 CPU
armstat -s cpu                         # 仅常用 CPU 列/行，无 SUM
armstat -s freq,idle                   # SUM + CPU 频率/利用率/LPI
armstat -S -s idle                     # 仅汇总 Busy/Idle/IOWait + bounds
armstat -s sysstat                     # 汇总计数器 + CPU IRQ 行
armstat -s cpu_irq                     # 仅每 CPU IRQ
armstat -S -s summary_freq_mhz,busy_percent  # 最窄汇总配方
armstat -a                             # 全部 80 字段 + 插槽/CPU 行
armstat -a -H uncore                   # 完整视图但不含 uncore UID
armstat -a -H cpu                      # 仅汇总 + 插槽行
armstat -s power,temp                  # 功耗表计与温度
armstat -S -s power00                  # 单个功耗表计
armstat -H power                       # 隐藏功耗表计
armstat -H temp                        # 隐藏温度
armstat -s ipc                         # SUM + CPU IPC，无原始 PMU
armstat -s pmu                         # 原始 PMU（默认 cycles,instructions）
armstat -p cycles,instructions         # 原始计数 + 所选视图中的 IPC
armstat -I                             # IPC + 原始 cycles/instructions
armstat -P                             # 禁用 perf 采集
```

选择是声明式且与顺序无关的：重复 `-s` 合并为一个并集，`-H` 无论位置始终做减法。
`-a` 不是 `--with-cpu` 的别名；`--export` 与 `-O` 被拒绝。`-H cpu`/`-H pkg`/
`-H pmu`/`-H ipc`/`-H uncore`/`-H freq`/`-H all` 分别按字段或行做减法；`-H all`
清空一切，在参数解析阶段以 `runtime.no_output_columns` 失败。完整规则见
[字段选择](docs/REFERENCE.zh-CN.md#字段选择)。

`-c`/`--cpu` 过滤采样资源和 CPU 派生的 SUM 值。它接受 CPU ID/区间（`0,1,4-7`、
`0..3`）或独立关键字 `core`/`package`（每组第一个在线 CPU，不做聚合）。关键字必须单独
使用；`-c core` 在静态解析阶段可用，但采样要求 Linux topology 可读。导出中不存在的
请求 ID 在绘图中跳过并告警。详见 [CPU 过滤](docs/REFERENCE.zh-CN.md#cpu-过滤)。

`-p` 追加原始事件列。同时包含字面量 `cycles` 和 `instructions` 的列表在选择了 IPC
字段时也计算 IPC；单独 `-p cycles` 不会。`-I` 补充缺失的基线对并显示原始计数与 IPC；
`-s ipc` 选择汇总/CPU IPC 而不含原始计数；`-s pmu` 选择原始 PMU 而不含 IPC。`-P`
禁用 perf 并与显式 PMU/IPC 请求冲突。显式失败保留不可用列；自动 IPC 除非 `-d` 静默。
完整规则见 [PMU](docs/REFERENCE.zh-CN.md#pmu)。

命令模式（`armstat [options] -- command [args...]`）围绕命令采集一个区间，包含采集、
启动与等待开销。统计默认写 stderr，子进程保留 stdout/stderr；JSON/NDJSON/CSV 请用
`-o FILE`。返回子进程退出码（127/126/128+signal），监控/输出失败返回 1。INT/TERM/
QUIT 转发给子进程组，继承的 SIGHUP 忽略保留；`-i`、`-n`、`-D`、`--probe`、`-l`
与命令模式冲突。详见[输出生命周期](docs/REFERENCE.zh-CN.md#输出生命周期)。

区间模式优雅处理 INT/TERM/HUP/QUIT 并闭合 JSON 输出。被中断的有界采集（`-n N`）仍以 0
退出并保留已完成样本，同时打印 `armstat: interrupted by SIGTERM after 2 of 5 requested
intervals`；`--require-complete` 会让这种情况以 1 退出并报告
`runtime.incomplete_capture`。`-n 0` 持续运行直到被停止。详见
[信号与部分采集](docs/REFERENCE.zh-CN.md#信号与部分采集)。

`-D` 输出一次原始快照，包含累计计数与当前传感器，不含 delta/rate，并忽略视图选择；支持
功耗表计、uncore UID 和温度传感器行，见[文本](docs/REFERENCE.zh-CN.md#文本)。

从 turbostat 迁移时，armstat 保留自己的字段组、格式与一秒默认间隔：

| turbostat 概念 | armstat 含义 |
|---|---|
| `Avg_MHz` / `Bzy_MHz` | `Freq` 是当前 sysfs 采样，不是区间/忙碌频率 |
| 硬件 C0 `Busy%` | 软件 procstat 非空闲补集（不含 idle/iowait；含 steal/guest） |
| `Totl%C0` | `TotlBusy%`，有效所选 CPU `Busy%` 的软件求和 |
| `Any%C0` | ARM64 无通用等价；`AnyBusyMin%`/`AnyBusyMax%` 是保证性（可能偏松）procstat 界 |
| `IRQ` | 汇总 `IRQs` 来自全局 `/proc/stat`；每 CPU `IRQ` 来自 `/proc/interrupts` |
| Idle residency | `LPI-N` 是独立 cpuidle 统计，其和不等于 `Idle%` |
| Power in W | `power00`–`power05` 是每表计 hwmon 功耗（mW）；不提供能量/joules |

## 导出与绘图

```bash
armstat -S -f json -o summary.json -i 1 -n 60
armstat --with-cpu -f csv -o cpus.csv -i 1 -n 60
armstat-plot summary summary.json
armstat-plot summary summary.json --preset temp
armstat-plot summary summary.json --preset temp --chart box
armstat-plot summary summary.json --preset busy --chart hist
armstat-plot summary summary.json --y power00 --y2 temp0
armstat-plot summary summary.json --preset throttle --stats
armstat-plot cpu cpus.csv
armstat-plot cpu cpus.csv --preset hotspot
armstat-plot cpu cpus.csv --preset busy --chart heatmap
armstat-plot cpu cpus.csv --preset busy --chart bar --top 8
armstat-plot summary before.json after.json --preset freq \
  --label before --label after
armstat-plot report summary.json cpus.csv -o report.html
```

JSON 是区间对象数组；NDJSON 每行一个完整对象，适合长采集；CSV 按 scope 使用汇总/插槽/
CPU/混合行。都带 `schema_version=9`、区间序号、测量时长与时间戳；加载器只接受版本 9。
默认 JSON/CSV 为常用 SUM 字段；`--with-cpu` 增加 18 个常用 CPU 字段；`-a`/`--all`/
`-s all` 增加插槽与全部 80 个字段；原始 PMU 仍需显式请求。CSV 布局固定：能力变化导致列
变化时，采集会在受影响区间之前停止；请重启 CSV 或改用 JSON/NDJSON。`-o -` 写 stdout；
命令模式拒绝它和 stdout 别名。详见 [JSON](docs/REFERENCE.zh-CN.md#json)、
[NDJSON](docs/REFERENCE.zh-CN.md#ndjson) 与 [CSV](docs/REFERENCE.zh-CN.md#csv)。

绘图工具是已保存导出的离线查看器。JSON 数组、NDJSON 和当前 CSV 按内容识别；
`--recover-tail` 丢弃末尾一个截断的 NDJSON 记录。`armstat-plot summary` 画汇总导出，
`armstat-plot cpu` 画逐 CPU 导出，`armstat-plot report` 生成 HTML。没有 `--preset`/`--y`
时，summary 画可用的 `freq`/uncore、功耗、温度、`ipc` 和 `busy_percent`
（`Summary Overview`）；CPU 画可用的 `freq`、`busy_percent` 和 `ipc`
（`CPU Overview`）。缺失字段跳过并告警。

`--chart` 选择渲染方式：`line`（默认）画时间序列 panel；summary 额外支持 `box`、`hist`
分布图；CPU 额外支持 `heatmap`（CPU/组 × 时间，默认显示全部所选 CPU）、`bar`（平均值
排名 + min–max 须线）和 `box`（逐 CPU/组分布）。非折线图仅支持单输入，不使用
`--smooth`，自动文件名追加图表类型。

1–5 个 panel 的 Summary 折线图在每个多序列 panel 旁单独显示图例；单序列 panel 不显示图例。
6–10 panel 网格、单 panel 超过 16 条序列以及 CPU/组图共用一个图例。

汇总 preset：`freq`、`power`、`temp`、`busy`、`ipc`、`throttle`（与 overview 同字段/
顺序；仅单输入）。CPU preset：`freq`、`busy`、`ipc`、`hotspot`（Busy%+Freq，按 max
Busy% 取前 8；仅单输入）。`power`/`temp` 画所有可用数值槽位，label 为 `Power1`–
`Power6` 与 `Temp1`–`Temp16`。`--y`/`--y1` 加 `--y2`..`--y10` 最多十个 panel。旧
`power`/`temp` JSON 字段仍可用 `--y power`/`--y temp` 选择；旧 CSV 的 `power`/温度
表头会规范化到 `power00`/`temp0`–`temp3`；MemBW 与 energy 不是绘图字段。多输入进入
对比模式（字段严格一致，按 elapsed 或 wall 对齐，最多 4 输入 × 8 公共 CPU）。完整
绘图规则见[导出画图](docs/REFERENCE.zh-CN.md#导出画图)。

### HTML 报告

`armstat-plot report` 从已保存导出或证据包生成静态、自包含的 HTML 报告，内嵌
Summary/CPU Overview SVG 图、Summary 分布箱线图、CPU 热力图、指标卡片（含 Uncore、每个
功耗表计与 Temp）、统计表、逐 CPU 统计、告警和溯源信息。不需要服务器、外部脚本或网络。
支持一个 summary 导出加一个
CPU 导出，或一个合并导出；不支持对比报告。`--last`、`--sample-range`、`--start-time`/
`--end-time`、`-c/--cpu`、`--probe-json`、`--smooth` 可过滤或标注报告。详见
[HTML 报告](docs/REFERENCE.zh-CN.md#html-报告)。输入必须带一致的逐样本 scope；没有默认
overview 字段的 section 会跳过并告警。

## 证据包与自动化采集

`schemas/` 下有五个 Draft 2020-12 schema：list v2、interval v9、probe v2、diagnostics v1
和 manifest v1。`make schemas` 从 `--list -f json` 重新生成；`make schema-check`（也属于
`make test`）校验。`armstat --list -f json` 是静态元数据，`--probe` 读取实时能力。详见
[schemas/README.md](schemas/README.md) 与
[探测与列表契约](docs/REFERENCE.zh-CN.md#探测与列表契约)。

结构化诊断与完整性检查：

```bash
armstat --diagnostics=json --require-complete -S -f json \
  -o capture.json -i 1 -n 5
```

`--diagnostics=json` 向 stderr 写 JSON Lines（`diagnostic_schema_version: 1`），包含
error/warning/info/debug 事件与最终 result 记录；stdout 仍是正常数据流。
`--require-complete` 让被中断的有界采集以 1 退出并报告 `runtime.incomplete_capture`，
而不是默认的 0。详见[结构化诊断](docs/REFERENCE.zh-CN.md#结构化诊断)。

一键证据包：

```bash
armstat --bundle evidence --with-cpu -f ndjson -i 1 -n 300
```

`--bundle DIR` 新建目录，包含采集文件（默认 NDJSON）、`probe.json`、`fields.json`、
`version.txt` 与 `manifest.json`；已存在目录会被拒绝且永不覆盖。它仅支持区间模式，与
`-o`、`--probe`、`--list`、`-D` 和命令模式冲突。probe/fields/version 失败会删除新目录；
之后的失败会保留目录并写入 error/interrupted manifest。详见
[证据包与自动化采集](docs/REFERENCE.zh-CN.md#证据包与自动化采集)。

MCP 适配器（`armstat-mcp`）通过 stdio 使用换行分隔的 JSON-RPC 2.0，提供
`armstat_list`、`armstat_probe`、`armstat_capture`、`armstat_bundle`；`--self-test`
运行 hermetic 自测。capture/bundle 要求有界迭代、强制 JSON 诊断/`--require-complete`、
执行超时并返回结构化错误。MCP 没有 `--with-cpu`/`-S`；使用 `show`/`hide`。详见
[MCP 适配器](docs/REFERENCE.zh-CN.md#mcp-适配器)。

## 平台限制与排查

armstat 是面向 ARM64 Linux 服务器的区间采样器，不替代 cpupower、lm-sensors 或 perf，
也不是 daemon、远程采集器、时序数据库或 Web 仪表盘。VM/容器运行与主机结构测试只验证
契约和可移植性；请在每个目标型号上确认遥测。详见
[范围边界](docs/REFERENCE.zh-CN.md#范围边界)。

功耗发现将最多 6 个 `power_meter` 设备映射到 `power00`–`power05`；uncore 最多 4 个
UID 槽位；温度最多 16 个 thermal/hwmon 槽位（重复 label 加 `#2`，不做跨来源去重，因此
同一物理传感器可能占两个槽位）。不报告内存带宽。完整发现规则见
[传感器映射与缺失数据](docs/REFERENCE.zh-CN.md#传感器映射与缺失数据)。

CPU ID 大于 1023 不可表示；armstat 告警并继续采样可表示的在线 ID。`-c core`/`-c package`
要求 Linux topology 可读，并在热插拔后重新解析。每 CPU IRQ 依赖可读的
`/proc/interrupts`、所选 CPU 列和至少一行完整 per-CPU 计数；否则只有受影响 CPU 的 IRQ
不可用。

数据缺失或异常时，先运行：

```bash
armstat --probe
armstat --list
armstat -d -i 1 -n 2
```

`--probe` 报告身份、拓扑、cpufreq、Busy/Idle 策略、idle 状态名、uncore 设备、功耗表计、
温度传感器和 open-only PMU 结果。它不能与 `-i`、`-n`、`-N`、`-l`、`-D`、命令模式或
非 text/JSON 格式组合。`--list` 是静态元数据，与 `--probe`、`-D`、命令模式和非
text/JSON 格式冲突。精确字段见
[探测与列表契约](docs/REFERENCE.zh-CN.md#探测与列表契约)。

## 开发与文档

```bash
make test
make debug-test
make analyze
make target-test    # ARM64 Linux 运行时检查
```

目标机验收覆盖元数据、选择、probe/list、格式、信号、诊断、证据包、资源、能力标志
（FREQ、PMU、CPUIDLE、POWER、TEMP、UNCORE）与 summary soak（`-S -a`）；资源监视与 soak
为可选项，需将 `ARMSTAT_SOAK_ITERATIONS` 设为正数（CI 使用 1000）。详见
[ARM64 目标机验收](docs/REFERENCE.zh-CN.md#arm64-目标机验收)。

非 ARM 主机上运行 `make O=/tmp/armstat-build test`；目标机验收、NDJSON 运行时和真实
MCP 数据需要 ARM64 Linux；绘图需要 matplotlib，终端测试需要 PTY。详见
[构建与验证](docs/REFERENCE.zh-CN.md#构建与验证)。

- [综合参考](docs/REFERENCE.zh-CN.md)：架构、公式、完整契约、导出、绘图、诊断、证据包、
  schema、MCP、构建、安装与目标机验收。
- [schemas/README.md](schemas/README.md)：schema 校验示例与限制。
- `man armstat`；贡献规则见源码树 `AGENTS.md`。

项目使用 GPL-2.0 许可证，见 [COPYING](COPYING)。
