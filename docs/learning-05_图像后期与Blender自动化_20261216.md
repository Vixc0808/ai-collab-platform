# 学习笔记 05：图像后期与 Blender 自动化

日期：2026-12-16  
范围：第二轮学习清单第 5 步；只读学习，不修改现有平台、规则、SOP 或图像／3D 流程  
已装基础：Photoshop 2024、ffmpeg 9.0.2、Blender 5.3.1、Shotcut、Kdenlive  
候选项目：rembg、Upscayl、mcp-for-blender、GPT-Image2-Skill（上游提示词参考）

## 一、这一步的核心结论

图像后期不要把所有问题塞给“再生成一张”。更稳的分工是：

```text
底图 / 原始素材
  → rembg 去背景（批量、保留 mask）
  → Photoshop / ffmpeg 修边与合成
  → Upscayl 放大（确实需要高分辨率时）
  → 精确文字 / 品牌 Logo 用本地排版
  → 验收尺寸、透明度、边缘、文字和文件副本

Blender 自动化：
  3D 场景计划 → Blender 建模 / 材质 / 灯光 → 渲染多角度自检 → 调整 → 导出
```

一句话：**去背景和放大是独立、可复现的步骤；Blender 自动化很有价值，但必须从“只读／小样＋渲染自检”开始，不能一开始就把本机 Blender 全权交给外部插件。**

## 二、候选项目与事实数据

