# DeliveryTimeLab · 城市外卖配送时长分析

从骑手接单到顾客收餐，时间花在哪个环节？选一组订单，看取餐前后各用了多久，再用两个接单情景比较预测结果。

[图文使用教程](docs/guide.md) · [数据来源与字段](data/README.md) · [接口与代码示例](docs/api.md) · [重新训练与验证](docs/reproduce.md) · [试读一份导出 CSV](examples/lunch.csv)

## 在本机打开

1. [下载 main 分支 ZIP](https://github.com/dingwdc/DeliveryTimeLab/archive/refs/heads/main.zip)，完整解压到可写目录。也可以用 Git 克隆。
2. 在 Windows 10/11 x64 上双击 **`start.cmd`**。脚本优先使用本机的 Python 3.13 启动器创建独立环境，找不到时下载并校验便携 Python 和依赖。首次配置请联网。环境保存在项目的 `.local` 中，无需管理员权限，配置完成即可离线使用。
3. 浏览器自动打开。若没有弹出网页，把控制台显示的完整地址复制到浏览器。首页应显示 **546,302 单**，平均 **25.13 分钟**。回到控制台按回车退出。

服务仅监听本机。自动模式优先使用已安装的 MySQL 8.0 或 8.4 服务端程序创建独立实例，也可以用 `start.cmd --engine sqlite` 直接选择 SQLite。**浏览页面、下载统计或预测情景均无需原始运单。**

![配送概览，含时长分布、小时趋势和在手单量对照](docs/images/overview.png)

<details>
<summary><strong>已有 Python，或使用 macOS / Linux</strong></summary>

使用 64 位 CPython 3.13，在项目根目录执行。示例使用 SQLite。完整测试环境为 Windows 11 x64 与 Python 3.13.7。

```powershell
git clone https://github.com/dingwdc/DeliveryTimeLab.git
Set-Location DeliveryTimeLab
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-demo.txt
.\.venv\Scripts\python.exe -X utf8 -B -m delivery.web --engine sqlite
```

macOS / Linux 的命令如下。该路径未在原生 macOS 或 Linux 主机上实测。

```bash
git clone https://github.com/dingwdc/DeliveryTimeLab.git
cd DeliveryTimeLab
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements-demo.txt
.venv/bin/python -X utf8 -B -m delivery.web --engine sqlite
```

使用虚拟环境时可以跳过 `start.cmd`。两种环境互不依赖。

</details>

## 先做一次筛选

进入 **配送概览**，依次选择 **10 月 23 日 → 午餐 10–14 → 1–2 km → 0 单**。选中的 3,383 单平均用时 23.54 分钟，139 单超过 40 分钟。点击右上角 **导出统计**，对照 [lunch.csv](examples/lunch.csv) 中的第一条数据。

| 页面 | 可以尝试的操作 |
| --- | --- |
| 配送概览 | 切换时长和单量，查看分布、中位数与第 90 百分位数 |
| 分组分析 | 切换日期、时段、商客距离和在手单量，观察两段时间 |
| 同骑手对照 | 在可比订单内切换在手单量与取餐状态，核对覆盖率 |
| 模型评估 | 比较四种模型、特征消融、分段贡献及长时订单误差 |
| 情景预测 | 保存一个情景，改变两个输入，比较两次估计 |
| 数据溯源 | 查看采样时间、清洗过程、来源、使用条件和文件摘要 |

## 仓库内容

| 目录 | 内容 |
| --- | --- |
| [delivery/](delivery/) | Flask 与 Waitress 服务、SQLite 和 MySQL 适配、前端、清洗、分层分析与 LightGBM 训练 |
| [data/](data/) | 9,946 个统计单元、数据版本、评估汇总和可直接推理的模型 |
| [results/](results/) | 16 份分析 CSV、分组与切片核验、接口性能记录 |
| [tools/](tools/) 与 [tests/](tests/) | 独立事件回放、滚动验证、浏览器检查、模型与接口测试 |
| [examples/](examples/) | 筛选结果、预测输入、可执行的接口示例 |

在装有 Python 3.13 的环境下，运行 `python -X utf8 -B -m tools.check_results` 可离线复核统计表和性能记录，仅使用标准库。若要从官方原始运单重新计算，请按照[复现教程](docs/reproduce.md)另建研究环境。

## 数据使用范围

来源为[美团与 INFORMS TSL 研究挑战赛](https://github.com/meituan/Meituan-INFORMS-TSL-Research-Challenge/tree/1f9b4288cee5a78d1e5da007fc306bbaa662fc6d)，覆盖中国一座匿名城市，接单日期为 2022 年 10 月 17 至 24 日。样本时间短，分组差异只能说明统计关联。情景估计不作为送达承诺、个人绩效或调度依据。

请遵守[发布方的使用条件](https://github.com/meituan/Meituan-INFORMS-TSL-Research-Challenge/blob/1f9b4288cee5a78d1e5da007fc306bbaa662fc6d/License.txt)。数据及衍生成果用于非商业研究。本仓库提供汇总统计、模型和[从原始出处获取数据的程序](delivery/acquire.py)。原始运单与单笔订单的衍生表仅保存在使用者本机。**请勿上传运行后的 `.local` 目录。**

本研究由美团提供数据支持。

This research was supported by data provided by Meituan.
