"""Shared classification vocabulary."""
import json
import re
from pathlib import Path

VOCAB = json.loads((Path(__file__).resolve().parents[1] /
                    "client/macos/Sources/ScoutCore/Resources/facets.json").read_text(encoding="utf8"))
GROUPS = VOCAB["groups"]
FORMATS = VOCAB["formats"]
ENTITIES = VOCAB["entities"]
TOPICS = list(GROUPS) + sum(GROUPS.values(), [])
CUES = {
    "AI 智能体": "Agent|Agents|智能体|Agentic|OpenClaw",
    "智能体架构": "Agent 架构|智能体框架|Agent framework|Agent Architecture|智能体系统",
    "Harness Engineering": "Agent Harness|Harness 工程|Harness",
    "多智能体": "multi-agent|multi agent|多 Agent|多智能体协作",
    "工具调用": "MCP|Function Calling|Tool Use|Tool Calling|Skills|插件|Agent Skill",
    "上下文与记忆": "上下文|长期记忆|Agent Memory|Context Engineering|上下文压缩",
    "模型与推理": "LLM|LLMs|大模型|语言模型|language models|Gemini|Gemma|GPT|DeepSeek|模型推理|reasoning|生成式 AI|ChatGPT|Claude",
    "模型架构": "Transformer|MoE|注意力机制|神经网络|neural networks|扩散模型",
    "模型训练": "微调|蒸馏|预训练|后训练|fine-tuning|training|机器学习|深度学习|LoRA|模型优化",
    "强化学习": "reinforcement learning|RLHF|RL|奖励模型|AlphaGo|MuZero",
    "推理优化": "量化模型|KV cache|推理加速|推理成本|inference",
    "多模态": "multimodal|图像|视频生成|语音|音频|image|images|video|audio|speech|vision|Veo|Nano Banana|Sora|Imagen|视觉",
    "评测": "benchmark|benchmarks|evaluation|evaluating|evals|评估模型|基准测试|测评",
    "安全与对齐": "安全|对齐|safety|security|alignment|jailbreak|风险治理|隐私|越狱|可解释性|interpretability",
    "软件工程": "Spec|CI|TDD|软件开发|编程实践|开发者|software engineering",
    "AI 编程": "Claude Code|Codex|Cursor|AI编程|AI Coding|Vibe Coding|coding agent|辅助编程|代码生成|Copilot",
    "需求与规格": "规格驱动|需求分析|需求工程|SDD|Spec-driven",
    "架构设计": "微服务|系统架构|架构师|设计模式",
    "测试与质量": "单元测试|自动化测试|代码审查|code review|测试驱动",
    "工程交付": "DevOps|CI/CD|持续集成|持续交付|部署",
    "知识工程": "知识库|知识检索|知识建模|知识管理",
    "本体": "Ontology|Ontologies|本体论",
    "知识图谱": "knowledge graph|GraphRAG",
    "RAG": "检索增强|retrieval augmented|向量检索",
    "领域建模": "DDD|领域驱动|领域模型",
    "个人知识管理": "Obsidian|个人知识库|NotebookLM|笔记系统|个人 Wiki",
    "数据采集": "爬虫|数据抓取|采集系统",
    "数据工程": "ETL|数据管道|数据平台",
    "数据治理": "数据质量|数据清洗|数据标准",
    "数据库": "SQLite|PostgreSQL|MySQL|seekdb|向量库",
    "数据分析": "SQL|可视化|数据科学|data analysis",
    "半导体制造": "晶圆|半导体|硅片",
    "拉晶工艺": "单晶炉|拉晶|直拉法",
    "工业智能": "智能制造|工业 AI|工厂|工业软件|过程控制",
    "控制论": "cybernetics|控制理论",
    "具身智能": "robotics|robots|robot|机器人|具身",
    "量化交易": "量化投资|量化策略|回测|选股|看海量化|因子投资",
    "市场研究": "A股|股票|股市|证券|美股",
    "投资策略": "资产配置|价值投资|投资组合",
    "产品设计": "用户体验|产品经理|用户研究|产品迭代|交互设计",
    "商业模式": "创业|商业化|融资|营收|定价",
    "组织管理": "团队管理|团队协作|企业转型|企业管理|组织变革",
    "个人效率": "生产力|办公效率|productivity|时间管理",
    "研究": "实验结果|论文|对照实验|消融|benchmark|research|提出了|实验表明",
    "教程": "手把手|指南|一步步|tutorial|how to|guide|最佳实践|如何",
    "案例": "复盘|实战|case study|实践经验|实践案例|工程案例|交接清单",
    "工具发布": "新版本|正式发布|开源发布|上线|introducing|release|推出|launching|发布了",
    "动态": "宣布|快讯|消息|公告|announcing|update|最新进展",
    "观点": "反思|为什么|认为|思考|评论|论证|观点",
    "Google DeepMind": "DeepMind", "Skill": "Skills", "GPT": "GPT5|GPT4"
}


