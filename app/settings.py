from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    llm_provider: str = "gemini"  # "gemini" | "ollama" (chat model AND embeddings)
    temperature: float = 0.0
    google_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen3:4b-instruct-2507-q4_K_M"
    ollama_embedding_model: str = "nomic-embed-text"
    ollama_num_ctx: int = 8192
    ollama_keep_alive: str = "30m"
    ollama_timeout: float = 120.0  # seconds without a response from Ollama before the call fails (instead of hanging)
    ollama_num_predict: int = 1024  # max tokens per model reply: a looping small model must not run until the context fills
    ollama_reasoning: bool | None = None  # None = do not send; False disables thinking on models that think
    db_url: str = ""
    db_admin_url: str = ""
    api_keys: str = ""  # "role:key,role:key"
    max_sql_length: int = 2000
    kb_path: str = "data/knowledge.json"  # built by scripts/ingest.py
    embedding_model: str = "gemini-embedding-001"
    rag_top_k: int = 4

    def key_roles(self) -> dict[str, str]:
        out = {}
        for pair in filter(None, (p.strip() for p in self.api_keys.split(","))):
            role, _, key = pair.partition(":")
            if key:
                out[key] = role
        return out


@lru_cache
def get_settings() -> Settings:
    return Settings()
