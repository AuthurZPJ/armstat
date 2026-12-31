# armstat

<p align="center">
  <a href="README.md">English</a> | <b>简体中文</b>
</p>

`armstat` 是面向 ARM64 Linux 服务器的监控工具，风格接近 `turbostat`。
它观察 CPU 频率、Busy/Idle、空闲状态、功耗与能量、温度、PMU 计数和 IPC，
通过 Linux 的 `sysfs`、`procfs`、`hwmon` 与 `perf_event_open()` 采集数据，
输出带时间戳的文本、JSON、NDJSON 或 CSV，并提供绘图工具。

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
./armstat -S -a -f json -o summary.json -i 1 -n 5
sudo make install
```

`--probe` 列出可用数据源；`--probe -f json` 以 JSON 对象输出 schema 2 报告。
`--list -f json` 输出静态字段表。PMU/IPC 通常需要 root 或宽松的
`/proc/sys/kernel/perf_event_paranoid` 设置。可选指标是否可用，取决于服务器
提供的接口及发现的传感器 label。

安装后可使用 `armstat`、`armstat-plot-summary`、`armstat-plot-cpu` 和
`man armstat`。绘图另需 Python 3 与 matplotlib，采集器本身不依赖 Python。
交叉编译见[构建参考](docs/REFERENCE.zh-CN.md#构建与验证)，分阶段安装见
[安装说明](docs/REFERENCE.zh-CN.md#安装)。

## 如何读输出

| 模式 | 每个采样区间的行 |
|---|---|
| 默认 | 一行 `SUM` |
| `-a` | `SUM` 与每 CPU 动态指标，保留 CPU 拓扑 |
| `-S` | 一行 `SUM` |
| `-s cpu` | 每 CPU 频率、Busy/Idle/IOWait、LPI 驻留与可用 IPC；仅 legacy 映射包含 CPU `Temp` |
| `-s all` | 完整基础视图，包含插槽行、配置、LPI usage 与汇总温度槽位 |
| 显式 `-s` | 所选列组或字段要求的层级 |

周期采样的第一条结果在一个完整区间之后输出。`-n 1` 测量一个区间后退出，
`-n 0` 持续运行到收到中断。默认区间为一秒，接受 `0.000001`–`31536000` 秒。比率公式使用
实测窗口，它可能与请求的区间时长不同。

只输出 `SUM` 时，文本每个区间输出一行带时间的数据；其他视图按区间分块，
标明时间与实测时长。文本时间保留日期和时区，小数精简为毫秒。
表头带单位，例如 `CtxSw[/int]` 表示本区间内的计数。`-q` 只隐藏启动说明；
`--quiet-all` 还省略表头、时间和区间标记。能取得有效尺寸的交互式终端默认按
屏幕高度自动重复表头；
`-N N` 改为每 N 个样本重复，`-N 0` 关闭自动重复。重定向、管道或无法取得有效
尺寸的终端，默认只在启动和布局变化时打印表头，也可用 `-N N` 指定重复间隔。

`SUM` 中的字段按各自规则汇总：

| 字段类别 | 含义 |
|---|---|
| 频率、Busy/Idle | 所选 CPU 有效值的平均 |
| LPI 状态 | 所选 CPU 对应状态的平均，要求每个 CPU 的值都有效 |
| PMU | 所选 CPU 的区间计数之和，要求所有 CPU 事件组都有效 |
| 系统计数器 | 全局区间计数 |
| 功耗、温度、内存带宽 | 平台数据源，各自保留传感器覆盖范围；汇总温度使用槽位 0–3 |

插槽（package）行默认隐藏；使用 `-s pkg`（或 `package`）、`-s pkg_freq_mhz` 等
精确字段或 `-s all` 按需显示。它按物理 package ID 汇总所选 CPU。CPU 行使用
真实 Linux CPU 编号，按编号排序；package 拓扑仍可用于 CPU 身份识别与绘图分组。

### 主要指标

| 字段 | 单位 | 解读 |
|---|---|---|
| `Freq`、`Min`、`Max` | MHz | 当前频率采样值与配置上下限 |
| `Idle%`、`Busy%`、`IOWait%` | % | 区间利用率与 I/O 等待记账 |
| `LPI-N` | % | 状态 N 的 cpuidle 时间增量除以区间时长 |
| `LPI-N_usage` | /s | 每 CPU 状态进入次数的区间增量/秒 |
| `Power`、`Energy` | mW、J | package 传感器功耗与区间能量估算 |
| `Temp0` ... `Temp3`、CPU `Temp` | °C | 槽位 0–3；仅 legacy 映射包含 CPU `Temp` |
| `MemBW` | MiB/s | 平台内存读取字节计数器的速率 |
| `CtxSw`、`IRQs`、`SoftIRQs`、PMU | count/interval | 区间计数，不是每秒速率 |
| `IPC` | instructions/cycle | 指令数除以周期数 |

`Freq` 是瞬时采样值；`SUM` 和插槽行也只是当前 CPU 样本的平均，不是区间平均
频率或忙碌时的有效频率。显示小数位不代表传感器精度。完整的
[来源与公式](docs/REFERENCE.zh-CN.md#指标来源与计算)集中在综合参考中。

`Temp0`–`Temp3` 是汇总槽位 0–3（稳定 ID `temp_vdie0`–`temp_vdie3`）。运行时
文本表头使用已发现传感器的 label（清理并截断到 31 字节，缺省回退 `TempN`），
JSON/CSV key 仍为 `temp0`–`temp3`。默认 `sensors` 模式隐藏 CPU 行 `Temp`；
legacy `thermal-zone-index` 恢复它。
详见[传感器映射](docs/REFERENCE.zh-CN.md#传感器映射与缺失数据)。

### Busy/Idle 与 LPI

默认的 `--busy-source auto` 对所有 CPU 使用 `/proc/stat`，包括 `nohz_full`
CPU。该路径将 iowait 包含在 `Idle%` 内；`Busy% = 100 - Idle%`，因此
`IOWait%` 是补充拆分，不是第三个互斥利用率分桶。短区间会受到 `USER_HZ`
记账精度影响，解读利用率时建议使用约一秒的区间。

`--busy-source schedstat` 用于诊断，不可用时按 CPU 回退到 procstat。任务运行
时间在上下文切换时结算，当前仍在执行的时间可能未计入该区间。`task-clock`
是这一实现的兼容别名。

每个 LPI 状态直接报告自己的 sysfs 区间统计，独立于 `Idle%` 和其他可见列。
例如 `Idle%=90`、`LPI-0=10`、`LPI-1=50` 无需补齐。隐藏某个状态不会重新
分配其时间，默认也不新增 `IdleGap` 列。

cpuidle 在状态退出时结算时间。长时间空闲可能使前几个窗口显示 0，退出后的
窗口超过 100%；工具保留这些值。软件记账不能证明硬件实际进入了请求的状态。
列只暴露状态 0–7，更深状态不折叠到其他列；`--probe` 报告最多 16 个已发现状态
的内核名称，因此可见列之外的状态名也可查询。

状态缺失、禁用、读取失败或计数器回退时，对应值独立显示不可用。累计计数器
恢复时需重新建立基线，下一完整区间才能恢复统计。不可用值在文本中为 `-`，
JSON/NDJSON 中为 `null`，CSV 中为空。没有 cpuidle 支持时，LPI 列隐藏，Busy/Idle
仍可使用。若初始化后所选视图只剩 CPU 行标识而没有数据列，启动报错。

## 常用命令

```bash
armstat -n 1                           # 测量一个完整区间
armstat -D                              # 立即读取原始 proc/sysfs 快照
armstat -q -- sleep 2                    # 围绕命令执行测量一个区间
armstat -S -a -i 1 -n 10                # 扩展汇总字段
armstat -a -c 0,1,4-7                   # 选择 CPU
armstat -s cpu                         # 常用 CPU 指标，不带 SUM
armstat -s cpu,freq,idle                # 指定指标的 SUM 与 CPU 行
armstat -s freq-config                 # CPU 频率上下限、governor、boost
armstat -s idle-usage                  # 每 CPU 空闲状态进入次数/秒
armstat -s all                         # 完整基础视图
armstat -s all,membw                   # 额外请求内存读取带宽
armstat -s pkg_freq_mhz                 # 仅插槽频率
armstat -s power,temp                   # 功耗与温度
armstat -s temp                         # 汇总温度槽位
ARMSTAT_TEMP_POLICY=thermal-zone-index armstat -s cpu,temp  # Legacy CPU Temp 映射
armstat -H temp                         # 隐藏温度
armstat -H ipc                          # 不自动采集 IPC
armstat -P                             # 禁用 perf PMU 采集
armstat -s ipc                          # 仅汇总 IPC，明确报告采集问题
armstat -I                             # 周期、指令与 IPC
armstat -J                             # 区间能量
```

`--cpu` 过滤采样，包括 PMU 资源和由 CPU 数据计算的汇总值；平台传感器和全局
计数器仍保留各自范围。默认汇总基于所选 CPU，展开 CPU 行后仍保留，例如
`-a -c 0-3`；插槽行继续按显式选择输出。`-s cpu` 仍仅输出 CPU 行；只需过滤后
的汇总时使用 `-S --cpu ...`。

`freq` 选择当前频率与 UncoreFreq，`idle` 选择 LPI 驻留及 Busy/Idle/IOWait。
`freq-config`、`idle-usage` 分别选择 CPU 配置和状态进入速率。`-a` 省略这两组
及插槽行，CPU 的 `Pkg`、`Core`、`Node` 列仍用于身份识别与分组。
慢配置刷新会对已确认共享的 cpufreq policy 去重读取，并按耗时预算推进。
读取失败或过期的配置显示为不可用；`-d` 报告刷新耗时、轮询时长与数据年龄。
`MemBW` 需要显式选择：使用 `-s membw`（或 `mem`）、`-s mem_bw`，可单独请求或
与其他选择组合。默认、`-S`、`-a` 和 `-s all` 均不会自动启用它。

列组名不区分大小写，`Freq` 与 `freq` 相同。匹配顺序为列组、精确稳定字段 ID、
文本/JSON 别名。重名别名不会展开行层级；通过 `cpu`、`core`、`numa` 或稳定
CPU 字段 ID 请求 CPU 行；仅属 CPU 的别名，如 `Min`、`lpi0_usage`，也会自动展开。
`core`、`numa`、`freq-config`、`idle-usage` 自动启用
CPU 行。单独 `-s cpu` 提供常用动态指标且不带 SUM，组合选择按请求的字段与
层级输出；快捷默认不会重新启用显式 `-H` 排除的字段。独立 `-p`、`-I`、`-J`
请求保留所需的 SUM 输出。

首个 `-s` 替换之前的视图设置：`-a -s cpu` 使用 CPU 快捷视图，`-s cpu -a`
使用扩展动态视图。

`-s` 与 `-H` 接受列组或字段。首个 `-s` 建立白名单，并保留显式 `-p`、`-I`、
`-J` 请求；重复 `-s` 取并集，包括 `-s all` 的完整选择，不会重新启用被 `-H`
隐藏的无关列组；显式再选被隐藏的列组或字段可恢复。未知字段会在启动时报错并提示
`armstat --list`；非法 CPU 列表、匹配不到在线 CPU，以及不能输出任何行的选择
都会在启动时失败。不能产生数据的空选择还会给出指向 `--list`、`--probe` 以及
`-S`/汇总字段的 Next 提示。

`armstat --list` 列出字段 ID、层级、单位、文本标签、JSON key、列组和 PMU
名称；文本每行带 `groups=` 列，`--list -f json` 以 `list_schema_version: 1`
输出同一注册表，并在字段中携带 `groups` 数组。脚本中优先使用稳定字段 ID。
`armstat --help` 列出完整选项。

### 命令模式与原始快照

`armstat [选项] -- command [参数...]` 围绕命令执行测量一个区间，包含少量采集、
启动和等待开销。统计覆盖所选 CPU 和平台来源，不限于该命令的进程。默认将
统计写到 stderr，命令保留原有
stdout 和 stderr；使用 `-f json`、`ndjson` 或 `csv` 时应配合 `-o FILE`，否则
统计会与子进程 stderr 混流。命令模式不能与显式 `-i`、`-n`、`-D`、`--probe`
或 `-l` 组合。

初始化失败时不执行命令；初始化期间收到停止请求也不会启动命令，并报告中断信号。
测量成功后，即使命令失败也输出统计，并返回命令的退出码：找不到命令为 127，
其他 exec 失败为 126，被信号终止为 128 加信号编号。
监控或输出失败返回 1。INT、TERM、QUIT 转发给命令的进程组；HUP 仅在未继承
SIG_IGN 时转发，继承的 HUP 忽略状态（例如 `nohup` 下）会同时保留在 armstat
与命令中。前台终端访问和 shell 作业控制仍会保留。
命令模式拒绝 `-o -` 以及解析到 stdout 的路径（如 `/dev/stdout`、`/dev/fd/1`、
`/proc/self/fd/1`），因为子进程 stdout 会与统计共用同一输出流；请省略 `-o`
（统计写到 stderr）或使用 `-o FILE`。

`-D`/`--Dump` 不等待区间，立即输出一份诊断文本，包含累计计数器和当前传感器
读数并标明单位，不计算增量或利用率。`-c` 限定 CPU，视图和字段选择不限制快照。
其温度段打印 `temperature_policy` 与 `temp_cpu_mapping`，随后是
存在传感器时的 `Slot Label Temperature[mC] Source` 表，`Source` 为传感器路径。
它不能与命令、
显式 `-i`/`-n`、`--probe`、`-l`、非文本格式或显式 PMU/IPC 请求组合；`-q` 和
`-N` 不改变诊断正文。

### 无人值守采集与信号

区间模式会优雅处理 INT、TERM、HUP 和 QUIT。即使非交互 shell 以后台方式启动
armstat 时把这些信号设为忽略，INT、TERM 和 QUIT 仍会停止采集；继承的 HUP
忽略状态会保留，因此 `nohup` 风格的运行会继续执行。收到停止请求会打断区间
等待；若采集或输出已在进行，该区间会先完成，随后刷新已完成输出并闭合 JSON
数组；NDJSON 与 CSV 只包含完整刷新过的记录（若没有完成任何区间，CSV 可以为空）。

无界采集（`-n 0`）在停止请求后以 0 退出。有界采集（`-n N`）若在 N 个区间前被
中断，也会在写入已完成样本后以 0 退出，并在 stderr 报告：

```text
armstat: interrupted by SIGTERM after 2 of 5 requested intervals
```

已完成计数可以为 0，此时 JSON 为 `[]`。要求有界采集完整结束的自动化脚本应
检查该诊断或样本数量。命令模式沿用相同的继承 HUP 规则，并把 INT、TERM、QUIT
转发给命令的进程组，见上文。`-o -` 将统计或发现元数据写到 stdout；命令模式
会拒绝它以及 `/dev/stdout` 等 stdout 别名。

### 从 turbostat 迁移

规范选项为 `-n`/`--num_iterations`、`-N`/`--header_iterations`、
`-S`/`--Summary`、`-J`/`--Joules`、`-o`/`--out` 和 `-D`/`--Dump`。
长选项区分大小写，旧拼写和 `-O` 不再接受。`-P`/`--no-perf` 禁用 PMU 采集
及 `--probe` 的 perf 探测，与显式 PMU/IPC 请求冲突；探测只用 `--probe`。
Busy/Idle 来源选择规则保持不变。

armstat 保留自己的列组、格式和默认一秒区间，并非完全兼容的替代品。相近字段
应按以下口径解读：

| turbostat 概念 | armstat 含义 |
|---|---|
| `Avg_MHz` / `Bzy_MHz` | `Freq` 是当前 sysfs 采样值，不是区间平均或忙时频率 |
| 硬件 C0 `Busy%` | 默认 `Busy%` 来自软件 `/proc/stat` 记账 |
| 空闲驻留 | `LPI-N` 是独立 cpuidle 区间统计，合计无需等于 `Idle%` |
| 功率 W / 能量 J | `Power` 使用 mW；`-J` 在功耗旁增加估算的区间 `Energy[J]` |

### PMU

```bash
armstat -p cycles,instructions
armstat -p cache-misses,branches
armstat -p 0x11
```

默认、`-S`、`-a`、`-s all` 和 `-s cpu` 视图尝试用 `cycles,instructions` 提供
IPC，不增加原始计数列或 CPU 行。所选 N 个 CPU 需要 2N 个 perf 文件描述符。
任一 CPU 事件组初始化失败时，隐藏自动 IPC 并关闭其计数器；除 `-d` 外不报
诊断。`-H ipc` 关闭这项自动采集。其他 `-s` 白名单只有明确选择 IPC 才采集它。

`-p` 选择原始事件计数并抑制自动 IPC；需要 IPC 时加 `-I` 或显式 IPC 选择。
`-I` 显示原始 `cycles,instructions` 及 IPC，`-s ipc` 或 `-s cpu_ipc` 只请求 IPC。
显式 IPC 请求会为自定义事件列表补齐所需事件对，并在初始化失败时报告问题、
保留不可用列。自动初始化成功后，后续读取失效也保留 IPC 列，以 `-`、`null`
或空单元格表示，保持 CSV 布局。

原始事件要求 `0x` 或 `0X` 前缀，后跟不超过 64 位的十六进制数。未知或重复
名称、超过 16 个事件的列表会被拒绝。已知事件打不开时仍显示为不可用。
`mem-read` 与 `mem-write` 统计退休的加载和存储指令次数，不是字节数。
可选事件依赖具体 CPU；事件组超过硬件或文件描述符容量时，应减少 CPU 或事件数。

当事件数超过 PMU 实现的可编程计数器，或被其他 perf 用户阻塞时，perf 组可能
打开成功却从不被调度。enabled 时间推进而 running 时间未推进的区间记为未调度。
armstat 仅在同一条件的连续两个未调度区间后告警，每个未调度 episode 只告警一次。
全 CPU 未调度与部分 CPU 未调度两套诊断相互独立：各自要求连续两个同类区间，
任何不属于该类型的区间都会清零并重新武装，完全调度区间会同时重新武装两者。
若所有有测区间（enabled 时间增量非零）的 CPU 都未调度，输出强告警；若只有部分
CPU 未调度，则输出轻量告警，列出未调度/被测 CPU 数，指出这些 CPU 的每 CPU
计数器不可用，并说明汇总 PMU/IPC 需要所有所选 CPU 有效。受影响区间内相应 PMU
列不可用；请减少事件数。显式 `-p`、`-I` 或显式 PMU/IPC 选择即使没有 `-d` 也会
告警；自动 IPC 仅在 `-d` 下告警。基线读取不参与分类，从下一次读取开始评估。

显式请求失败会给出可能原因：perf 权限、文件描述符上限、CPU/事件不可用，或
该 PMU 不支持所选事件；自动 IPC 仅在 `-d` 下报告失败。

## 导出与绘图

```bash
armstat -S -a -f json -o summary.json -i 1 -n 60
armstat -S -a -f ndjson -o summary.ndjson -i 1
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

