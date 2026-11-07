# Phase 7：真实语义检索、混合检索、重排与评测

## 本次文件变更（与Phase 6比较）

| 文件 | 操作 | 内容 |
|---|---|---|
| `app/retrieval.py` | 新建 | Embedding、余弦相似度、RRF混合检索和Cross-Encoder Rerank |
| `app/rag_eval.py` | 覆盖 | 同一测试集的四种策略评测，增加Hit@K和耗时 |
| `app/ai_routes.py` | 覆盖 | 检索和问答接口增加`strategy`参数 |
| `app/agent.py` | 覆盖 | `search_policy`工具增加可选`strategy`参数 |
| `tests/test_retrieval.py` | 新建 | 模拟向量测试检索逻辑，不下载模型 |
| `requirements-rag.txt` | 新建 | 可选的FastEmbed依赖 |
| `PHASE7_GUIDE.md` | 新建 | 本说明和实验操作 |

其他文件（`requirements.txt`、原有测试、知识库、数据库等）**没有修改**。

## 操作步骤（Windows Trae PowerShell）

1. 先`git status`并提交上一阶段，再创建新分支`git switch -c feat/hybrid-rag`。
2. 将ZIP内7个文件复制到项目根目录，按原路径覆盖旧文件。
3. 先运行` .\venv\Scripts\python.exe -m pytest -q `；这些测试不下载模型。
4. 执行` .\venv\Scripts\python.exe -m pip install -r requirements-rag.txt `。这是额外依赖，不改原`requirements.txt`。
5. 运行真实向量检索评测：

```powershell
.\venv\Scripts\python.exe -m app.rag_eval --strategies bm25 dense hybrid --top-k 3 --out phase7-comparison.json
```

首次使用会下载约90MB的`BAAI/bge-small-zh-v1.5`模型，需要连接Hugging Face或其可用镜像；不同设备运行时间不同。

6. 确保机器磁盘与网络足够，再比较Cross-Encoder重排序：

```powershell
.\venv\Scripts\python.exe -m app.rag_eval --strategies bm25 dense hybrid hybrid_rerank --top-k 3 --out phase7-comparison-with-rerank.json
```

`BAAI/bge-reranker-base`首次下载约1GB，CPU推理可能较慢。**没下载成功就先做前三种策略，绝不把假重排序结果写进简历。**

7. 用` .\venv\Scripts\python.exe -m uvicorn app.main:app --reload `启动API。

`GET /ai/knowledge/search`现在可传`strategy=bm25/dense/hybrid/hybrid_rerank`。

`POST /ai/knowledge/ask`请求示例：

```json
{"question":"顾客想补开增值税票应该怎么办？","top_k":3,"strategy":"hybrid"}
```

`POST /ai/chat`的`search_policy`工具也可以由模型选择`strategy`，默认仍是原有bm25。

## 本阶段的技术与数据限制

- `dense`：真实文本Embedding + 小型语料的全量余弦相似度检索。**还没有使用向量数据库**，小语料没必要先加复杂存储。
- `hybrid`：BM25候选与Dense候选采用RRF融合；RRF是名次分数，不能与余弦相似度或BM25原始分数比较。
- `hybrid_rerank`：对混合召回的最多10条候选做Cross-Encoder重排序；模型输出分数也不是概率。
- 实验阈值`MIN_DENSE_COSINE=0.62`只是起点，不能直接当上线阈值；尤其需要使用**额外保留的负例/难例**校准。
- 实验语料约十余条条目、题集规模小且与资料同源；观察到的指标仅说明教学样本上的表现，不代表生产质量。
- 检索速度指标含首次模型加载/缓存命中情况，不能作为严格线上P95延迟；要在热身后单独重复评测。
- 改动`knowledge/policies.json`后需要**重启Python服务**以清空缓存；不要将真实客户信息放入演示知识库。
- 配置错误会返回明确错误/HTTP 503；不会悄悄降级成关键词检索，却向用户谎称已使用Embedding。

## 独立练习

1. 对比 4种策略的 `Recall@3`、`MRR@3`、负例拒答率，找到三个失败案例。
2. 在不改变测试问题的前提下将 `MIN_DENSE_COSINE` 从0.62换成0.7，解释召回和拒答变化。
3. 自己新增3条口语化同义词/负例，放入单独`knowledge/holdout_cases.json`，避免只对原题集调参。
4. 解释：Reranker只能重排候选，为什么不能修复“第一阶段压根没召回正确政策”的问题？
