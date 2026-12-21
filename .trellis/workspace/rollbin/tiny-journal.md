# Change journal (tiny-trellis)

## 2026-12-17 16:21
- Reason: 初始化原型与lnav规范索引
- Changed: .trellis/spec/index.md, .trellis/spec/lnav-format.md, .trellis/spec/yarn-log-prototype.md
- Verify: none — specs only
- Checks: no project checks registered
- Review: self
- Commit: c5222e9 (with uncommitted changes)

## 2026-12-17 16:30
- Reason: 统一原型角色回退命名并补充回归测试
- Changed: .trellis/spec/yarn-log-prototype.md, proto/yarnlog_split_proto.py, tests/test_yarnlog_split_proto.py
- Verify: `python3 -m unittest discover -s tests -v` — exit 0 — OK
- Checks: no project checks registered
- Review: self
- Commit: c5222e9 (with uncommitted changes)

## 2026-12-18 09:32
- Reason: 审核并细化YARN拆分器初版设计
- Changed: BRIEF.md
- Verify: `git diff --check -- BRIEF.md && python3 -m unittest discover -s tests -v` — exit 0 — OK
- Checks: no project checks registered
- Review: self
- Commit: c5222e9 (with uncommitted changes)

## 2026-12-18 10:18
- Reason: 根据 Gemini 与独立复核完善 YARN 拆分器设计契约和验收项
- Changed: BRIEF.md
- Verify: `git diff --check -- BRIEF.md` — exit 0 — no output
- Checks: no project checks registered
- Review: independent
- Commit: c5222e9 (with uncommitted changes)

## 2026-12-18 10:36
- Reason: 依据 Gemini 与独立复核收敛 YARN 拆分器设计契约与验收边界
- Changed: BRIEF.md
- Verify: `git diff --check -- BRIEF.md && python3 -m unittest discover -s tests -v` — exit 0 — OK
- Checks: no project checks registered
- Review: independent
- Commit: c5222e9 (with uncommitted changes)

## 2026-12-21 18:18
- Reason: 完成严格字节级 PowerShell 拆分器、Pages 查看器接入、测试和线上部署验证
- Changed: .github/workflows/pages.yml, .trellis/tasks/2026-12-21-实现正式-powershell-拆分器并接入-web-查看器.md, INTEGRATION.md, README.md, configs/default/de-keymap.json.sample, configs/default/default-keymap.json.sample, configs/default/default-theme.json.sample, configs/default/dracula.json.sample, configs/default/eldar.json.sample, configs/default/fr-keymap.json.sample, configs/default/grayscale.json.sample, configs/default/modus-operandi.json.sample, configs/default/monocai.json.sample, configs/default/night-owl.json.sample, configs/default/root-config.json.sample, configs/default/solarized-dark.json.sample, configs/default/solarized-light.json.sample, configs/default/sv-keymap.json.sample, configs/default/uk-keymap.json.sample, configs/default/us-keymap.json.sample, src/Split-YarnLog.ps1, tests/Split-YarnLog.Tests.ps1, web/index.html
- Verify: `out/pwsh-7.7.1/pwsh -NoLogo -NoProfile -Command 'Import-Module Pester -RequiredVersion 5.7.1; Invoke-Pester -Path ./tests -Output Detailed'` — exit 0 — Tests Passed: 18, Failed: 0, Skipped: 1, Inconclusive: 0, NotRun: 0
- Checks: no project checks registered
- Review: independent
- Task: .trellis/tasks/2026-12-21-实现正式-powershell-拆分器并接入-web-查看器.md
- Commit: 591a282 (with uncommitted changes)
