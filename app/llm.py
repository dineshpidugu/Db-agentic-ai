"""Chat model and embeddings factories: one setting (LLM_PROVIDER) switches both."""
from app.rag import Embeddings
from app.settings import Settings

PROVIDERS = ("gemini", "ollama")


def _check(settings: Settings) -> str:
    if settings.llm_provider not in PROVIDERS:
        raise ValueError(f"LLM_PROVIDER must be one of {PROVIDERS}, got {settings.llm_provider!r}")
    return settings.llm_provider


def chat_model_name(settings: Settings) -> str:
    return settings.ollama_model if _check(settings) == "ollama" else settings.gemini_model


def embedding_id(settings: Settings) -> str:
    """Identifies the embedding model. Stored in the knowledge base: vectors from different
    models are not comparable (and may have different sizes), so a mismatch forces a rebuild."""
    if _check(settings) == "ollama":
        return f"ollama:{settings.ollama_embedding_model}"
    return f"gemini:{settings.embedding_model}"


def make_chat_model(settings: Settings):
    if _check(settings) == "ollama":
        from langchain_ollama import ChatOllama

        kwargs = {}
        if settings.ollama_reasoning is not None:
            kwargs["reasoning"] = settings.ollama_reasoning
        return ChatOllama(
            model=settings.ollama_model,
            base_url=settings.ollama_base_url,
            num_ctx=settings.ollama_num_ctx,
            num_predict=settings.ollama_num_predict,
            client_kwargs={"timeout": settings.ollama_timeout},
            temperature=settings.temperature,
            keep_alive=settings.ollama_keep_alive,
            **kwargs,
        )
    from langchain_google_genai import ChatGoogleGenerativeAI

    return ChatGoogleGenerativeAI(
        model=settings.gemini_model, google_api_key=settings.google_api_key, temperature=settings.temperature
    )


def make_embeddings(settings: Settings) -> Embeddings:
    if _check(settings) == "ollama":
        from langchain_ollama import OllamaEmbeddings

        # keep_alive is deliberately not passed: OllamaEmbeddings wants an int and the tiny
        # embedding model is cheap to reload.
        return OllamaEmbeddings(model=settings.ollama_embedding_model, base_url=settings.ollama_base_url,
                                client_kwargs={"timeout": min(settings.ollama_timeout, 60.0)})
    from langchain_google_genai import GoogleGenerativeAIEmbeddings

    return GoogleGenerativeAIEmbeddings(model=settings.embedding_model, google_api_key=settings.google_api_key)
