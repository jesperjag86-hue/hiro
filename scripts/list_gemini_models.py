"""List the Gemini API models your GEMINI_API_KEY can use for generate_content.

    uv run python -m scripts.list_gemini_models [filter]   e.g. ... gemma
"""

import sys

from google import genai

from pipeline.app import load_env

if __name__ == "__main__":
    load_env(".env")
    needle = sys.argv[1].lower() if len(sys.argv) > 1 else ""
    for m in genai.Client().models.list():
        actions = getattr(m, "supported_actions", None) or []
        if "generateContent" in actions and needle in m.name.lower():
            print(m.name.removeprefix("models/"))
