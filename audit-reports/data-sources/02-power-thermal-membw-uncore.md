# 数据源审计：Power / Energy / Temperature / MemBW / UncoreFreq

- 审计对象：`power_mw`、`energy_joules`、`temp_vdie0..3`、`mem_bw`、`uncore_freq`。
- 审计方式：只读精读实现、`--probe`/`--list` 元数据、文档与测试；用主线内核文档与源码核对 ABI；未修改生产代码或现有文档，未在目标 ARM64 机器上运行采样。
- 基线：当前工作区（`src/` 未改；工作区中另有并行的 `scripts/plot_*`、`tests/test_plot_*`、`README*`、`docs/REFERENCE*`、`man/armstat.8` 改动，非本次审计产生；本报告只读，引用行号以本次审计时的工作区为准）。
- 判定：A 合适；B 有条件合适（可用但存在 ARM64/语义/可用性/命名限制，需要文档或实现改进）；C 不合适/需替换或收窄语义；D 数据源缺失/无法通用。
- 结论总览：**未发现确定性的 P0 数值换算或聚合错误**；主要风险是来源覆盖、旧内核路径兼容、字段语义与可用性。

## 1. 摘要

| 字段 | 结论 | 一句话判断 |
|---|---|---|
| `power_mw` | **B** | 标准 ACPI hwmon ABI、µW→mW 正确；但只认 `name=="power_meter"` 且只查新路径，旧内核会漏；多表计/多 socket 不可用；称为 “package power” 过强。 |
| `energy_joules` | **B** | 由同一功率源做端点梯形积分，公式正确；是估计值而非硬件能量计数器；误差主要来自硬件平均窗口与采样间隔；`energyN_input` 存在但不通用。 |
| `temp_vdie0..3` | **C** | 温度 ABI、m°C→°C、负温度、标签与去重实现正确；但前 4 个“已发现槽位”可能是板级/环境/NVMe/SCMI 重复传感器，`temp_vdie` 命名与“任意发现槽位”语义冲突，且没有 CPU/package 映射。 |
| `mem_bw` | **C**（按通用主线 ARM64 口径可判 **D**） | `/sys/class/memory/mem*/mem_bytes_read` 未找到主线 ABI/代码证据，高度疑似厂商/BSP 特定接口；多 `mem*` 设备时 unique 匹配会直接不可用；只读字节、单位由属性名推断；`MemBW` 命名偏宽。 |
| `uncore_freq` | **C** | 主线 Kunpeng `hisi_uncore_freq` 驱动存在，但 devfreq 设备名是 ACPI `HISI04F1:NN`，关键词表匹配不到；还漏掉 `memory-controller`/`dmc`/`ddr`/`dram`/`bus`/`actmon`/`mbus` 等常见 ARM64 devfreq；多设备 unique 失败；Hz→MHz 正确；“UncoreFreq” 对 Kunpeng 成立、对通用 ARM64 偏 x86 语义。 |

**P1 问题（按目标影响排序）**

1. Power 旧内核路径：6.15 之前 `power1_average` 在 `/sys/class/hwmon/hwmonX/device/`，当前只查 `/sys/class/hwmon/hwmonX/power1_average`。
2. Power 来源语义：只匹配 ACPI `power_meter`；其他 hwmon 电源传感器被漏掉；多表计/多 socket unique 失败；单个表计可能测的是整机/机箱而非 CPU package。
3. Temperature 槽位语义：`thermal_zone` 优先、按数字顺序取前 4，可能把板级/环境/NVMe/SCMI 重复传感器放进 `temp_vdie0..3`。
4. MemBW 非主线：来源、单位、作用域均依赖厂商 BSP；多 `mem*` 设备、32 位回绕、只读带宽命名都有风险。
5. UncoreFreq 发现失败：主线 Kunpeng 驱动设备名 `HISI04F1:NN` 不在关键词表；多 uncore domain 时 unique 匹配也不可用。
6. 文档/元数据不足：Power 未说明 ACPI/驱动/路径/平均窗口；MemBW 未说明厂商特定；Uncore 关键词表未文档化；温度槽位未明确“可能非 CPU”。

## 2. 逐字段表

| 字段 | 实际源路径与发现规则 | 采样方式 / 单位换算 | ABI / ARM64 可得性 | 结论 | 关键证据 |
|---|---|---|---|---|---|
| `power_mw` | 扫描 `/sys/class/hwmon/hwmonN/name`，仅 `strcmp(name, "power_meter")==0`，再要求 `/sys/class/hwmon/hwmonN/power1_average` 存在；候选数必须恰好为 1 | 每个采样端点读一次 `power1_average`；取前后端点均值；`raw µW / 1000` 截断为整数 mW；baseline 用 delta=0 初始化 | 主线 `acpi_power_meter`（ACPI 4.0、ACPI000D）的 hwmon 名；不是所有 ARM64/Kunpeng 都有；6.15 前路径在 `hwmonN/device/`；其他 hwmon 电源芯片名称不同 | B | `src/platform/power_sensor.c:30-31,164-215`；`src/platform/power_sensor.c:142-162`；`src/core/aggregator.c:345-353`；`src/platform/power_interval.c:93-101` |
| `energy_joules` | 无独立源；由 `power_mw` 的端点均值积分 | 端点梯形：`E = ((P_prev+P_cur)/2) * delta_s / 1000`（mW→J）；区间值，非累计 | 依赖 Power 可得；无硬件能量计数器路径；ACPI `power_meter` 不暴露 `energyN_input` | B | `src/platform/power_interval.c:59-104`；`src/output/columns.c:271-274`；`docs/REFERENCE.md:148-159` |
| `temp_vdie0..3` | 先按数字顺序扫描 `/sys/class/thermal/thermal_zoneN/temp`（label=`type`），再按数字顺序扫描 `/sys/class/hwmon/hwmonN/tempM_input`（label=`<chip>/<tempM_label>`）；最多 16 个，按顺序填 0..15；summary 只暴露 0..3 | 每个采样读一次；m°C / 1000.0 → °C；负温度保留；单槽读失败只清该槽 mask | thermal_zone/hwmon temp ABI 均为主线；但“前四个”与 CPU/package 无绑定；hwmon 会包含 NVMe、板级 LM75、SCMI 等；SCMI 可能同时注册 thermal zone 与 hwmon | C | `src/platform/power_sensor.c:339-409`；`src/platform/power_sensor.c:500-524`；`src/output/columns.c:112-124,405-420`；`src/output/formatter_values.c:173-191` |
| `mem_bw` | 扫描 `/sys/class/memory/`，匹配目录名以 `mem` 开头的条目，再要求 `mem_bytes_read` 存在；候选数必须恰好为 1 | 每个采样读累计字节；`Δbytes * 1e6 / Δus / 1024²` → MiB/s；`current < previous` 视为 reset，区间不可用；首样本/恢复后先建基线 | **未找到主线 ABI/代码证据**；主线内存热插拔是 `/sys/devices/system/memory`；主线 ARM64 内存带宽通常走 perf PMU（如 HiSilicon DDRC PMU、ARM CMN）；该接口应为厂商/BSP 特定 | C（通用口径 D） | `src/platform/membw.c:44-88,117-141,151-179,187-215`；`src/core/sample_cache.c:775-780`；`src/core/aggregator.c:340-343` |
| `uncore_freq` | 扫描 `/sys/class/devfreq/<entry>/cur_freq`；仅当 `<entry>` 小写名称包含 `uncore/interconnect/fabric/noc/cci/ccn/cmn` 之一；候选数必须恰好为 1 | 每个采样读一次 `cur_freq`（Hz 点样本）；`Hz / 1e6` → MHz；summary only | devfreq 是主线类；Kunpeng 有主线 `hisi_uncore_freq`（ACPI `HISI04F1`，v6.17+；openEuler OLK-6.6 有回移），但设备名是 `HISI04F1:NN`，不被关键词匹配；其他 ARM64 devfreq 多为 `memory-controller`/`dmc`/`bus`/`actmon`/`mbus`/`cci` | C | `src/platform/cpufreq.c:236-259,261-308,482-495`；`src/core/sample_cache.c:534-553`；`src/output/formatter_record.c:141-142` |

