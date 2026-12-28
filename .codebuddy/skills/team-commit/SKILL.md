---
name: team-commit
description: >-
  多人协作管理平台的提交前检查与提交规范助手。只要涉及提交代码、commit、推送、
  push、提 PR、合并请求、"把这次改动交上去"、"提交前先跑一遍"、"能不能直接推 main"，
  就应该使用这个 skill。它会读取项目的 CI 定义，按同样的标准在本地复跑一遍检查
  （Django 配置检查、迁移一致性、端到端烟测、前端构建、敏感信息扫描），校验 commit
  message 是否符合 Conventional Commits，拦截直接提交 main 分支，并在 PR 前检查分支是否
  线性、是否落后主干、Rebase and merge 是否会冲突，给出「feat 分支 + PR」的正确路径与
  平台上的联动方式。
---

# 团队提交流程

这个项目的提交有四条硬规则，违反任何一条都会在 CI、主干保护或本地运行时被挡下来。
与其等出问题，不如提交前在本地用同样的标准跑一遍 —— 这个 skill 就是把这件事标准化。

## 四条规则（以及为什么）

### 1. 不在 main 上提交，改动走 feat 分支 + PR

主干 `main` 是受保护分支：GitHub 上勾了 "Require a pull request" 与 "Do not allow bypassing"，
直推会被服务端拒绝；而且**只有走 PR 的提交才会在平台的提交树里留下 PR 记录**，代码工程域的
分支进度、迁出点、需求单关联全靠这条链路。所以任何改动都先落到 `feat/*` 分支。

分支命名建议带需求单号：`feat/STAR-1024-导出月报`，这样平台按 `--story=` 回填关联时一眼能对上。

例外说明：把**已经评审过的 PR 合并回主干**时，main 上本来就会出现合并提交（merge commit 或
rebase 后的提交），这是正常流程；这条规则拦的是「把还没走 PR 的开发改动直接提交到 main」。
合并动作本身照常做，不需要为绕过检查而改写提交历史。

### 2. commit message 遵循 Conventional Commits

格式：`type(scope): 一句话描述`，type 取值 `feat` / `fix` / `docs` / `refactor` / `perf` /
`test` / `chore` / `build` / `ci`。首行控制在 72 字符内。

涉及需求单的改动，请在描述后面附上平台约定的序号：`--story=1024`。后端会从这个标记反查
需求单并自动建立 commit ↔ 需求单关联，平台提交树上就会显示对应单号的徽标。

### 3. 提交前跑通与 CI 相同的检查

CI 定义在 `.github/workflows/ci.yml`，它就是唯一权威标准。下面的脚本会解析这个文件，
把里面声明的步骤在本地复跑一遍，避免"本地能跑、CI 红了"。

### 4. 提交/推送前必须对齐最新 main（不可跳过，不需要用户提醒）

本仓库是**前后端同仓**：`frontend/` 和 `backend/` 共享同一个工作目录、同一条检出的分支。
开发分支落后 main 时，切到这条分支意味着工作目录里的**另一半代码也退回旧版**——
前端新页面配旧后端接口就是 404，权限类修复没跟上是 403（2026-11-30 提交树页两连坑）。

**只要用户说"提交/推送/开 PR"，第一件事就是 fetch + rebase main，不要等用户再强调。**
工作区有未提交改动时按下面这套走（直接 rebase 会被拒）：

```bash
git fetch origin
git rev-list --count HEAD..origin/main      # 0 = 已对齐；非 0 必须 rebase
git stash push -u -m "wip: <主题>"           # 有改动时先暂存（-u 连新文件一起）
git rebase origin/main
git stash pop                               # 冲突先解决；解不了就 abort 后求助
```

共享分支（`feat/dev` 这类多人共用的分支）在 rebase main 前还要先对齐它自己的远端，
避免把别人刚推的提交丢掉：

```bash
git rev-list --count HEAD..origin/feat/dev   # >0 表示远端有别人的新提交
git diff --stat HEAD origin/feat/dev        # 为空 = 只是重复提交（SHA 不同），可 reset 对齐
```

- rebase 会重写历史，推送必须用 `git push --force-with-lease origin <分支>`，禁止裸 `--force`；
- **禁止用 `git merge origin/main` 更新 feat 分支**：会生成 merge commit，GitHub 的
  "Rebase and merge" 会直接拒绝；只能 rebase；
- 检查脚本（precommit_check.py）把「基线对齐检查」列为一等公民：落后 main 直接 FAIL，
  提交都过不了，不用等运行时炸。

