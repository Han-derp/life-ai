"""运行时设置的 API contract。"""

from pydantic import BaseModel, Field


class SettingsResponse(BaseModel):
    api_key_configured: bool
    # 只回显尾 4 位，**绝不返回 Key 全文**
    api_key_hint: str
    model: str
    base_url: str
    recommended_models: list[str]
    providers: dict[str, str]
    ollama: dict[str, str]
    #: 本机**已经下载好**的 Ollama 模型名。界面上的换模型只能从这里挑 ——
    #: 填一个没 pull 过的名字只会得到一句难懂的报错（和当初 deepseek-chat 那次一样 ✗）。
    ollama_models: list[str] = Field(default_factory=list)
    #: 三档（roleplay / analysis / vision）的当前配置。**不含 Key 全文** ✓。
    tiers: dict[str, dict] = Field(default_factory=dict)
    #: 有没有设访问密码。**绝不回显密码本身** ✓。
    password_enabled: bool = False
    #: 全本地模式（Q1★/R-4）。界面靠它显示"这一条会去哪"。
    local_only: bool = False
    env_path: str


class SettingsUpdate(BaseModel):
    """留空 = 不改。"""

    api_key: str | None = Field(default=None, max_length=200)
    model: str | None = Field(default=None, max_length=100)
    #: ⚠️ 这一项和另两项不同：**改完要重启后端**（provider 是 import 时建的）
    local_only: bool | None = None
    #: 本地模型名（要先 `ollama pull`）。同样**需要重启**。
    ollama_model: str | None = Field(default=None, max_length=100)
    #: 三档表单：`{tier: {provider, base_url, api_key, model}}`。
    #: 留空 = 沿用 `DEEPSEEK_*`。⚠️ 档里传空字符串表示"清掉自己填的那份"。
    tiers: dict[str, dict] | None = None
    #: 访问密码。`None` = 不改；**空字符串 = 清除** ✓（界面上有明确的「清除」按钮 ✓）。
    #: 设上之后**立刻生效** ✓（`auth` 每次请求都读环境变量 ✓）。
    app_password: str | None = Field(default=None, max_length=200)


class SettingsTestResponse(BaseModel):
    ok: bool
    detail: str | None = None
    reply: str | None = None
    model: str | None = None
    usage: dict | None = None