## 3. 详细发现

### P0（明显错误数值 / 错误聚合）

**未发现确定性的 P0。** 已逐项核对：

- Power：hwmon ABI 的 `powerY_average` 单位是 microWatt；`acpi_power_meter` 的 `_PMM` 经驱动 `*1000` 后正是 µW，代码 `/1000` 得 mW，单位链正确（`power_sensor.c:157-158`；外部 `drivers/hwmon/acpi_power_meter.c`、`Documentation/ABI/testing/sysfs-class-hwmon`）。`is_microwatts` 恒为 1（`power_sensor.c:211`），依赖 hwmon ABI 的 µW；主线 ABI 下正确，但若厂商 BSP 的 `power_meter` 不遵守单位约定会整体 1000 倍偏差。整数除法会截断 <1 mW，但不构成明显错误。
- Energy：`(mW * s) / 1000 = J`，与测试 `100000/120000 mW, 1 s -> 110 J` 一致（`test_core_logic.c:793-815`）；失效后 `power_gap` 会阻止跨缺失窗口积分并在恢复后重建基线（`power_interval.c:65-86`），这部分行为正确；问题在“估计语义/误差”而非公式。
- MemBW：`bytes * 1e6 / us / 1024²` 对 bytes 计数器是正确的 MiB/s 换算（`membw.c:169-176`；`test_core_logic.c:817-838`）。
- Temp：m°C→°C、负温度、槽位 mask 均正确（`formatter_values.c:173-179`；`test_temperature.c:227-278`）。
- Uncore：`cur_freq` 为 Hz（devfreq/OPP 主线口径），`/1e6` 得 MHz 正确（`formatter_record.c:141-142`；`probe.c:239-241`）。

若严格以 turbostat `PkgWatt` 语义衡量，`Power` 的“package”声明是语义错误而非计算错误，见 P1-2。

### P1（典型 ARM64 目标不可用 / 误导）

#### P1-1 Power 旧内核路径不兼容（6.15 之前会漏掉已存在的 `power1_average`）

- 当前实现只检查 `/sys/class/hwmon/%s/power1_average`（`src/platform/power_sensor.c:191-194`）。
- 主线 `acpi_power_meter` 在 v6.15 之前使用 `hwmon_device_register()`，`power1_average` 等属性挂在 ACPI 设备上，用户侧路径是 `/sys/class/hwmon/hwmonX/device/power1_average`；v6.15 起改用 `hwmon_device_register_with_info()` 才迁到 `/sys/class/hwmon/hwmonX/power1_average`。上游 commit `16746ce8adfe04f9ff8df75c1133286ba93c0e17` 的提交说明明确写了 old/new 路径；v6.14 源码仍是旧注册方式，v6.15 已是新方式。
- 影响：Kunpeng 920 常见的 4.19/5.10/6.6 系 BSP 内核（未回移该转换时）即使有 ACPI000D power meter，也会被报成 0 候选、Power 不可用；`--probe` 看不到任何候选，用户很难定位。
- 同类路径差异也适用于 `power1_average_interval` 等属性。
- 建议：发现时同时检查 `<hwmon>/power1_average` 与 `<hwmon>/device/power1_average`（或解析 `device` symlink/父设备），并在 `--probe` 报告实际命中的路径；新增 fixture 测试覆盖两条路径。

#### P1-2 Power 只匹配 ACPI `power_meter`，且 “package power” 语义过强

- 名称过滤是硬编码的 `name == "power_meter"`（`power_sensor.c:30,188`）；其他 hwmon 电源传感器不会进入候选：
  - 主线 `ina2xx` 的 SY24655 支持 `power1_average`（`HWMON_P_AVERAGE`），hwmon 名是芯片名（如 `sy24655`），不是 `power_meter`；
  - `power_supply_hwmon` 为电源/电池注册 `HWMON_P_INPUT | HWMON_P_AVERAGE`，hwmon 名来自 power supply 名（如 `AC`、`battery`）；
  - `scmi-hwmon` 以 `scmi_sensors` 暴露 `powerN_input`；PMBus 核心以芯片名暴露 `powerX_input`；它们既不叫 `power_meter`，也没有 `power1_average`。
- 这些遗漏**不一定是 bug**：它们通常是板级 rail、PSU、电池或 SCMI 传感器，不能不加区分地求和成“CPU package power”。真正的问题是当前文档/列描述把它们统称为 package power，而没有说明只接受 ACPI power meter：
  - `columns.c:234-237`：“Package power averaged from the interval endpoints”；
  - `README.md:248`：“Package sensor power”；`man/armstat.8:564`：“endpoint-average package power”；
  - 实际 ACPI power meter 的 `_PMD` 可指向多个被测域，`power1_is_battery` 还可能表示电池；驱动文档只保证“ACPI 4.0 power meter 的平均功率”，不保证是 CPU package。
