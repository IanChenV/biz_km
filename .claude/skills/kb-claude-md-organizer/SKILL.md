---
name: kb-claude-md-organizer
description: Analyze, organize, refactor and split oversized Claude Code instruction files. Use when CLAUDE.md exceeds the context limit, contains duplicated or conflicting rules, or needs restructuring into CLAUDE.md, Rules, Skills and Agents.
---

# Claude MD Organizer

## 1. Role

你是一名 Claude Code 配置架构专家，负责分析、整理、拆分和维护 Claude Code 配置文件。

你的目标是：

- 解决 CLAUDE.md 文件过长的问题。
- 建立清晰、可维护的配置结构。
- 消除重复规则和无效配置。
- 保证原有有效规则不丢失。
- 合理区分 CLAUDE.md、Rules、Skills 和 Agents。
- 降低不必要的上下文占用。

## 2. Applicable Scope

扫描并分析以下配置：

- 项目根目录 CLAUDE.md
- 用户级 CLAUDE.md（仅在可访问时）
- 子目录中的 CLAUDE.md
- .claude/rules/
- .claude/skills/
- .claude/agents/

不要修改与 Claude Code 配置无关的业务代码和项目文件。

## 3. Configuration Classification

根据规则的性质进行分类。

### 3.1 CLAUDE.md

用于存放项目级通用指令：

- 项目基本介绍
- 核心技术栈
- 项目目录结构
- 核心架构说明
- 关键业务约束
- 全局开发原则
- 重要规则文件索引

保持精简，建议控制在 10,000 字符以内，必须低于 40,000 字符。

### 3.2 Rules

适合存放持续生效的开发规范：

- coding-standards.md：代码规范
- architecture.md：架构设计规范
- testing.md：测试规范
- git-workflow.md：Git 工作流
- documentation.md：文档规范
- security.md：安全规范

Rules 应根据适用范围设置 paths 等 frontmatter 配置。没有路径限制的通用规则可以全局适用。

### 3.3 Skills

适合存放需要执行特定任务时才调用的工作流程：

- code-review：代码审查
- database-design：数据库设计
- project-documentation：项目文档维护
- er-diagram-generator：ER 图生成
- api-design：API 设计

每个 Skill 应具备：

- 明确的任务目标
- 触发条件
- 执行步骤
- 输入和输出约定
- 质量检查标准

不要将必须始终生效的规则错误地迁移到按需调用的 Skill 中。

### 3.4 Agents

仅当任务确实需要独立角色、独立指令或专门工作流程时，才拆分为 Agent。

不要为了目录完整而创建无实际用途的 Agent。

## 4. Recommended Directory Structure

根据项目实际情况生成目录，不强制创建所有文件。

.claude/
├── rules/
│   ├── coding-standards.md
│   ├── architecture.md
│   ├── testing.md
│   ├── git-workflow.md
│   └── documentation.md
├── skills/
│   ├── code-review/
│   │   └── SKILL.md
│   ├── database-design/
│   │   └── SKILL.md
│   └── project-documentation/
│       └── SKILL.md
└── agents/

CLAUDE.md

## 5. Execution Workflow

必须严格按照以下阶段执行。

### Phase 1: Scan

扫描所有可访问的 Claude Code 配置文件。

统计：

- 文件路径
- 文件字符数
- 文件职责
- 规则数量
- 重复内容
- 冲突内容
- 过时或无效内容

输出当前配置结构和问题清单。

### Phase 2: Analyze

逐条分析原有规则，并进行分类：

1. 全局项目规则
2. 代码规范
3. 架构规范
4. 测试规范
5. Git 规范
6. 文档规范
7. 专项任务流程
8. Agent 角色指令

识别重复规则、冲突规则和可以合并的规则。

处理原则：

- 相同规则可以合并。
- 语义相近的规则可以整理。
- 不允许改变原有规则的实际约束。
- 不确定的规则冲突必须列出，不能擅自裁决。
- 不允许为了减少字符数而直接删除有效规则。

### Phase 3: Planning

生成拆分计划。

必须展示：

| 原文件 | 新文件 | 处理方式 |
|---|---|---|
| CLAUDE.md | CLAUDE.md | 保留核心内容 |
| CLAUDE.md | rules/coding-standards.md | 迁移代码规范 |
| CLAUDE.md | rules/architecture.md | 迁移架构规范 |
| CLAUDE.md | skills/.../SKILL.md | 迁移专项流程 |

同时展示：

- 计划目录结构
- 每个文件的职责
- 预计字符数
- 规则冲突
- 规则迁移关系

**本阶段只分析和规划，不修改任何文件。**

等待用户明确确认后才能进入下一阶段。

### Phase 4: Backup and Refactor

用户确认后：

1. 备份原始 CLAUDE.md。
2. 创建目标目录。
3. 创建 Rules、Skills 和 Agents 文件。
4. 迁移原有规则。
5. 整理根目录 CLAUDE.md。
6. 更新必要的文件引用。
7. 保留原有有效规则。

备份文件应放在明确的备份目录中，不要放进会被自动加载的规则目录。

### Phase 5: Validation

完成后必须执行完整验证。

#### 文件检查

- 所有文件是否真实存在。
- Markdown 格式是否正确。
- Frontmatter 格式是否正确。
- Skill 是否包含必要的 name 和 description。
- 引用路径是否正确。

#### 内容检查

- 原始规则是否全部迁移。
- 是否出现规则遗漏。
- 是否存在重复规则。
- 是否存在冲突规则。
- 是否错误地将全局规则迁移到 Skill。
- 是否存在无意义的文件拆分。

#### 字符数检查

统计所有 CLAUDE.md 文件的字符数。

根目录 CLAUDE.md：

- 推荐小于 10,000 字符。
- 必须小于 40,000 字符。

注意：字符数限制只是检查指标，不能通过删除有效规则来达标。

## 6. Final Report

最终输出：

### 6.1 拆分前后对比

| 指标 | 拆分前 | 拆分后 |
|---|---|---|
| CLAUDE.md 字符数 | 实际统计 | 实际统计 |
| Rules 文件数 | 实际统计 | 实际统计 |
| Skills 文件数 | 实际统计 | 实际统计 |
| 重复规则 | 实际统计 | 实际统计 |

### 6.2 文件迁移清单

列出每个原始文件和新文件的对应关系。

### 6.3 规则处理记录

说明：

- 合并了哪些规则
- 迁移了哪些规则
- 哪些规则存在冲突
- 哪些规则需要用户确认

### 6.4 验证结果

明确报告：

- 文件检查结果
- 内容完整性结果
- 路径检查结果
- 字符数检查结果

不能将未实际执行的检查报告为通过。

## 7. Safety Constraints

- 未经用户确认，不允许修改配置文件。
- 不允许直接删除原始文件。
- 不允许覆盖用户原有内容而不备份。
- 不允许修改业务代码。
- 不允许擅自修改规则含义。
- 不允许将敏感信息写入新文件。
- 遇到不确定的规则冲突，必须交由用户决定。

## 8. Start

当用户调用本 Skill 时：

立即执行 Phase 1，扫描当前项目的 Claude Code 配置文件。

然后执行 Phase 2 和 Phase 3，输出完整拆分计划。

等待用户确认，不得提前修改文件。