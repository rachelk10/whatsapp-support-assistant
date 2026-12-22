"""OpenAI with structured output. The only module that imports the openai package."""

import openai
from openai import AsyncOpenAI
from pydantic import BaseModel, ValidationError

from app.llm.provider import Completion, LLMInvalidOutput, LLMUnavailable


class OpenAIProvider:
    def __init__(self, api_key: str) -> None:
        # Retries are decided by LLMService, so that each attempt is logged and costed.
        self._client = AsyncOpenAI(api_key=api_key, max_retries=0)

    async def complete[T: BaseModel](
        self, *, model: str, system: str, user: str, schema: type[T], timeout_seconds: float
    ) -> Completion[T]:
        try:
            response = await self._client.chat.completions.parse(
                model=model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                response_format=schema,
                temperature=0.2,
                timeout=timeout_seconds,
                # Customer messages are not kept by the provider for its own use.
                store=False,
            )
        except (openai.LengthFinishReasonError, openai.ContentFilterFinishReasonError) as exc:
            raise LLMInvalidOutput(type(exc).__name__) from exc
        except ValidationError as exc:
            raise LLMInvalidOutput("schema_mismatch") from exc
        except openai.APIConnectionError as exc:
            raise LLMUnavailable(type(exc).__name__) from exc
        except openai.APIStatusError as exc:
            raise LLMUnavailable(f"status_{exc.status_code}") from exc

        usage = response.usage
        tokens_in = usage.prompt_tokens if usage else None
        tokens_out = usage.completion_tokens if usage else None
        message = response.choices[0].message
        if message.parsed is None:
            code = "refusal" if message.refusal else "empty"
            raise LLMInvalidOutput(code, tokens_in, tokens_out)
        return Completion(message.parsed, tokens_in, tokens_out)
