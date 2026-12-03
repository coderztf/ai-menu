# 实施计划

1. 在根目录 `.gitignore` 添加 `.DS_Store` 规则。
2. 用 `git rm --cached -- .DS_Store` 从索引移除已跟踪记录，保留磁盘文件。
3. 检查本地文件、Git 索引、忽略规则及状态。

影响范围为根目录 `.gitignore` 和 `.DS_Store` 的 Git 索引记录。

验收通过：本地 `.DS_Store` 仍存在，Git 索引已移除该文件，根目录和子目录中的 `.DS_Store` 均匹配忽略规则。