- 多电源/多 socket：候选数必须恰好为 1（`power_sensor.c:196-207`）。若系统有多个 ACPI000D（如每 socket/每域一个）或多个 `power_meter` hwmon，`Power` 直接不可用；若只有一个整机/机箱表计，则把整机平均功率当成 package power 展示。代码没有 `measures/`、`power1_is_battery`、`model_number` 的检查，也没有显式源选择。
- 建议：
  1. 将文档/列描述收窄为“ACPI power meter（`power_meter` hwmon）平均功率”，并明确它不等同于 turbostat `PkgWatt`；若要保留 “package” 字样，应要求显式配置或平台白名单。
  2. 在 `--probe` 报告表计身份（`model_number`/`power1_is_battery`/`measures/` 是否存在）与 `power1_average_interval`，帮助判断作用域。
  3. 不要把任意 `power1_average` 自动相加；如扩展，优先支持显式 `--power-source`/配置选择，并对多表计给出“逐表计”或明确失败。
  4. 若产品目标要求“每 socket 功耗”，当前单标量字段无法表达；需要 per-package 字段/行或明确说明不支持。

#### P1-3 `power1_average` 是硬件平均窗口，端点梯形积分会引入滞后/平滑误差

- ACPI power meter 返回的是可配置平均间隔上的平均功率；驱动 `update_meter()` 还会在 `caps.sampling_time`（ms）内复用缓存值；`power1_average_interval` 单位 ms（hwmon ABI）。代码完全没有读取该 interval（`power_sensor.c` 无相关路径）。
- `power_interval.c:93-101` 假设两端点之间线性变化，取 `(prev+cur)/2`。当 `power1_average` 本身是“过去 N ms 的平均”时：
  - 采样间隔 < 硬件平均窗口或 `sampling_time`：连续读数可能相同/高度相关，短时尖峰被平滑，梯形积分低估瞬态；
  - 采样间隔 > 硬件平均窗口：两端点只是两个尾随平均，负载在区间中段突变时误差大；
  - 例如 1 s 区间内 0.5 s 200 W、0.5 s 100 W，若两端点都读到 100 W，估计 100 J，真实约 150 J（约 33% 低估）；实际误差取决于相位与窗口。
- 代码也没有校验 `delta_us` 与 `power1_average_interval` 的关系；`power1_average` 读成功不等于读数已刷新。
- 建议：读取并上报 `power1_average_interval`/`min`/`max`（`--probe` 与 `-d`）；文档明确“Power 是硬件平均、Energy 是端点估计”，建议采样间隔不小于平均窗口；如可能，对 `delta_us < interval` 给出诊断而非静默给出高置信度数值。无需为了能量精度改用 `power1_input`（ACPI 驱动也没有），保持与 Power 同源更重要。
- 关于更直接的硬件能量源：hwmon ABI 定义了 `energyY_input`（累计 microJoule，部分 INA238/SCMI 等驱动可提供），但 `acpi_power_meter` 不提供，且各驱动是否提供、作用域（rail/设备/package）不统一，单位也需按 µJ→J 处理并考虑累计回绕/重置。若未来接入，建议作为独立可选字段/后端，明确来源与作用域，不要用它静默替换当前与 Power 同源的估计值。

#### P1-4 温度前 4 槽可能不是 CPU die：thermal_zone 优先 + 无类型过滤 + SCMI 重复注册

- 扫描顺序固定：先所有 `thermal_zoneN`（按数字序），再所有 `hwmonN/tempM_input`（按数字序），按发现顺序填 0..15（`power_sensor.c:345-406`）。summary 只暴露 0..3（`columns.c:405-420`），没有 label/type 过滤、没有 CPU/package 映射、没有跨来源去重。
- ARM64 上常见的非 die 候选：
  - ACPI 热区 `acpitz`（thermal ABI 文档示例就是 `acpitz`），可能是机箱/板级热区；
  - SoC/板级 thermal zone（`soc-thermal`、`board` 等）与 hwmon 板级芯片（LM75/TMP 系列，hwmon 名随芯片）；
  - NVMe：主线 `nvme` hwmon 以 `nvme` 为名暴露 `temp1_input`（Composite 等），会出现在 hwmon 扫描中；
  - SCMI：`scmi-hwmon` 把温度传感器同时注册为 hwmon（`scmi_sensors/tempN_input`）和（若 DT 有 thermal zone）thermal zone；同一物理传感器可能占两个槽位，且标签不同（如 thermal zone 的 type vs `scmi_sensors/<name>`），不会被 `#2` 去重逻辑识别。
- 因此：只要系统有 ≥4 个可发现 `thermal_zoneN/temp` 的 thermal zone，`temp_vdie0..3` 全部来自 thermal zone；不足 4 个时，剩余槽位按 hwmon 枚举顺序补入，可能是 NVMe/板级传感器，也可能是 CPU/SoC 传感器，取决于驱动注册顺序。**没有 ABI 保证前 4 个是 CPU die。**
- 测试 fixture 反而演示了这种语义：`thermal_zone0..2` 是 `soc-thermal/unused/board`，`hwmon0/1` 是 `scmi_sensors` 的 `board` 重复项，`hwmon2` 是 `soc_thermal/cluster`（`test_temperature.c:185-216`）；测试证明排序/去重正确，也说明前 4 槽可以是 board/重复标签。
- 建议（按侵入性从小到大）：
  1. 文档明确：`temp_vdieN` 只是“第 N 个已发现传感器槽位”，可能是板级/环境/NVMe/SoC 传感器，不是 CPU die 温度保证；`--probe`/`-D` 的 label/path/source 是唯一可靠映射。
  2. 在 interval JSON/CSV 之外提供可机读的槽位元数据（或要求随 capture 保存 `probe.json`）；当前 interval 导出只有 `temp0..3` 数值（`formatter_record.c:229-235`），无法区分来源。
  3. 如坚持 `temp_vdie` 语义，需按 label/type 筛选（如仅 `cpu`/`die`/`package`/`socket`/`soc` 关键词或明确白名单），并做 CPU/package 映射；无法映射时该槽应不可用而不是塞入任意传感器。更好的方向是把字段改名为通用 `temp_slot0..3`（保留 text label/JSON `tempN` 兼容），另设显式 `vdie` 字段或让用户配置映射。
  4. 对 SCMI 这类双注册来源做去重（同一物理 sensor 的 thermal_zone 与 hwmon 只保留一个），或至少避免同一传感器占据两个 summary 槽位。
  5. 保持负温度、m°C→°C、重复标签 `#2/#3` 的现有行为（这些实现是正确的）。

#### P1-5 `temp_vdie` 命名、标签/JSON 键与导出元数据

