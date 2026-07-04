"""Azure OpenAI model factory with three tiers.

large  — director, key scenes
medium — proposer, narrator, NPC decisions in important contexts
small  — plausibility review, routine NPC ticks
"""

from __future__ import annotations

import os
from typing import Literal

from dotenv import load_dotenv
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.azure import AzureProvider

Tier = Literal["large", "medium", "small"]


def azure_model(tier: Tier) -> OpenAIChatModel:
    load_dotenv()
    endpoint = os.getenv("AZURE_OPENAI_ENDPOINT")
    api_key = os.getenv("AZURE_OPENAI_API_KEY")
    if not endpoint or not api_key:
        raise RuntimeError(
            "缺少 Azure OpenAI 設定：請複製 .env.example 為 .env 並填入 "
            "AZURE_OPENAI_ENDPOINT 與 AZURE_OPENAI_API_KEY"
        )
    deployment = (
        os.getenv(f"AZURE_DEPLOYMENT_{tier.upper()}")
        or os.getenv("AZURE_DEPLOYMENT_MEDIUM")
        or "gpt-4o"
    )
    api_version = os.getenv("AZURE_OPENAI_API_VERSION", "2024-10-21")
    return OpenAIChatModel(
        deployment,
        provider=AzureProvider(
            azure_endpoint=endpoint,
            api_key=api_key,
            api_version=api_version,
        ),
    )
