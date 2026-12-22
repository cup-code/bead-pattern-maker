# 拼豆图纸生成器

把照片、像素画、Logo、手写字变成**可打印、可拼搭的拼豆（Perler / fuse beads）图纸**——带真实可购买的色号、每色颗数、实物尺寸，以及实测的相似度评分。

[![用 skills.sh 安装](https://img.shields.io/badge/install-npx%20skills%20add-blue)](https://skills.sh)

```bash
npx skills add cup-code/bead-pattern-maker
```

> 仓库目前是私有的：这条命令现在只在本机已登录 GitHub 时可用，公开后任何人都能安装。

## 你会得到什么

| 输出 | 说明 |
|---|---|
| **符号稿纸**（最终交付物） | 可打印的方格图：每颗豆一个符号，标尺线（每 10 格加粗）、中心箭头，以及含色号、色名和精确颗数的颜色表 |
| 可选：**用料清单 CSV**（`--shopping-list`） | 可直接用 Excel 打开的采购清单：符号、色号、色名、十六进制颜色、颗数 |
| 可选：**摆放视图**（`--html`） | 一个独立的 HTML 文件：把豆板放在屏幕旁，放一颗点一格；按颜色和总数的进度自动保存 |
| **相似度报告** | 把成品豆面与原图在固定尺寸下逐点比较：色差超标的面积 ≤ 4% 为优，≤ 8% 为良，> 8% 说明细节正在丢失；并指出瓶颈是格数还是色数 |
| **结构警告** | 标出只有 1 格宽、熨烫后容易断开的连接处 |

![狗狗头拼豆图纸：78×51 格，12 色，1829 颗豆](examples/dog_head_sheet.png)

## 和一般转换工具的区别

大多数“照片转拼豆”工具只是缩放加减色。这个技能采用的是 pic2pat、MakeBead、BeadMapper 这类专业工具的流程：

- **按人眼感知处理颜色**——量化和配豆都在 CIELAB 空间（ΔE76）里进行，而不是直接比较 RGB，“接近”的颜色和人眼看到的一致
- **按意图处理背景**——`--cutout border` 把与边缘相连的背景清空，适合做单个主体；`--cutout auto` 只在边缘颜色均匀时才抠图；`--cutout off` 整幅都做成豆子，白底也不例外。不写参数时保留整幅，但与边缘相连的浅色背景留空。和背景颜色接近的主体部分（比如白底上的米白绒球）在抠图后会保留下来
- **按图片类型重采样**——像素画按最近邻 1:1 映射，绝不重新平均；照片用线性光空间的面积平均来缩小，没有锯齿，也不会发暗
- **真实品牌色板**——每一格都吸附到最接近的真实豆色：内置 Perler（103 色），也可以用自己的 MARD / Artkal / Hama 色表
- **规格对齐豆板**——29×29 小板、52×52 大板、78 或 104 大规格，或者把目标实物尺寸（如“15×10 cm”）换算成格数；实物尺寸印在稿纸上（5 mm 标准豆 / 2.6 mm 迷你豆）
- **实测决定格数**——不指定尺寸时，默认在 **60×60 豆板**上出图，并同时打印实测的规格对比表。脚本先诊断原图（描边粗细、特征的数量和大小、纹理密度），再把 29/52/58/78/87/104 每一档都实际生成一遍，逐一与原图比较。每一档检查三项要求：**颜色**（色差超标的面积 ≤ 8%）、**结构**（眼睛、花朵、标记等关键特征中至少 90% 仍以不少于 3 格的形状存在）、**描边**（线条至少 1 格宽才能连得上）；同时满足三项的最小规格会被标出来（加 `--auto-size` 就直接按它出图）。它打印对比表（实物尺寸、豆数、平均色差、超标比例、特征存活、描边），并说明再小一档会丢什么。`--suggest-only` 只打印表格，不出图
- **合理的色数**——儿童像素图 4–6 色，常规 8–12 色，照片级 15–25 色；`--min-count` 把不值得为它买一整袋的颜色并入相近色
- **可选的 Bayer 抖动**——用于平滑的渐变（默认关闭：零散的噪点在豆子尺度上没法拼）

## 用法

直接对 AI 助手说（例如“把这张照片做成 29×29 的 Perler 拼豆图纸”），或者自己运行脚本（结果确定，每次相同）：

```bash
# 照片，用真实 Perler 色号，规格对齐豆板（只输出稿纸）
python3 scripts/make_bead_pattern.py in.png out.png \
  --fit-board 29 --colors 16 --palette perler --min-count 15 --contrast 1.12

# 像素画：按原始像素 1:1，不重采样
python3 scripts/make_bead_pattern.py sprite.png out.png --grid 32x32 --resample nearest

# 用 5 mm 豆拼一个 15×10 cm 的物件
python3 scripts/make_bead_pattern.py in.png out.png --physical 15x10

# 可选的附加输出，需要时才加：用料清单 + 摆放视图
python3 scripts/make_bead_pattern.py in.png out.png --palette perler --colors 16 \
  --min-count 15 --shopping-list out_list.csv --html out_view.html
```

运行环境：Python 3 和 [Pillow](https://python-pillow.org)（`pip install Pillow`），不需要 numpy。

## 测试

```bash
python3 scripts/selftest.py        # 约 20 秒，测试图在运行时现场绘制
```

每次改动脚本后都运行一次。它用合成的测试图检查上面这些规则（抠图保留绒球、去掉柔和边缘、默认豆板、像素画、颜色表计数、品牌色板、结果确定、可选输出），已知的缺陷会标成“预期失败”，直到被修好。

## 自定义豆子品牌

把自己的色板做成 CSV（列为 `code,name,hex`），格式见 [references/palettes/custom-template.csv](references/palettes/custom-template.csv)，然后用 `--palette-csv 你的品牌.csv`。稿纸的颜色表会列出可直接购买的真实色号。

## 许可证

MIT