- 字段 ID 仍是 `temp_vdie0..3`（`columns.c:112-124`），但 description 已写 “Temperature of discovered sensor slot N”；运行时 text header 使用发现标签（`columns.c:699-731`），JSON/CSV key 是 `temp0..3`（`columns.c:113`）。因此：
  - 文本表头通常能显示真实来源（如 `nvme/Composite`），这是好的缓解；
  - `--list`/选择语法/脚本看到的仍是 `temp_vdieN`，且 loader 保留 `vdie0`、`vdie0(c)`、`temp_vdie0` 等旧别名（`scripts/armstat_loader.py:113-124`）；
  - interval JSON/CSV 只有 `temp0..3` 数值，没有 label/source/path；`--probe` 有完整 `{slot,label,source,path,value_mc}`（`probe.c:272-303`、`probe.h:79-82`），`-D` raw dump 也打印 label/path（`formatter_raw.c:214-232`）。
- 命名冲突是真实的：`temp_vdie` 暗示 die 温度，但实现和文档已把它定义为通用 discovered sensor slot；机器消费者若只看 CSV/JSON 的 `temp0`，无法知道它是不是 die。
- 建议：保留机器 key `temp0..3` 的兼容性可以接受，但应把字段 ID/文档语义改成“sensor slot”，或在 `--probe`/manifest 中强制携带槽位映射；loader 的 `vdie` 别名可保留为兼容但应在文档标注 deprecated。

#### P1-6 MemBW：非主线、厂商/BSP 特定接口；unique 匹配与回绕风险

- 发现逻辑：`opendir("/sys/class/memory")`，匹配名字以 `mem` 开头的条目，要求 `mem_bytes_read` 存在，候选数必须为 1（`membw.c:54-88`）。
- 主线核对：
  - 主线 `Documentation/ABI/testing` 中未找到 `mem_bytes_read` 或 `/sys/class/memory` 的 ABI 文档；主线内存热插拔类路径是 `/sys/devices/system/memory`（`drivers/base/memory.c` 的 `memory_subsys`），不是 `/sys/class/memory`；
  - 本次主线 ABI 文档与主线代码结构未找到该路径；Bootlin 标识符检索未命中（旁证；其检索页对已知符号也未返回结果，不作为唯一否定依据）；
  - 主线 ARM64 内存带宽通常通过 perf uncore PMU 获取（如 `drivers/perf/hisilicon/hisi_uncore_ddrc_pmu.c`、`drivers/perf/arm-cmn.c`），而不是该 sysfs 路径。
  - 结论：**未找到主线证据；该接口很可能是 HiSilicon/Kunpeng BSP 或特定厂商内核的私有接口**（不排除某个 out-of-tree 驱动；但当前仓库未给出处/文档）。
- 风险：
  - 多 `mem*` 设备（多 socket/NUMA/DDRC 各一个 `memN`）时 `candidate_count != 1`，指标不可用；大型多路系统恰恰最容易出现多实例。没有求和/按 NUMA 聚合策略。
  - 只读 `mem_bytes_read`，没有写计数器；`MemBW` 标签易被读成总带宽，虽然 description/REFERENCE/man 写的是 read（`columns.c:277`、`docs/REFERENCE.md:151`、`man/armstat.8:573`）。
  - 单位由属性名推断为 bytes；无厂商文档/单位探测。若 BSP 计数器是 64B 事务、KiB 或 per-DDRC 分片，换算会整体偏差。
  - 回绕：`current < previous` 一律按 reset 处理（`membw.c:160-161,204-207`）。64 位计数器可忽略回绕；若厂商暴露 32 位计数器且高带宽下在采样间隔内回绕，会每个区间都判为 reset，长期不可用。代码不检测位宽，也不尝试模回绕。
  - 采样口径：`delta_us` 是两次 snapshot 开始时间之差（`collector.c`），counter 读取发生在采集流程后段（`sample_cache.c:775-780`，在 freq/idle/power 之后）；短间隔下读取偏移与驱动刷新延迟会引入误差。计数器读取失败/重置会重设基线，行为安全（不伪造 0）。
- 建议：
  1. 文档/README/`--list` 明确标注：这是厂商/BSP 特定接口，不是主线 ABI；标准 ARM64 内核上通常不存在，`MemBW` 默认不可用属预期。
  2. 若保留该路径，增加 `--probe` 的 source/单位/候选说明，并在多 `mem*` 时明确“歧义不可用”；若要支持多实例，需先定义“求和还是按 socket”并避免把分片当总量。
  3. 主线替代方案：用 HiSilicon DDRC PMU / ARM CMN 等 perf 事件计算读写带宽（需要 root/perf 权限），或作为可选后端而不是默认假设。
  4. 增加 fixture：多 `mem*`、非 `mem` 条目、缺失属性、counter reset、32 位回绕（若确认位宽）等。

#### P1-7 UncoreFreq：关键词启发式漏掉主线 Kunpeng `HISI04F1` 与常见 ARM64 devfreq 名称

- 当前发现：`/sys/class/devfreq` 下检查 `cur_freq` 存在，且目录项名称（`entry->d_name`）小写包含 `uncore/interconnect/fabric/noc/cci/ccn/cmn`；唯一匹配才可用（`cpufreq.c:236-259,261-308`）。`/sys/class/devfreq/<dev>/name` 属性也返回父设备名（devfreq 核心 `name_show`），代码没有读取；更关键的是，它没有检查父设备驱动/ACPI HID。
- **主线 Kunpeng 反例**：`drivers/devfreq/hisi_uncore_freq.c`（`ARM_HISI_UNCORE_DEVFREQ`）匹配 ACPI HID `HISI04F1`，Kconfig 说明“HiSilicon Kunpeng SoCs…uncore domain contains system interconnects and L3 cache”。该驱动以 `devm_devfreq_add_device(dev, ...)` 注册，devfreq 类设备名取 `dev_name(dev)`（`drivers/devfreq/devfreq.c` 的 `dev_set_name(&devfreq->dev, "%s", dev_name(dev))`）；ACPI 平台设备名是 `HID:instance`（`drivers/acpi/scan.c` 的 `"%s:%02x"`；`drivers/acpi/acpi_platform.c` 用 `dev_name(&adev->dev)` 作为平台设备名），即 `/sys/class/devfreq/HISI04F1:00`、`HISI04F1:01`。名称不含任何关键词，**该驱动设备不会被匹配；若系统没有其他关键词 devfreq，`--probe` 报 0 候选、UncoreFreq 不可用**（openEuler 25.03/OLK-6.6 有该驱动回移；上游主线自 v6.17-rc1 起包含，v6.16 及更早没有）。
- 其他 ARM64 常见 devfreq 名称也不在表内：RK3399 DMC 的 DT 节点 `memory-controller`（`rk3399-base.dtsi`）、i.MX8M DDRC 的 `memory-controller@3d400000`、i.MX bus、Allwinner mbus、Exynos bus、Tegra actmon 等；若厂商用 `ddr`/`dram`/`dmc` 命名也都不命中；`mtk-cci-devfreq` 的 `cci` 能命中（这是合理命中）。`cmn/ccn` 在主线是 PMU 驱动（`arm-cmn`/`arm-ccn`），不是 devfreq，通常不会出现在 `/sys/class/devfreq`。
- 多设备/误匹配：
  - 即使把 `HISI04F1` 加入匹配，多 socket/多 die 的 `HISI04F1:00`/`:01` 仍会触发 `candidate_count != 1` 而不可用；代码没有 per-domain 输出/聚合策略。
  - 关键词是子串匹配，可能命中名称含 `noc`/`fabric`/`interconnect` 的非目标 devfreq（例如某些 GPU/NPU/总线设备）；一旦恰好唯一，就会在默认 SUM 的 `UncoreFreq` 列显示错误设备的频率。默认 common 视图会因 `has_uncore_freq_support()` 而显示它（`columns.c:223-226,405-407`），风险高于仅在显式选择时显示。