#### GitHub 网络异常：优先用本地代理端口，没有再回退默认方式

当 `git fetch` / `git push` / `git ls-remote` 访问 GitHub 报网络错误（如
`SSL_read: unexpected eof`、`CONNECT tunnel failed 504`、`Failed to connect`、
`Connection timed out`、`gateway_timeout`）时，**不要立刻放弃，也不要直接改走 API 拼装提交**，
按下面顺序处理：

1. 用包装脚本重试同一条 git 命令：

   ```bash
   python .codebuddy/skills/team-commit/scripts/git_with_proxy.py fetch origin
   python .codebuddy/skills/team-commit/scripts/git_with_proxy.py push origin <分支名>
   ```

2. 脚本会先跑一遍默认 `git`；遇到 GitHub 网络错误时，自动枚举本机回环监听端口，
   用 HTTP `CONNECT github.com:443` 探测哪些端口是可用代理（如 `127.0.0.1:10808`、
   `7890`、`7897` 等），再用 `git -c http.proxy=http://127.0.0.1:<port> ...` 重试。
3. 代理只通过命令行 `-c http.proxy=...` 单次传入，**不修改用户全局 `http.proxy` 配置**。
4. 本地代理都探测不通时，脚本自动回退默认网络方式再试一次；仍失败再提示用户检查
   本机代理/VPN 开关（环境变量里的代理可能是沙箱/IDE 网关，不代表本机直连代理不可用）。

`precommit_check.py` 的基线 `fetch origin main` 已内置这条回退链路。

## 执行步骤

### 第 1 步：对齐基线 + 确认在开发分支上

```bash
git fetch origin
git rev-list --count HEAD..origin/main   # 非 0 就必须 rebase，见规则 4
git stash push -u -m "wip: <主题>"        # 工作区不干净时先暂存
git rebase origin/main
git stash pop
git rev-parse --abbrev-ref HEAD          # 期望 feat/* 或其他非主干分支
```

在 `main` 上就先 `git switch -c feat/<主题>`，别在主干上改代码。

### 第 2 步：跑检查脚本

```bash
python .codebuddy/skills/team-commit/scripts/precommit_check.py
```

脚本会做四件事，并按 CI 的步骤清单逐项打印 `[PASS]` / `[FAIL]`：

1. **读 CI 定义**：解析 `.github/workflows/ci.yml`，列出 CI 实际会跑的步骤，按需执行对应本地检查；
   如果 CI 新增了脚本还没覆盖的步骤，会明确提示「本地脚本落后于 CI，请同步」。
2. **分支校验**：当前分支是 `main` / `master` 直接判失败。
3. **提交内容校验**：列出待提交文件，并校验 commit message 格式（可用 `--message` 传入准备写的
   message，否则校验最近一次提交）。
4. **实际跑检查**：后端 `check` / `makemigrations --check` / `migrate` / 演示数据 / 端到端烟测、
   前端 `npm run build`、敏感信息扫描。

退出码非 0 表示还有没过，先修再提交。

### 第 3 步：写 commit message 并提交

```bash
git add -A
git commit -m "feat(backend): 新增提交树接口并回填需求单关联 --story=1024"
```

### 第 4 步：PR 前检查能否 Rebase and merge（必须）

```bash
python .codebuddy/skills/team-commit/scripts/check_pr_ready.py
```

它会检查五件事，全部 `[PASS]` 才能点 "Rebase and merge"：

1. 当前不在 `main` / `master`；
2. 已对齐 `origin/main`（落后 0 个提交）；
3. 分支是线性的，没有 merge commit；
4. 模拟 rebase 到 `origin/main` 无冲突（优先 `git merge-tree`，旧 Git 用临时 worktree 真跑）；
5. 工作区是否还有未提交改动（只警告）。

输出 `[FAIL]` 时会直接给出修复命令；退出码非 0 不要开 PR。

### 第 5 步：推分支并开 PR

```bash
git push -u origin feat/STAR-1024-导出月报
```

推送后按仓库地址给出 PR 创建链接：

```
https://github.com/HermitWJ/Code-Development-Team-Collaboration-Management-Platform/compare/main...<分支名>?expand=1
```

合并方式选 **Rebase and merge**。主干要求 linear history，不要选 "Create a merge commit"；
只有明确允许压平历史时才用 Squash and merge。

### 第 6 步：等 CI 绿了再合

主干保护里勾了 "Require status checks to pass"，CI 没绿就合不进去。三个 check 分别是
「后端 · 配置检查与端到端烟测」「前端 · 构建」「敏感信息扫描」。