def rank(scores):
    best = max(scores.values(), default=0)
    return [k for k in sorted(scores, key=scores.get, reverse=True)
            if scores[k] >= max(.16, best - .035)][:2]


def semantic_scores(rows, model_dir, weights):
    """Optional local BGE Chinese encoder. No network or remote model code."""
    import torch
    from transformers import AutoTokenizer, BertConfig, BertModel
    from safetensors.torch import load_file

    tokenizer = AutoTokenizer.from_pretrained(model_dir, local_files_only=True)
    model = BertModel(BertConfig.from_pretrained(model_dir, local_files_only=True))
    state = load_file(weights)
    state.pop("embeddings.position_ids", None)
    model.load_state_dict(state, strict=True)
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    model.eval().to(device)
    torch.set_num_threads(4)

    @torch.inference_mode()
    def encode(texts):
        batch = tokenizer(texts, padding=True, truncation=True, max_length=160, return_tensors="pt")
        return model(**batch.to(device)).last_hidden_state[:, 0].cpu()

    labels = TOPICS + FORMATS
    vectors = encode([k + "，" + CUES.get(k, "").replace("|", "，") for k in labels])
    center = vectors.mean(0)
    unit = torch.nn.functional.normalize
    for start in range(0, len(rows), 32):
        batch = rows[start:start + 32]
        docs = encode([title + "。" + summary[:300] for _, title, summary in batch])
        scores = unit(docs-center) @ unit(vectors-center).T
        for (key, _, _), values in zip(batch, scores.tolist()):
            yield key, dict(zip(labels, values))


def classify(title, summary, body, rows, semantic=None):
    semantic = semantic or {}
    active = {r["name"]: r for r in rows}
    names = [*TOPICS, *FORMATS, *ENTITIES] + sorted(set(active)-set(TOPICS+FORMATS+ENTITIES+["其他"]))
    scores, reasons = {}, {}
    for name in names:
        row = active.get(name)
        cues = [name, *CUES.get(name, "").split("|")]
        if row and name not in TOPICS + FORMATS + ENTITIES:
            cues.extend(json.loads(row["aliases_json"] or "[]"))
        for cue in filter(None, cues):
            token = re.escape(cue)
            if cue[0].isascii():
                token = r"(?<![a-z0-9])" + token
            if cue[-1].isascii():
                token += r"(?![a-z0-9])"
            pattern = re.compile(token, re.I)
            value = (8 if pattern.search(title) else 0) + (3 if pattern.search(summary[:600]) else 0)
            if name == "工具发布" and cue == "推出" and not pattern.search(title):
                value = 0
            if not value and (not summary or len(body) < 200) and pattern.search(body[:2400]):
                value = 2
            if value:
                scores[name] = scores.get(name, 0) + value
                reasons.setdefault(name, "命中：" + cue)
    for name in rank({k: v for k, v in semantic.items() if k in TOPICS}):
        scores[name] = scores.get(name, 0) + 4 * semantic[name]
        reasons[name] = (reasons.get(name, "") + f" 语义相似度 {semantic[name]:.3f}").strip()
    ordered = sorted(scores, key=scores.get, reverse=True)
    topics = [k for k in ordered if k not in ENTITIES + FORMATS]
    topics = [k for k in topics if not any(child in topics and scores[child] >= scores[k] / 2
                                           for child in GROUPS.get(k, []))]
    formats = [k for k in ordered if k in FORMATS]
    if "全解析" in title and "插件" in title:
        formats = ["教程"]
        reasons["教程"] = "插件使用解析"
    if re.search(r"brings new|new features|what.s new", title, re.I):
        formats = ["工具发布"]
        reasons["工具发布"] = "标题明确介绍新增功能"
    if not formats:
        formats = rank({k: v for k, v in semantic.items() if k in FORMATS})
        if formats:
            reasons[formats[0]] = "内容类型语义匹配"
    entities = [k for k in ordered if k in ENTITIES]
    selected = (topics[:3] or ["其他"]) + formats[:1] + entities
    return selected, {k: reasons.get(k, "未识别主题") for k in selected}