| 项目 | 数据（GitHub API，2026-12-16） | 它的能力 | 适合借鉴 | 注意 |
| --- | --- | --- | --- | --- |
| `danielgatis/rembg` | 26,208★／2,583 forks；MIT；2026-12-15 推送 [citation:GitHub](https://github.com/danielgatis/rembg) | 本地 CLI 和 Python 库：`rembg i` 单张、`rembg p` 整文件夹批量、`-w` 监听新文件、`-m` 选模型、`-om` 只输出 mask、`-a` 启用 alpha matting、`-dc` 处理软边颜色污染 [citation:README](https://github.com/danielgatis/rembg) | 最适合批量抠图／去背景：保留原图、输出透明背景图，并可保留 mask 做诊断 | 本地模型可离线；部分模型需要下载；README 还列了云服务模型（withoutbg／AtlasCloud），不应默认使用云端 [citation:README](https://github.com/danielgatis/rembg) |
| `upscayl/upscayl` | 54,402★／2,912 forks；AGPL-3.0；2026-12-14 推送 [citation:GitHub](https://github.com/upscayl/upscayl) | 免费开源 AI 图像放大／增强桌面软件，支持 Windows／macOS／Linux [citation:README](https://github.com/upscayl/upscayl) | 作为最后一步“放大已有低清图像”的独立工具；保留放大前后对比副本 | README 提醒需要 Vulkan 兼容 GPU，许多集显可能不行；AGPL-3.0；当前未安装 |
| `ahujasid/mcp-for-blender` | 39,362★／3,676 forks；GPL-3.0；2026-12-15 推送 [citation:GitHub](https://github.com/ahujasid/mcp-for-blender) | 两个组件：Blender 插件（socket 服务）＋ MCP Server；支持创建／修改对象、材质／颜色、AI 写 Blender Python、多角度／相机／线框／X-Ray／动画条预览和渲染用于自检，还能接入资产库 [citation:README](https://github.com/ahujasid/mcp-for-blender) | **最值得学的闭环**：AI 操作 Blender 后，自己从多个视角渲染并检查结果，而不是只看一句“做好了” | README 明确是第三方项目、非 Blender 官方；Premium 是付费 AI 3D／图像／视频功能；当前未安装，不得默认启用付费 |
| `wuyoscar/GPT-Image2-Skill` | 6,356★／503 forks；MIT；2026-12-15 推送 [citation:GitHub](https://github.com/wuyoscar/GPT-Image2-Skill) | 191 条编号提示词／31 个类别；两个 Agent Skills：`gpt-image`（生成／编辑）和 `get-prompt-from-image`（从参考图反推提示词）；配套 CLI，并支持离线 `--dry-run` [citation:README](https://github.com/wuyoscar/GPT-Image2-Skill) | 借鉴“按类别管理图像提示词、从参考图反推提示词、先 dry-run 检查参数”的方式；可与我们现有的提示词／经验卡管理结合 | 核心是 GPT Image／OpenAI／OpenRouter 付费模型；不照抄成 Seedream 提示词、不运行付费请求 |

## 三、rembg：批量去背景工作流

### 1. 基本命令（来自 README，仅作学习参考）

```text
# 单张去背景
rembg i input.png output.png

# 只保留 mask 作为诊断
rembg i -om input.png mask.png

# 开启 alpha matting，处理发丝和半透明边缘
rembg i -a input.png output.png

# 减少软边颜色污染
rembg i -dc input.png output.png

# 整个文件夹批量处理
rembg p input_dir output_dir

# 监听文件夹，新文件自动处理
rembg p -w input_dir output_dir
```

以上参数来自 rembg README。[citation:rembg README](https://github.com/danielgatis/rembg)

### 2. 适合的流程

1. 原图只读，输出到新目录；
2. 先拿 1～3 张试模型，检查发丝、透明物体、浅色边缘；
3. 通过后再整批处理；
4. 重要图片同时保留原图、透明图、mask；
5. 有严重边缘问题时，使用 `-a`／`-dc` 或回到 Photoshop 修边，不要盲目重跑全批。

### 3. 注意

- 去背景效果对浅色衣服、头发、玻璃、透明物体和运动模糊较难；
- 本地模型也会下载模型文件并占磁盘；
- 不要自动启用 README 中的云 API 模式；只用本地模型。

## 四、Upscayl：什么时候才需要放大

- 适用：原图分辨率低于目标用途（印刷、封面、头像、商品图）且无法重新生成／重拍；
- 不适用：原图已经清晰、文字或 Logo 由本地排版生成；先盲目放大只会增加文件体积和伪细节；
- README 提醒需要 Vulkan 兼容 GPU，许多集显可能无法工作。[citation:Upscayl README](https://github.com/upscayl/upscayl)
- 验收必须看 100% 细节：边缘是否锐化过度、纹理是否塑料化、人脸是否变形、文字是否出现伪影；
- 保存“原图 / 放大图 / 放大倍数 / 模型 / 使用日期”，原始文件不覆盖。

## 五、Blender 自动化：值得学的是“渲染自检”闭环

### 1. mcp-for-blender 能做什么

README 把它拆成两个组件：[citation:mcp-for-blender](https://github.com/ahujasid/mcp-for-blender)

1. **Blender Addon**：在 Blender 里起一个 socket 服务，接收命令；
2. **MCP Server**：将 AI 客户端连接到 Blender Addon。

能力包括：

- 创建、修改、删除 3D 对象；
- 修改材质和颜色；
- AI 直接写 Blender Python；
- 多角度、相机、线框、X-Ray、动画条视图与渲染，用于 AI 自己检查结果；
- 通过 Poly Haven、Sketchfab 等资产库取素材。[citation:mcp-for-blender](https://github.com/ahujasid/mcp-for-blender)

### 2. 推荐的安全试用顺序（以后若老板批准）

```text
1. 先用 Blender 手工建模一个最小场景（只含立方体和灯光）
2. 只连接本地 MCP，不启用 Premium、不使用外部付费生成
3. 让 AI 只改一个对象的位置或材质
4. 让 Blender 渲染 2～3 个视角截图，人工检查
5. 再决定是否允许批量建模／渲染
```

### 3. 风险

- **第三方插件**：README 明确不是 Blender 官方项目；安装前需要代码审查和备份；
- **代码执行**：AI 可写 Blender Python，等于在本机执行脚本；必须先限制工作目录、文件访问和外部网络；
- **Premium 付费功能**：AI 3D 模型、图像、视频生成可能收费；默认关闭，不输入付费凭据；
- **资产版权**：Poly Haven／Sketchfab 等资产有各自许可，不能默认认为是可商用；
- **性能与备份**：3D 渲染吃 GPU／CPU，批量前先小样，保留 `.blend` 工程副本。

## 六、图像后期验收清单

- [ ] 原始图片未被覆盖，输出在约定目录；
- [ ] 去背景边缘没有明显白边、绿边、发丝断裂；
- [ ] 透明图有正确 alpha 通道，PNG／WebP 格式符合要求；
- [ ] 放大后没有明显假细节、文字乱码或人脸变形；
- [ ] 画面文字、Logo、品牌色准确，优先本地 HTML／PS／字体排版；
- [ ] 尺寸、比例、文件大小符合目标平台；
- [ ] 记录使用的工具／模型／版本／参数；
- [ ] 有原始图、处理图、必要 mask 或工程文件可回退。

## 七、映射到本地平台（建议，暂不修改）

| 工作 | 适合谁 | 建议产物 |
| --- | --- | --- |
| 图像创意、提示词、风格方向 | 豆包 | 提示词方案、构图与颜色建议 |
| 免费生成底图 | Codex + 免费 Seedream | 原始生成图、模型/tokens/耗时记录 |
| 去背景／批处理 | Codex（以后若装 rembg） | 透明图、mask、处理日志、前后对比 |
| 放大／高清修复 | Codex（以后若装 Upscayl） | 原图、放大图、倍率、模型、质检截图 |
| 3D／合成自动化 | Codex + Blender（以后若装 mcp-for-blender） | `.blend` 工程、渲染自检图、脚本、最终导出 |
| 验收与授权 | 老板 + DeepSeek／Codex 复核 | 逐项验收记录、未解决项、版权说明 |

继续遵守当前 SOP-IMG-01：`free_only`、不自动切付费、原图不覆盖、精确文字用本地排版、交付写清模型／规格／tokens／耗时／路径／未解决项。以上只是建议，不改现有规则。

## 八、本轮暂不采用／不安装

- **rembg、Upscayl、mcp-for-blender 都不安装**：本轮只学习，需要时再由老板明确批准；
- **不启用 mcp-for-blender Premium**；
- **不运行 GPT-Image2-Skill 的付费生成请求**，只借提示词库结构与 `--dry-run` 思路；
- **不让 AI 自动化直接覆盖原始图片、原始 `.blend` 或未经授权的资产**。

## 九、结论

第 5 步学到的组合是：

1. **rembg**：批量、可复现地去背景，保留原图和 mask；
2. **Photoshop／ffmpeg**：负责精修和精确排版，不把品牌文字交给模型猜；
3. **Upscayl**：只在确实需要高分辨率时使用，先确认 Vulkan GPU 和 AGPL 许可；
4. **Blender + mcp-for-blender**：最有价值的是“AI 操作后渲染多角度自检”；但第三方和代码执行风险要用小样＋审批控制；
5. **GPT-Image2-Skill**：提示词画廊、参考图反推提示词和 dry-run 的库结构值得学，但不照搬付费模型。

至此第二轮推荐的学习顺序第 1～5 步都已形成学习笔记；没有修改现有平台、SOP、规则库或工作流，也没有安装新工具。后续是否把某一项做成方案，要由老板另行拍板。

## Sources

- [rembg](https://github.com/danielgatis/rembg)
- [Upscayl](https://github.com/upscayl/upscayl)
- [mcp-for-blender](https://github.com/ahujasid/mcp-for-blender)
- [GPT-Image2-Skill](https://github.com/wuyoscar/GPT-Image2-Skill)
- [GitHub API](https://api.github.com/)

## Confidence Assessment

**High Confidence（90%+）**：rembg 的命令行模式与参数、Upscayl 的 Vulkan 要求、mcp-for-blender 的组件／能力／第三方与 Premium 说明、GPT-Image2-Skill 的目录与技能说明均来自仓库 README；数据来自 2026-12-16 GitHub API。

**Medium Confidence（70–89%）**：图像后期与 Blender 自动化的分步流程和验收清单，是结合本机已装 PS／ffmpeg／Blender 的适配建议。

**Lower Confidence（50–69%）**：实际去背景／放大效果、Blender 自动化稳定性取决于具体素材、GPU 和版本，本轮未安装、未实测。

## Research Methodology

1. 读取 rembg、Upscayl、mcp-for-blender、GPT-Image2-Skill 的 README 和 GitHub 元数据。
2. 核对本地已装 Photoshop、ffmpeg、Blender 5.3.1 的能力边界。
3. 整理去背景、放大、精确排版、Blender 自动化和渲染自检的候选流程与风险。
4. 本轮未安装新工具、未执行外部脚本、未改平台代码／规则／SOP／工作流。

**Prepared By：** 阿c（Codex）  
**Date：** 2026-12-16  
**Status：** Step 5 Complete；只读学习，等待老板决定是否进入实施
