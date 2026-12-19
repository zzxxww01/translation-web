"""
Translation Agent - Glossary Manager

Manage global and project-specific glossaries.
"""

import json
import os
import tempfile
import threading
from collections import OrderedDict
from contextlib import contextmanager
from pathlib import Path
from typing import Optional, List, Dict, Tuple

from .models import Glossary, GlossaryTerm, TranslationStrategy


DEFAULT_GLOBAL_GLOSSARY_FILENAME = "global_glossary_semi.json"


class GlossaryManager:
    """术语表管理器"""

    # 类级 per-key 锁:GlossaryManager 在多处分别实例化,实例级锁无法互斥;用类级锁
    # 保证同一 project/global 的读改写与原子落盘跨实例串行(审计 C5)。
    _locks: Dict[str, threading.RLock] = {}
    _locks_guard = threading.Lock()
    _read_cache: OrderedDict[
        str,
        Tuple[Tuple[int, int, int, int], Glossary],
    ] = OrderedDict()
    _read_cache_guard = threading.Lock()
    _read_cache_max = 256

    @classmethod
    def _get_lock(cls, key: str) -> threading.RLock:
        with cls._locks_guard:
            lock = cls._locks.get(key)
            if lock is None:
                lock = threading.RLock()
                cls._locks[key] = lock
            return lock

    @contextmanager
    def project_lock(self, project_id: str):
        """保护项目术语表 load->mutate->save 的临界区,避免并发编辑丢更新(lost update)。"""
        with self._get_lock(f"project:{project_id}"):
            yield

    @contextmanager
    def global_lock(self):
        """Protect global glossary load-mutate-save operations."""
        with self._get_lock("global"):
            yield

    @staticmethod
    def _file_signature(file_path: Path) -> Optional[Tuple[int, int, int, int]]:
        try:
            stat = file_path.stat()
        except FileNotFoundError:
            return None
        return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)

    @classmethod
    def _cache_key(cls, file_path: Path, scope: str) -> str:
        return f"{scope}:{file_path.resolve()}"

    @classmethod
    def _get_cached(
        cls,
        file_path: Path,
        scope: str,
        signature: Tuple[int, int, int, int],
    ) -> Optional[Glossary]:
        key = cls._cache_key(file_path, scope)
        with cls._read_cache_guard:
            cached = cls._read_cache.get(key)
            if cached is None or cached[0] != signature:
                return None
            cls._read_cache.move_to_end(key)
            return cached[1].model_copy(deep=True)

    @classmethod
    def _store_cached(
        cls,
        file_path: Path,
        scope: str,
        glossary: Glossary,
    ) -> None:
        signature = cls._file_signature(file_path)
        if signature is None:
            return
        key = cls._cache_key(file_path, scope)
        with cls._read_cache_guard:
            cls._read_cache[key] = (signature, glossary.model_copy(deep=True))
            cls._read_cache.move_to_end(key)
            while len(cls._read_cache) > cls._read_cache_max:
                cls._read_cache.popitem(last=False)

    @classmethod
    def _load_cached_file(
        cls,
        file_path: Path,
        *,
        scope: str,
    ) -> Glossary:
        signature = cls._file_signature(file_path)
        if signature is None:
            return Glossary()
        cached = cls._get_cached(file_path, scope, signature)
        if cached is not None:
            return cached

        with open(file_path, "r", encoding="utf-8") as handle:
            glossary = normalize_glossary(
                Glossary(**json.load(handle)),
                default_scope=scope,
            )
        cls._store_cached(file_path, scope, glossary)
        return glossary.model_copy(deep=True)

    @staticmethod
    def _atomic_write_json(file_path: Path, payload) -> None:
        """原子写:写临时文件再 os.replace,避免半写导致 glossary.json 非法 JSON。"""
        fd, tmp = tempfile.mkstemp(
            dir=str(file_path.parent), prefix=file_path.name, suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            os.replace(tmp, file_path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def __init__(self, global_path: str = "glossary", projects_path: str = "projects"):
        """
        初始化术语表管理器

        Args:
            global_path: 全局术语表目录
            projects_path: 项目目录
        """
        self.global_path = Path(global_path)
        self.projects_path = Path(projects_path)
        self.global_path.mkdir(parents=True, exist_ok=True)

    def _get_global_glossary_file_path(self) -> Path:
        return self.global_path / DEFAULT_GLOBAL_GLOSSARY_FILENAME

    def _resolve_project_dir(self, project_id: str) -> Path:
        """兜底路径边界校验:project_id 含 ../ 或 ..\\ 时拒绝越界读写 glossary.json。

        路由层已有 validate_path_component,这里是不依赖调用方的第二道防线(审计 BE1)。
        """
        # 在 POSIX 上反斜杠不是路径分隔符，单靠 Path.resolve() 会把
        # ``..\evil`` 当作普通目录名；Windows 部署时同一输入却会越界。
        # 因此先按跨平台路径组件规则拒绝两类分隔符。
        if (
            not project_id
            or project_id in {".", ".."}
            or "/" in project_id
            or "\\" in project_id
        ):
            raise ValueError(f"Invalid project_id: {project_id}")

        base = self.projects_path.resolve()
        target = (self.projects_path / project_id).resolve()
        # `target == base` 也要拒：一个路径相对于它自己也满足 is_relative_to，
        # 于是 ""、"."、"demo/.." 会解析回 projects 根，把 glossary.json 写到
        # 根目录上。
        if target == base or not target.is_relative_to(base):
            raise ValueError(f"Invalid project_id: {project_id}")
        return target

    def load_global(self) -> Glossary:
        """
        加载全局术语表

        Returns:
            Glossary: 术语表
        """
        file_path = self._get_global_glossary_file_path()
        with self._get_lock("global"):
            return self._load_cached_file(file_path, scope="global")

    def save_global(self, glossary: Glossary) -> None:
        """
        保存全局术语表

        Args:
            glossary: 术语表
        """
        with self._get_lock("global"):
            glossary = normalize_glossary(glossary, default_scope="global")
            glossary.version += 1
            file_path = self._get_global_glossary_file_path()
            self._atomic_write_json(file_path, glossary.model_dump(mode="json"))
            self._store_cached(file_path, "global", glossary)
            from .glossary_exports import publish
            publish(self.global_path, glossary)

    def load_project(self, project_id: str) -> Glossary:
        """
        加载项目术语表

        Args:
            project_id: 项目 ID

        Returns:
            Glossary: 术语表
        """
        file_path = self._resolve_project_dir(project_id) / "glossary.json"
        with self._get_lock(f"project:{project_id}"):
            return self._load_cached_file(file_path, scope="project")

    def save_project(self, project_id: str, glossary: Glossary) -> None:
        """
        保存项目术语表

        Args:
            project_id: 项目 ID
            glossary: 术语表
        """
        project_dir = self._resolve_project_dir(project_id)
        with self._get_lock(f"project:{project_id}"):
            glossary = normalize_glossary(glossary, default_scope="project")
            glossary.version += 1
            project_dir.mkdir(parents=True, exist_ok=True)
            self._atomic_write_json(
                project_dir / "glossary.json", glossary.model_dump(mode="json")
            )
            self._store_cached(project_dir / "glossary.json", "project", glossary)

    def merge(self, global_glossary: Glossary, project_glossary: Glossary) -> Glossary:
        """
        合并全局和项目术语表（**全局优先**，2026-08-09 反转）

        原先是「项目优先」，实测造成严重问题：项目词表里沉淀的是**翻译当时**的
        旧译名，一旦全局词表修正（capex 资本支出→资本开支、node 制程节点→判据型、
        agentic 智能体化→智能体…），旧值会把修正压回去，且难以察觉——
        一份项目词表就能让全局词表整体失效。全局词表是单一事实源，理应最高优先级。

        项目词表的正当用途是**补充**全局没有的项目专属术语（型号、人名、一次性概念），
        不是覆盖全局。**不支持单篇破例**：某篇需要不同译法时，改全局词表本身
        （多半意味着该词条的判据没写清，值得写清楚给所有文章受益）。

        Args:
            global_glossary: 全局术语表
            project_glossary: 项目术语表

        Returns:
            Glossary: 合并后的术语表
        """
        merged = Glossary(version=max(global_glossary.version, project_glossary.version))

        # 依赖 Glossary.add_term 的同名覆盖语义：后写者赢。故项目在先、全局在后。
        for term in project_glossary.terms:
            merged.add_term(term)

        for term in global_glossary.terms:
            merged.add_term(term)

        return merged

    def load_merged(self, project_id: str) -> Glossary:
        """Load merged glossary; global terms win over project terms on a clash."""
        return self.merge(
            self.load_global(),
            self.load_project(project_id),
        )

    def add_term(
        self,
        glossary: Glossary,
        original: str,
        translation: Optional[str],
        strategy: TranslationStrategy = TranslationStrategy.TRANSLATE,
        note: Optional[str] = None
    ) -> GlossaryTerm:
        """
        添加术语到术语表

        Args:
            glossary: 术语表
            original: 原文
            translation: 翻译
            strategy: 翻译策略
            note: 词义说明

        Returns:
            GlossaryTerm: 添加的术语
        """
        term = GlossaryTerm(
            original=original,
            translation=translation,
            strategy=strategy,
            note=note,
        )
        glossary.add_term(term)
        return term

    def get_term(self, glossary: Glossary, original: str) -> Optional[GlossaryTerm]:
        """
        查找术语

        Args:
            glossary: 术语表
            original: 原文

        Returns:
            Optional[GlossaryTerm]: 术语，如果不存在返回 None
        """
        return glossary.get_term(original)

    def apply_strategy(
        self,
        text: str,
        term: GlossaryTerm,
        is_first_occurrence: bool = False
    ) -> str:
        """
        应用术语翻译策略

        Args:
            text: 原文中的术语
            term: 术语定义
            is_first_occurrence: 是否是首次出现

        Returns:
            str: 翻译后的文本
        """
        if term.strategy == TranslationStrategy.PRESERVE:
            return text  # 保持原文

        if term.strategy == TranslationStrategy.PRESERVE_ANNOTATE:
            if is_first_occurrence and term.translation:
                return f"{text}（{term.translation}）"
            else:
                return text  # 后续保持原文

        if term.strategy == TranslationStrategy.FIRST_ANNOTATE:
            if is_first_occurrence and term.translation:
                return f"{term.translation}（{text}）"
            else:
                return term.translation or text

        # TRANSLATE 策略
        return term.translation or text

    def to_dict(
        self,
        glossary: Glossary,
        *,
        include_strategy_notes: bool = False,
    ) -> Dict[str, str]:
        """
        将术语表转换为简单字典（用于 prompt）

        Args:
            glossary: 术语表

        Returns:
            Dict[str, str]: {original: translation}
        """
        result = {}
        for term in glossary.terms:
            if getattr(term, "status", "active") != "active":
                continue
            if include_strategy_notes and term.strategy == TranslationStrategy.PRESERVE:
                result[term.original] = f"[保持原文] {term.original}"
            elif (
                include_strategy_notes
                and term.strategy == TranslationStrategy.FIRST_ANNOTATE
            ):
                result[term.original] = f"{term.translation}（首次标注原文）"
            else:
                result[term.original] = term.translation or term.original
        return result

    def to_list(self, glossary: Glossary) -> List[Dict]:
        """
        将术语表转换为列表格式（用于 prompt）

        Args:
            glossary: 术语表

        Returns:
            List[Dict]: 术语列表
        """
        return [
            term.model_dump(mode="json")
            for term in glossary.terms
            if getattr(term, "status", "active") == "active"
        ]

    def import_from_file(self, file_path: str) -> Glossary:
        """
        从文件导入术语表

        支持格式：
        - JSON: {"terms": [...]}
        - CSV: original,translation,strategy,note

        Args:
            file_path: 文件路径

        Returns:
            Glossary: 导入的术语表
        """
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"File not found: {file_path}")

        if path.suffix == '.json':
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            return normalize_glossary(
                Glossary(**data),
                default_scope="project",
            )

        elif path.suffix == '.csv':
            import csv
            glossary = Glossary()
            with open(path, 'r', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                for row in reader:
                    term = GlossaryTerm(
                        original=(row.get('original') or ''),
                        translation=row.get('translation'),
                        strategy=TranslationStrategy(row.get('strategy', 'translate')),
                        note=row.get('note'),
                        tags=[
                            tag.strip()
                            for tag in (row.get('tags') or '').split(',')
                            if tag.strip()
                        ],
                    )
                    glossary.add_term(term)
            return normalize_glossary(glossary, default_scope="project")

        else:
            raise ValueError(f"Unsupported file format: {path.suffix}")

    def export_to_file(self, glossary: Glossary, file_path: str) -> None:
        """
        导出术语表到文件

        Args:
            glossary: 术语表
            file_path: 文件路径
        """
        path = Path(file_path)

        if path.suffix == '.json':
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(glossary.model_dump(mode="json"), f, ensure_ascii=False, indent=2)

        elif path.suffix == '.csv':
            import csv
            with open(path, 'w', encoding='utf-8', newline='') as f:
                writer = csv.DictWriter(
                    f,
                    fieldnames=['original', 'translation', 'strategy', 'note', 'tags'],
                )
                writer.writeheader()
                for term in glossary.terms:
                    writer.writerow({
                        'original': term.original,
                        'translation': term.translation or '',
                        'strategy': term.strategy.value,
                        'note': term.note or '',
                        'tags': ','.join(term.tags),
                    })

        else:
            raise ValueError(f"Unsupported file format: {path.suffix}")

DEFAULT_GLOSSARY_TAG_GROUPS: Dict[str, set[str]] = {
    "company": {
        "TSMC",
        "Apple Silicon",
        "NVIDIA",
        "AMD",
        "Intel",
        "Qualcomm",
        "MediaTek",
        "Samsung",
        "SK Hynix",
        "Micron",
    },
    "manufacturing": {
        "foundry",
        "wafer",
        "fab",
        "node",
        "process",
        "EUV",
        "EUV lithography",
        "DUV",
        "photolithography",
        "etching",
        "deposition",
        "CMP",
    },
    "chip": {
        "Apple Silicon",
        "SoC",
        "GPU",
        "CPU",
        "NPU",
        "TPU",
        "chiplet",
        "logic chip",
        "memory chip",
        "analog chip",
        "RF chip",
        "semiconductor",
        "integrated circuit",
        "transistor",
    },
    "packaging": {
        "packaging",
        "CoWoS",
        "InFO",
    },
    "memory": {
        "HBM",
        "SRAM",
        "DRAM",
        "NAND flash",
        "memory chip",
    },
    "ai": {
        "AI",
        "LLM",
        "token",
        "context window",
        "inference",
        "training",
        "fine-tuning",
        "RLHF",
        "transformer",
        "attention",
        "self-attention",
        "parameter",
        "weights",
        "model architecture",
        "neural network",
        "deep learning",
        "machine learning",
        "GPU cluster",
        "data center",
        "cloud computing",
        "edge computing",
    },
    "performance": {
        "throughput",
        "latency",
        "bandwidth",
        "yield",
        "utilization rate",
        "efficiency",
        "performance",
        "benchmark",
        "FLOPS",
        "TOPS",
        "HPC",
        "Moore's Law",
        "scalability",
    },
    "business": {
        "capex",
        "opex",
        "R&D",
        "IDM",
        "fabless",
        "anchor tenant",
        "gross margin",
        "revenue",
        "net income",
        "market share",
        "supply chain",
        "bottleneck",
        "lead time",
    },
    "general": {
        "IoT",
        "5G",
        "virtualization",
    },
}


def normalize_glossary_tags(tags: Optional[List[str]]) -> List[str]:
    normalized: List[str] = []
    seen = set()
    for raw in tags or []:
        tag = raw.strip()
        if not tag:
            continue
        key = tag.lower()
        if key in seen:
            continue
        seen.add(key)
        normalized.append(tag)
    return normalized


def infer_glossary_tags(original: str) -> List[str]:
    normalized = original.strip()
    if not normalized:
        return []
    return [
        tag
        for tag, terms in DEFAULT_GLOSSARY_TAG_GROUPS.items()
        if normalized in terms
    ]


def normalize_glossary_term(
    term: GlossaryTerm,
    *,
    default_scope: Optional[str] = None,
) -> GlossaryTerm:
    original = term.original.strip()
    translation = term.translation.strip() if isinstance(term.translation, str) else term.translation
    note = term.note.strip() if isinstance(term.note, str) else term.note
    strategy = term.strategy
    if original.casefold() == "token":
        translation = "token"
        strategy = TranslationStrategy.PRESERVE
        note = (
            "严禁翻译：强制保留英文 token，且一律小写（Token→token；"
            "Tokenomics 等复合专名除外），不能译为「词元/令牌」"
        )
    first_occurrence = (
        term.first_occurrence.strip()
        if isinstance(term.first_occurrence, str) and term.first_occurrence.strip()
        else None
    )
    tags = normalize_glossary_tags(term.tags)
    if not tags:
        tags = infer_glossary_tags(original)

    return term.model_copy(
        update={
            "original": original,
            "translation": translation,
            "strategy": strategy,
            "note": note,
            "tags": tags,
            "first_occurrence": first_occurrence,
            "scope": default_scope or term.scope or "project",
            "source": term.source or "manual",
            "status": term.status or "active",
        }
    )


def normalize_glossary(
    glossary: Glossary,
    *,
    default_scope: Optional[str] = None,
) -> Glossary:
    normalized = glossary.model_copy(update={"terms": []})
    for term in glossary.terms:
        normalized.add_term(normalize_glossary_term(term, default_scope=default_scope))
    return normalized


def create_default_global_glossary() -> Glossary:
    """创建默认全局术语表。当前默认内容仍以半导体术语为主。"""
    glossary = Glossary(version=1)

    default_terms = [
        # ========== 公司与品牌 ==========
        ("TSMC", "台积电", TranslationStrategy.FIRST_ANNOTATE, "Taiwan Semiconductor Manufacturing Company"),
        ("Apple Silicon", None, TranslationStrategy.PRESERVE, "苹果自研芯片品牌"),
        ("NVIDIA", "英伟达", TranslationStrategy.FIRST_ANNOTATE, None),
        ("AMD", "AMD", TranslationStrategy.PRESERVE, "超微半导体"),
        ("Intel", "英特尔", TranslationStrategy.FIRST_ANNOTATE, None),
        ("Qualcomm", "高通", TranslationStrategy.FIRST_ANNOTATE, None),
        ("MediaTek", "联发科", TranslationStrategy.FIRST_ANNOTATE, None),
        ("Samsung", "三星", TranslationStrategy.FIRST_ANNOTATE, None),
        ("SK Hynix", "SK海力士", TranslationStrategy.FIRST_ANNOTATE, None),
        ("Micron", "美光", TranslationStrategy.FIRST_ANNOTATE, None),

        # ========== 芯片制造相关 ==========
        ("foundry", "晶圆代工厂", TranslationStrategy.FIRST_ANNOTATE, "后续可简称'代工厂'"),
        ("wafer", "晶圆", TranslationStrategy.TRANSLATE, None),
        ("fab", "晶圆厂", TranslationStrategy.FIRST_ANNOTATE, "fabrication facility"),
        ("node", "制程节点", TranslationStrategy.TRANSLATE, "如 7nm, 5nm, 3nm"),
        ("process", "工艺", TranslationStrategy.TRANSLATE, "指芯片制造工艺"),
        ("EUV", "EUV", TranslationStrategy.PRESERVE, "极紫外光刻 (Extreme Ultraviolet)"),
        ("EUV lithography", "EUV光刻", TranslationStrategy.FIRST_ANNOTATE, "极紫外光刻技术"),
        ("DUV", "DUV", TranslationStrategy.PRESERVE, "深紫外光刻 (Deep Ultraviolet)"),
        ("photolithography", "光刻", TranslationStrategy.TRANSLATE, None),
        ("etching", "蚀刻", TranslationStrategy.TRANSLATE, None),
        ("deposition", "沉积", TranslationStrategy.TRANSLATE, None),
        ("CMP", "化学机械抛光", TranslationStrategy.FIRST_ANNOTATE, "Chemical Mechanical Planarization"),

        # ========== 芯片类型与组件 ==========
        ("SoC", "SoC", TranslationStrategy.FIRST_ANNOTATE, "系统级芯片 (System on Chip)"),
        ("GPU", "GPU", TranslationStrategy.PRESERVE, "图形处理器"),
        ("CPU", "CPU", TranslationStrategy.PRESERVE, "中央处理器"),
        ("NPU", "NPU", TranslationStrategy.FIRST_ANNOTATE, "神经网络处理器"),
        ("TPU", "TPU", TranslationStrategy.FIRST_ANNOTATE, "张量处理器 (Tensor Processing Unit)"),
        ("chiplet", "芯粒", TranslationStrategy.FIRST_ANNOTATE, None),
        ("packaging", "封装", TranslationStrategy.TRANSLATE, None),
        ("CoWoS", "CoWoS", TranslationStrategy.PRESERVE, "Chip on Wafer on Substrate"),
        ("InFO", "InFO", TranslationStrategy.PRESERVE, "Integrated Fan-Out"),
        ("HBM", "HBM", TranslationStrategy.PRESERVE, "高带宽内存 (High Bandwidth Memory)"),
        ("SRAM", "SRAM", TranslationStrategy.PRESERVE, "静态随机存取存储器"),
        ("DRAM", "DRAM", TranslationStrategy.PRESERVE, "动态随机存取存储器"),
        ("NAND flash", "NAND闪存", TranslationStrategy.FIRST_ANNOTATE, None),
        ("logic chip", "逻辑芯片", TranslationStrategy.TRANSLATE, None),
        ("memory chip", "存储芯片", TranslationStrategy.TRANSLATE, None),
        ("analog chip", "模拟芯片", TranslationStrategy.TRANSLATE, None),
        ("RF chip", "射频芯片", TranslationStrategy.FIRST_ANNOTATE, "Radio Frequency"),

        # ========== AI/LLM 相关 ==========
        ("AI", "AI", TranslationStrategy.PRESERVE, "人工智能"),
        ("LLM", "LLM", TranslationStrategy.PRESERVE, "大语言模型 (Large Language Model)"),
        ("token", "token", TranslationStrategy.PRESERVE, "不翻译，保留原文"),
        ("context window", "上下文窗口", TranslationStrategy.TRANSLATE, None),
        ("inference", "推理", TranslationStrategy.TRANSLATE, None),
        ("training", "训练", TranslationStrategy.TRANSLATE, None),
        ("fine-tuning", "微调", TranslationStrategy.TRANSLATE, None),
        ("RLHF", "RLHF", TranslationStrategy.FIRST_ANNOTATE, "基于人类反馈的强化学习"),
        ("transformer", "Transformer", TranslationStrategy.PRESERVE, "一种深度学习模型架构"),
        ("attention", "注意力机制", TranslationStrategy.TRANSLATE, None),
        ("self-attention", "自注意力机制", TranslationStrategy.TRANSLATE, None),
        ("parameter", "参数", TranslationStrategy.TRANSLATE, None),
        ("weights", "权重", TranslationStrategy.TRANSLATE, None),
        ("model architecture", "模型架构", TranslationStrategy.TRANSLATE, None),
        ("neural network", "神经网络", TranslationStrategy.TRANSLATE, None),
        ("deep learning", "深度学习", TranslationStrategy.TRANSLATE, None),
        ("machine learning", "机器学习", TranslationStrategy.TRANSLATE, None),
        ("GPU cluster", "GPU集群", TranslationStrategy.FIRST_ANNOTATE, None),
        ("data center", "数据中心", TranslationStrategy.TRANSLATE, None),
        ("cloud computing", "云计算", TranslationStrategy.TRANSLATE, None),
        ("edge computing", "边缘计算", TranslationStrategy.TRANSLATE, None),

        # ========== 性能与指标 ==========
        ("throughput", "吞吐量", TranslationStrategy.TRANSLATE, None),
        ("latency", "延迟", TranslationStrategy.TRANSLATE, None),
        ("bandwidth", "带宽", TranslationStrategy.TRANSLATE, None),
        ("yield", "良率", TranslationStrategy.TRANSLATE, None),
        ("utilization rate", "利用率", TranslationStrategy.TRANSLATE, None),
        ("efficiency", "效率", TranslationStrategy.TRANSLATE, None),
        ("performance", "性能", TranslationStrategy.TRANSLATE, None),
        ("benchmark", "基准测试", TranslationStrategy.FIRST_ANNOTATE, None),
        ("FLOPS", "FLOPS", TranslationStrategy.PRESERVE, "每秒浮点运算次数"),
        ("TOPS", "TOPS", TranslationStrategy.PRESERVE, "每秒万亿次运算 (Trillions Operations Per Second)"),

        # ========== 商业与运营 ==========
        ("capex", "资本支出", TranslationStrategy.FIRST_ANNOTATE, "Capital Expenditure"),
        ("opex", "运营支出", TranslationStrategy.FIRST_ANNOTATE, "Operating Expense"),
        ("R&D", "研发", TranslationStrategy.TRANSLATE, "Research and Development"),
        ("IDM", "IDM", TranslationStrategy.FIRST_ANNOTATE, "垂直整合制造商 (Integrated Device Manufacturer)"),
        ("fabless", "无晶圆厂", TranslationStrategy.FIRST_ANNOTATE, "无晶圆厂设计公司"),
        ("anchor tenant", "锚定客户", TranslationStrategy.FIRST_ANNOTATE, "核心大客户"),
        ("gross margin", "毛利率", TranslationStrategy.TRANSLATE, None),
        ("revenue", "营收", TranslationStrategy.TRANSLATE, None),
        ("net income", "净收入", TranslationStrategy.TRANSLATE, None),
        ("market share", "市场份额", TranslationStrategy.TRANSLATE, None),
        ("supply chain", "供应链", TranslationStrategy.TRANSLATE, None),
        ("bottleneck", "瓶颈", TranslationStrategy.TRANSLATE, None),
        ("lead time", "交货周期", TranslationStrategy.FIRST_ANNOTATE, None),

        # ========== 其他技术术语 ==========
        ("HPC", "HPC", TranslationStrategy.PRESERVE, "高性能计算 (High Performance Computing)"),
        ("IoT", "IoT", TranslationStrategy.PRESERVE, "物联网 (Internet of Things)"),
        ("5G", "5G", TranslationStrategy.PRESERVE, "第五代移动通信技术"),
        ("semiconductor", "半导体", TranslationStrategy.TRANSLATE, None),
        ("integrated circuit", "集成电路", TranslationStrategy.FIRST_ANNOTATE, "IC"),
        ("transistor", "晶体管", TranslationStrategy.TRANSLATE, None),
        ("Moore's Law", "摩尔定律", TranslationStrategy.PRESERVE, None),
        ("virtualization", "虚拟化", TranslationStrategy.TRANSLATE, None),
        ("scalability", "可扩展性", TranslationStrategy.TRANSLATE, None),
    ]

    for original, translation, strategy, note in default_terms:
        normalized_original = original.strip()
        glossary.add_term(GlossaryTerm(
            original=normalized_original,
            translation=translation.strip() if isinstance(translation, str) else translation,
            strategy=strategy,
            note=note.strip() if isinstance(note, str) else note,
            tags=infer_glossary_tags(normalized_original),
            scope="global",
        ))

    return glossary
