# file-scan-dedup

扫描查重 - 06_10_file-scan-dedup（目录快照对比、识别新增、查重报告）

## 这个技能做什么

扫描目录文件并做查重，识别"新增了什么"并输出说明报告。适用于以下场景：用户上传/同步/拷贝了一批文件后想知道哪些是新增的、新增内容的情况如何、有没有与库里重复的文件；对某个目录做快照并与上次对比（新增/修改/删除）；按哈希查重找重复文件；生成"文件扫描查重说明报告.md"说明本次新增内容与情况。触发词：扫描上传文件、文件查重、去重、识别新增、新增内容说明、增量识别、快照对比、差异报告、目录清单、重复文件。纯 Python 标准库脚本，可放进 GitHub 仓库复用。

## 安装

把本仓库整个目录放进你的 agent 技能目录（agent 读取 `SKILL.md` 的目录）：

```
<你的技能目录>/
└── file-scan-dedup/
    ├── SKILL.md
    └── ...
```

常见位置：Claude Code 的 `~/.claude/skills/`，豆包 Agent 模式的 `.user_skills/`。放好后重开一轮对话即可被识别。

## 目录结构

```
file-scan-dedup/
  ├── references/
  │   ├── rules.md
  │   └── workflow.md
  ├── scripts/
  │   └── scan_dedup.py
  ├── .gitignore
  ├── LICENSE
  ├── README.md
  ├── SKILL.md
  └── repo-name.txt
```

## 说明

- `scripts/`：可直接运行的脚本，依赖见脚本头部注释。
- `references/`：细则与模板，`SKILL.md` 会按需引用。

## 使用

不需要记命令：在对话里描述任务，agent 命中 `SKILL.md` 里的触发条件后会自动按其中流程执行。
也可以直接点名使用本技能。

## 许可

MIT