## 与平台代码工程域的联动

平台只读接入远程仓库，成员 push 之后会自动同步，所以**分支名和 commit 标题直接决定平台上的呈现**：

| 你的动作 | 平台上的效果 |
| --- | --- |
| 分支 `feat/STAR-1024-...` 从 main 切出 | 分支页出现这条分支，迁出点 = 它从 main 切出的那个提交 |
| commit 标题带 `--story=1024` | 提交树上该节点显示 `STAR-1024` 徽标，需求单详情能反向看到这条提交 |
| push 到远程 | webhook 触发同步，提交树与分支汇总自动更新（没配 webhook 时由定时校准兜底，最长延迟几分钟） |

所以「改代码 → 推 feat 分支 → 开 PR → 合 main」这条链，和平台上的「分支树 / 迁出点 /
需求单关联」是同一件事的两端：分支和标题写对了，平台上的进度才是准的。

## PR 前检查没过怎么办

| 检查结果 | 原因 | 修复 |
| --- | --- | --- |
| 落后 `origin/main` | 分支基线旧 | `git fetch origin && git rebase origin/main` |
| 存在 merge commit | 曾用 `git merge origin/main` 同步 | `git rebase -i origin/main` 删掉 merge 提交；历史本身是并行分叉、冲突太多时，用 `git reset --soft origin/main && git commit` 压成一个提交 |
| rebase 冲突 | 与主干改了同一段 | `git rebase origin/main`，解决后 `git add -A && git rebase --continue`；实在解不了就 `git rebase --abort` 后求助 |
| 工作区有改动 | 还没提交 | 先 `git add -A && git commit`，否则不会进入 PR |
| 没有新提交 | 分支和 main 一样 | 确认代码是否已经合并过 |

**不要用 merge commit 绕过 rebase 检查**：主干要求 linear history，merge commit 会被拒绝，
平台的分支进度也会出现多余节点。

## 检查没过怎么办

- **端到端烟测失败**：先看是哪一组检查挂了（脚本会打印组号与原因），本地复现：
  `cd backend && DB_ENGINE=sqlite .venv/Scripts/python.exe smoke_test.py`。
- **敏感信息扫描失败**：命中的是 `.github/scan/patterns.txt` 里的规则；真实凭据必须从代码和
  文档里移除，改用环境变量注入。注意这个规则文件本身是豁免的，别把规则字面量抄进文档，
  否则会自己命中自己。
- **迁移一致性失败**（`makemigrations --check`）：模型改了但没生成迁移，跑
  `python manage.py makemigrations` 补上，并把迁移文件一起提交。
- **前端构建失败**：`npm run build`，报错会直接指出是哪个组件。
- **烟测会动数据吗**：不会。`smoke_test.py` 在 `DB_ENGINE=sqlite` 且没有显式指定
  `SQLITE_DB_PATH` 时，自动切到 `backend/db.smoke.sqlite3`，每次运行重建并自动灌演示数据，
  **绝不碰开发库 `db.sqlite3`**。历史教训：早期版本在开发库上清理 `no_seq >= 1024` 的需求单，
  把握手建的数据一起删了，且把发号器重置回 1023，导致"新建的单总落在被删区间"。
  手工调试要用别的库时，显式 `SQLITE_DB_PATH=/path/to/xx.sqlite3` 并自行 migrate。

## 常见请求的应对

| 用户说 | 怎么做 |
| --- | --- |
| "帮我提交这些改动" | 先跑第 1、2 步，确认分支与检查，再按规范写 message 提交、推送并给 PR 链接 |
| "提交/推送/开 PR"（任何说法） | **先 fetch + rebase origin/main**（脏工作区先 stash），跑检查，再提交并 `--force-with-lease` 推送；用户不需要重复提醒 |
| "直接推 main 行不行" | 不行，解释保护规则与平台提交树的需求，改走 feat 分支 + PR |
| "这个 PR 能不能 rebase merge" | 先跑 `check_pr_ready.py`；FAIL 就按输出的命令修，不要点按钮试 |
| "CI 挂了帮我看看" | 打开对应 run 的日志定位失败的 job；本地按同样的命令复现 |
| "这个 commit message 行不行" | 用脚本的 message 校验，或按上面的格式规范判断 |
| GitHub fetch/push 报 SSL EOF、CONNECT 504、超时 | 先跑 `python .codebuddy/skills/team-commit/scripts/git_with_proxy.py <原git参数>`，自动优先用本机可用代理端口，没有再回退默认方式 |
