# V9 五日研究榜冻结与读回

此程序只校验调用方实际读取的文件、生成待提交的公开研究记录。它没有联网、提交、通知或交易权限。GitHub 连接器负责固定真实提交、取得原始字节和提交时间、执行仅新建写入。审核人员或原双报任务负责逐项查阅外部证据。脚本无法鉴别虚构审核意见或本地复制伪装的远端文件。不得用本地拷贝代替独立下载。

## 运行顺序

1. 前一有效交易日收市后可通过 quickrefit 生成 advance_candidate。该结果保留真实时间。只要目标日、信息、训练标签、模型或合格宇宙有变化，须在截止前重新计算、提交、完整读回。没有新增合格成熟组时使用纯推理回执。新训练需登记所用规则，采用原五日隔离与固定参数。
2. 从同一真实源提交取得 receipt.json、review.json、ranking.json，并取得该次完整 Actions ZIP、ID、SHA256。按冻结截止前的真实批次选择，不跨日。生产状态只用于定位文件。
3. 从不可变归档提交重新下载整份候选到独立目录。保留 quickrefit 的 verification.json、全部 files 成员、pending 和 training_parts。若由 ZIP 包装，先验整个包的哈希并在隔离目录还原原文件树。与训练输出独立比较。原 runner_v2 可用 model.txt 或 v9_lambdarank_poc.txt、features.json、training_receipt.json、training_rows.csv.gz 或 training_parts、full_ranking.json、inference_features.csv 或原 evidence.zip 加 bundle_manifest.json。纯推理还需 inference_receipt.json。训练回执不等于当次推理回执。
4. 原双报运行于预测日且尚未到北京时间 08:50 时，先完成数据与外部证据预审，执行 prefreeze。保留此次运行的真实 started_at。记录文件只代表候选。跨过 08:50 后，复核 08:35 至 08:50 新增事件，不能采纳首发晚于截止的事件。补齐复核记录后执行 freeze。
5. 查验两个目标路径均不存在，用相同父提交原子新建 cohort 与 publication。禁止覆盖，分支头改变时重新检查。若已存在，只可验原记录。按提交 SHA 将两文件逐字节读回到另一个目录，再执行 confirm。只有两者均通过且完整正文实际送出，方可称交付成功。会话发送时间独立记录。
6. 已过截止且缺原先当日预审或冻结证据，只执行 verify 并按实际时间单列迟到结果。若需查询历史正式状态，按原始提交读取 cohort 和 publication，不能重跑 freeze。原有 V8 备份及旧纪录一概保留。

## 命令

在 Python 3.12 加载 runner_v2 同一依赖环境，确保 alpha5d_v9_research.py 可导入。所有时间传带时区 ISO 8601。以下 shell 变量均由实际证据填充。

```bash
export PYTHONPATH="$RUNNER_DIR${PYTHONPATH:+:$PYTHONPATH}"
args=(--forecast-date "$DAY" --producer "$PRODUCER" --artifact "$ZIP"
      --artifact-id "$ART_ID" --workflow-run-id "$RUN_ID" --artifact-sha256 "$ART_SHA256"
      --source-commit "$SOURCE_SHA" --candidate "$LOCAL_MODEL_DIR" --remote "$READBACK_MODEL_DIR"
      --archive-commit "$ARCHIVE_SHA" --archive-committed-at "$ARCHIVE_AT" --out "$STAGE")
python v9_freeze.py verify "${args[@]}"
```

verify 支持迟到实验，永远不出正式榜。使用独立新目录保存输出，避免与 quickrefit 自带的 verification.json 重名。仅在真正按时运行的预测日继续以下步骤。

```bash
args+=(--started-at "$ACTUAL_START")
python v9_freeze.py prefreeze "${args[@]}"
# 到达截止后复核外部来源，填入真实审核证据
args+=(--prefreeze "$STAGE/prefreeze.json" --review "$EVIDENCE_REVIEW")
python v9_freeze.py freeze "${args[@]}"
# 此时仅已生成文件。由连接器原子新建两个公开路径并按提交重新下载
python v9_freeze.py confirm "${args[@]}" --published "$READBACK_ROOT" \
  --publication-commit "$PUBLICATION_SHA" --publication-committed-at "$PUBLICATION_AT"
```

输出位置为 data/alpha5d/cohorts/YYYY-MM-DD.json 与 data/alpha5d/publications/YYYY-MM-DD-0850-evidence.json。READBACK_ROOT 下应保留相同相对路径。confirm 核对同日的原文件，额外生成 publication_readback.json。所有输出仅允许新建。任一步失败均停止正式发布，记录具体错误，独立交付有依据的市场分析。

## 外部证据复核文件

以下是字段示意，故意不可直接通过。替换全部占位符，按原顺序填满前 20 只，至少核对三个行业，五张卡保持原顺序。refresh 中列出此次复核真实查阅的来源。报告正文另写市场、热度、历史和风险等栏目。提交前检查只有公开研究数据。

```json
{
  "status": "PASSED",
  "forecast_date": "<目标日>",
  "prefreeze_sha256": "<prefreeze.json 的 record_sha256>",
  "input_sha256": "<原始输入摘要>",
  "model_sha256": "<模型摘要>",
  "through": "<目标日>T08:50:00+08:00",
  "refreshed_at": "<本次实际复查完成时间>",
  "calendar_verified": true,
  "industry_verified": true,
  "source_timing_verified": true,
  "rerank_required": false,
  "unresolved_blockers": [],
  "refresh": {
    "finding": "<截至08:50新增事项及是否影响模型>",
    "sources": [{"url":"<原始链接>","retrieved_at":"<实际读取时间>","first_public_at":"<可核验首次公开时间>"}]
  },
  "top20": [
    {"symbol":"<按V9顺序的带交易所前缀代码>","finding":"<事件或风险复核>","sources":[{"url":"<原始链接>","retrieved_at":"<实际读取时间>","timing":"UNVERIFIED","scored":false}]}
  ],
  "sectors": [
    {"sector":"<行业>","finding":"<强弱证据与反例>","sources":[{"url":"<原始链接>","retrieved_at":"<实际读取时间>","first_public_at":"<可核验首次公开时间>"}]}
  ],
  "cards": [
    {"symbol":"<带交易所前缀代码>","hypothesis":"<五日假设>","risk":"<反方证据>","confirmation":"<确认条件>","invalidation":"<失效条件>","action":"<行动>"}
  ]
}
```

若公告首发时刻未证实，保留 timing=UNVERIFIED 及 scored=false。不可将未核内容计入模型，亦不能以占位文本通过复核。若发现须重排的重大冲突，设置 rerank_required 并停止使用原候选。资格变动或行业归属歧义须先照原合同复核。执行 WAIT 仍计算研究成绩。代理标签与正式总回报分开。

## 回归测试

```bash
python -m unittest discover -s . -p 'test_v9_freeze.py' -v
```

使用合成时钟的测试仅验证程序行为。正式运行只能使用真实时钟。