- Hz→MHz 换算正确（`formatter_record.c:141-142`、`probe.c:239-241`）；`cur_freq` 是点样本，不是区间平均，列描述已说明（`columns.c:225`）。
- 命名：Kunpeng 的 `hisi_uncore_freq` 确实把“system interconnects + L3 cache”称为 uncore，所以 “UncoreFreq” 对 Kunpeng 目标并非纯粹 x86 误用；但通用 ARM64 的 devfreq 多为内存控制器/总线/CCI，叫 “UncoreFreq” 会误导。建议保留 `uncore_freq` ID 兼容，但描述/标签区分“devfreq domain frequency（Kunpeng uncore；其他 SoC 可能是 memory controller/bus/CCI）”，并在 probe/输出中带 device 标识。
- 建议：
  1. 发现逻辑增加 `HISI04F1`（大小写不敏感）或父设备驱动名 `hisi_uncore_freq` 匹配；同时考虑读取 `/sys/class/devfreq/<dev>/related_cpus`（驱动自定义属性）与 `/sys/class/devfreq/<dev>/device/driver`，而不是只匹配目录名。
  2. 多设备时不要静默失败或任选：提供 per-domain 字段/按 `related_cpus` 映射到所选 CPU，或显式设备选择/明确聚合规则（频率不可相加；可用均值/主域或要求 `-c` 选中单域）。至少 `--probe` 列出所有设备与 `related_cpus`。
  3. 文档列出匹配规则（当前只写“unique matching devfreq”），并说明 `HISI04F1`/常见名称的覆盖；`--list` description 同步。
  4. 增加 fixture：`HISI04F1:00`、`HISI04F1:01`、`memory-controller`、`dmc`、`bus`、`cci`、无关含 `noc` 名称、多候选、`cur_freq` 缺失/为 0。
  5. 同步 `tests/target_resources.py:124` 的关键词表（它复制了发现规则）；否则修发现后 FD 预算测试会漂移。

### P2（文档 / 测试 / 命名 / 一致性改进）

#### P2-1 `delta_us==0` 的 Energy=0.0 与 `columns.c` 的“零长度不可用”描述不一致

- `power_interval.c:74-86`：当 `delta_us==0 && !power_gap` 时，`interval_avg_power_mw = current_power`、`interval_energy_joules = 0.0`；当 `delta_us==0 && power_gap` 时才为 NAN。`test_core_logic.c:796-798` 明确断言 baseline 调用（delta=0）返回 avg=100000、energy=0.0。
- `columns.c:273-274` 的 Energy availability 写的是“Requires valid power readings at both interval endpoints; unavailable when power is unavailable or the interval is zero-length.” 这与上述 0.0 路径矛盾。
- 正常主循环不会输出零长度区间：初始 baseline 调用 `calculate_interval_stats()` 后丢弃（`armstat.c:383`）；`armstat.c:712-721` 跳过 `interval_delta_us==0` 的 snapshot；`consume_sampling_gap()` 对零长度基线调用 `calculate_interval_stats()` 后丢弃（`armstat.c:549-565`）；command baseline 也先 reset 再 delta=0，completion 明确拒绝零 delta（`armstat.c:775-815`）。因此这是**潜在契约/测试/文档不一致**，不是当前正常采样可见的错值；但若未来把基线 stats 输出或新增调用方，会显示 `0.00 J` 而不是 `-`。
- 建议：二选一并统一测试/文档：① 零长度一律让 avg/energy 为 NAN，仅用 `prev_power_reading=current_power` 建立基线（需调整 `test_core_logic.c:796-798` 的期望）；或 ② 保留 baseline 0.0 语义，但修改 `columns.c` availability 文案为“无有效前序端点时不可用；零长度基线不输出”，并在 REFERENCE 说明。

#### P2-2 `--probe` 元数据缺口

- 已有：uncore `supported/device/mhz/candidates`（`probe.c:212-243`）；power `available/mw/source/candidates`（`probe.c:245-270`）；temp `policy/sensor_count/per_core_power/sensors[{slot,label,source,path,value_mc}]`（`probe.c:272-303`）；mem_bw `supported/source/candidates`（`probe.c:305-324`）。
- 缺口：
  - Power 未报告 `power1_average_interval`/min/max、`power1_is_battery`、`measures/`；无法判断平均窗口与作用域；
  - Uncore 没有像 power/mem 那样的 ambiguity note（`probe.c:609-612,625-628` 有 note；uncore 无）；多候选只能看 `candidate_count`；
  - MemBW 未报告单位/是否 bytes、是否厂商接口；
  - 温度在 `--probe` 有 label/source/path，但 interval JSON/CSV 没有；文档未明确“interval 导出不带槽位映射”。
- 建议：为 probe schema 增加可选字段（注意 probe_schema_version 仍为 2 时只能加可选属性，或按项目规则升版）；至少文档说明现有字段的限制。

#### P2-3 测试与 fixture 的证明边界

