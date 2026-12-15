# V9 盘前候选与验证

固定 28 个特征和 LambdaRank 参数，禁止改写旧榜。2026-12-15 的训练结果在 `data/alpha5d/research/v9/runs/20261215-repair`，已从固定提交 c5f3cfa21e15e208cb6a38eef3f618bc8d8136c8 逐字节下载并独立复算。相关的迟到实验发布及归档读回见 103b1c19644ff031fec0fdf2324164eb3c82e485。该次双报任务在 08:55:53 才启动，无法补造当日 08:50 预测。原始报价包由上游 Actions 按其保留期存放。模型重放所需的训练行、当前特征、权重、排序以及待成熟特征已独立留存。

## 开始

在仓库根目录使用 Python 3.12，指定以下路径。每次使用新的输出目录。

```bash
DIR=research/alpha5d_v9/runner_v3
SEED=data/alpha5d/research/v9/runs/20261215-repair
python -m pip install -r "$DIR/requirements.txt"
python -m unittest discover -s "$DIR" -p 'test_*.py' -v
python "$DIR/verify_remote.py" "$SEED"
```

以上步骤验证初始权重与 59,699 行矩阵、3,641 个分数及排序。执行目录中的真实数据须取自归档提交。不要根据已知结果挑选下一个种子。

## 每轮处理

- 只处理成功的 main 分支公开数据作业，校验同一批次的 ZIP、三份上游文件、时间与哈希。相同预测日的不同输入分别存放。前一交易日收盘后可预生成候选，始终以真实时间登记。自动准备只允许写入 candidates 和 verified，不能创建正式榜。
- 候选目录为 `data/alpha5d/research/v9/candidates/<预测日期>/<artifact_id>`。远端写入后从不可变提交重新读取原始字节，逐一比较并重算分数。核验通过才在 `data/alpha5d/research/v9/verified/<预测日期>/<artifact_id>.json` 创建证明。无证明须重新查验，不得凭单个状态字段通过。
- 先选预测日严格早于目标日的最近有验证记录的种子。同日多份取当时可用、通过原门槛的最后一次完整数据，使用输入时间和标识消除歧义。开始时使用 12 月 15 日种子。待成熟分组的 D5 须早于当期预测日，复权起止价取同一份后续价序列。原组不足 98% 则单列未通过，不补值。仅有新合格组时才全量拟合。否则复用模型进行当日全量推理。该指标只作收益代理。
- 需要人工运行时，先从 GitHub 读取种子的全部训练分片、清单、特征配置、模型、训练回执、pending 和验证文件。将新下载的真实原始 ZIP、SHA256、输入哈希及新目标日传给下列命令。使用新目录并按清单提交完整输出，按提交 SHA 全量读回。自动预计算失败也可执行此入口。
  
```bash
python "$DIR/quickrefit.py" --base "$BASE" --artifact "$ZIP" --artifact-id "$ART_ID" \
  --artifact-sha256 "$ART_SHA256" --forecast-date "$DAY" --output "$CANDIDATE" \
  --expected-input-sha256 "$INPUT_SHA256"
```

正式发布必须严格执行 [USAGE.md](USAGE.md) 的当日预审、截止复核、仅新建和读回程序。验证原始输入必须使用与候选绑定的原始 ZIP 及同一源提交的 receipt、review 和 ranking。重新获取归档后，逐项检查远端证明中所有文件的摘要。预计算、技术验收、正式冻结和交付分开记录。观察同一股票组合多次不增加独立成绩样本。仅可使用公开市场研究数据。
