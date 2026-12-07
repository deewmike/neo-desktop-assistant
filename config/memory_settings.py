import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv


def flag(name, default=False):
    return os.getenv(name, str(default)).lower() in {'true','1','yes','on'}


@dataclass(frozen=True)
class MemorySettings:
    enabled: bool = True
    db: str = 'data/neo_memory.db'
    model_dir: str = 'models/embeddings/e5-small'
    top_k: int = 5
    max_tokens: int = 300
    threshold: float = 0.80
    threads: int = 2
    auto_save: bool = False
    archive: bool = False
    cloud_context: bool = False
    ollama_url: str = 'http://127.0.0.1:11434'
    ollama_model: str = 'qwen3:4b'

    @classmethod
    def from_env(cls):
        load_dotenv()
        s = cls(flag('NEO_MEMORY_ENABLED', True), os.getenv('NEO_MEMORY_DB','data/neo_memory.db'),
                os.getenv('NEO_MEMORY_MODEL_DIR','models/embeddings/e5-small'),
                int(os.getenv('NEO_MEMORY_TOP_K','5')), int(os.getenv('NEO_MEMORY_MAX_TOKENS','300')),
                float(os.getenv('NEO_MEMORY_SIMILARITY_THRESHOLD','0.80')), int(os.getenv('NEO_MEMORY_THREADS','2')),
                flag('NEO_MEMORY_AUTO_SAVE'), flag('NEO_MEMORY_ARCHIVE'), flag('NEO_MEMORY_CLOUD_CONTEXT'),
                os.getenv('OLLAMA_URL','http://127.0.0.1:11434'), os.getenv('OLLAMA_MODEL','qwen3:4b'))
        if not (1 <= s.top_k <= 20 and 64 <= s.max_tokens <= 2000 and 0 <= s.threshold <= 1 and 1 <= s.threads <= 16):
            raise ValueError('Configurazione memoria non valida')
        return s