- `test_temperature.c` 是唯一覆盖真实发现逻辑的 fixture：私有 sysfs 树覆盖 thermal_zone 优先、数字排序、hwmon label 组合、重复标签 `#2`、负温度、单槽读失败、16 槽上限（`test_temperature.c:185-216,227-340`）。它**证明**排序/标签/去重/单位/负值/上限；**不能证明**真实 ARM64 前 4 槽是 CPU die、SCMI 双注册去重、NVMe/板级传感器会如何占位。
- `test_core_logic.c:793-838` 证明 Power/Energy 梯形与 MemBW 数学、失败重基线；不覆盖发现/路径/单位来源。
- `test_probe_output.c:114-173,206-253` 用合成 report 证明 probe 文本/JSON 的候选、note、sensor 字段格式；不执行发现。
- `test_sample_collection.c:108-113,323-359` mock `read_uncore_freq`，只证明采集 gating/读取次数；不覆盖 devfreq 名称发现。
- `test_runtime_smoke.c:205-220,2405-2425` 用合成 stats/record 证明序列化、getter、可见性；不证明来源语义。
- `test_target_arm64.sh` 可在 `ARMSTAT_REQUIRE_{POWER,TEMP,MEMBW,UNCORE}=1` 时强制要求对应源（`test_target_arm64.sh:31-34,905-947`），并检查 probe 计数/路径一致性（`524-617,657-709`）；但默认 `0`，不要求时接受不可用；且没有“该温度槽必须是 CPU die / 该 uncore 设备必须是 Kunpeng uncore”的语义 ground truth。
- `tests/target_resources.py:93-141` 复制了温度/电源/uncore/membw 的发现规则与关键词表；实现改动后必须同步，否则资源预算测试会误判。
- 结论：fixture 证明“契约与算法”，不证明“来源合适/语义正确”；这与文档自述（`docs/REFERENCE.md:1662-1664`）一致，但当前对 Power/MemBW/Uncore 的发现几乎没有 fixture，回归风险高。

#### P2-4 其他精度/采样细节

- 采样时间口径：`delta_us` 是两次 snapshot 开始时间之差，而 power/mem 读取在采集后段（`sample_cache.c:859-866`）；对 1 s 默认间隔误差小，对亚秒/高抖动采集可能偏移。可接受，但文档可注明“interval 以 snapshot 起点计”。
- Power 整数截断：`raw/1000` 丢弃亚 mW；若未来接入小功率 rail，建议内部保留 µW 或四舍五入。
- hwmon 温度例外：hwmon ABI 允许少数芯片用 `temp*` 文件报告 mV 而非 m°C（`Documentation/hwmon/sysfs-interface`）；当前对所有 hwmon temp 通道统一 `/1000` 为 °C。对 ARM64 服务器常见的 CPU/SoC/NVMe 传感器不构成问题，但对任意板级芯片是潜在误读；至少文档注明该 ABI 例外。
- 阈值/告警：代码未读取 `power1_average_interval`、`temp*_crit`、`power1_alarm` 等；这不影响数值正确性，但限制诊断能力。

## 4. 文档 / `--list` / `--probe` / 测试一致性

| 主张/契约 | 实现/证据 | 一致性评估 |
|---|---|---|
| `Power` 是 package power（`columns.c:236`；`README.md:248`；`man/armstat.8:564`） | 实际只接受 `name=="power_meter"` 的 ACPI 4.0 power meter（`power_sensor.c:188`）；ACPI 表计作用域由固件 `_PMD` 决定，可能是整机/域，不保证 CPU package | **声明过强**；应改为 ACPI power meter average，或明确平台白名单 |
| Power 需要唯一 `power_meter/power1_average`（`README.md:827-830`、`man/armstat.8:914-918`、`docs/REFERENCE.md:310-313`） | 唯一匹配准确（`power_sensor.c:196-207`）；但未说明 hwmon 名过滤、ACPI 驱动、旧内核 `device/` 路径、`power1_average` 平均窗口、其他 hwmon 电源芯片为何被排除 | **不完整**；路径/驱动/作用域/窗口需补充 |
| Energy 是估计值（`docs/REFERENCE.md:157-159`；`README.md:249,514`；`man/armstat.8:564-565`） | 实现确实是端点梯形；列 availability 另称零长度不可用，与 delta=0 返回 0.0 矛盾（P2-1） | 估计语义一致；零长度契约不一致 |
| `temp_vdie0..3` 映射“前四个已发现传感器槽位”（`docs/REFERENCE.md:150,162-165,330`；`README.md:278-283`；`columns.c:117-122`） | 扫描顺序/标签/去重/负值实现与文档一致（`power_sensor.c:339-409`；`columns.c:699-731`） | **机制描述一致**；但未明确警告槽位可能是 board/ambient/NVMe/SCMI 重复；`temp_vdie` 命名仍暗示 die |
| 温度发现不分配给 CPU，CPU 行无温度（`docs/REFERENCE.md:323-325,337`） | `per_core_power` 恒 0；无 CPU 温度字段（`power_sensor.c:526-529`；`formatter_record.c:229-235`） | 一致；但 summary 的 `temp_vdie` 也没有 package 映射，需说明“不是 die 保证” |
| MemBW 唯一 `/sys/class/memory/mem*/mem_bytes_read`，读带宽（`docs/REFERENCE.md:151`；`README.md:251,827-830`；`man/armstat.8:573,914-918`） | 实现一致（`membw.c:54-88`）；但文档未说这是非主线/厂商 BSP 接口，也未说多 `mem*` 会不可用 | **缺 vendor-specific 声明**；通用 ARM64 用户会误以为标准源 |
| UncoreFreq 唯一匹配 devfreq `cur_freq`（`docs/REFERENCE.md:141,312-313`；`README.md:829-830`；`man/armstat.8:532`） | 实现还要求目录名命中未文档化的关键词表（`cpufreq.c:236-259`）；主线 Kunpeng `HISI04F1:NN` 不命中；多设备失败 | **文档与发现规则不一致**；需列出匹配规则并修 HISI04F1/多域 |
| `--list` 描述：Power 需唯一 `power_meter/power1_average`；Uncore 需唯一 devfreq；Temp 是 discovered sensor slot；MemBW 需唯一 `mem_bytes_read`（`columns.c:117-122,225-226,236-237,273-278`） | 与实现基本一致；`--list` 是静态元数据，温度 label 固定 `Temp0..3`，不反映运行时标签 | 基本一致；缺 ACPI/vendor/关键词/作用域说明 |
| `--probe` 报告候选路径/计数/温度 label+source+path（`docs/REFERENCE.md:933-966`） | 实现一致（`probe.c:212-324,597-629`）；ambiguity note 仅 power/mem；power 无 average interval；interval 导出无 label | 大部分一致；P2-2 缺口 |
| 测试验证真实来源/ARM64 行为 | fixture 只覆盖温度发现；power/membw/uncore 发现无 fixture；target test 默认不强制，且只做格式/一致性检查 | **覆盖不足**；不能从 `make test` 推断目标机 Power/MemBW/Uncore 可用或语义正确 |

## 5. 建议清单（按优先级）

**P1（先做）**

