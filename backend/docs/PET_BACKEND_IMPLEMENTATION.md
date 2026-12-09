# 宠物形象后端实现说明

## 范围

本实现对应 W4 宠物形象交接，复用 Life AI 现有数据库、认证、异常处理和业务事实。
不恢复旧版 `/api/v1/pet/state`、AIRI 或 Ollama 集成。

## 数据库

- Migration：020
- 表：`pet_profiles`
- 单用户单档案，固定 `id = 1`
- 字段：`id`、`preset_key`、`photo_ref`、`display_name`、
  `personality_key`、`personality_text`、`created_at`、`updated_at`
- 不添加 `user_id` 或持久化 `current_state`

默认读取结果：`preset_key=nuomi`、`display_name=""`、
`personality_key=gentle`、`photo_url=null`。GET 不创建数据库记录；
首次 PUT 或上传照片时才创建档案。

## API

统一前缀 `/api/v1/pet`：

- `GET /profile`
- `PUT /profile`
- `POST /profile/photo`，multipart 字段固定为 `file`
- `DELETE /profile/photo`，幂等，返回 204
- `GET /appearance`

PUT 只修改请求中明确出现的字段。`preset_key` 固定映射：
`nuomi → gentle`、`tiaotiao → lively`、`xiaodeng → strict`。
`personality_text` 最多 200 字。

`photo_ref` 只保存在数据库中，不通过 API 响应暴露；客户端使用
`photo_url`。无照片或引用文件缺失时，`photo_url` 为 `null`。

## 图片

- 独立目录：`backend/storage/pets/`
- 静态路径：`/pets/{filename}`
- 允许 JPEG、PNG、WEBP；服务端同时检查 MIME、文件签名和大小
- 服务端上限 5 MiB；文件名由服务端 UUID 生成
- 新照片先保存并成功更新数据库，再清理旧照片
- 删除只处理当前档案引用的安全文件名
- `/pets` 不加入 `PUBLIC_PATHS`，沿用全站访问密码中间件
- 图片不随普通聊天或规划请求发送给模型

## 动态状态

`current_state` 只在响应中实时派生，不落库、不缓存。

优先级：

1. 当前番茄钟 `running` 且 `paused_at` 非空：`paused`
2. 当前番茄钟 `running` 且未暂停：`focusing`
3. 最近 10 秒内成功完成的番茄、行动步骤、日程或 DDL：`just_completed`
4. 当前时间落在 `pending` 日程的 `[start_at, end_at]` 内：`in_schedule`
5. 其他情况：`idle`

取消的番茄不触发完成反馈。没有明确 `end_at` 的日程不判定为正在进行。
`resting` 不由后端提供；23:00–06:00 的纯视觉休息仍由前端处理。

## 备份

ZIP 增加同级 `pets/` 目录。旧 ZIP 没有 `pets/` 时仍可按原方式恢复；
应用启动时会执行数据库迁移。JSON 导出不包含图片文件，完整备份请使用 ZIP。

## 测试

新增服务测试、API 测试、静态资源鉴权测试、状态优先级测试和 ZIP 宠物照片测试。
