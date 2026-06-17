"""Integration tests for LLM API connectivity.

These tests make real API calls and must be explicitly opted into by setting
RUN_LLM_INTEGRATION_TESTS=1 in the environment. Run them when you want to verify
that your API keys and provider configuration are working:

    RUN_LLM_INTEGRATION_TESTS=1 pytest tests/agents/test_api.py -v
"""

import os

import pytest
from dotenv import load_dotenv

load_dotenv()

RUN_INTEGRATION = os.environ.get("RUN_LLM_INTEGRATION_TESTS") == "1"


@pytest.mark.skipif(
    not RUN_INTEGRATION or not os.environ.get("KISSKI_API_KEY"),
    reason="Set RUN_LLM_INTEGRATION_TESTS=1 and KISSKI_API_KEY to run",
)
def test_kisski_api():
    """Verify the KISSKI/SAIA API is reachable and returns a response."""
    import litellm
    from saged.agents.config import KISSKI_BASE_URL, DEFAULT_KISSKI_MODEL

    response = litellm.completion(
        model=f"openai/{DEFAULT_KISSKI_MODEL}",
        api_base=KISSKI_BASE_URL,
        api_key=os.environ["KISSKI_API_KEY"],
        messages=[{"role": "user", "content": "Reply with the single word: pong"}],
        max_tokens=10,
    )

    text = response.choices[0].message.content.strip()
    assert text, "Expected a non-empty response"
    print(f"\nKISSKI response: {text}")


@pytest.mark.skipif(
    not RUN_INTEGRATION or not os.environ.get("GOOGLE_API_KEY"),
    reason="Set RUN_LLM_INTEGRATION_TESTS=1 and GOOGLE_API_KEY to run",
)
def test_gemini_api():
    """Verify the Gemini API is reachable and returns a response."""
    from google import genai
    from saged.agents.config import DEFAULT_GEMINI_MODEL

    client = genai.Client(api_key=os.environ["GOOGLE_API_KEY"])
    response = client.models.generate_content(
        model=DEFAULT_GEMINI_MODEL,
        contents="Reply with the single word: pong",
    )

    text = response.text.strip()
    assert text, "Expected a non-empty response"
    print(f"\nGemini response: {text}")
