"""
llm_service.py
Supports Gemini (for cloud/Streamlit deployments) and local Ollama, while
failing gracefully with clear errors if the selected provider isn't configured.
"""
from functools import lru_cache
import requests

import config


class OllamaUnavailable(Exception):
    """Raised when Ollama is unreachable; kept for backward compatibility."""
    pass


class LLMConfigurationError(Exception):
    """Raised when a cloud LLM provider is missing an API key or SDK."""
    pass


def is_ollama_running() -> bool:
    try:
        r = requests.get(f"{config.OLLAMA_BASE_URL}/api/tags", timeout=3)
        return r.status_code == 200
    except requests.exceptions.RequestException:
        return False


def list_local_models():
    try:
        r = requests.get(f"{config.OLLAMA_BASE_URL}/api/tags", timeout=3)
        r.raise_for_status()
        return [m["name"] for m in r.json().get("models", [])]
    except requests.exceptions.RequestException:
        return []


def _generate_gemini(prompt: str) -> str:
    api_key = config.get_secret("GEMINI_API_KEY", "")
    if not api_key:
        raise LLMConfigurationError(
            "GEMINI_API_KEY is not set. Add it to Streamlit Secrets (or .env) "
            "or set LLM_PROVIDER='ollama' when running locally with Ollama."
        )
    model_name = config.get_secret("GEMINI_MODEL", "gemini-2.5-flash")
    try:
        from importlib import import_module

        genai = import_module("google.genai")
        genai_types = import_module("google.genai.types")

        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model=model_name,
            contents=prompt,
            config=genai_types.GenerateContentConfig(
                temperature=config.LLM_TEMPERATURE,
            ),
        )
        return response.text or ""
    except ImportError:
        # Fallback REST call if google-genai isn't installed
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model_name}:generateContent?key={api_key}"
        )
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": config.LLM_TEMPERATURE},
        }
        r = requests.post(url, json=payload, timeout=config.LLM_REQUEST_TIMEOUT)
        r.raise_for_status()
        data = r.json()
        candidates = data.get("candidates", [])
        if not candidates:
            return ""
        parts = candidates[0].get("content", {}).get("parts", [])
        return "".join(p.get("text", "") for p in parts)


@lru_cache(maxsize=1)
def get_llm():
    """Returns a LangChain-compatible Ollama chat model when using Ollama."""
    provider = (config.LLM_PROVIDER or "gemini").strip().lower()
    if provider == "ollama":
        if not is_ollama_running():
            raise OllamaUnavailable(
                f"Can't reach Ollama at {config.OLLAMA_BASE_URL}. "
                "Start it with `ollama serve` and make sure the model is pulled "
                f"(`ollama pull {config.OLLAMA_MODEL}`)."
            )
        from langchain_ollama import OllamaLLM
        return OllamaLLM(
            model=config.OLLAMA_MODEL,
            base_url=config.OLLAMA_BASE_URL,
            temperature=config.LLM_TEMPERATURE,
        )
    return provider


def generate(prompt: str) -> str:
    provider = (config.LLM_PROVIDER or "gemini").strip().lower()
    if provider == "gemini":
        return _generate_gemini(prompt)
    if provider == "ollama":
        llm = get_llm()
        return llm.invoke(prompt)
    raise LLMConfigurationError(
        f"Unsupported LLM_PROVIDER '{config.LLM_PROVIDER}'. Use 'gemini' or 'ollama'."
    )