`-o`/`--out` 将统计写入文件。JSON 是区间对象数组；NDJSON 每行写入一个完整
区间对象并刷新输出，适合长期采集和实时读取。CSV 按选择输出汇总、插槽、CPU
或混合行。三种格式都含 `schema_version=9`、区间编号、实测时长和时间戳。随附
绘图加载器只接受第 9 版。
`-o -` 将统计或发现元数据写到 stdout；命令模式会拒绝它，因为子进程 stdout
会与统计共用同一输出流（`/dev/stdout` 等别名也会被拒绝）。
默认 JSON 只包含 `summary`，默认 CSV 使用 `Scope=SUM` 的汇总布局；显式选择
插槽字段或使用 `-s all` 仍可输出插槽行。

CSV 要求列布局固定。运行中能力变化导致列改变时，采集会在写入该区间前停止，
并返回非零状态；此时重新开始 CSV 采集，或使用允许字段集变化的 JSON/NDJSON。
已有输出文件只在初始化和基线采集成功后打开；后续失败保留已经写入的前缀。
开始新一轮采集会覆盖指定文件。

绘图加载器按内容识别 JSON 数组和 NDJSON。采集中断在半条记录时，可用
`armstat-plot-summary summary.ndjson --preset freq --recover-tail` 丢弃末尾
没有换行的不完整记录，并在 stderr 报告。完整坏记录和文件中间的损坏仍报错；
JSON 数组和 CSV 不支持此恢复选项。逐样本刷新不保证断电后的磁盘持久性。

