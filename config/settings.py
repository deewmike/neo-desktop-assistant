"""Configuration: existing .env is preserved."""
from dataclasses import dataclass
import os
from dotenv import load_dotenv


def _flag(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).lower() in {'1', 'true', 'yes', 'on'}


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str = ''
    gemini_model: str = 'gemini-3.5-flash-lite'
    gemini_deep_model: str = 'gemini-3.8-flash'
    groq_api_key: str = ''
    groq_model: str = 'openai/gpt-oss-20b'
    groq_deep_model: str = 'openai/gpt-oss-120b'
    groq_reasoning_effort: str = 'low'
    ollama_url: str = 'http://127.0.0.1:11434'
    ollama_model: str = 'qwen3:4b'
    ollama_enabled: bool = True
    first_event_timeout: float = 6.0
    request_timeout: float = 90.0
    max_tool_rounds: int = 4
    history_turns: int = 10
    max_tokens: int = 2048
    tavily_api_key: str = ''
    web_search_provider: str = 'tavily'
    render_enabled: bool = False
    vision_enabled: bool = False
    tts_enabled: bool = False

    @classmethod
    def from_env(cls):
        load_dotenv()
        return cls(
            gemini_api_key=os.getenv('GEMINI_API_KEY') or os.getenv('GOOGLE_API_KEY', ''),
            gemini_model=os.getenv('GEMINI_MODEL', 'gemini-3.5-flash-lite'),
            gemini_deep_model=os.getenv('GEMINI_DEEP_MODEL', 'gemini-3.8-flash'),
            groq_api_key=os.getenv('GROQ_API_KEY', ''),
            groq_model=os.getenv('GROQ_MODEL', 'openai/gpt-oss-20b'),
            groq_deep_model=os.getenv('GROQ_DEEP_MODEL', 'openai/gpt-oss-120b'),
            groq_reasoning_effort=os.getenv('GROQ_REASONING_EFFORT', 'low'),
            ollama_url=os.getenv('OLLAMA_URL', 'http://127.0.0.1:11434'),
            ollama_model=os.getenv('OLLAMA_MODEL', 'qwen3:4b'),
            ollama_enabled=_flag('OLLAMA_ENABLED', True),
            first_event_timeout=float(os.getenv('NEO_FIRST_EVENT_TIMEOUT', '6')),
            request_timeout=float(os.getenv('NEO_REQUEST_TIMEOUT', '90')),
            max_tool_rounds=int(os.getenv('NEO_MAX_TOOL_ROUNDS', '4')),
            history_turns=int(os.getenv('NEO_HISTORY_TURNS', '10')),
            max_tokens=int(os.getenv('NEO_MAX_TOKENS', '2048')),
            tavily_api_key=os.getenv('TAVILY_API_KEY', ''),
            web_search_provider=os.getenv('NEO_WEB_SEARCH_PROVIDER', 'tavily').strip().lower(),
            render_enabled=_flag('NEO_RENDER_ENABLED'),
            vision_enabled=_flag('NEO_VISION_ENABLED'),
            tts_enabled=_flag('NEO_TTS_ENABLED'),
        )

    def __post_init__(self):
        if self.web_search_provider not in {'tavily', 'gemini'}:
            raise ValueError('NEO_WEB_SEARCH_PROVIDER: usa tavily o gemini')
        if min(self.first_event_timeout, self.request_timeout, self.max_tool_rounds,
               self.history_turns, self.max_tokens) <= 0:
            raise ValueError('I limiti di NEO devono essere positivi')
