"""自动记忆抽取的 API contract。"""

from pydantic import BaseModel, Field


class ExtractionResultResponse(BaseModel):
    checked_messages: int
    created_observations: int
    # 因为"核不到出处"被丢掉的条数。>0 说明模型在改写引用。
    dropped_without_source: int
    provider: str | None = None
    went_to_cloud: bool = False
    #: 她这次**建议**了几个新标签（匹不上清单里的任何一个时才建议，绝不硬塞）
    suggested_tags: int = 0


class ExtractionPendingResponse(BaseModel):
    pending_messages: int


class CloudFallbackNotice(BaseModel):
    task: str
    provider: str
    reason: str
    at: str


class CloudFallbackNoticeResponse(BaseModel):
    """非空 = "上一次记忆抽取走了云端"。

    §5.4 要求回退时记日志；但日志没人看，而这一步的后果是
    "你以为只在本机的东西上云了"。所以它必须能被界面读出来。
    """

    notice: CloudFallbackNotice | None = None


class ExtractionBatchRequest(BaseModel):
    limit: int = Field(default=10, ge=1, le=50)
