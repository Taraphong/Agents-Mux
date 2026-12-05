"""The chat providers the page can select, in one place.

Every provider appears here once: the id saved in settings, the label shown on
the page, the endpoint the OpenAI-compatible client appends ``/chat/completions``
to, and the environment variable that can supply its key. Keeping them together
stops a saved id from pointing at a label or endpoint that belongs to another
provider.

The client speaks the OpenAI chat-completions shape for every provider except
Anthropic and Gemini, which have their own request builders.

An empty ``base_url`` marks an endpoint that is account-, region- or
deployment-specific (Azure, Vertex AI, Cloudflare, Databricks, a RunPod
endpoint, a seeded wiki...). The page then asks for the Base URL instead of
sending the key to a guessed host.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ProviderSpec:
    """One selectable chat provider and the endpoint its key travels to."""

    id: str
    label: str
    base_url: str = ""
    env_key: str = ""


PROVIDER_CATALOG: tuple[ProviderSpec, ...] = (
    ProviderSpec("openai", "OpenAI", "https://api.openai.com/v1", "OPENAI_API_KEY"),
    ProviderSpec(
        "anthropic", "Anthropic", "https://api.anthropic.com/v1", "ANTHROPIC_API_KEY"
    ),
    ProviderSpec(
        "gemini",
        "Google AI Studio (Gemini)",
        "https://generativelanguage.googleapis.com/v1beta",
        "GEMINI_API_KEY",
    ),
    # Vertex AI takes a Google OAuth access token as the bearer key, so there is
    # no static key to ship and no fixed host (the project and region are part
    # of the URL).
    ProviderSpec("vertex", "Google Cloud Vertex AI", "", "VERTEX_AI_ACCESS_TOKEN"),
    ProviderSpec("azure", "Microsoft Azure OpenAI", "", "AZURE_OPENAI_API_KEY"),
    ProviderSpec(
        "bedrock",
        "Amazon Bedrock",
        "https://bedrock-runtime.us-east-1.amazonaws.com/openai/v1",
        "AWS_BEARER_TOKEN_BEDROCK",
    ),
    ProviderSpec(
        "deepseek", "DeepSeek", "https://api.deepseek.com/v1", "DEEPSEEK_API_KEY"
    ),
    ProviderSpec("xai", "xAI (Grok)", "https://api.x.ai/v1", "XAI_API_KEY"),
    ProviderSpec(
        "mistral", "Mistral AI", "https://api.mistral.ai/v1", "MISTRAL_API_KEY"
    ),
    ProviderSpec(
        "cohere", "Cohere", "https://api.cohere.ai/compatibility/v1", "CO_API_KEY"
    ),
    ProviderSpec("groq", "Groq", "https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    ProviderSpec(
        "or", "OpenRouter", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"
    ),
    ProviderSpec(
        "together", "Together AI", "https://api.together.ai/v1", "TOGETHER_API_KEY"
    ),
    ProviderSpec(
        "fireworks",
        "Fireworks AI",
        "https://api.fireworks.ai/inference/v1",
        "FIREWORKS_API_KEY",
    ),
    ProviderSpec(
        "deepinfra",
        "DeepInfra",
        "https://api.deepinfra.com/v1/openai",
        "DEEPINFRA_API_KEY",
    ),
    ProviderSpec(
        "hf", "Hugging Face", "https://router.huggingface.co/v1", "HF_API_KEY"
    ),
    ProviderSpec(
        "perplexity",
        "Perplexity",
        "https://api.perplexity.ai/orchestrator/v1",
        "PERPLEXITY_API_KEY",
    ),
    ProviderSpec(
        "cerebras", "Cerebras", "https://api.cerebras.ai/v1", "CEREBRAS_API_KEY"
    ),
    ProviderSpec(
        "sambanova", "SambaNova", "https://api.sambanova.ai/v1", "SAMBANOVA_API_KEY"
    ),
    ProviderSpec(
        "nvidia", "NVIDIA NIM", "https://integrate.api.nvidia.com/v1", "NVIDIA_API_KEY"
    ),
    ProviderSpec("cloudflare", "Cloudflare Workers AI", "", "CLOUDFLARE_API_TOKEN"),
    ProviderSpec(
        "baseten", "Baseten", "https://inference.baseten.co/v1", "BASETEN_API_KEY"
    ),
    ProviderSpec("modal", "Modal", "", "MODAL_PROXY_TOKEN"),
    ProviderSpec("runpod", "RunPod", "", "RUNPOD_API_KEY"),
    ProviderSpec(
        "novita", "Novita AI", "https://api.novita.ai/openai/v1", "NOVITA_API_KEY"
    ),
    ProviderSpec(
        "siliconflow",
        "SiliconFlow",
        "https://api.siliconflow.com/v1",
        "SILICONFLOW_API_KEY",
    ),
    ProviderSpec(
        "nebius",
        "Nebius AI Studio",
        "https://api.studio.nebius.com/v1",
        "NEBIUS_API_KEY",
    ),
    ProviderSpec("lambda", "Lambda", "https://api.lambda.ai/v1", "LAMBDA_API_KEY"),
    ProviderSpec(
        "hyperbolic",
        "Hyperbolic",
        "https://api.hyperbolic.ai/inference/v1",
        "HYPERBOLIC_API_KEY",
    ),
    ProviderSpec(
        "parasail", "Parasail", "https://api.parasail.io/v1", "PARASAIL_API_KEY"
    ),
    ProviderSpec(
        "featherless",
        "Featherless AI",
        "https://api.featherless.ai/v1",
        "FEATHERLESS_API_KEY",
    ),
    ProviderSpec("chutes", "Chutes", "https://llm.chutes.ai/v1", "CHUTES_API_KEY"),
    ProviderSpec(
        "friendli",
        "FriendliAI",
        "https://api.friendli.ai/serverless/v1",
        "FRIENDLIAI_API_KEY",
    ),
    ProviderSpec("watsonx", "IBM watsonx", "", "WATSONX_API_KEY"),
    ProviderSpec("oci", "Oracle OCI Generative AI", "", "OCI_GENAI_API_KEY"),
    ProviderSpec("databricks", "Databricks Mosaic AI", "", "DATABRICKS_TOKEN"),
    ProviderSpec("snowflake", "Snowflake Cortex", "", "SNOWFLAKE_PAT"),
    ProviderSpec(
        "digitalocean",
        "DigitalOcean Gradient AI",
        "https://inference.do-ai.run/v1",
        "GRADIENT_MODEL_ACCESS_KEY",
    ),
    ProviderSpec(
        "vercel",
        "Vercel AI Gateway",
        "https://ai-gateway.vercel.sh/v1",
        "AI_GATEWAY_API_KEY",
    ),
    ProviderSpec("aimlapi", "AI/ML API", "https://api.aimlapi.com/v1", "AIML_API_KEY"),
    ProviderSpec("unify", "Unify", "https://api.unify.ai/v0", "UNIFY_KEY"),
    ProviderSpec(
        "martian", "Martian", "https://api.withmartian.com/v1", "MARTIAN_API_KEY"
    ),
    ProviderSpec("eden", "Eden AI", "https://api.edenai.run/v3", "EDEN_AI_API_KEY"),
    ProviderSpec(
        "requesty", "Requesty", "https://router.requesty.ai/v1", "REQUESTY_API_KEY"
    ),
    ProviderSpec(
        "helicone", "Helicone", "https://ai-gateway.helicone.ai/v1", "HELICONE_API_KEY"
    ),
    ProviderSpec("glama", "Glama", "https://gateway.glama.ai/v1", "GLAMA_API_KEY"),
    ProviderSpec(
        "inference_net",
        "Inference.net",
        "https://api.inference.net/v1",
        "INFERENCE_API_KEY",
    ),
    ProviderSpec(
        "dashscope",
        "Alibaba Model Studio (Qwen)",
        "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
        "DASHSCOPE_API_KEY",
    ),
    ProviderSpec(
        "byteplus",
        "ByteDance BytePlus (Doubao)",
        "https://ark.ap-southeast.bytepluses.com/api/v3",
        "ARK_API_KEY",
    ),
    ProviderSpec(
        "qianfan",
        "Baidu Qianfan (ERNIE)",
        "https://api.baiduqianfan.ai/v1",
        "QIANFAN_API_KEY",
    ),
    ProviderSpec(
        "hunyuan",
        "Tencent Hunyuan",
        "https://api.hunyuan.cloud.tencent.com/v1",
        "HUNYUAN_API_KEY",
    ),
    ProviderSpec(
        "zhipu", "Zhipu AI / Z.ai (GLM)", "https://api.z.ai/api/paas/v4", "ZAI_API_KEY"
    ),
    ProviderSpec(
        "moonshot",
        "Moonshot AI (Kimi)",
        "https://api.moonshot.ai/v1",
        "MOONSHOT_API_KEY",
    ),
    ProviderSpec("minimax", "MiniMax", "https://api.minimax.io/v1", "MINIMAX_API_KEY"),
    ProviderSpec("yi", "01.AI (Yi)", "https://api.01.ai/v1", "YI_API_KEY"),
    ProviderSpec(
        "baichuan", "Baichuan", "https://api.baichuan-ai.com/v1", "BAICHUAN_API_KEY"
    ),
    ProviderSpec("stepfun", "StepFun", "https://api.stepfun.ai/v1", "STEP_API_KEY"),
    ProviderSpec(
        "spark",
        "iFlytek Spark",
        "https://spark-api-open.xf-yun.com/v1",
        "IFLYTEK_API_KEY",
    ),
    ProviderSpec(
        "sensenova",
        "SenseTime SenseNova",
        "https://token.sensenova.cn/v1",
        "SENSENOVA_API_KEY",
    ),
    ProviderSpec(
        "ai21", "AI21 Labs (Jamba)", "https://api.ai21.com/studio/v1", "AI21_API_KEY"
    ),
    ProviderSpec(
        "upstage", "Upstage (Solar)", "https://api.upstage.ai/v1", "UPSTAGE_API_KEY"
    ),
    ProviderSpec(
        "naver",
        "Naver HyperCLOVA X",
        "https://clovastudio.stream.ntruss.com/v1/openai",
        "CLOVASTUDIO_API_KEY",
    ),
    ProviderSpec(
        "krutrim", "Krutrim", "https://cloud.olakrutrim.com/v1", "KRUTRIM_API_KEY"
    ),
    ProviderSpec("sarvam", "Sarvam AI", "https://api.sarvam.ai/v1", "SARVAM_API_KEY"),
    ProviderSpec(
        "liquid", "Liquid AI", "https://api.liquid.ai/openai/v1", "LIQUID_API_KEY"
    ),
    ProviderSpec(
        "inception",
        "Inception Labs (Mercury)",
        "https://api.inceptionlabs.ai/v1",
        "INCEPTION_API_KEY",
    ),
    # Local OpenAI-compatible servers: loopback endpoints may run without a key.
    ProviderSpec(
        "ollama", "Ollama (local)", "http://127.0.0.1:11434/v1", "OLLAMA_API_KEY"
    ),
    ProviderSpec(
        "lmstudio", "LM Studio (local)", "http://127.0.0.1:1234/v1", "LMSTUDIO_API_KEY"
    ),
    # A custom provider has no default: the Base URL field supplies its endpoint.
    ProviderSpec("custom", "Custom (OpenAI-compatible)", "", "CUSTOM_API_KEY"),
)

PROVIDERS: tuple[str, ...] = tuple(spec.id for spec in PROVIDER_CATALOG)
PROVIDER_LABELS: dict[str, str] = {spec.id: spec.label for spec in PROVIDER_CATALOG}
PROVIDER_BASE_URLS: dict[str, str] = {
    spec.id: spec.base_url for spec in PROVIDER_CATALOG
}
PROVIDER_ENV_KEYS: dict[str, str] = {spec.id: spec.env_key for spec in PROVIDER_CATALOG}
# Providers whose endpoint the user must supply before the first request.
BASE_URL_REQUIRED = frozenset(spec.id for spec in PROVIDER_CATALOG if not spec.base_url)


def provider_catalog_payload() -> list[dict[str, object]]:
    """Return the catalog for the settings page.

    Only what the page renders is sent: no API key, no masked value and no
    server-side state, so the payload can be logged without leaking anything.
    """
    return [
        {
            "id": spec.id,
            "label": spec.label,
            "base_url": spec.base_url,
            "requires_base_url": not spec.base_url,
        }
        for spec in PROVIDER_CATALOG
    ]
