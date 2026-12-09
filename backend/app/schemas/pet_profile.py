"""宠物形象配置的请求 / 响应模型（`03` §2 / §3）。

## 为什么叫 `pet_profile.py` 而不是 `pet.py`

`tests/test_removed_integrations.py:21` 有一条**清理红线**：
`app/schemas/pet.py` 必须**不存在**（它当年装的是被移除的 `PetMoodResponse`）。
这里是形象配置的模型（档案 / 照片），与被删掉的心情模型没有关系；
另起一个文件名，就不用去动那条红线 ✓。

## 响应里为什么**没有** `photo_ref`

A 2026-12-08 书面定：`photo_ref` 是**后端存储用的文件名**，不对外暴露。
前端只需要拼好的 `photo_url`（`/pets/<文件名>`）—— 它去读 `photo_ref` 只会拿到
`undefined`，照片就永远按"没照片"渲染，而且**不报错** ✗。
所以 `tests/test_frontend_contracts.py` 第 8 组直接把"前端不许访问 `.photo_ref`"锁死了。

## 无照片时 `photo_url` 是 `null`，**字段不省**

同一个决定：前端靠"值为 null"判断，不靠"字段不存在"——
少了字段和"没有照片"在 JS 里都是 falsy，看着一样，但契约上必须只有一种表达 ✓。
"""

from typing import Literal

from pydantic import BaseModel, Field

#: 名字上限与设置页 `PET_NAME_MAX`（`frontend/js/settings.js`）保持一致。
#: 两边不同的话，用户在输入框里能打满 12 个字、保存却 422 ✗。
DISPLAY_NAME_MAX = 12

#: `personality_text` 上限（`02` Q1：自定义补充限 200 字）。
PERSONALITY_TEXT_MAX = 200


class PetProfileResponse(BaseModel):
    """`GET` / `PUT /pet/profile` 的响应。

    `personality_key` 一并返回，但它是**服务端按 `preset_key` 反查出来的**
    （固定 1:1，见 `01` §2.1）—— 前端不许提交、也不许拿它做判断（`07` §4 第 3 条）。

    ## `personality_text` 是**用户自己打的字**（2026-12-09 起，`07` §3 v1.6）

    它和 `personality_key` 是**两件事**，别合并：

    - `personality_key`：`gentle` / `lively` / `strict`，由 `preset_key` 反查，**恒为那三个值之一**；
    - `personality_text`：自由文本（≤200 字），用户在设置页自己填的「我家这只是什么性格」，
      只在「用自己照片当形象」时有意义（预设立绘的性格是固定的，没得选）。

    必须出现在响应里 —— 少了它，设置页每次打开都是空输入框，
    用户会以为上次没保存（而且**不报错** ✗）。空串 = 没填，与 `NULL` 同一种表达。
    """

    preset_key: str
    personality_key: str
    display_name: str
    personality_text: str = ""
    photo_url: str | None


class PetProfileUpdate(BaseModel):
    """**全部字段可选**，且**只写给了的那几个**（`03` §2）。

    ⚠️ 前端一次只发一个字段：选角发 `{preset_key}`、改名发 `{display_name}`、
    填性格发 `{personality_text}`（2026-12-09 起，只在用自己照片时出现）。
    如果后端把"没给的字段"当成"清空"，改一次名就会把选好的立绘打回默认 ✗
    —— 而前端不会报错，用户只看到"我的宠物怎么变了"。

    `personality_text` 传**空串**表示"清掉这句性格"（不是"没填"）——
    与 `display_name` 同一种语义：`strip()` 之后原样存，空串 = 没填。
    """

    preset_key: Literal["nuomi", "tiaotiao", "xiaodeng"] | None = None
    display_name: str | None = Field(default=None, max_length=DISPLAY_NAME_MAX)
    personality_text: str | None = Field(default=None, max_length=PERSONALITY_TEXT_MAX)


class PetPhotoResponse(BaseModel):
    """上传的返回：**只有** `photo_url`（A 2026-12-08：不返回 `photo_ref`）。"""

    photo_url: str
