"""Technical skill taxonomy.

Each canonical skill has aliases and belongs to one or more families. Skills in the same family are
*related* (partial credit, reported as "related experience"), never *identical*: Kafka experience is
relevant to a Pulsar requirement but is never reported as Pulsar experience.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache


@dataclass(frozen=True)
class Skill:
    name: str
    aliases: tuple[str, ...] = ()
    families: tuple[str, ...] = ()
    case_sensitive_aliases: tuple[str, ...] = field(default=())
    match_name: bool = True  # False for names that are common English words


def _s(name: str, aliases: str = "", families: str = "", cs: str = "", match_name: bool = True) -> Skill:
    split = lambda v: tuple(a.strip() for a in v.split("|") if a.strip())  # noqa: E731
    return Skill(name, split(aliases), split(families), split(cs), match_name)


SKILLS: tuple[Skill, ...] = (
    # Languages
    _s("Python", "python3|python 3", "lang_dynamic|backend_lang"),
    _s("Java", "java 8|java 11|java 17|java 21", "lang_jvm|backend_lang"),
    _s("Kotlin", "", "lang_jvm|mobile_native"),
    _s("Scala", "", "lang_jvm|data_processing"),
    _s("Go", "golang", "backend_lang|lang_systems", cs="Go"),
    _s("Rust", "", "lang_systems"),
    _s("C++", "cpp|c\\+\\+", "lang_systems"),
    _s("C#", "c#|csharp|\\.net core|dotnet|\\.net", "backend_lang|lang_dotnet"),
    _s("TypeScript", "typescript|ts", "lang_js"),
    _s("JavaScript", "javascript|ecmascript|es6", "lang_js"),
    _s("Ruby", "", "lang_dynamic|backend_lang", cs="Ruby", match_name=False),
    _s("PHP", "", "lang_dynamic|backend_lang"),
    _s("Elixir", "", "backend_lang|lang_functional"),
    _s("Haskell", "", "lang_functional"),
    _s("Swift", "swiftui", "mobile_native", cs="Swift"),
    _s("Objective-C", "objective-c|objc", "mobile_native"),
    _s("SQL", "sql", "sql"),
    _s("Bash", "shell scripting|bash", "scripting"),
    _s("Solidity", "", "blockchain"),
    # Backend frameworks
    _s("Django", "", "py_web"),
    _s("FastAPI", "fast api", "py_web"),
    _s("Flask", "", "py_web"),
    _s("Spring Boot", "spring boot|spring framework", "jvm_web"),
    _s("Node.js", "node\\.js|nodejs|node", "js_backend"),
    _s("Express", "express\\.js|expressjs", "js_backend", match_name=False),
    _s("NestJS", "nest\\.js|nestjs", "js_backend"),
    _s("Ruby on Rails", "rails|ruby on rails", "rb_web"),
    _s("Laravel", "", "php_web"),
    _s("ASP.NET", "asp\\.net|asp\\.net core", "lang_dotnet"),
    _s("gRPC", "grpc", "rpc"),
    _s("GraphQL", "graphql", "api_style"),
    _s("REST APIs", "rest api|restful|rest apis|restful apis", "api_style"),
    # Frontend
    _s("React", "react\\.js|reactjs|react", "frontend_framework"),
    _s("React Native", "react native", "mobile_cross"),
    _s("Next.js", "next\\.js|nextjs", "frontend_framework"),
    _s("Vue", "vue\\.js|vuejs|vue", "frontend_framework"),
    _s("Angular", "angularjs|angular", "frontend_framework"),
    _s("Svelte", "sveltekit|svelte", "frontend_framework"),
    _s("Tailwind CSS", "tailwind", "css"),
    _s("HTML/CSS", "html|css|html5|css3", "css"),
    _s("Flutter", "dart", "mobile_cross"),
    # Data stores
    _s("PostgreSQL", "postgres|postgresql|psql", "rdbms"),
    _s("MySQL", "mariadb|mysql", "rdbms"),
    _s("SQL Server", "mssql|sql server", "rdbms"),
    _s("Oracle Database", "oracle db|oracle database|pl/sql", "rdbms"),
    _s("MongoDB", "mongo|mongodb", "document_db"),
    _s("DynamoDB", "dynamodb", "document_db|aws_service"),
    _s("Cassandra", "cassandra|scylladb", "wide_column"),
    _s("Redis", "", "cache"),
    _s("Memcached", "", "cache"),
    _s("Elasticsearch", "elasticsearch|opensearch|elastic search", "search_engine"),
    _s("Snowflake", "", "warehouse"),
    _s("BigQuery", "big query|bigquery", "warehouse|gcp_service"),
    _s("Redshift", "", "warehouse|aws_service"),
    _s("ClickHouse", "clickhouse", "warehouse"),
    _s("Databricks", "", "warehouse|data_processing"),
    # Streaming and messaging
    _s("Kafka", "apache kafka|kafka streams|kafka", "streaming"),
    _s("Pulsar", "apache pulsar", "streaming"),
    _s("Kinesis", "aws kinesis|kinesis", "streaming|aws_service"),
    _s("RabbitMQ", "rabbit mq|rabbitmq", "messaging"),
    _s("SQS", "amazon sqs|aws sqs|sqs", "messaging|aws_service"),
    _s("Google Pub/Sub", "pub/sub|pubsub", "messaging|gcp_service"),
    _s("NATS", "", "messaging"),
    _s("Flink", "apache flink|flink", "stream_processing"),
    _s("Spark", "apache spark|pyspark|spark", "data_processing"),
    _s("Airflow", "apache airflow|airflow", "orchestration"),
    _s("dbt", "", "data_modeling", cs="dbt"),
    # Cloud and infrastructure
    _s("AWS", "amazon web services|aws", "cloud"),
    _s("GCP", "google cloud platform|google cloud|gcp", "cloud"),
    _s("Azure", "microsoft azure|azure", "cloud"),
    _s("Kubernetes", "kubernetes|k8s|eks|gke|aks", "container_orchestration"),
    _s("Docker", "docker|containers|containerization", "containers"),
    _s("Terraform", "terraform", "iac"),
    _s("Pulumi", "", "iac"),
    _s("CloudFormation", "cloudformation|aws cdk|cdk", "iac|aws_service"),
    _s("Ansible", "", "config_mgmt"),
    _s("Helm", "helm charts|helm", "container_orchestration"),
    _s("Linux", "linux|unix", "os"),
    _s("CI/CD", "ci/cd|continuous integration|continuous delivery|github actions|gitlab ci|jenkins|circleci", "cicd"),
    _s("Prometheus", "", "observability"),
    _s("Grafana", "", "observability"),
    _s("Datadog", "", "observability"),
    _s("OpenTelemetry", "opentelemetry|otel", "observability"),
    _s("Lambda", "aws lambda|serverless", "serverless|aws_service"),
    _s("Nginx", "", "web_server"),
    _s("Istio", "service mesh|istio", "service_mesh"),
    # AI / ML
    _s("Machine Learning", "machine learning|ml engineering", "ml"),
    _s("Deep Learning", "deep learning|neural networks", "ml"),
    _s("PyTorch", "pytorch|torch", "ml_framework"),
    _s("TensorFlow", "tensorflow|keras", "ml_framework"),
    _s("scikit-learn", "scikit-learn|sklearn", "ml_framework"),
    _s("LLMs", "large language models|llm|llms|generative ai|genai", "llm"),
    _s("RAG", "retrieval augmented generation|retrieval-augmented generation|rag", "llm_app", cs="RAG"),
    _s("LangChain", "langchain", "llm_framework"),
    _s("LangGraph", "langgraph", "llm_framework"),
    _s("LlamaIndex", "llamaindex|llama index", "llm_framework"),
    _s("Prompt Engineering", "prompt engineering|prompt design", "llm_app"),
    _s("Vector Databases", "vector database|vector databases|vector db|pinecone|weaviate|qdrant|milvus|pgvector|chroma", "vector_store"),
    _s("Embeddings", "embeddings|semantic search", "llm_app"),
    _s("Fine-tuning", "fine-tuning|fine tuning|finetuning|lora|rlhf", "ml"),
    _s("MLOps", "mlops|ml ops|mlflow|kubeflow|sagemaker|vertex ai", "mlops"),
    _s("LLMOps", "llmops|llm ops|llm evaluation|evals", "mlops|llm_app"),
    _s("NLP", "natural language processing|nlp", "ml"),
    _s("Computer Vision", "computer vision|opencv", "ml"),
    _s("Hugging Face", "hugging face|huggingface|transformers", "ml_framework"),
    _s("Pandas", "", "data_analysis"),
    _s("NumPy", "numpy", "data_analysis"),
    # Practices and architecture
    _s("Distributed Systems", "distributed systems|distributed computing", "architecture"),
    _s("Microservices", "microservices|micro-services|service-oriented architecture|soa", "architecture"),
    _s("Event-Driven Architecture", "event-driven|event driven|event sourcing|cqrs", "architecture"),
    _s("System Design", "system design|systems design", "architecture"),
    _s("Data Engineering", "data engineering|data pipelines|etl|elt", "data_processing"),
    _s("Security", "application security|appsec|security engineering|owasp", "security"),
    _s("Testing", "unit testing|test automation|tdd|integration testing|pytest|jest|playwright|cypress", "testing"),
    _s("Agile", "agile|scrum|kanban", "process"),
    _s("Git", "github|gitlab", "vcs"),
)

# Families that are too broad to count as "related" (sharing them says little about transferability).
WEAK_FAMILIES = {"process", "vcs", "architecture", "testing", "cloud"}
RELATED_CREDIT = 0.4


@dataclass
class _Index:
    by_name: dict[str, Skill]
    patterns: list[tuple[re.Pattern[str], str]]


def _alias_regex(alias: str) -> str:
    # Aliases may already contain regex escapes (e.g. "c\\+\\+"); otherwise escape them.
    body = alias if "\\" in alias else re.escape(alias)
    return rf"(?<![A-Za-z0-9_+#.-]){body}(?![A-Za-z0-9_+#-]|\.[A-Za-z])"


@lru_cache(maxsize=1)
def _index() -> _Index:
    by_name = {s.name.lower(): s for s in SKILLS}
    entries: list[tuple[str, str, bool]] = []
    for s in SKILLS:
        names = set(s.aliases) | ({s.name.lower()} if s.match_name and s.name not in s.case_sensitive_aliases else set())
        for a in names:
            entries.append((a, s.name, False))
        for a in s.case_sensitive_aliases:
            entries.append((a, s.name, True))
    entries.sort(key=lambda e: -len(e[0]))  # longest alias wins ("react native" before "react")
    patterns = [(re.compile(_alias_regex(a), 0 if cs else re.IGNORECASE), name) for a, name, cs in entries]
    return _Index(by_name, patterns)


def canonical(name: str) -> str | None:
    """Map a free-text skill name to its canonical taxonomy name, or None if unknown."""
    key = name.strip().lower()
    idx = _index()
    if key in idx.by_name:
        return idx.by_name[key].name
    found = find_skills(name)
    return found[0][0] if len(found) == 1 else None


def normalize_skill(name: str) -> str:
    """Canonical name when known, otherwise the trimmed original (unknown skills are kept, not dropped)."""
    return canonical(name) or name.strip()


def find_skills(text: str) -> list[tuple[str, tuple[int, int]]]:
    """Return (skill, span) for each distinct skill mentioned in text, first occurrence order."""
    if not text:
        return []
    consumed: list[tuple[int, int]] = []
    found: dict[str, tuple[int, int]] = {}
    for pattern, name in _index().patterns:
        for m in pattern.finditer(text):
            span = m.span()
            if any(span[0] < e and s < span[1] for s, e in consumed):
                continue
            if name == "Go" and re.match(r"Go\s+(to|ahead|live|back|beyond)\b", text[span[0]:span[0] + 14]):
                continue
            consumed.append(span)
            found.setdefault(name, span)
    return sorted(found.items(), key=lambda kv: kv[1][0])


def families(skill: str) -> set[str]:
    s = _index().by_name.get(skill.lower())
    return set(s.families) - WEAK_FAMILIES if s else set()


def related(a: str, b: str) -> bool:
    if a.lower() == b.lower():
        return False
    return bool(families(a) & families(b))


def best_related(required: str, have: set[str]) -> str | None:
    """A candidate skill related to (but not the same as) the required one, if any."""
    for h in sorted(have):
        if related(required, h):
            return h
    return None
