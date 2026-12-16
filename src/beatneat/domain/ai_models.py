"""Model defaults and first-party API bases, checked November 22, 2026."""

from typing import Final

OPENAI_BASE: Final = "https://api.openai.com/v1"
XAI_BASE: Final = "https://api.x.ai/v1"
GEMINI_BASE: Final = "https://generativelanguage.googleapis.com/v1beta"
LM_STUDIO_BASE: Final = "http://localhost:1234/v1"

DEFAULT_MODELS: Final = {
    "openai": "gpt-5.4-mini",
    "xai": "grok-4.7",
    "gemini": "gemini-3.5-flash-lite",
    "lm_studio": "google/gemma-4-e4b",
}
CLOUD_BASES: Final = {"openai": OPENAI_BASE, "xai": XAI_BASE, "gemini": GEMINI_BASE}
CLOUD_PROVIDERS: Final = frozenset(CLOUD_BASES)
