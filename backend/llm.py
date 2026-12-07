"""
AWS Bedrock access. The user pastes their Bedrock API key (the value of
AWS_BEARER_TOKEN_BEDROCK) on the app's start screen; the frontend sends it with every
request in the header  X-AWS-Bearer-Token.

The key is used only for the current request. It is never written to disk, logged, or put
into the process environment: it is passed straight to the Bedrock client, so two users'
requests can never use each other's key.

The model is fixed to a cheap, fast Claude model (Haiku). Override with the environment
variables BEDROCK_MODEL / AWS_REGION if your account needs a different one.

Requires langchain-aws >= 1.10 (for the bedrock_api_key parameter).
"""

import os
from dataclasses import dataclass

from fastapi import HTTPException, Request

MODEL_ID = os.getenv("BEDROCK_MODEL", "us.anthropic.claude-haiku-4-5-20251001-v1:0")
REGION = os.getenv("AWS_REGION", "us-east-1")


@dataclass
class LLMConfig:
    bearer_token: str
    region: str = REGION
    model: str = MODEL_ID

    def __repr__(self):  # never print the key, even by accident
        return f"LLMConfig(region={self.region!r}, model={self.model!r}, key='***')"


def clean_key(raw: str) -> str:
    """Undo common paste mistakes: quotes, a leading "Bearer ", spaces or line breaks inside."""
    token = raw.strip().strip("\"'")
    if token.lower().startswith("bearer "):
        token = token[7:]
    return "".join(token.split())


def config_from_request(request: Request, required: bool = True) -> LLMConfig | None:
    """Read the Bedrock key the frontend sent in the request header."""
    token = clean_key(request.headers.get("x-aws-bearer-token") or "")
    if not token:
        if required:
            raise HTTPException(401, "No Bedrock key. Enter it on the start screen and press Set.")
        return None
    return LLMConfig(bearer_token=token)


def get_chat_model(cfg: LLMConfig, **kwargs):
    """A LangChain Bedrock chat model that authenticates with this config's key."""
    from langchain_aws import ChatBedrockConverse  # imported here so the server starts without it

    # bedrock_api_key sends "Authorization: Bearer <key>" on every request of this client.
    # Do NOT set AWS_BEARER_TOKEN_BEDROCK in os.environ instead: boto3 reads that variable
    # on the first request (not when the client is created), so it could pick up another
    # user's key, or silently fall back to the machine's own AWS credentials.
    return ChatBedrockConverse(model=cfg.model, region_name=cfg.region,
                               bedrock_api_key=cfg.bearer_token, **kwargs)