绘图保留时间戳和不可用数据造成的空缺。使用输入文件的 `--list-fields` 查询
可用曲线。JSON、NDJSON 和 CSV 的 `--sample-range START:END` 都只保留所选样本，
`--cpu-filter` 还可减少保留的 CPU 曲线。向绘图脚本传入多个输入可叠加对比，
`--label` 每个输入重复一次；省略时使用文件 stem，重复名称自动编号。
`--start-time` 与 `--end-time` 在按各输入应用 `--sample-range` 之后，按闭区间
墙钟窗口过滤（ISO 8601 带偏移或本地 naive 时间，或 Unix 秒）。边界按样本精确
时间戳比较；若结束边界需要包含该秒内更晚的样本，请使用小数秒。汇总对比要求
解析出的字段或预设完全一致；CPU 对比叠加各输入所选 CPU 的交集，`--cpu-filter`
对每个输入生效。`--group-by` 与 `--top` 仅适用于单输入。自动生成的对比文件名
以 `compare__` 开头；单输入未提供 `--label` 时保留原有输出名和图例。详细规则见
[绘图参考](docs/REFERENCE.zh-CN.md#导出画图)和
[导出契约](docs/REFERENCE.zh-CN.md#输出契约)。
大图会减少渲染点，保留分桶峰谷和缺失区间边界；排名和平滑仍使用全部所选样本。
从源码运行时，以 `scripts/plot_sum.py`、`scripts/plot_cpu.py` 替代安装后的命令。

排查采样开销时，`-d` 在 stderr 报告采集、聚合、输出耗时及跳过的采样时点数。
终端或管道读取过慢会延迟采样，`duration_us` 始终记录实测区间。

### 证据包与自动化采集

使用与采集相同的权限，先在采集旁保存发现元数据：

```bash
armstat --probe -f json -o probe.json      # probe_schema_version 2
armstat --list -f json -o fields.json      # list_schema_version 1
armstat -v > armstat-version.txt
armstat -a -f ndjson -o capture.ndjson -i 1 -n 300
```

`probe.json` 与 `fields.json` 是侧车文件；区间采集仍使用 `schema_version=9`。
`probe.json` 记录身份、拓扑、候选来源、温度策略与传感器列表，以及 open-only
PMU 结果。`--probe` 仅做 open-only 检查：它在首个所选 CPU 上打开 `cycles` 和
显式请求的事件组，不验证调度或每个 CPU 的可用性，这些必须在实际采集中确认。`--list`
是静态元数据，不探测平台。若采集请求了事件，请对 `--probe` 使用相同的显式
PMU/IPC 选择（`-p`、`-I` 或 `-s ipc`），让侧车记录 requested group 的 open
结果。自动化采集建议使用有界的 `-n N`、`-o FILE` 以及 JSON 或 NDJSON；
`-n 0`（默认）会持续运行到中断。命令模式下使用机器格式时应配合 `-o`，避免
子进程 stderr 与统计混流。

`probe.json` 与 `fields.json` 是某一时刻的侧车文件，采集本身不会内嵌它们。
请将它们与采集保存在一起，不要把 open-only 探测结果当作 PMU 事件已调度或在
所有 CPU 上可用的证明；这些必须在采集样本中确认。无人值守运行时，有界
`-n N` 配合 JSON/NDJSON 是证据链最简单的做法，详见
[无人值守采集与信号](#无人值守采集与信号)。
离线对比采集时，可向绘图脚本传入多个文件，并使用 `--label` 以及可选的
`--start-time`/`--end-time` 时间窗。

## 平台限制与排查

### 范围边界

armstat 是面向 ARM64 Linux 服务器的区间采样工具。它报告 Linux
sysfs/procfs/hwmon/perf 数据源，不替代 cpupower（频率与 governor 策略管理）、
lm-sensors（完整传感器发现与配置）或 perf（任意事件跟踪与调用栈）。它不是
守护进程、远程采集器、时序数据库或 Web 仪表盘，也不提供逐核功耗或逐核温度。
证据包是保存在采集旁边的普通文件；`--probe` 与 `--list` 是发现侧车，不是内嵌
的采集元数据，也不能证明 PMU 调度或硬件行为。虚拟机/容器运行和主机结构测试
只验证契约与可移植性；每个目标型号仍需确认实际遥测结果。

功耗要求恰好一个 `power_meter/power1_average` 数据源，内存带宽要求恰好一个
`mem_bytes_read` 数据源。发现存在歧义时，指标保持不可用，`--probe` 会说明原因。

默认温度策略为 `ARMSTAT_TEMP_POLICY=sensors`（`auto` 为别名），不依赖 NUMA
拓扑。它按数字顺序扫描 `thermal_zoneN/temp`（label 取自 `type`，缺失回退
`thermal_zoneN`），再按数字顺序扫描 `hwmonN/tempM_input`（label 为
`<chip>/<sensor>`，chip 取 hwmon name、缺失回退 `hwmonN`，sensor 取
`tempM_label`、缺失回退 `tempM`），填充槽位 0–15；重复 label 依次追加 `#2`、
`#3`。槽位 0–3 对应汇总 `temp_vdie0`–`temp_vdie3` / JSON `temp0`–`temp3`；
文本表头使用传感器 label（空格、制表符和控制字符替换为 `_`，截断到 31 字节，
缺省回退 `TempN`；清理截断后仍重名的表头再追加 `#2`、`#3`）。缺失槽位的汇总
字段隐藏。通用传感器不分配给 CPU，因此
CPU 行 `Temp` 隐藏。
`ARMSTAT_TEMP_POLICY=thermal-zone-index` 是 legacy 兼容模式：仅当
`/sys/devices/system/node/nodeN` 存在时把 `thermal_zoneN/temp` 映射为槽位与
NUMA 节点 N，保留稀疏槽位、忽略 hwmon，并在发现传感器时按 CPU 的 NUMA 节点
恢复 CPU 行 `Temp`。`none` 与 `disabled` 关闭温度（`disabled` 报告策略 `none`）；
未知值导致启动失败，错误文案列出 `sensors`、`auto`、`thermal-zone-index`、
`none` 与 `disabled`。负温度保留。
此后端不提供逐核功耗或逐核温度。

```bash
ARMSTAT_TEMP_POLICY=thermal-zone-index armstat -s cpu,temp
```

编译表示范围不含 1023 以上的 CPU ID；工具会告警并采样可表示的在线 CPU。
当前没有专门的核心聚合行。CPU 热插拔会重建相关状态，在重新建立基线后恢复输出。

数据缺失或异常时，先检查：

```bash
armstat --probe
armstat --list
armstat -d -i 1 -n 2
```

`--probe` 报告平台身份、CPU 拓扑、候选来源（`package_power_candidates`、
`mem_bw_candidates`、`uncore_freq_candidates`）、温度策略与传感器
（`temperature_policy`、`temp_cpu_mapping`、`temp_sensors`，以及每个传感器的
`temp_sensor_<i>_slot`/`_label`/`_source`/`_path`/`_value_mc`，仅 legacy 模式
额外含 `_numa_node`）、Busy/Idle 策略、cpufreq 可用性（`cpufreq_cpu`、
`cpufreq_driver`、`cpufreq_cpuinfo_cur_freq`、`cpufreq_scaling_cur_freq` 与
`freq_source`）以及 PMU open-only 结果。文本以 `armstat probe` 和
`probe_schema_version: 2` 开头；
`-f json` 输出 JSON 对象，顶层为身份/拓扑标量
（含 `nohz_full_cpus`），并含 `cpu`、`idle`、`busy_source`、`cpufreq`、
`uncore_frequency`、`package_power`、`temperature`、`memory_bandwidth` 和 `pmu`
对象；`temperature` 含 `policy`、`cpu_temp_mapping`、`sensor_count`、
`per_core_power` 和 `sensors`（`slot`、`label`、`source`、`path`、`value_mc`、
`numa_node`）。`--list` 报告静态字段注册表；`-f json` 输出
`list_schema_version: 1`，包含 groups、fields 和 PMU events。PMU 探测只在首个
所选 CPU 上打开 `cycles` 及显式请求的事件组，不验证调度或每 CPU 可用性；这些
仍需通过实际采集确认。探测
报告 `pmu_cycles`、`pmu_probe_cpu`、`pmu_cycles_errno`，以及显式请求时的
`pmu_requested_*`；`-P` 跳过 perf 探测。当前 `Freq` 仍只读取
`cpuinfo_cur_freq`；`scaling_cur_freq` 仅报告可用性。`--probe` 的发现范围不受
`-s`/`-H` 选择影响（显式 PMU/IPC 请求仍可能增加 requested events 探测）。

`--probe` 不能与 `-i`、`-n`、`-N`、`-J`、`-l`、`-D`、命令模式或非 text/json
格式组合；`-P` 跳过 perf 探测，但与显式 PMU/IPC 请求冲突。`--probe` 仍可使用
`-c`、`-B`、`-d` 和 `-o`。`--list` 接受 text/json 与 `-o`，忽略测量/视图
选项，并与 `--probe` 和非 text/json 格式冲突。

完整契约见[探测与列表契约](docs/REFERENCE.zh-CN.md#探测与列表契约)。

## 开发与文档

```bash
make test
make debug-test
make analyze
make target-test    # ARM64 Linux 运行检查
```

目标机验收还检查 probe schema 2、JSON probe 结构、温度策略/传感器列表
（含 `cpu_temp_mapping: false`）、requested events 探测、list JSON、raw dump
温度表以及默认 `-a` CSV 不含 `cpu.temp`；还检查文本 `--list` 的 `groups=`
列组、区间/list/probe 的 `-o -` 输出且不创建名为 `-` 的文件、INT/TERM/HUP/QUIT
优雅停止、JSON/NDJSON/CSV 有界采集的部分捕获诊断、继承 SIGHUP 忽略状态的
保留，以及继承 INT/TERM/QUIT 忽略状态被覆盖后的停止行为。
目标机稳定性测试按 CPU 数和可用频率/空闲源计算文件描述符上限；最多 16 个温度
传感器由 64 个预留位置覆盖，并检查预热后的持续增长。

- [综合参考](docs/REFERENCE.zh-CN.md)：架构、公式、导出、绘图、构建、安装与目标机验收。
- `man armstat`：安装后的命令行手册。
- 源码目录中的 `AGENTS.md`：代码与文档维护规则。

项目采用 GPL-2.0 许可证，完整文本见 [COPYING](COPYING)。
