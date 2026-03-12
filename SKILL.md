---
name: jimeng4-image-gen
description: Generate images via Volcengine Jimeng 4.0 (jimeng_t2i_v40) with built-in submit rate limiting and result polling.
---

# 即梦4.0 图片生成（Jimeng 4.0）

这是一个 **最小可用** 的即梦4.0（火山引擎 Visual）图片生成脚本封装：
- 默认使用 `req_key = jimeng_t2i_v40`
- 提交任务（submit）自动做 **全局限流**（默认 65 秒 1 次，留安全余量）
- 自动轮询查询结果（result）直到 `done`
- 输出：保存 PNG 到本地，并在 stdout 打印 task_id / 输出路径

> 凭证不写入任何文件：只从环境变量读取。

## 环境变量

必需：
- `JIMENG_ACCESS_KEY_ID`
- `JIMENG_SECRET_ACCESS_KEY`

可选：
- `VOLC_REGION`（默认 `cn-north-1`）

## 使用

生成一张图：

```bash
python3 skills/jimeng4-image-gen/scripts/gen.py --prompt "一只戴着墨镜的猫在冲浪，超写实，电影级光影" --out ./out/jimeng.png
```

常用参数：

```bash
python3 skills/jimeng4-image-gen/scripts/gen.py --prompt "赛博朋克风格的七番街酒吧内景，霓虹灯，细节丰富" --scale 0.6
python3 skills/jimeng4-image-gen/scripts/gen.py --prompt "产品海报风，极简" --force-single
```

## 说明

- submit 限流：默认 65 秒/次（可通过 `--min-submit-interval` 调整）
- result 查询：默认每 0.6 秒轮询一次（可通过 `--poll-interval` 调整）
- 若遇到 429，会自动退避等待并重试