1. **Power 路径兼容**：`discover_package_power_sensor()` 同时检查 `<hwmon>/power1_average` 与 `<hwmon>/device/power1_average`（或解析 `device` symlink），记录实际路径；增加旧/新路径 fixture（`power_sensor.c:191-194`；测试可仿照 `test_temperature.c` 的私有 sysfs 树）。
2. **Power 语义与文档收窄**：把 “package power” 改为“ACPI power meter average（`power_meter` hwmon）”，说明 ACPI000D/`acpi_power_meter`、`power1_average` µW、平均窗口 ms、不保证 CPU package、其他 hwmon 电源传感器（PMBus/INA/SCMI/power_supply）为何不自动采用；多表计/多 socket 明确失败或按表计拆分（`columns.c:234-237`、`README.md:248,827-843`、`docs/REFERENCE.md:148,310-313`、`man/armstat.8:564,914-918`）。
3. **Power 平均窗口**：读取 `power1_average_interval`（及 min/max）并在 `--probe`/`-d` 报告；文档建议采样间隔 ≥ 平均窗口；对 `delta_us < interval` 可给诊断；Energy 继续标注估计值（`power_sensor.c`、`probe.c`、`docs/REFERENCE.md:156-159`）。
4. **Temperature 语义**：二选一——(a) 改名为通用 sensor slot（保留 text label/JSON `tempN` 兼容），或 (b) 保留 `temp_vdie` 但按 label/type 筛选并做 CPU/package 映射，无法映射时不可用；至少文档明确槽位可能是板级/环境/NVMe/SCMI，且 interval 导出不带 label/source，需配合 `--probe`/`-D`（`power_sensor.c:339-409`、`columns.c:112-124,699-731`、`formatter_record.c:229-235`、`docs/REFERENCE.md:315-337`）。
5. **Temperature 去重**：识别 SCMI 等同时注册 thermal_zone 与 hwmon 的同一传感器（可按 label/path/设备关联），避免重复占槽；若不去重，文档必须说明（`scmi-hwmon.c` 主线行为；`test_temperature.c:185-216` 可扩展 fixture）。
6. **MemBW 定位**：文档/README/`--list` 标注非主线、厂商/BSP 特定、多 `mem*` 不可用、只读 bytes；若继续支持，增加单位/候选诊断；主线替代方案写明 perf PMU（HiSilicon DDRC PMU/ARM CMN）。对 32 位回绕与采样时间口径给出说明或检测（`membw.c:54-88,151-179,187-215`、`docs/REFERENCE.md:151,310-313`）。
7. **UncoreFreq 发现修复**：匹配 ACPI `HISI04F1`/父驱动 `hisi_uncore_freq`（不只看目录名），并覆盖常见 ARM64 devfreq（`memory-controller`/`dmc`/`ddr`/`dram`/`bus`/`actmon`/`mbus`，谨慎处理 `cci`）；多设备按 `related_cpus` 映射/显式选择/聚合，不能静默失败或任选；文档列出规则；同步 `tests/target_resources.py:124`（`cpufreq.c:236-259,261-308`、`probe.c:212-243`）。
8. **UncoreFreq 命名/描述**：保留 `uncore_freq` ID，但明确“devfreq domain frequency；Kunpeng HISI04F1 是 uncore（interconnect+L3），其他 SoC 可能是 memory controller/bus/CCI”，在 probe/文本/JSON 中暴露 device；若产品只面向 Kunpeng，可在文档中明确“Kunpeng uncore”。（`columns.c:223-226`、`docs/REFERENCE.md:141`）

**P2（随后做）**

9. **零长度 Energy 契约统一**：按 P2-1 二选一，修改 `power_interval.c:74-86` 或 `columns.c:273-274` 与测试/文档；避免未来输出 `0.00 J`。
10. **Probe 元数据**：增加 power 平均窗口/作用域、uncore 多候选说明、mem 单位/厂商标识；文档说明 interval 导出不带温度 label/source（`probe.c:597-629`、`probe.h:64-88`、`docs/REFERENCE.md:933-966`）。
11. **Fixture 补齐**：Power 新旧路径/多候选/非 power_meter 的 `power1_average`；MemBW 多 `mem*`/reset/回绕；Uncore `HISI04F1:00/01`/常见名称/多候选/误匹配；Temperature SCMI 双注册/NVMe/板级；更新 `target_resources.py`（`tests/test_temperature.c`、`tests/test_core_logic.c`、`tests/test_probe_output.c`、`tests/target_resources.py`）。
12. **精度/采样细节**：内部保留 µW 或四舍五入；文档注明 interval 以 snapshot 起点计、hwmon 温度可能为 mV 的 ABI 例外（`power_sensor.c:157-158`、`sample_cache.c:859-866`、`collector.c`）。
13. **Loader/文档命名**：`scripts/armstat_loader.py:113-124` 的 `vdie` 别名保留但标 deprecated；`README.zh-CN.md:210-213,236-238,701-714`、`docs/REFERENCE.zh-CN.md:124,131-134,267-288,769-796` 与英文同步收窄语义。

## 6. 对 lead 补充核查点的确认

1. **Power 的其他 hwmon 驱动 / 多表计**：**确认**。`power1_average` 并非 `power_meter` 专属：`ina2xx`（SY24655）、`power_supply_hwmon` 等都可暴露 `HWMON_P_AVERAGE`；`scmi-hwmon`/PMBus 暴露的是 `powerN_input`。当前 `name=="power_meter"` + `power1_average` 双重过滤会漏掉它们；同时这些传感器通常是 rail/电池/板级，不应自动当 package power 求和。多 socket/多 PSU/多 ACPI000D 时 unique 匹配会令 `Power` 不可用；单个表计也可能测整机。另确认旧内核路径差异（P1-1）。
2. **MemBW 主线属性**：**确认未找到主线证据**。主线 ABI 文档无 `mem_bytes_read`/`/sys/class/memory`；主线内存热插拔走 `/sys/devices/system/memory`；Bootlin 检索未命中（旁证）；主线 ARM64 带宽通常走 perf PMU。倾向判定为厂商/BSP 特定接口；多 `mem*` 设备（多 socket/NUMA/DDRC）会使当前 unique 匹配不可用，且无聚合策略。
3. **温度板级/环境传感器抢占**：**确认风险高**。thermal_zone 全部先于 hwmon 且按数字序取前 4；`acpitz`/SoC/board 热区、NVMe `nvme` hwmon、LM75 等板级 hwmon 都可能进入槽位；SCMI 还可能同一传感器同时注册 thermal_zone 与 hwmon，标签不同而不被 `#2` 去重。代码无 label/type 过滤、无 CPU/package 映射。
4. **`delta_us==0` 的 Energy=0.0 与 columns 文案**：**确认代码路径存在不一致**。`power_interval.c:74-86` 在 `delta_us==0 && !power_gap` 返回 avg=current、energy=0.0，`test_core_logic.c:796-798` 明确断言；而 `columns.c:273-274` 称零长度不可用。正常主循环跳过零长度（`armstat.c:712-721`），基线 stats 被丢弃（`armstat.c:549-565`），所以当前不会输出该 0.0；属于潜在契约/文档不一致，建议统一。

