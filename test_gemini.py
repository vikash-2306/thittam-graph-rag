"""Manual connectivity check. Importing this file makes no request."""
from pathlib import Path

from dotenv import load_dotenv

from llm_provider import LLMProvider, ProviderError


def main():
    load_dotenv(Path(__file__).resolve().with_name(".env"), override=True)
    try:
        # Explicit selection, SDK retries and automatic continuation disabled.
        client = LLMProvider("gemini")
        client.invoke([("human", "Reply only OK.")])
    except ProviderError as error:
        print("Gemini connectivity check failed.", str(error))
        return 1
    print("Gemini connectivity check succeeded.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