## 7. 外部核对来源

- Linux hwmon ABI：`Documentation/hwmon/sysfs-interface`（power average µW、average interval ms、energy input µJ、temp m°C/少数芯片 mV）、`Documentation/ABI/testing/sysfs-class-hwmon`：<https://docs.kernel.org/hwmon/sysfs-interface.html>、<https://docs.kernel.org/admin-guide/abi-testing-files.html>。
- ACPI power meter 驱动文档：<https://docs.kernel.org/hwmon/acpi_power_meter.html>；源码 `drivers/hwmon/acpi_power_meter.c`（`update_meter` 缓存、`power1_average` 返回 `power*1000` µW、`power1_average_interval` ms）；路径迁移 commit `16746ce8adfe04f9ff8df75c1133286ba93c0e17`（v6.15 起 `hwmonX/`，此前 `hwmonX/device/`）。
- 其他 hwmon 电源驱动：`drivers/hwmon/ina2xx.c`（SY24655 `HWMON_P_AVERAGE`）、`drivers/power/supply/power_supply_hwmon.c`（`HWMON_P_AVERAGE`）、`drivers/hwmon/scmi-hwmon.c`（`powerN_input` + temp hwmon/thermal zone 双注册）、`drivers/hwmon/pmbus/pmbus_core.c`（`powerX_input`）。
- devfreq：`Documentation/ABI/testing/sysfs-class-devfreq`、`drivers/devfreq/devfreq.c`（类设备名取 `dev_name(dev)`；`name_show` 返回父设备名）；`drivers/devfreq/hisi_uncore_freq.c`（ACPI `HISI04F1`、Kunpeng uncore、`related_cpus`）、`drivers/devfreq/Kconfig`（`ARM_HISI_UNCORE_DEVFREQ`）；ACPI 设备名 `HID:instance`（`drivers/acpi/scan.c`、`drivers/acpi/acpi_platform.c`）。上游 v6.17-rc1 起包含；openEuler OLK-6.6/25.03 有回移（openEuler issue `IBC4SJ`）。
- 主线内存接口：`drivers/base/memory.c`（`/sys/devices/system/memory`）、`Documentation/ABI/testing`（无 `mem_bytes_read`/`/sys/class/memory`）；主线 ARM64 带宽 PMU 示例 `drivers/perf/hisilicon/hisi_uncore_ddrc_pmu.c`、`drivers/perf/arm-cmn.c`。
- 温度/其他：`Documentation/ABI/testing/sysfs-class-thermal`（`acpitz` 示例、m°C）；`drivers/nvme/host/hwmon.c`（`nvme` hwmon、Composite）；`drivers/hwmon/lm75.c`（板级芯片 hwmon）。
- 外部厂商线索（仅作覆盖范围佐证，不作为主线 ABI 依据）：Deepin kernel PR #1462（Kunpeng new SOC 的 acpi_power_meter 回移/修复）；openEuler issue `IBC4SJ`（uncore 动态调频）；华为 Kunpeng DevKit 文档中 `/sys/class/hwmon/hwmon1/power1_average` 缺失告警（旧内核/机型上 in-band 功耗可能不可用）。

## 8. 返回给 lead 的 5–8 条最重要结论

1. **无确定性 P0**：Power/Energy/MemBW/Temp/Uncore 的单位换算与现有公式均正确（µW→mW、mW·s/1000→J、bytes/s→MiB/s、m°C→°C、Hz→MHz）；问题集中在来源覆盖、路径兼容、语义命名和测试。
2. **Power 旧内核路径是确定的可用性缺陷**：v6.15 前 `acpi_power_meter` 的 `power1_average` 在 `/sys/class/hwmon/hwmonX/device/`；当前只查 `hwmonX/power1_average`（`power_sensor.c:191-194`），旧 BSP 内核会 0 候选、Power 不可用。应双路径探测。
3. **Power 语义过强且来源窄**：只接受 `name=="power_meter"` 的 ACPI 表计；其他 hwmon 的 `power1_average`（INA2xx SY24655、power_supply）被漏，但不应自动求和；多表计/多 socket unique 失败；单表计可能是整机而非 CPU package；“Package power”文案需收窄，并补 `power1_average_interval` 说明平均窗口。
4. **Energy 是合理的估计但非硬件能量**：端点梯形公式正确，误差来自硬件平均窗口/缓存/采样间隔/瞬态；ACPI `power_meter` 不暴露 `energyN_input`（hwmon 其他驱动有累计 µJ，但不通用、需 delta/回绕且作用域不同）；建议继续同源估计并标注估计/误差，不要静默切换源。
5. **温度：`temp_vdie0..3` 不保证是 die**：thermal_zone 优先、无 label/type 过滤、无 CPU 映射；`acpitz`/board/SoC、NVMe `nvme`、LM75、SCMI 双注册都可能进入前 4 槽；`temp_vdie` 命名与“discovered sensor slot”冲突，JSON/CSV 只有 `temp0..3` 无 label/source。应改名/筛选/去重，或至少明确声明并强制携带 probe 映射。
6. **MemBW 不是主线通用源**：未找到 `/sys/class/memory`/`mem_bytes_read` 主线 ABI/代码证据，倾向厂商/BSP 特定；多 `mem*` 设备 unique 失败、只读带宽命名、bytes 单位假设、32 位回绕风险；文档必须标 vendor-specific，通用 ARM64 替代是 perf PMU（HiSilicon DDRC/ARM CMN）。
7. **UncoreFreq 在初始 Kunpeng 目标上很可能不可用（P1）**：主线 `hisi_uncore_freq`（ACPI `HISI04F1`，v6.17+；openEuler OLK-6.6 回移）设备名是 `HISI04F1:NN`，关键词表匹配不到；还漏 `memory-controller`/`dmc`/`ddr`/`dram`/`bus`/`actmon`/`mbus`；多 domain unique 失败。应增加 HID/驱动匹配、`related_cpus` 映射/显式选择/聚合，并文档化匹配规则；Hz→MHz 正确，`UncoreFreq` 对 Kunpeng 可保留但对通用 ARM64 需注明 devfreq 语义。
8. **测试只能证明契约，不能证明来源合适**：`test_temperature.c` 覆盖温度发现顺序/标签/去重/负值/上限；Power/MemBW/Uncore 发现无 fixture；target test 默认不强制且无语义 ground truth；`target_resources.py` 复制了发现规则。修复上述 P1 时必须同步补 fixture/目标测试，并统一 `delta_us==0` 的 Energy 契约。
